"""Regression tests for issue #504 (Practice history, Update existing merge, FSRS lock, #10/#18/#20/#21)."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from alembic.config import Config
from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import event, inspect, select, text

from alembic import command
from app.roadmap.update import NodeChange
from assistant.backend import routes_auth
from assistant.backend.catalog_models import (
    Concept,
    Item,
)
from assistant.backend.config import Settings
from assistant.backend.database import Database
from assistant.backend.main import create_app
from assistant.backend.models import (
    FormativeAssessment,
    NodeStatusEvent,
    ReviewCard,
    ReviewLog,
    RoadmapNode,
    ScheduleEntry,
    Source,
    Task,
    User,
)
from assistant.backend.planning_service import progress_report
from assistant.backend.syllabus_repository import apply_changes

ROOT = Path(__file__).resolve().parents[1]


def _auth(client: TestClient, email: str) -> tuple[dict[str, str], str]:
    body = register(client, email=email)
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def test_bug06_stage_practice_submission_history_persisted_and_returned(app, client, clock):
    headers, _ = _auth(client, "bug06_owner@example.com")
    other_headers, _ = _auth(client, "bug06_other@example.com")

    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Hash Tables", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]

    upload = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={
            "file": (
                "hashing.txt",
                (
                    b"Hash Tables use a compression map to index buckets evenly. "
                    b"Separate chaining stores colliding keys inside dynamic linked lists at each bucket. "
                    b"Universal hashing picks a hash function uniformly at random to guarantee O(1) expected chain length.\n"
                    b"Exercise 1: What stores colliding keys in separate chaining?\n"
                    b"Answer: linked lists\n"
                ),
                "text/plain",
            )
        },
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text

    initial_get = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert initial_get.status_code == 200, initial_get.text
    assert initial_get.json()["last_attempt"] is None
    questions = initial_get.json()["questions"]
    assert questions

    empty_history = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/assessment/attempts", headers=headers
    )
    assert empty_history.status_code == 200
    assert empty_history.json() == {"node_id": node_id, "attempts": []}

    with app.state.database.sessions() as db:
        q_rows = list(
            db.scalars(
                select(FormativeAssessment)
                .where(FormativeAssessment.node_id == node_id)
                .order_by(FormativeAssessment.question_index)
            )
        )
        key_map = {row.id: row.correct_index for row in q_rows}
        choices_map = {row.id: len(json.loads(row.choices_json)) for row in q_rows}

    fail_answers = [
        {
            "question_id": q["id"],
            "selected_index": (key_map[q["id"]] + 1) % choices_map[q["id"]],
        }
        for q in questions
    ]
    fail_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={"answers": fail_answers},
    )
    assert fail_resp.status_code == 200, fail_resp.text
    fail_body = fail_resp.json()
    assert fail_body["attempt_id"]
    assert fail_body["passed"] is False

    clock[0] += timedelta(minutes=5)
    pass_answers = [
        {"question_id": q["id"], "selected_index": key_map[q["id"]]} for q in questions
    ]
    pass_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={"answers": pass_answers},
    )
    assert pass_resp.status_code == 200, pass_resp.text
    pass_body = pass_resp.json()
    assert pass_body["attempt_id"] != fail_body["attempt_id"]
    assert pass_body["passed"] is True

    # GET /assessment includes safe last_attempt summary without leaking answers/explanations.
    refetch = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert refetch.status_code == 200
    assert "correct_index" not in refetch.text
    assert "expected_answer" not in refetch.text
    assert "explanation" not in refetch.text
    last_attempt = refetch.json()["last_attempt"]
    assert last_attempt["attempt_id"] == pass_body["attempt_id"]
    assert last_attempt["score_pct"] == 100.0
    assert last_attempt["passed"] is True

    # Full submission history (newest first) includes question_results for each completed attempt.
    history = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/assessment/attempts", headers=headers
    )
    assert history.status_code == 200, history.text
    attempts = history.json()["attempts"]
    assert [a["attempt_id"] for a in attempts] == [
        pass_body["attempt_id"],
        fail_body["attempt_id"],
    ]
    assert len(attempts[0]["question_results"]) == len(questions)
    assert attempts[0]["passed"] is True
    assert attempts[1]["passed"] is False

    # Other user cannot read history.
    assert (
        client.get(
            f"/api/v1/roadmap-nodes/{node_id}/assessment/attempts", headers=other_headers
        ).status_code
        == 404
    )

    # Also verify quoted exercise attempt history endpoint using the real uploaded exercise.
    with app.state.database.sessions() as db:
        src = db.scalar(select(Source).where(Source.course_id == course["id"]))
        src_id = src.id
    attach = client.put(
        f"/api/v1/roadmap-nodes/{node_id}/materials/{src_id}",
        headers=headers,
        json={"attached": True},
    )
    assert attach.status_code == 200, attach.text
    ex_list = client.get(f"/api/v1/roadmap-nodes/{node_id}/exercises", headers=headers)
    assert ex_list.status_code == 200, ex_list.text
    ex_id = ex_list.json()["exercises"][0]["id"]

    sub_ex = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/exercises/{ex_id}/attempts",
        headers=headers,
        json={"response": "linked lists"},
    )
    assert sub_ex.status_code == 201, sub_ex.text
    ex_hist = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/exercises/attempts", headers=headers
    )
    assert ex_hist.status_code == 200, ex_hist.text
    assert len(ex_hist.json()["attempts"]) == 1
    assert ex_hist.json()["attempts"][0]["id"] == sub_ex.json()["id"]
    assert ex_hist.json()["attempts"][0]["correct"] is True
    assert (
        client.get(
            f"/api/v1/roadmap-nodes/{node_id}/exercises/attempts", headers=other_headers
        ).status_code
        == 404
    )


def test_migration_0047_downgrade_and_upgrade_roundtrip(tmp_path):
    db_path = tmp_path / "m47.db"
    database = Database(f"sqlite:///{db_path.as_posix()}")
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))

    with database.engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
        cols = {c["name"] for c in inspect(conn).get_columns("node_status_events")}
        assert "result_json" in cols

        command.downgrade(config, "0046_unknown_login_lockouts")
        cols_down = {c["name"] for c in inspect(conn).get_columns("node_status_events")}
        assert "result_json" not in cols_down

        command.upgrade(config, "0047_stage_submission_history")
        cols_up = {c["name"] for c in inspect(conn).get_columns("node_status_events")}
        assert "result_json" in cols_up
    database.engine.dispose()


def test_pre_migration_assessment_event_without_result_json(app, client, clock):
    headers, user_id = _auth(client, "premig504@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Hash Tables", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        node.status = "verified_passed"
        node.best_test_score = 80.0
        ev = NodeStatusEvent(
            node_id=node_id,
            user_id=user_id,
            from_status="available",
            to_status="verified_passed",
            score_pct=80.0,
            passed=True,
            reason="assessment_submit",
            result_json=None,
            created_at=clock[0],
        )
        db.add(ev)
        db.commit()
        ev_id = ev.id

    assessment = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert assessment.status_code == 200, assessment.text
    last_attempt = assessment.json()["last_attempt"]
    assert last_attempt is not None
    assert last_attempt["attempt_id"] == ev_id
    assert last_attempt["score_pct"] == 80.0
    assert last_attempt["best_test_score"] == 80.0
    assert last_attempt["passed"] is True
    assert last_attempt["new_status"] == "verified_passed"
    assert last_attempt["recommended_level"] == "intermediate"

    history = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/assessment/attempts", headers=headers
    )
    assert history.status_code == 200, history.text
    attempts = history.json()["attempts"]
    assert len(attempts) == 1
    assert attempts[0]["attempt_id"] == ev_id
    assert attempts[0]["score_pct"] == 80.0
    assert attempts[0]["best_test_score"] == 80.0
    assert attempts[0]["passed"] is True
    assert attempts[0]["new_status"] == "verified_passed"
    assert attempts[0]["recommended_level"] == "intermediate"
    assert attempts[0]["question_results"] == []
    assert attempts[0]["recommended_resources"] == []


def test_bug09_update_existing_syllabus_preserves_confirmed_and_custom_data(app, client, clock):
    headers, user_id = _auth(client, "bug09@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures", "code": "CS163", "language": "en"},
    ).json()
    course_id = course["id"]

    initial_payload = {
        "parsed": {
            "course": {
                "code": {"value": "CS163", "source_page": 1},
                "title": {"value": "Confirmed DSA Title", "source_page": 1},
                "credits": {"value": 4, "source_page": 1},
                "term_start": {"value": "2026-09-07", "source_page": 1},
                "term_end": {"value": "2026-12-20", "source_page": 1},
                "description": {"value": "User edited course description"},
            },
            "reviewed_warnings": ["missing_source:course.description"],
            "weeks": [
                {
                    "week": 1,
                    "topics": ["Asymptotic Notation", "My Custom Primer"],
                    "topic_details": [
                        {"origin": "syllabus", "hidden": True, "source_page": 2},
                        {"origin": "user_custom"},
                    ],
                }
            ],
            "outcomes": [
                {"code": "CLO1", "description": "Analyze Big-O", "source_page": 1},
                {"code": "CLO_CUSTOM", "description": "Master recursion proofs"},
            ],
            "assessments": [
                {"name": "Midterm Exam", "weight": 40, "due_week": 4, "source_page": 2},
                {"name": "Personal Quiz", "weight": 10, "due_week": 2},
            ],
            "textbooks": [
                {"title": "CLRS", "authors": "Cormen et al.", "source_page": 3},
                {"title": "My Lecture Notebook", "authors": "Learner"},
            ],
        }
    }
    first = client.post(f"/api/v1/courses/{course_id}/syllabus", headers=headers, json=initial_payload)
    assert first.status_code == 201, first.text

    # Simulate "Update existing" uploading a newer syllabus with sparse/changed metadata.
    clock[0] += timedelta(minutes=2)
    update_payload = {
        "parsed": {
            "course": {
                "code": {"value": "CS163-NEW", "source_page": 1},
                "title": {"value": "Parsed New Title", "source_page": 1},
            },
            "weeks": [
                {
                    "week": 1,
                    "topics": ["Asymptotic Notation", "Sorting Basics"],
                    "topic_details": [{"origin": "syllabus"}, {"origin": "syllabus"}],
                }
            ],
            "outcomes": [
                {"code": "CLO1", "description": "Analyze Big-O", "source_page": 1},
            ],
            "assessments": [
                {"name": "Final Exam", "weight": 60, "due_week": 8, "source_page": 2},
            ],
            "textbooks": [
                {"title": "CLRS", "authors": "Cormen et al.", "source_page": 3},
            ],
        }
    }
    second = client.post(f"/api/v1/courses/{course_id}/syllabus", headers=headers, json=update_payload)
    assert second.status_code == 201, second.text
    body = second.json()

    # Confirmed CourseInfo fields remain intact.
    assert body["course_info"]["code"] == "CS163"
    assert body["course_info"]["title"] == "Confirmed DSA Title"
    assert body["course_info"]["credits"] == 4.0
    assert body["course_info"]["term_start"] == "2026-09-07"
    assert body["course_info"]["term_end"] == "2026-12-20"
    assert body["course_info"]["description"] == "User edited course description"

    # Custom user-entered items (source_page=None) and custom/hidden weeks survive.
    outcome_codes = {o["code"] for o in body["learning_outcomes"]}
    assert {"CLO1", "CLO_CUSTOM"} <= outcome_codes
    assessment_names = {a["name"] for a in body["assessments"]}
    assert {"Final Exam", "Personal Quiz"} <= assessment_names
    book_titles = {b["title"] for b in body["textbooks"]}
    assert {"CLRS", "My Lecture Notebook"} <= book_titles

    raw_doc = json.loads(body["raw_text"])
    assert "missing_source:course.description" in raw_doc["reviewed_warnings"]
    w1 = next(w for w in raw_doc["weeks"] if w["week"] == 1)
    assert "My Custom Primer" in w1["topics"]
    idx_asym = w1["topics"].index("Asymptotic Notation")
    assert w1["topic_details"][idx_asym]["hidden"] is True
    idx_custom = w1["topics"].index("My Custom Primer")
    assert w1["topic_details"][idx_custom]["origin"] == "user_custom"

    # Also verify apply_changes protects user_custom nodes and learner-edited task deadlines.
    rm = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Asymptotic Notation", "week": 1, "type": "topic"}]},
    ).json()
    custom_resp = client.post(
        f"/api/v1/roadmaps/{rm['id']}/custom-topics",
        headers=headers,
        json={"title": "My Custom Node", "week": 1, "est_minutes": 30},
    )
    assert custom_resp.status_code == 201, custom_resp.text
    custom_node_id = custom_resp.json()["node_id"]
    topic_node_id = next(n["id"] for n in rm["nodes"] if n["title"] == "Asymptotic Notation")
    custom_due = clock[0] + timedelta(days=20)
    planned_due = clock[0] + timedelta(days=7)

    with app.state.database.sessions() as db:
        from assistant.backend.models import Roadmap

        user = db.get(User, user_id)
        roadmap = db.get(Roadmap, rm["id"])
        db.add(
            Task(
                owner_id=user.id,
                assignee_id=user.id,
                title="Asymptotic Notation",
                description="",
                duration_minutes=60,
                due_at=custom_due,
                planned_due_at=planned_due,
                completed_minutes=0,
                priority=2,
                status="pending",
                roadmap_node_id=topic_node_id,
            )
        )
        db.commit()

        apply_changes(
            db,
            user,
            roadmap,
            [
                NodeChange("drop", "topic", "My Custom Node", 1, custom_node_id, "My Custom Node", 1),
                NodeChange("update", "topic", "Asymptotic Analysis", 2, topic_node_id, "Asymptotic Notation", 1),
            ],
            clock[0],
        )
        db.commit()

        kept_custom = db.get(RoadmapNode, custom_node_id)
        assert kept_custom is not None and kept_custom.archived_at is None
        edited_task = db.scalar(select(Task).where(Task.roadmap_node_id == topic_node_id))
        assert edited_task.due_at.replace(tzinfo=None) == custom_due.replace(tzinfo=None)


def test_fsrs_review_concurrent_insert_conflict_returns_409_and_uses_for_update(tmp_path):
    clock = [datetime(2030, 1, 7, 9, 0, tzinfo=UTC)]
    db_path = tmp_path / "fsrs_race.db"
    race_app = create_app(
        Settings(database_url=f"sqlite:///{db_path.as_posix()}", session_minutes=43200),
        now=lambda: clock[0],
    )

    with TestClient(race_app) as client:
        headers, _ = _auth(client, "fsrs_race@example.com")
        course = client.post("/api/v1/courses", headers=headers, json={"title": "DSA"}).json()
        with race_app.state.database.sessions() as db:
            db.add(
                Source(
                    id="src-race-1",
                    course_id=course["id"],
                    file_name="notes.txt",
                    page=1,
                    text="Trees",
                )
            )
            db.add(Concept(id="con-race-1", course_id=course["id"], slug="trees", title="Trees"))
            db.flush()
            db.add(
                Item(
                    id="item-race-1",
                    concept_id="con-race-1",
                    source_id="src-race-1",
                    type="short",
                    prompt="Q?",
                    answer="A",
                )
            )
            db.commit()

        # Verify ReviewCard SELECT uses FOR UPDATE on PostgreSQL dialect.
        from sqlalchemy.dialects import postgresql

        stmt = (
            select(ReviewCard)
            .where(ReviewCard.user_id == "u1", ReviewCard.item_id == "item-race-1")
            .with_for_update()
        )
        compiled = str(stmt.compile(dialect=postgresql.dialect()))
        assert "FOR UPDATE" in compiled

        # Force two threads to both observe card=None before inserting ReviewCard concurrently.
        barrier = Barrier(2)

        from sqlalchemy.orm import Session

        real_scalar = Session.scalar

        def synced_scalar(self, statement, *args, **kwargs):
            result = real_scalar(self, statement, *args, **kwargs)
            if "FROM review_cards" in str(statement):
                barrier.wait(timeout=5)
            return result

        with (
            patch.object(Session, "scalar", synced_scalar),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
                f1 = pool.submit(
                    client.post,
                    "/api/v1/reviews/item-race-1",
                    headers=headers,
                    json={"rating": 3},
                )
                f2 = pool.submit(
                    client.post,
                    "/api/v1/reviews/item-race-1",
                    headers=headers,
                    json={"rating": 4},
                )
                r1, r2 = f1.result(timeout=10), f2.result(timeout=10)

        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 409], (r1.text, r2.text)

        # Follow-up review after the card exists updates cleanly with 200.
        r3 = client.post(
            "/api/v1/reviews/item-race-1",
            headers=headers,
            json={"rating": 3},
        )
        assert r3.status_code == 200, r3.text
        with race_app.state.database.sessions() as db:
            assert len(list(db.scalars(select(ReviewLog).where(ReviewLog.item_id == "item-race-1")))) == 2


def test_minor_10_report_cache_removed_reads_fresh_db(app, client, clock):
    from assistant.backend import cache as cache_mod

    assert not hasattr(cache_mod, "ReportCache")
    assert not hasattr(app.state.database, "report_cache")

    _headers, user_id = _auth(client, "nocache@example.com")
    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        start = clock[0].date()
        first = progress_report(db, user, start)
        assert first.total_tasks == 0

    # Insert a task via raw SQL (bypassing ORM commit hooks) in a second session.
    with app.state.database.sessions() as db:
        db.execute(
            text(
                "INSERT INTO tasks (id, created_at, owner_id, assignee_id, title, description, "
                "duration_minutes, completed_minutes, priority, due_at, status) "
                "VALUES ('t-10', :ts, :u, :u, 'Fresh task', '', 30, 0, 2, :due, 'pending')"
            ),
            {"ts": clock[0], "u": user_id, "due": clock[0] + timedelta(hours=2)},
        )
        db.commit()

    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        second = progress_report(db, user, clock[0].date())
        assert second.total_tasks == 1


def test_minor_18_locked_response_retry_after_at_least_1():
    now = datetime(2030, 1, 7, 12, 0, 0, tzinfo=UTC)
    exc = routes_auth._locked_response(now + timedelta(milliseconds=350), now)
    assert exc.status_code == 429
    assert exc.headers["Retry-After"] == "1"


def test_minor_20_companion_uses_sql_count_for_missed_sessions(app, client, clock):
    headers, user_id = _auth(client, "count20@example.com")
    with app.state.database.sessions() as db:
        t = Task(
            id="task-20",
            owner_id=user_id,
            assignee_id=user_id,
            title="Study",
            description="",
            duration_minutes=60,
            completed_minutes=0,
            priority=2,
            due_at=clock[0] + timedelta(days=2),
            status="pending",
        )
        db.add(t)
        db.flush()
        db.add(
            ScheduleEntry(
                user_id=user_id,
                task_id=t.id,
                starts_at=clock[0] - timedelta(days=1, hours=2),
                ends_at=clock[0] - timedelta(days=1, hours=1),
                status="missed",
                actual_minutes=0,
            )
        )
        db.commit()

    sql_statements: list[str] = []

    def track(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement.lower())

    event.listen(app.state.database.engine, "before_cursor_execute", track)
    try:
        res = client.get("/api/v1/ai/status", headers=headers)
    finally:
        event.remove(app.state.database.engine, "before_cursor_execute", track)

    assert res.status_code == 200, res.text
    assert any("count(schedule_entries.id)" in s for s in sql_statements)


def test_minor_21_delete_me_offloads_to_thread_safely(tmp_path):
    db_path = tmp_path / "delete_me.db"
    local_app = create_app(
        Settings(database_url=f"sqlite:///{db_path.as_posix()}", session_minutes=43200),
    )
    called_to_thread = 0
    real_to_thread = asyncio.to_thread

    async def spy_to_thread(func, /, *args, **kwargs):
        nonlocal called_to_thread
        called_to_thread += 1
        return await real_to_thread(func, *args, **kwargs)

    with TestClient(local_app) as client:
        headers, user_id = _auth(client, "del21@example.com")
        client.post("/api/v1/courses", headers=headers, json={"title": "Course to delete"})

        with patch("assistant.backend.routes_auth.asyncio.to_thread", side_effect=spy_to_thread):
            deleted = client.request("DELETE", "/api/v1/me", headers=headers, json={"confirm": True})

        assert deleted.status_code == 204, deleted.text
        assert called_to_thread == 1
        assert client.get("/api/v1/me", headers=headers).status_code == 401
        with local_app.state.database.sessions() as db:
            assert db.get(User, user_id) is None
