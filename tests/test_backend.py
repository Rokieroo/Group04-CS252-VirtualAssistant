from datetime import UTC, datetime, timedelta

import pytest
from conftest import availability, plan, register, task
from sqlalchemy import event, select

from assistant.backend.models import AuthSession, User


def test_accounts_hash_password_and_sessions_and_revoke(
    client, app, account, headers, clock
):
    assert "password" not in str(account)
    with app.state.database.sessions() as db:
        user = db.get(User, account["user"]["id"])
        assert user.password_hash.startswith("$argon2id$")
        assert "correct-horse-123" not in user.password_hash
        session = db.scalar(select(AuthSession))
        assert session.token_hash != account["access_token"]
    assert client.get("/api/v1/me", headers=headers).json()["name"] == "Minh"
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": "MINH@example.com", "password": "wrong"}
        ).status_code
        == 401
    )
    logged = client.post(
        "/api/v1/auth/login",
        json={"email": "MINH@example.com", "password": "correct-horse-123"},
    )
    assert logged.status_code == 200
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/v1/me", headers=headers).status_code == 401
    new_headers = {"Authorization": "Bearer " + logged.json()["access_token"]}
    clock[0] += timedelta(days=31)  # past the fixture's 30-day session
    assert client.get("/api/v1/me", headers=new_headers).status_code == 401


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/me",
        "/api/v1/tasks",
        "/api/v1/goals",
        "/api/v1/schedule",
        "/api/v1/ai/messages",
        "/api/v1/notifications",
        "/api/v1/reports/weekly",
    ],
)
def test_private_endpoints_require_authentication(client, path):
    assert client.get(path).status_code == 401


def test_register_duplicates_input_and_profile_validation(client, headers):
    assert (
        client.post(
            "/api/v1/auth/register",
            json={
                "name": "Other",
                "email": "MINH@example.com",
                "password": "long-enough-123",
                "birth_year": 2004,
            },
        ).status_code
        == 409
    )
    assert (
        client.patch(
            "/api/v1/me", headers=headers, json={"timezone": "Imaginary/Place"}
        ).status_code
        == 422
    )
    assert (
        client.patch("/api/v1/me", headers=headers, json={"name": None}).status_code == 422
    )
    assert (
        client.patch(
            "/api/v1/me", headers=headers, json={"personality": "possessive"}
        ).status_code
        == 422
    )
    result = client.patch(
        "/api/v1/me",
        headers=headers,
        json={"personality": "direct", "timezone": "Asia/Saigon"},
    )
    assert result.status_code == 200
    assert result.json()["timezone"] == "Asia/Saigon"


def test_goal_crud_and_foreign_goal_protection(client, headers):
    goal = client.post(
        "/api/v1/goals", headers=headers, json={"title": "Pass CS252"}
    ).json()
    created = task(client, headers, goal_id=goal["id"])
    other = register(client, "Thang", "thang@example.com")
    other_headers = {"Authorization": "Bearer " + other["access_token"]}
    for method in ("get", "patch", "delete"):
        kwargs = {"json": {"title": "stolen"}} if method == "patch" else {}
        assert (
            getattr(client, method)(
                "/api/v1/goals/" + goal["id"], headers=other_headers, **kwargs
            ).status_code
            == 404
        )
    denied = client.post(
        "/api/v1/tasks",
        headers=other_headers,
        json={
            "title": "No",
            "duration_minutes": 30,
            "due_at": "2030-01-08T00:00:00Z",
            "goal_id": goal["id"],
        },
    )
    assert denied.status_code == 404
    assert (
        client.patch(
            "/api/v1/goals/" + goal["id"], headers=headers, json={"title": "Finish CS252"}
        ).status_code
        == 200
    )
    assert client.delete("/api/v1/goals/" + goal["id"], headers=headers).status_code == 204
    assert (
        client.get("/api/v1/tasks/" + created["id"], headers=headers).json()["goal_id"]
        is None
    )


