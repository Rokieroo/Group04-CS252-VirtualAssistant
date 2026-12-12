"""Durable diagnostic sessions, program-map edges and stage FSRS/score sync (#407)."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

from alembic.config import Config
from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from alembic import command
from app.catalog.exercises import quote_hash
from assistant.backend import gating_repository, routes_learning
from assistant.backend.catalog_models import (
    Concept,
    Exercise,
    ExerciseAttempt,
    NodeExercise,
    NodeMaterial,
)
from assistant.backend.gating_repository import (
    _formative_review_items,
    sync_checkpoint_score,
)
from assistant.backend.models import (
    CoursePrereq,
    DiagnosticSessionRow,
    FormativeAssessment,
    NodeStatusEvent,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    Source,
)


def _headers(client, email):
    return {"Authorization": f"Bearer {register(client, email=email)['access_token']}"}


def _start(client, headers):
    resp = client.post(
        "/api/v1/onboarding/diagnostic:start",
        headers=headers,
        json={
            "track": "it_cs",
            "goal_text": "Learn algorithms, data structures, and backend",
            "self_level": "basic",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["diagnostic_id"]


def _submit(client, headers, diagnostic_id, answers=()):
    return client.post(
        f"/api/v1/onboarding/diagnostic/{diagnostic_id}:submit",
        headers=headers,
        json={"answers": list(answers)},
    )


def test_session_is_stored_in_the_database_and_scoped_to_its_learner(app):
    with TestClient(app) as client:
        owner = _headers(client, "diag-durable@example.com")
        other = _headers(client, "diag-other@example.com")
        diagnostic_id = _start(client, owner)
        with app.state.database.sessions() as db:
            row = db.scalar(
                select(DiagnosticSessionRow).where(
                    DiagnosticSessionRow.diagnostic_id == diagnostic_id
                )
            )
            assert row is not None and row.result is None
            assert '"correct_index"' in row.session  # the key stays server-side

        assert _submit(client, other, diagnostic_id).status_code == 404

        first = _submit(client, owner, diagnostic_id)
        assert first.status_code == 200, first.text
        body = first.json()
        with app.state.database.sessions() as db:
            row = db.get(DiagnosticSessionRow, (row.user_id, diagnostic_id))
            assert row.submitted_at is not None
            assert row.answers == "[]"
            assert row.result is not None
            # The program map's prerequisite edges are stored between the new courses.
            course_ids = {c["id"] for c in body["program_map"]["courses"]}
            stored = set(
                db.execute(
                    select(CoursePrereq.parent_course_id, CoursePrereq.child_course_id).where(
                        CoursePrereq.parent_course_id.in_(course_ids)
                    )
                ).all()
            )
        expected = {
            (e["parent_course_id"], e["child_course_id"]) for e in body["program_map"]["edges"]
        }
        assert expected and stored == expected

        # Replays come from the stored result, without new courses or edges.
        second = _submit(client, owner, diagnostic_id)
        assert second.status_code == 200
        assert second.json() == body
        with app.state.database.sessions() as db:
            assert db.query(CoursePrereq).filter(
                CoursePrereq.parent_course_id.in_(course_ids)
            ).count() == len(expected)


def test_expired_unsubmitted_session_is_not_found(app):
    with TestClient(app) as client:
        headers = _headers(client, "diag-expired@example.com")
        diagnostic_id = _start(client, headers)
        with app.state.database.sessions() as db:
            row = db.scalar(
                select(DiagnosticSessionRow).where(
                    DiagnosticSessionRow.diagnostic_id == diagnostic_id
                )
            )
            row.expires_at = row.created_at - timedelta(seconds=1)
            db.commit()
        assert _submit(client, headers, diagnostic_id).status_code == 404


def _stage(client, headers, title="Hash Tables"):
    course = client.post(
        "/api/v1/courses", headers=headers, json={"title": "DSA", "code": "CS163", "language": "en"}
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": title, "week": 1, "type": "topic"}]},
    ).json()
    return course["id"], rm["nodes"][0]["id"]


def test_formative_only_stage_submit_schedules_fsrs_reviews(app, client):
    headers = _headers(client, "fsrs-formative@example.com")
    course_id, node_id = _stage(client, headers)
    upload = client.post(
        f"/api/v1/courses/{course_id}/sources",
        headers=headers,
        files={"file": ("hashing.txt", (
            b"Hash Tables use a compression map to index buckets evenly. "
            b"Separate chaining stores colliding keys inside linked lists at each bucket. "
            b"Universal hashing picks a hash function at random for O(1) expected chains."
        ), "text/plain")},
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text
    assert client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers).status_code == 200
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        assert node.concept_id is None
        rows = list(
            db.scalars(select(FormativeAssessment).where(FormativeAssessment.node_id == node_id))
        )
        assert rows and any(r.source_id for r in rows)
        answers = [{"question_id": r.id, "selected_index": r.correct_index} for r in rows]

    resp = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={"answers": answers},
    )
    assert resp.status_code == 200, resp.text
    with app.state.database.sessions() as db:
        cards = list(db.scalars(select(ReviewCard).where(ReviewCard.node_id == node_id)))
        assert cards, "a formative-only stage must still get FSRS review cards"
        assert db.get(RoadmapNode, node_id).concept_id is not None

    # A second submit reviews the same cards instead of adding new ones.
    client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={"answers": answers},
    )
    with app.state.database.sessions() as db:
        again = list(db.scalars(select(ReviewCard).where(ReviewCard.node_id == node_id)))
        assert len(again) == len(cards)


# The quoted page's text is "cp"; a quote counts only while that page is unchanged.
_CP_HASH = hashlib.sha256(b"cp").hexdigest()


def _checkpoint(db, node_id, user_id, course_id, now, correct_flags):
    src = Source(course_id=course_id, file_name="cp.pdf", page=1, text="cp", kind="material")
    db.add(src)
    db.flush()
    for i, ok in enumerate(correct_flags):
        ex = Exercise(
            id=f"ex-cp-{node_id[:8]}-{i}", origin="user_material", source_id=src.id, page=1,
            owner_id=user_id, type="mcq", prompt=f"Q{i}", choices='["A","B"]', answer="A",
            location="p.1", quote_hash=quote_hash(f"Q{i}", ["A", "B"], "A"), source_hash=_CP_HASH,
            license="user",
        )
        db.add(ex)
        db.flush()
        db.add(NodeExercise(node_id=node_id, exercise_id=ex.id, role="checkpoint"))
        db.add(
            ExerciseAttempt(
                user_id=user_id, exercise_id=ex.id, node_id=node_id,
                response="A" if ok else "B", correct=ok, created_at=now,
            )
        )
    db.flush()


def test_full_checkpoint_attempts_set_best_score_and_status(app, client, clock):
    headers = _headers(client, "cp-sync@example.com")
    course_id, node_id = _stage(client, headers)
    now = clock[0]
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        _checkpoint(db, node_id, user_id, course_id, now, [True] * 8 + [False] * 2)
        sync_checkpoint_score(db, node, user_id, now)
        assert node.best_test_score == 80.0
        assert node.status == "verified_passed"
        assert db.scalar(
            select(NodeStatusEvent.reason).where(NodeStatusEvent.node_id == node_id)
        ) == "checkpoint_attempts"
        # A worse retake never lowers the best score or the verified status.
        for attempt in db.scalars(
            select(ExerciseAttempt).where(ExerciseAttempt.node_id == node_id)
        ):
            db.add(
                ExerciseAttempt(
                    user_id=user_id, exercise_id=attempt.exercise_id, node_id=node_id,
                    response="B", correct=False, created_at=now + timedelta(minutes=1),
                )
            )
        db.flush()
        sync_checkpoint_score(db, node, user_id, now + timedelta(minutes=1))
        assert node.best_test_score == 80.0
        assert node.status == "verified_passed"
        db.rollback()


def test_partial_checkpoint_does_not_score_the_stage(app, client, clock):
    headers = _headers(client, "cp-partial@example.com")
    course_id, node_id = _stage(client, headers)
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        _checkpoint(db, node_id, user_id, course_id, clock[0], [True] * 9)
        sync_checkpoint_score(db, node, user_id, clock[0])
        assert node.best_test_score is None
        assert node.status != "verified_passed"
        db.rollback()


def test_attempt_route_acquires_stage_write_lock(app, client, monkeypatch):
    headers = _headers(client, "cp-lock@example.com")
    course_id, node_id = _stage(client, headers)
    entered: list[str] = []
    events: list[tuple[str, bool]] = []
    lock_held = False
    real_lock = gating_repository._stage_write_lock
    real_record = routes_learning.record_attempt
    real_sync = routes_learning.sync_checkpoint_score

    from contextlib import contextmanager

    @contextmanager
    def recording_lock(db, node):
        nonlocal lock_held
        entered.append(node.id)
        with real_lock(db, node):
            lock_held = True
            real_commit = db.commit

            def tracked_commit():
                events.append(("commit", lock_held))
                return real_commit()

            db.commit = tracked_commit
            try:
                yield
            finally:
                db.commit = real_commit
                lock_held = False

    def tracked_record(*args, **kwargs):
        events.append(("record_attempt", lock_held))
        return real_record(*args, **kwargs)

    def tracked_sync(*args, **kwargs):
        events.append(("sync_checkpoint_score", lock_held))
        return real_sync(*args, **kwargs)

    monkeypatch.setattr("assistant.backend.routes_learning._stage_write_lock", recording_lock)
    monkeypatch.setattr("assistant.backend.routes_learning.record_attempt", tracked_record)
    monkeypatch.setattr("assistant.backend.routes_learning.sync_checkpoint_score", tracked_sync)

    source_text = "Exercise 1: Q0?\nA. Choice A\nB. Choice B\nAnswer: A\n"
    choices = ["Choice A", "Choice B"]
    with app.state.database.sessions() as db:
        user_id = db.scalar(select(Roadmap.user_id).join(RoadmapNode).where(RoadmapNode.id == node_id))
        src = Source(
            course_id=course_id, file_name="cp.txt", page=1, text=source_text, kind="material"
        )
        db.add(src)
        db.flush()
        ex = Exercise(
            id="ex-lock-0",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=user_id,
            type="mcq",
            prompt="Q0?",
            choices=json.dumps(choices),
            answer="A",
            location="Exercise 1:",
            quote_hash=quote_hash("Q0?", choices, "A"),
            source_hash=hashlib.sha256(source_text.encode()).hexdigest(),
            license="private",
        )
        db.add(ex)
        db.flush()
        db.add(NodeExercise(node_id=node_id, exercise_id=ex.id, role="checkpoint"))
        db.commit()

    resp = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/exercises/ex-lock-0/attempts",
        headers=headers,
        json={"response": "A"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["correct"] is True
    assert entered == [node_id]
    assert events == [
        ("record_attempt", True),
        ("sync_checkpoint_score", True),
        ("commit", True),
    ]
    assert lock_held is False


def test_milestone_sync_checkpoint_score_counts_inherited_topic_exercises(app, client, clock):
    headers = _headers(client, "cp-milestone@example.com")
    course = client.post(
        "/api/v1/courses", headers=headers, json={"title": "DSA", "code": "CS163", "language": "en"}
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Arrays", "week": 1, "type": "topic"},
                {"title": "Midterm", "week": 2, "type": "milestone"},
            ]
        },
    ).json()
    topic_id = rm["nodes"][0]["id"]
    milestone_id = rm["nodes"][1]["id"]
    now = clock[0]

    with app.state.database.sessions() as db:
        milestone = db.get(RoadmapNode, milestone_id)
        user_id = db.get(Roadmap, milestone.roadmap_id).user_id
        src = Source(course_id=course["id"], file_name="cp.pdf", page=1, text="cp", kind="material")
        db.add(src)
        db.flush()
        for i in range(10):
            ex = Exercise(
                id=f"ex-ms-{i}",
                origin="user_material",
                source_id=src.id,
                page=1,
                owner_id=user_id,
                type="mcq",
                prompt=f"Q{i}",
                choices='["A","B"]',
                answer="A",
                location="p.1",
                quote_hash=quote_hash(f"Q{i}", ["A", "B"], "A"),
                source_hash=_CP_HASH,
                license="user",
            )
            db.add(ex)
            db.flush()
            # Linked to the covered topic, attempted on the milestone.
            db.add(NodeExercise(node_id=topic_id, exercise_id=ex.id, role="checkpoint"))
            db.add(
                ExerciseAttempt(
                    user_id=user_id,
                    exercise_id=ex.id,
                    node_id=milestone_id,
                    response="A" if i < 8 else "B",
                    correct=(i < 8),
                    created_at=now + timedelta(seconds=i),
                )
            )
        db.flush()
        sync_checkpoint_score(db, milestone, user_id, now)
        assert milestone.best_test_score == 80.0
        assert milestone.status == "verified_passed"
        db.rollback()


def test_formative_review_items_skips_rejected_sources_and_handles_concept_race(app, client):
    headers = _headers(client, "formative-rej@example.com")
    course_id, node_id = _stage(client, headers, title="Graphs")
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        rej_src = Source(
            id="src-rej", course_id=course_id, file_name="rej.txt", page=1, text="r", kind="material"
        )
        ok_src = Source(
            id="src-ok", course_id=course_id, file_name="ok.txt", page=1, text="o", kind="material"
        )
        db.add_all([rej_src, ok_src])
        db.flush()
        db.add(NodeMaterial(node_id=node_id, source_id=rej_src.id, confidence=0.0, method="manual"))
        db.add_all(
            [
                FormativeAssessment(
                    id="fa-rej",
                    node_id=node_id,
                    user_id=user_id,
                    question_index=0,
                    prompt="Rejected Q",
                    choices_json='["A","B"]',
                    correct_index=0,
                    explanation="exp",
                    source_ref="rej.txt",
                    source_id=rej_src.id,
                    source_page=1,
                    quote="r",
                ),
                FormativeAssessment(
                    id="fa-ok",
                    node_id=node_id,
                    user_id=user_id,
                    question_index=1,
                    prompt="Accepted Q",
                    choices_json='["A","B"]',
                    correct_index=0,
                    explanation="exp",
                    source_ref="ok.txt",
                    source_id=ok_src.id,
                    source_page=1,
                    quote="o",
                ),
            ]
        )
        # Pre-create the concept with the same slug in a separate connection to simulate a race
        # where the current transaction hasn't seen it yet, or verify savepoint handles IntegrityError.
        db.commit()

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        items = _formative_review_items(db, user_id, node)
        assert [it.id for it in items] == ["formative:fa-ok"]
        assert node.concept_id is not None
        db.commit()

    # Now simulate a concurrent Concept(course_id, "graphs-2") insert that wins the race.
    course_id2, node_id2 = _stage(client, headers, title="Graphs")
    with app.state.database.sessions() as db:
        existing = Concept(course_id=course_id2, slug="graphs", title="Graphs", confirmed=1)
        db.add(existing)
        db.flush()
        existing_id = existing.id
        src2 = Source(
            id="src-ok2", course_id=course_id2, file_name="ok2.txt", page=1, text="o", kind="material"
        )
        db.add(src2)
        db.flush()
        node2 = db.get(RoadmapNode, node_id2)
        user_id2 = db.get(Roadmap, node2.roadmap_id).user_id
        db.add(
            FormativeAssessment(
                id="fa-ok2",
                node_id=node_id2,
                user_id=user_id2,
                question_index=0,
                prompt="Q",
                choices_json='["A","B"]',
                correct_index=0,
                explanation="exp",
                source_ref="ok2.txt",
                source_id=src2.id,
                source_page=1,
                quote="o",
            )
        )
        db.commit()

    with app.state.database.sessions() as db:
        node2 = db.get(RoadmapNode, node_id2)
        user_id2 = db.get(Roadmap, node2.roadmap_id).user_id
        real_scalar = db.scalar
        lookups = 0

        def racing_scalar(stmt, *args, **kwargs):
            nonlocal lookups
            if "concepts" in str(stmt):
                lookups += 1
                if lookups == 1:
                    return None  # simulate pre-check missing the concurrent insert
            return real_scalar(stmt, *args, **kwargs)

        db.scalar = racing_scalar
        items2 = _formative_review_items(db, user_id2, node2)
        assert [it.id for it in items2] == ["formative:fa-ok2"]
        assert node2.concept_id == existing_id
        db.rollback()


def test_migration_0033_backfills_max_score_and_inherited_milestone_exercises(tmp_path):
    db_path = tmp_path / "m0033.db"
    url = f"sqlite:///{db_path.as_posix()}"
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    engine = create_engine(url)

    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0032_rec_target_proficiency")

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, password_hash, name, account_level, created_at) "
                "VALUES ('u1', 'u1@example.com', 'hash', 'U1', 'university', '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO courses (id, owner_id, title, code, language, created_at) "
                "VALUES ('c1', 'u1', 'DSA', 'CS163', 'en', '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO roadmaps (id, course_id, user_id, title, created_at) "
                "VALUES ('r1', 'c1', 'u1', 'RM', '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO roadmap_nodes (id, roadmap_id, title, type, week, status, position) "
                "VALUES ('t1', 'r1', 'Topic 1', 'topic', 1, 'available', 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO roadmap_nodes (id, roadmap_id, title, type, week, covers, status, position) "
                "VALUES ('m1', 'r1', 'Midterm', 'milestone', 2, '[\"t1\"]', 'available', 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO sources (id, course_id, file_name, page, text, kind) "
                "VALUES ('s1', 'c1', 'cp.pdf', 1, 'cp', 'material')"
            )
        )
        for i in range(10):
            conn.execute(
                text(
                    "INSERT INTO exercises (id, origin, source_id, page, owner_id, type, prompt, "
                    "choices, answer, location, difficulty, bloom_level, quote_hash, source_hash, "
                    "license, verification_status) "
                    "VALUES (:id, 'user_material', 's1', 1, 'u1', 'mcq', :p, '[\"A\",\"B\"]', 'A', "
                    "'p.1', 1, 'understand', :qh, :sh, 'user', 'verified')"
                ),
                {"id": f"e{i}", "p": f"Q{i}", "qh": f"qh{i}", "sh": f"sh{i}"},
            )
            conn.execute(
                text(
                    "INSERT INTO node_exercises (node_id, exercise_id, role) "
                    "VALUES ('t1', :eid, 'checkpoint')"
                ),
                {"eid": f"e{i}"},
            )
            # First pass: 8/10 = 80.0%
            conn.execute(
                text(
                    "INSERT INTO exercise_attempts (id, user_id, exercise_id, node_id, response, correct, created_at) "
                    "VALUES (:aid, 'u1', :eid, 'm1', 'A', :ok, :ts)"
                ),
                {
                    "aid": f"a1-{i}",
                    "eid": f"e{i}",
                    "ok": 1 if i < 8 else 0,
                    "ts": f"2026-01-01 00:00:{i:02d}",
                },
            )
            # Retake: 5/10 = 50.0% (worse than 80.0%)
            conn.execute(
                text(
                    "INSERT INTO exercise_attempts (id, user_id, exercise_id, node_id, response, correct, created_at) "
                    "VALUES (:aid, 'u1', :eid, 'm1', 'B', :ok, :ts)"
                ),
                {
                    "aid": f"a2-{i}",
                    "eid": f"e{i}",
                    "ok": 1 if i < 5 else 0,
                    "ts": f"2026-01-01 00:01:{i:02d}",
                },
            )

    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0033_diagnostic_sessions")
    with engine.connect() as conn:
        score = conn.execute(
            text("SELECT best_test_score FROM roadmap_nodes WHERE id = 'm1'")
        ).scalar()
        assert score == 80.0
    engine.dispose()
