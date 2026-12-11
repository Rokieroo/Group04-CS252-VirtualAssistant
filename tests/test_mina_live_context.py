"""Mina reads the learner's live stage and today's sessions on every turn."""

from datetime import timedelta

from fastapi.testclient import TestClient

from app.companion import Companion, CompanionContext
from app.companion.persona import SYSTEM_PROMPT
from assistant.backend import services
from assistant.backend.models import (
    Course,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    User,
)


def _register(client: TestClient, email: str) -> tuple[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123",
            "name": "Learner",
            "account_level": "university",
            "birth_year": 2002,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["user"]["id"]


def _seed(app, user_id: str, now) -> None:
    with app.state.database.sessions() as db:
        db.add(Course(id="crs-mina", owner_id=user_id, title="Data Structures"))
        db.flush()
        db.add(Roadmap(id="rm-mina", course_id="crs-mina", user_id=user_id, title="DS"))
        db.flush()
        db.add_all(
            [
                RoadmapNode(id="nd-mina-1", roadmap_id="rm-mina", type="topic", title="Arrays",
                            week=1, duration_minutes=60, status="verified_passed"),
                RoadmapNode(id="nd-mina-2", roadmap_id="rm-mina", type="topic", title="Recursion",
                            week=2, duration_minutes=60),
            ]
        )
        db.flush()
        db.add(
            Task(id="task-mina", owner_id=user_id, assignee_id=user_id, title="Study Recursion",
                 roadmap_node_id="nd-mina-2", duration_minutes=45, status="pending",
                 due_at=now + timedelta(days=2))
        )
        db.flush()
        db.add(
            ScheduleEntry(id="se-mina", user_id=user_id, task_id="task-mina", starts_at=now,
                          ends_at=now + timedelta(minutes=45), status="planned")
        )
        db.commit()


def test_snapshot_has_server_stage_titles_and_today_agenda(app, clock):
    now = clock[0]
    with TestClient(app) as client:
        _, user_id = _register(client, "mina_snapshot@example.com")
        _seed(app, user_id, now)
        with app.state.database.sessions() as db:
            snapshot = services._live_context_snapshot(
                db, db.get(User, user_id), "crs-mina", {"active_node_title": "Page open"}, now
            )
    assert snapshot["course_title"] == "Data Structures"
    assert snapshot["active_stage_title"] == "Recursion"
    assert snapshot["current_week"] == 2
    assert snapshot["active_node_title"] == "Page open"  # the client's page, kept apart
    assert snapshot["today"] == [
        {"title": "Study Recursion", "local_time": snapshot["today"][0]["local_time"],
         "minutes": 45, "status": "planned"}
    ]


def test_offline_reply_names_the_live_stage_and_todays_session(app, clock):
    now = clock[0]
    with TestClient(app) as client:
        token, user_id = _register(client, "mina_offline@example.com")
        _seed(app, user_id, now)
        headers = {"Authorization": f"Bearer {token}"}
        vi = client.post(
            "/api/v1/ai/chat",
            headers=headers,
            json={"message": "Hôm nay mình nên học gì?", "course_id": "crs-mina"},
        )
        assert vi.status_code == 200, vi.text
        assert vi.json()["provider"] == "offline"
        assert "Recursion" in vi.json()["reply"]
        assert "Hôm nay: Study Recursion lúc" in vi.json()["reply"]

        en = client.post(
            "/api/v1/ai/chat",
            headers=headers,
            json={"message": "What should I study today?", "course_id": "crs-mina"},
        )
        assert en.status_code == 200, en.text
        reply = en.json()["reply"]
        assert "Course progress: 1/2 stages passed by test, now on Week 2 (Recursion)." in reply
        assert "Today: Study Recursion at" in reply


def test_offline_note_marks_finished_sessions_and_handles_no_snapshot():
    base = {
        "name": "An", "timezone": "Asia/Ho_Chi_Minh", "mood": "neutral", "mode": "buddy",
        "personality": "warm",
        "weekly_progress": {"completed_minutes": 0, "completed_tasks": 0, "total_tasks": 0},
    }
    done = CompanionContext(
        **base,
        context_snapshot={"today": [{"title": "Graphs", "local_time": "08:00", "minutes": 30,
                                     "status": "completed"}]},
    )
    assert "Hôm nay: Graphs lúc 08:00 (đã xong)." in Companion._offline(done, "x", "vi").text
    plain = Companion._offline(CompanionContext(**base), "x", "en").text
    assert "Today:" not in plain and "Course progress" not in plain


def test_study_prompt_presents_mina_as_pathly_companion():
    assert SYSTEM_PROMPT.startswith("You are Mina, Pathly's AI study companion.")
    assert "You are Pathly," not in SYSTEM_PROMPT


def test_today_agenda_is_dst_safe_on_fall_back_day(app):
    from datetime import UTC, datetime

    with TestClient(app) as client:
        _, user_id = _register(client, "mina_dst@example.com")
        now_dst = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
        with app.state.database.sessions() as db:
            user = db.get(User, user_id)
            user.timezone = "America/New_York"
            db.add(Course(id="crs-dst", owner_id=user_id, title="DST Course"))
            db.flush()
            db.add(Roadmap(id="rm-dst", course_id="crs-dst", user_id=user_id, title="DST"))
            db.flush()
            db.add(RoadmapNode(id="nd-dst", roadmap_id="rm-dst", type="topic", title="Graphs", week=1, duration_minutes=60))
            db.flush()
            db.add(
                Task(
                    id="task-dst",
                    owner_id=user_id,
                    assignee_id=user_id,
                    title="Late Graphs",
                    roadmap_node_id="nd-dst",
                    duration_minutes=30,
                    status="pending",
                    due_at=now_dst + timedelta(days=2),
                )
            )
            db.flush()
            # 2026-11-01 23:30-05:00 = 2026-11-02 04:30 UTC (still Nov 1 in America/New_York)
            db.add(
                ScheduleEntry(
                    id="se-dst-in",
                    user_id=user_id,
                    task_id="task-dst",
                    starts_at=datetime(2026, 11, 2, 4, 30, tzinfo=UTC),
                    ends_at=datetime(2026, 11, 2, 5, 0, tzinfo=UTC),
                    status="planned",
                )
            )
            # 2026-11-02 00:15-05:00 = 2026-11-02 05:15 UTC (Nov 2 in America/New_York)
            db.add(
                ScheduleEntry(
                    id="se-dst-out",
                    user_id=user_id,
                    task_id="task-dst",
                    starts_at=datetime(2026, 11, 2, 5, 15, tzinfo=UTC),
                    ends_at=datetime(2026, 11, 2, 5, 45, tzinfo=UTC),
                    status="planned",
                )
            )
            db.commit()
        with app.state.database.sessions() as db:
            agenda = services._today_agenda(db, db.get(User, user_id), now_dst)
        assert agenda == [
            {"title": "Late Graphs", "local_time": "23:30", "minutes": 30, "status": "planned"}
        ]
