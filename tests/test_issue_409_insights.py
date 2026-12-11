"""Course insight edge cases and Mina snapshot savepoint (#409)."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from assistant.backend import services
from assistant.backend.catalog_models import Exercise, ExerciseAttempt, NodeExercise
from assistant.backend.models import (
    ChatMessage,
    Course,
    NodeStatusEvent,
    Roadmap,
    RoadmapNode,
    Source,
    User,
)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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


def _course(db, user_id: str, key: str, nodes: list[dict]) -> None:
    db.add(Course(id=f"crs-{key}", owner_id=user_id, title=f"Course {key}"))
    db.flush()
    db.add(Roadmap(id=f"rm-{key}", course_id=f"crs-{key}", user_id=user_id, title="Roadmap"))
    db.flush()
    for spec in nodes:
        db.add(RoadmapNode(roadmap_id=f"rm-{key}", duration_minutes=60, **spec))
    db.add(
        Source(
            id=f"src-{key}",
            course_id=f"crs-{key}",
            file_name="notes.pdf",
            page=1,
            text="notes",
            kind="material",
        )
    )
    db.flush()


def _exercise(db, user_id: str, key: str, ex_id: str) -> str:
    db.add(
        Exercise(
            id=ex_id,
            origin="user_material",
            source_id=f"src-{key}",
            page=1,
            owner_id=user_id,
            type="mcq",
            prompt=ex_id,
            choices='["A","B"]',
            answer="A",
            location="p.1",
            quote_hash=f"qh-{ex_id}",
            source_hash=f"sh-{ex_id}",
            license="user",
        )
    )
    db.flush()
    return ex_id


def _attempt(db, user_id, ex_id, node_id, correct, at, att_id=None):
    db.add(
        ExerciseAttempt(
            id=att_id or f"att-{ex_id}-{at.timestamp()}",
            user_id=user_id,
            exercise_id=ex_id,
            node_id=node_id,
            response="A" if correct else "B",
            correct=correct,
            created_at=at,
        )
    )


def _insight(app, user_id: str, course_id: str, now):
    with app.state.database.sessions() as db:
        return services.course_insights(db, db.get(User, user_id), course_id, now)


def test_milestone_only_stage_needs_full_checkpoint_to_verify(app, clock):
    now = clock[0]
    with TestClient(app) as client:
        _, user_id = _register(client, "milestone_only@example.com")
        with app.state.database.sessions() as db:
            _course(db, user_id, "ms", [{"id": "nd-ms-final", "type": "final", "title": "Final", "week": 10}])
            ex = _exercise(db, user_id, "ms", "ex-ms-0")
            _attempt(db, user_id, ex, "nd-ms-final", True, now)
            db.commit()
        ins = _insight(app, user_id, "crs-ms", now)
        assert ins.total_stages == 1
        assert ins.last_test_score_pct == 100
        assert ins.verified_passed_count == 0  # 1 answer is not a full checkpoint

        with app.state.database.sessions() as db:
            for i in range(1, 10):
                ex = _exercise(db, user_id, "ms", f"ex-ms-{i}")
                _attempt(db, user_id, ex, "nd-ms-final", True, now + timedelta(seconds=i))
            db.commit()
        assert _insight(app, user_id, "crs-ms", now).verified_passed_count == 1


def test_milestone_checkpoint_attempts_count_alongside_topics(app, clock):
    now = clock[0]
    with TestClient(app) as client:
        _, user_id = _register(client, "milestone_mix@example.com")
        with app.state.database.sessions() as db:
            _course(
                db,
                user_id,
                "mix",
                [
                    {"id": "nd-mix-t1", "type": "topic", "title": "Arrays", "week": 1},
                    {"id": "nd-mix-mid", "type": "midterm", "title": "Midterm", "week": 8},
                ],
            )
            ex_topic = _exercise(db, user_id, "mix", "ex-mix-t")
            ex_mid = _exercise(db, user_id, "mix", "ex-mix-m")
            _attempt(db, user_id, ex_topic, "nd-mix-t1", True, now - timedelta(hours=2))
            _attempt(db, user_id, ex_mid, "nd-mix-mid", False, now)
            db.commit()
        ins = _insight(app, user_id, "crs-mix", now)
        assert ins.total_stages == 1  # stage counts stay on topics
        assert ins.last_test_score_pct == 0  # ...but the latest Midterm attempt is seen
        assert "Midterm" in ins.message_vi


def test_practice_burst_cannot_hide_checkpoint_attempts(app, clock):
    now = clock[0]
    with TestClient(app) as client:
        _, user_id = _register(client, "practice_burst@example.com")
        with app.state.database.sessions() as db:
            _course(db, user_id, "pb", [{"id": "nd-pb", "type": "topic", "title": "Graphs", "week": 1}])
            ex_prac = _exercise(db, user_id, "pb", "ex-pb-prac")
            ex_chk = _exercise(db, user_id, "pb", "ex-pb-chk")
            db.add_all(
                [
                    NodeExercise(node_id="nd-pb", exercise_id=ex_prac, role="practice"),
                    NodeExercise(node_id="nd-pb", exercise_id=ex_chk, role="checkpoint"),
                ]
            )
            _attempt(db, user_id, ex_chk, "nd-pb", True, now - timedelta(days=1), "att-pb-chk")
            for i in range(1001):
                _attempt(
                    db, user_id, ex_prac, "nd-pb", False, now - timedelta(seconds=i), f"att-pb-{i}"
                )
            db.commit()
        ins = _insight(app, user_id, "crs-pb", now)
        assert ins.last_test_score_pct == 100
        assert ins.verified_passed_count == 1


def test_self_marked_stage_keeps_active_week_and_persisted_status_counts(app, clock):
    now = clock[0]
    with TestClient(app) as client:
        _, user_id = _register(client, "self_marked_active@example.com")
        with app.state.database.sessions() as db:
            _course(
                db,
                user_id,
                "sm",
                [
                    {"id": "nd-sm-1", "type": "topic", "title": "Intro", "week": 1,
                     "status": "verified_passed"},
                    {"id": "nd-sm-2", "type": "topic", "title": "Pointers", "week": 2,
                     "status": "self_marked"},
                    {"id": "nd-sm-3", "type": "topic", "title": "Lists", "week": 3},
                ],
            )
            db.commit()
        ins = _insight(app, user_id, "crs-sm", now)
        assert ins.verified_passed_count == 1
        assert ins.self_marked_count == 1
        assert ins.current_week == 2  # not advanced past the self-marked stage


def test_failed_insight_read_does_not_break_chat_turn(app, clock, monkeypatch):
    def boom(*_args, **_kwargs):
        raise SQLAlchemyError("simulated insight failure")

    monkeypatch.setattr(services, "_course_insight_facts", boom)
    with TestClient(app) as client:
        token, user_id = _register(client, "insight_fail@example.com")
        with app.state.database.sessions() as db:
            _course(db, user_id, "fail", [{"id": "nd-fail", "type": "topic", "title": "X", "week": 1}])
            db.commit()
        resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(token),
            json={"message": "hello", "course_id": "crs-fail"},
        )
        assert resp.status_code == 200, resp.text
        with app.state.database.sessions() as db:
            stored = db.query(ChatMessage).filter(ChatMessage.user_id == user_id).count()
        assert stored == 2


def test_last_test_score_falls_back_to_latest_node_status_event_not_best_score(app, clock):
    now = clock[0]
    with TestClient(app) as client:
        _, user_id = _register(client, "event_fallback@example.com")
        with app.state.database.sessions() as db:
            _course(
                db,
                user_id,
                "ev",
                [
                    {"id": "nd-ev-1", "type": "topic", "title": "Arrays", "week": 1, "best_test_score": 95},
                    {"id": "nd-ev-2", "type": "topic", "title": "Trees", "week": 2, "best_test_score": 90},
                ],
            )
            db.commit()
        # No ExerciseAttempt and no NodeStatusEvent -> do not fall back to historical best_test_score
        ins_empty = _insight(app, user_id, "crs-ev", now)
        assert ins_empty.last_test_score_pct is None

        with app.state.database.sessions() as db:
            db.add_all(
                [
                    NodeStatusEvent(
                        id="ev-1",
                        node_id="nd-ev-1",
                        user_id=user_id,
                        from_status="available",
                        to_status="verified_passed",
                        score_pct=95.0,
                        passed=True,
                        reason="checkpoint_attempts",
                        created_at=now - timedelta(hours=2),
                    ),
                    NodeStatusEvent(
                        id="ev-2",
                        node_id="nd-ev-2",
                        user_id=user_id,
                        from_status="available",
                        to_status="in_progress",
                        score_pct=55.0,
                        passed=False,
                        reason="checkpoint_attempts",
                        created_at=now - timedelta(hours=1),
                    ),
                ]
            )
            db.commit()
        ins_ev = _insight(app, user_id, "crs-ev", now)
        assert ins_ev.last_test_score_pct == 55
        assert "Trees" in ins_ev.message_vi