def test_task_crud_validation_and_isolation(client, headers):
    created = task(client, headers)
    other = register(client, "Other", "other@example.com")
    other_headers = {"Authorization": "Bearer " + other["access_token"]}
    assert client.get("/api/v1/tasks", headers=other_headers).json() == []
    assert (
        client.get("/api/v1/tasks/" + created["id"], headers=other_headers).status_code
        == 404
    )
    assert (
        client.patch(
            "/api/v1/tasks/" + created["id"], headers=other_headers, json={"title": "No"}
        ).status_code
        == 404
    )
    assert (
        client.delete("/api/v1/tasks/" + created["id"], headers=other_headers).status_code
        == 404
    )
    for changes in (
        {"duration_minutes": 0},
        {"priority": 4},
        {"title": "  "},
        {"due_at": "2029-01-01T00:00:00Z"},
        {"due_at": "2030-01-08T09:00:00"},
    ):
        payload = {
            "title": "Bad",
            "duration_minutes": 30,
            "due_at": "2030-01-08T09:00:00Z",
            **changes,
        }
        assert (
            client.post("/api/v1/tasks", headers=headers, json=payload).status_code == 422
        )
    assert (
        client.patch(
            "/api/v1/tasks/" + created["id"], headers=headers, json={"title": None}
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/tasks/" + created["id"], headers=headers, json={"title": "Geometry"}
        ).status_code
        == 200
    )
    assert (
        client.delete("/api/v1/tasks/" + created["id"], headers=headers).status_code == 204
    )
    assert client.get("/api/v1/tasks", headers=headers).json() == []


def test_task_date_filter_uses_users_local_day(client, headers):
    created = task(client, headers, due_at="2030-01-08T00:30:00+07:00")
    assert client.get("/api/v1/tasks?date=2030-01-07", headers=headers).json() == []
    assert (
        client.get("/api/v1/tasks?date=2030-01-08", headers=headers).json()[0]["id"]
        == created["id"]
    )


def test_preview_commit_repeat_replan_and_capacity(client, headers):
    availability(client, headers)
    created = task(client, headers)
    preview = plan(client, headers, commit=False)
    assert preview["committed"] is False and len(preview["entries"]) == 2
    assert client.get("/api/v1/schedule", headers=headers).json() == []
    first = plan(client, headers)
    assert first["committed"] is True
    second = plan(client, headers)
    assert first["entries"] == second["entries"]
    assert len(client.get("/api/v1/schedule", headers=headers).json()) == 2
    no_capacity = plan(client, headers, daily_limit_minutes=30)
    assert no_capacity["unscheduled"] == [
        {"task_id": created["id"], "minutes": 60, "reason": "insufficient_capacity"}
    ]


def test_plan_without_availability_reports_unscheduled(client, headers):
    created = task(client, headers)
    result = plan(client, headers)
    assert result["entries"] == []
    assert result["unscheduled"][0]["task_id"] == created["id"]


def test_busy_block_clears_conflicts_and_replan_avoids_them(client, headers):
    availability(client, headers)
    task(client, headers, duration_minutes=150)
    plan(client, headers)
    response = client.post(
        "/api/v1/busy-blocks",
        headers=headers,
        json={
            "starts_at": "2030-01-07T10:00:00+07:00",
            "ends_at": "2030-01-07T11:00:00+07:00",
            "title": "Class",
        },
    )
    assert response.status_code == 201
    result = plan(client, headers)
    assert result["unscheduled"][0]["minutes"] == 30
    assert all(
        x["ends_at"] <= "2030-01-07T03:00:00Z"
        or x["starts_at"] >= "2030-01-07T04:00:00Z"
        for x in result["entries"]
    )
    assert (
        client.delete(
            "/api/v1/busy-blocks/" + response.json()["id"], headers=headers
        ).status_code
        == 204
    )


