"""Durable diagnostic sessions, program-map edges and stage FSRS/score sync (#407)."""

from __future__ import annotations

from datetime import timedelta

from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import select

from assistant.backend.catalog_models import Exercise, ExerciseAttempt, NodeExercise
from assistant.backend.gating_repository import sync_checkpoint_score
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


def _checkpoint(db, node_id, user_id, course_id, now, correct_flags):
    src = Source(course_id=course_id, file_name="cp.pdf", page=1, text="cp", kind="material")
    db.add(src)
    db.flush()
    for i, ok in enumerate(correct_flags):
        ex = Exercise(
            id=f"ex-cp-{node_id[:8]}-{i}", origin="user_material", source_id=src.id, page=1,
            owner_id=user_id, type="mcq", prompt=f"Q{i}", choices='["A","B"]', answer="A",
            location="p.1", quote_hash=f"qh-{node_id[:8]}-{i}", source_hash=f"sh-{node_id[:8]}-{i}",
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