def test_check_in_idempotency_partial_credit_and_preserved_history(
    client, headers, clock
):
    availability(client, headers)
    created = task(client, headers)
    plan(client, headers)
    first = client.get("/api/v1/schedule", headers=headers).json()[0]
    url = "/api/v1/schedule/" + first["id"] + "/check-in"
    assert (
        client.post(url, headers=headers, json={"status": "completed"}).status_code
        == 409
    )
    clock[0] = datetime(2030, 1, 7, 3, tzinfo=UTC)
    assert (
        client.post(
            url, headers=headers, json={"status": "completed", "actual_minutes": 30}
        ).status_code
        == 200
    )
    assert (
        client.post(
            url, headers=headers, json={"status": "completed", "actual_minutes": 30}
        ).status_code
        == 200
    )
    assert (
        client.post(url, headers=headers, json={"status": "missed"}).status_code == 409
    )
    assert (
        client.get("/api/v1/tasks/" + created["id"], headers=headers).json()[
            "completed_minutes"
        ]
        == 30
    )
    plan(client, headers, starts_at="2030-01-07T10:00:00+07:00")
    entries = client.get("/api/v1/schedule", headers=headers).json()
    assert next(x for x in entries if x["id"] == first["id"])["actual_minutes"] == 30
    assert (
        sum(
            int(
                (
                    datetime.fromisoformat(x["ends_at"])
                    - datetime.fromisoformat(x["starts_at"])
                ).total_seconds()
                // 60
            )
            for x in entries
            if x["status"] == "planned"
        )
        == 60
    )
    assert (
        client.delete("/api/v1/tasks/" + created["id"], headers=headers).status_code == 409
    )


def test_missed_sessions_do_not_award_progress_and_can_be_replanned(
    client, headers, clock
):
    availability(client, headers)
    created = task(client, headers, duration_minutes=60)
    plan(client, headers)
    first = client.get("/api/v1/schedule", headers=headers).json()[0]
    clock[0] = datetime(2030, 1, 7, 3, tzinfo=UTC)
    assert (
        client.post(
            "/api/v1/schedule/" + first["id"] + "/check-in",
            headers=headers,
            json={"status": "missed"},
        ).status_code
        == 200
    )
    assert (
        client.get("/api/v1/tasks/" + created["id"], headers=headers).json()[
            "completed_minutes"
        ]
        == 0
    )
    result = plan(client, headers, starts_at="2030-01-07T10:00:00+07:00")
    assert len(result["entries"]) == 1
    report = client.get(
        "/api/v1/reports/weekly?start_date=2030-01-07", headers=headers
    ).json()
    assert report["missed_sessions"] == 1 and report["completed_minutes"] == 0


def test_complete_task_report_and_reminders(client, headers, clock):
    availability(client, headers)
    created = task(client, headers, duration_minutes=60)
    plan(client, headers)
    clock[0] = datetime(2030, 1, 7, 1, 50, tzinfo=UTC)
    first = client.get("/api/v1/notifications", headers=headers).json()
    second = client.get("/api/v1/notifications", headers=headers).json()
    reminders = [x for x in first if x["entry_id"]]
    assert len(reminders) == 1 and len(first) == len(second)
    assert (
        client.post(
            "/api/v1/notifications/" + reminders[0]["id"] + "/read", headers=headers
        ).json()["read"]
        is True
    )
    clock[0] = datetime(2030, 1, 7, 3, tzinfo=UTC)
    entry = client.get("/api/v1/schedule", headers=headers).json()[0]
    assert (
        client.post(
            "/api/v1/schedule/" + entry["id"] + "/check-in",
            headers=headers,
            json={"status": "completed"},
        ).status_code
        == 200
    )
    assert (
        client.get("/api/v1/tasks/" + created["id"], headers=headers).json()["status"]
        == "completed"
    )
    report = client.get(
        "/api/v1/reports/weekly?start_date=2030-01-07", headers=headers
    ).json()
    assert report["completed_minutes"] == 60 and report["completion_percent"] == 100
    assert not any(
        x["entry_id"] for x in client.get("/api/v1/notifications", headers=headers).json()
    )


def test_changing_availability_and_task_cancels_only_future_plans(client, headers):
    availability(client, headers)
    created = task(client, headers)
    plan(client, headers)
    assert (
        client.patch(
            "/api/v1/tasks/" + created["id"], headers=headers, json={"priority": 1}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/schedule", headers=headers).json() == []
    plan(client, headers)
    availability(client, headers, end="2030-01-07T11:00:00+07:00")
    assert client.get("/api/v1/schedule", headers=headers).json() == []


def test_cached_weekly_report_updates_after_task_changes(client, headers):
    assert client.get("/api/v1/reports/weekly", headers=headers).json()["total_tasks"] == 0
    created = task(client, headers)
    assert client.get("/api/v1/reports/weekly", headers=headers).json()["total_tasks"] == 1
    assert (
        client.patch(
            "/api/v1/tasks/" + created["id"], headers=headers, json={"status": "cancelled"}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/reports/weekly", headers=headers).json()["total_tasks"] == 0


def test_reading_notifications_never_writes(client, app, headers, clock):
    availability(client, headers)
    task(client, headers, duration_minutes=60)
    plan(client, headers)
    writes = []

    def record(connection, cursor, statement, *args):
        if statement.lstrip().split()[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
            writes.append(statement)

    clock[0] = datetime(2030, 1, 7, 1, 44, tzinfo=UTC)
    event.listen(app.state.database.engine, "before_cursor_execute", record)
    try:
        early = client.get("/api/v1/notifications", headers=headers).json()
        clock[0] = datetime(2030, 1, 7, 1, 45, tzinfo=UTC)
        due = client.get("/api/v1/notifications", headers=headers).json()
    finally:
        event.remove(app.state.database.engine, "before_cursor_execute", record)
    assert writes == []
    # The reminder appears exactly 15 minutes before the 02:00 UTC session.
    assert not any(x["entry_id"] for x in early)
    assert sum(bool(x["entry_id"]) for x in due) == 1


def test_hide_and_delete_course_cascade_and_ownership(client, app, headers, headers_b):
    from assistant.backend.catalog_models import Concept, Item
    from assistant.backend.models import (
        Course,
        CoursePrereq,
        ReviewCard,
        ReviewLog,
        Roadmap,
        RoadmapNode,
        ScheduleEntry,
        Source,
        Task,
    )

    other = headers_b

    c1 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Course To Hide & Delete", "code": "CS101"},
    ).json()
    c2 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Keep Course", "code": "CS102"},
    ).json()

    # PATCH hidden + GET /courses (?include_hidden)
    assert client.patch(
        f"/api/v1/courses/{c1['id']}",
        headers=other,
        json={"hidden": True},
    ).status_code == 404

    patched = client.patch(
        f"/api/v1/courses/{c1['id']}",
        headers=headers,
        json={"hidden": True},
    )
    assert patched.status_code == 200
    assert patched.json()["hidden"] is True

    all_courses = client.get("/api/v1/courses", headers=headers).json()
    assert {c["id"] for c in all_courses} == {c1["id"], c2["id"]}
    visible_only = client.get("/api/v1/courses?include_hidden=false", headers=headers).json()
    assert [c["id"] for c in visible_only] == [c2["id"]]

    # Unhiding restores visibility across reloads
    unhidden = client.patch(
        f"/api/v1/courses/{c1['id']}",
        headers=headers,
        json={"hidden": False},
    )
    assert unhidden.status_code == 200
    assert unhidden.json()["hidden"] is False
    visible_again = client.get("/api/v1/courses?include_hidden=false", headers=headers).json()
    assert {c["id"] for c in visible_again} == {c1["id"], c2["id"]}

    # Seed roadmap, node, source, concept, item, review_card, task, prereq on c1
    rm = client.post(
        f"/api/v1/courses/{c1['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Intro", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    client.post(
        f"/api/v1/courses/{c2['id']}/prereqs",
        headers=headers,
        json={"parent_course_id": c1["id"], "reason": "prereq"},
    )
    with app.state.database.sessions() as db:
        owner_id = db.get(Course, c1["id"]).owner_id
        db.add(Source(id="src-del-1", course_id=c1["id"], file_name="notes.txt", page=1, text="hello"))
        db.add(Concept(id="con-del-1", course_id=c1["id"], slug="intro", title="Intro"))
        db.flush()
        db.add(
            Item(
                id="item-del-1",
                concept_id="con-del-1",
                source_id="src-del-1",
                type="short",
                prompt="Q?",
                answer="A",
            )
        )
        db.flush()
        db.add(
            ReviewCard(
                user_id=owner_id,
                item_id="item-del-1",
                node_id=node_id,
                due_at=datetime(2030, 1, 8, tzinfo=UTC),
            )
        )
        db.add(
            ReviewLog(
                id="rlog-del-1",
                user_id=owner_id,
                item_id="item-del-1",
                node_id=node_id,
                rating=3,
                reviewed_at=datetime(2030, 1, 7, tzinfo=UTC),
                stability=2.0,
                difficulty=5.0,
            )
        )
        db.add(
            Task(
                id="task-del-1",
                created_at=datetime(2030, 1, 7, tzinfo=UTC),
                owner_id=owner_id,
                assignee_id=owner_id,
                title="Study Intro",
                description="",
                duration_minutes=30,
                completed_minutes=0,
                priority=2,
                due_at=datetime(2030, 1, 10, tzinfo=UTC),
                status="pending",
                roadmap_node_id=node_id,
            )
        )
        db.flush()
        db.add(
            ScheduleEntry(
                id="sched-del-1",
                created_at=datetime(2030, 1, 7, tzinfo=UTC),
                user_id=owner_id,
                task_id="task-del-1",
                starts_at=datetime(2030, 1, 8, 9, 0, tzinfo=UTC),
                ends_at=datetime(2030, 1, 8, 9, 30, tzinfo=UTC),
                status="planned",
                actual_minutes=0,
            )
        )
        db.commit()

    # DELETE requires ?confirm=true and ownership
    assert client.delete(f"/api/v1/courses/{c1['id']}", headers=headers).status_code == 400
    assert (
        client.delete(f"/api/v1/courses/{c1['id']}?confirm=true", headers=other).status_code
        == 404
    )

    deleted = client.delete(f"/api/v1/courses/{c1['id']}?confirm=true", headers=headers)
    assert deleted.status_code == 204

    with app.state.database.sessions() as db:
        assert db.get(Course, c1["id"]) is None
        assert db.get(Roadmap, rm["id"]) is None
        assert db.get(RoadmapNode, node_id) is None
        assert db.get(Source, "src-del-1") is None
        assert db.get(ReviewCard, (owner_id, "item-del-1")) is None
        assert db.get(ReviewLog, "rlog-del-1") is None
        assert db.get(Task, "task-del-1") is None
        assert db.get(ScheduleEntry, "sched-del-1") is None
        assert db.query(CoursePrereq).filter_by(parent_course_id=c1["id"]).all() == []
        assert db.get(Course, c2["id"]) is not None


def test_learning_preferences_refuse_a_week_that_its_days_cannot_hold(app, client, headers):
    """#678: weekly hours above 7 times the daily limit are refused, whichever field is sent."""
    path = "/api/v1/me/learning-preferences"

    def save(**fields):
        return client.patch(path, headers=headers, json=fields)

    both = save(weekly_hours=30, max_daily_minutes=30)
    assert (both.status_code, both.json()["detail"]) == (422, "weekly_hours_over_daily_limit")
    saved = client.get(path, headers=headers).json()
    assert saved["weekly_hours"] is saved["max_daily_minutes"] is None

    assert save(weekly_hours=7, max_daily_minutes=60).status_code == 200  # exactly 7 x 60 min
    assert save(weekly_hours=8).status_code == 422
    assert save(max_daily_minutes=59).status_code == 422
    saved = client.get(path, headers=headers).json()
    assert (saved["weekly_hours"], saved["max_daily_minutes"]) == (7, 60)

    # An account from before the check still changes its other preferences.
    with app.state.database.sessions() as db:
        user = db.get(User, client.get("/api/v1/me", headers=headers).json()["id"])
        user.weekly_hours, user.max_daily_minutes = 30, 30
        db.commit()
    assert save(weekly_reminder=False).status_code == 200
    assert save(weekly_hours=20).status_code == 422
    assert save(max_daily_minutes=300).status_code == 200


def test_learning_preferences_study_budget_and_planner_defaults(client, headers):
    # Invalid bounds rejected (weekly_hours 2-30, max_daily_minutes 30-480)
    assert (
        client.patch(
            "/api/v1/me/learning-preferences",
            headers=headers,
            json={"weekly_hours": 1},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/me/learning-preferences",
            headers=headers,
            json={"weekly_hours": 31},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/me/learning-preferences",
            headers=headers,
            json={"max_daily_minutes": 29},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/me/learning-preferences",
            headers=headers,
            json={"max_daily_minutes": 481},
        ).status_code
        == 422
    )

    saved = client.patch(
        "/api/v1/me/learning-preferences",
        headers=headers,
        json={"weekly_hours": 2, "max_daily_minutes": 60},
    )
    assert saved.status_code == 200
    assert saved.json()["weekly_hours"] == 2
    assert saved.json()["max_daily_minutes"] == 60

    # Partial preference update preserves previously saved study budget
    partial = client.patch(
        "/api/v1/me/learning-preferences",
        headers=headers,
        json={"guide_enabled": False},
    )
    assert partial.status_code == 200
    assert partial.json()["guide_enabled"] is False
    assert partial.json()["weekly_hours"] == 2
    assert partial.json()["max_daily_minutes"] == 60

    fetched = client.get("/api/v1/me/learning-preferences", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["weekly_hours"] == 2
    assert fetched.json()["max_daily_minutes"] == 60

    # Without availability, replan returns clear empty_reason
    task(client, headers, duration_minutes=180, due_at="2030-01-12T22:00:00+07:00")
    no_avail = client.post(
        "/api/v1/schedule/replan",
        headers=headers,
        json={
            "starts_at": "2030-01-07T08:00:00+07:00",
            "ends_at": "2030-01-13T22:00:00+07:00",
        },
    )
    assert no_avail.status_code == 200
    assert no_avail.json()["empty_reason"] == "no_availability"

    # With availability, replan without explicit limits respects saved 60 min/day & 120 min/week
    client.put(
        "/api/v1/availability",
        headers=headers,
        json={
            "windows": [
                {
                    "starts_at": "2030-01-07T09:00:00+07:00",
                    "ends_at": "2030-01-07T14:00:00+07:00",
                },
                {
                    "starts_at": "2030-01-08T09:00:00+07:00",
                    "ends_at": "2030-01-08T14:00:00+07:00",
                },
                {
                    "starts_at": "2030-01-09T09:00:00+07:00",
                    "ends_at": "2030-01-09T14:00:00+07:00",
                },
            ]
        },
    )
    replan = client.post(
        "/api/v1/schedule/replan",
        headers=headers,
        json={
            "starts_at": "2030-01-07T08:00:00+07:00",
            "ends_at": "2030-01-13T22:00:00+07:00",
            "max_session_minutes": 60,
        },
    )
    assert replan.status_code == 200
    body = replan.json()
    assert body["empty_reason"] is None
    # 180 min task capped by 120 min weekly budget (60 min/day across 2 days)
    scheduled_minutes = sum(
        int(
            (
                datetime.fromisoformat(e["ends_at"])
                - datetime.fromisoformat(e["starts_at"])
            ).total_seconds()
            // 60
        )
        for e in body["entries"]
    )
    assert scheduled_minutes == 120
    assert body["unscheduled"][0]["minutes"] == 60

    # Explicit limits in PlanRequest still override saved defaults
    override = client.post(
        "/api/v1/schedule/replan",
        headers=headers,
        json={
            "starts_at": "2030-01-07T08:00:00+07:00",
            "ends_at": "2030-01-13T22:00:00+07:00",
            "max_session_minutes": 60,
            "daily_limit_minutes": 180,
            "weekly_limit_minutes": 300,
        },
    )
    assert override.status_code == 200
    assert override.json()["unscheduled"] == []

    # Replanning a different week with no overlapping availability still reports no_availability
    next_week = client.post(
        "/api/v1/schedule/replan",
        headers=headers,
        json={
            "starts_at": "2030-01-14T08:00:00+07:00",
            "ends_at": "2030-01-20T22:00:00+07:00",
        },
    )
    assert next_week.status_code == 200
    assert next_week.json()["entries"] == []
    assert next_week.json()["empty_reason"] == "no_availability"
