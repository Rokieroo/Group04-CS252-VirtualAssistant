"""Tests for personalized roadmap proposals, acceptance flow, chat tool, and score triggers (#331)."""

import json
from datetime import timedelta

from fastapi.testclient import TestClient

from app.llm import LLMResult
from app.roadmap.personalize import (
    PersonalizeInput,
    StageSnapshot,
    propose_personalization,
    should_repropose_after_score,
)
from assistant.backend.models import (
    Course,
    Notification,
    Roadmap,
    RoadmapNode,
    RoadmapProposal,
    Task,
    utcnow,
)
from assistant.backend.personalize_repository import (
    PROPOSALS_PER_DAY,
    PROPOSALS_PER_MINUTE,
    _snapshot_hash,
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


def _seed_course_roadmap(
    app, user_id: str, suffix: str
) -> tuple[str, str, list[str]]:
    with app.state.database.sessions() as db:
        course = Course(
            id=f"crs-{suffix}",
            owner_id=user_id,
            title="Data Structures & Algorithms",
        )
        db.add(course)
        db.flush()
        roadmap = Roadmap(
            id=f"rm-{suffix}",
            course_id=course.id,
            user_id=user_id,
            title="DSA Roadmap",
        )
        db.add(roadmap)
        db.flush()
        n1 = RoadmapNode(
            id=f"nd-{suffix}-1",
            roadmap_id=roadmap.id,
            type="topic",
            title="Algorithm Analysis & Big-O",
            week=1,
            duration_minutes=120,
        )
        n2 = RoadmapNode(
            id=f"nd-{suffix}-2",
            roadmap_id=roadmap.id,
            type="topic",
            title="Hash Tables",
            week=2,
            duration_minutes=150,
        )
        n3 = RoadmapNode(
            id=f"nd-{suffix}-3",
            roadmap_id=roadmap.id,
            type="milestone",
            title="Midterm Exam",
            week=3,
            duration_minutes=90,
        )
        db.add_all([n1, n2, n3])
        db.commit()
        return course.id, roadmap.id, [n1.id, n2.id, n3.id]


def test_different_learners_receive_distinct_proposals_with_reasons(app):
    with TestClient(app) as client:
        tok_a, uid_a = _register(client, "basic_learner@example.com")
        tok_b, uid_b = _register(client, "advanced_learner@example.com")
        crs_a, _, _ = _seed_course_roadmap(app, uid_a, "a")
        crs_b, _, _ = _seed_course_roadmap(app, uid_b, "b")

        prop_a = client.post(
            f"/api/v1/courses/{crs_a}/roadmap:propose",
            headers=_auth(tok_a),
            json={
                "weekly_hours": 3,
                "target_goal": "Pass Midterm Exam with solid foundations",
                "current_level": "basic",
            },
        )
        assert prop_a.status_code == 200, prop_a.text
        data_a = prop_a.json()

        prop_b = client.post(
            f"/api/v1/courses/{crs_b}/roadmap:propose",
            headers=_auth(tok_b),
            json={
                "weekly_hours": 12,
                "target_goal": "Focus on advanced graph problems",
                "current_level": "advanced",
            },
        )
        assert prop_b.status_code == 200, prop_b.text
        data_b = prop_b.json()

        assert data_a["changes"] and data_b["changes"]
        assert all(c["reason"] for c in data_a["changes"])
        assert all(c["reason"] for c in data_b["changes"])
        actions_a = {c["action"] for c in data_a["changes"]}
        actions_b = {c["action"] for c in data_b["changes"]}
        assert "add_foundation" in actions_a
        assert "skip_known" in actions_b
        assert actions_a != actions_b


def test_accept_preserves_all_canonical_syllabus_topics_and_enforces_ownership(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "accept_owner@example.com")
        other_tok, _ = _register(client, "accept_other@example.com")
        crs_id, rm_id, original_ids = _seed_course_roadmap(app, uid, "acc")

        # Ownership check on propose
        assert (
            client.post(
                f"/api/v1/courses/{crs_id}/roadmap:propose",
                headers=_auth(other_tok),
                json={"weekly_hours": 2, "target_goal": "Midterm", "current_level": "basic"},
            ).status_code
            == 404
        )

        prop = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={
                "weekly_hours": 10,
                "target_goal": "Skip intro and focus on Midterm",
                "current_level": "advanced",
            },
        )
        assert prop.status_code == 200, prop.text
        proposal = prop.json()
        readback = client.get(
            f"/api/v1/courses/{crs_id}/roadmap:proposals/{proposal['proposal_id']}",
            headers=_auth(tok),
        )
        assert readback.status_code == 200, readback.text
        assert readback.json() == proposal

        # Other user cannot accept
        assert (
            client.post(
                f"/api/v1/courses/{crs_id}/roadmap:accept",
                headers=_auth(other_tok),
                json={"proposal_id": proposal["proposal_id"]},
            ).status_code
            == 404
        )

        # Accept partial index 0
        acc = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={
                "proposal_id": proposal["proposal_id"],
                "accepted_change_indices": [0],
            },
        )
        assert acc.status_code == 200, acc.text
        acc_data = acc.json()
        assert acc_data["roadmap_id"] == rm_id
        assert acc_data["applied_count"] == 1
        duplicate = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal["proposal_id"], "accepted_change_indices": [0]},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"] == "proposal_index_already_applied"

        # All original syllabus nodes are still present (never deleted)
        with app.state.database.sessions() as db:
            persisted = (
                db.query(RoadmapNode)
                .filter(RoadmapNode.roadmap_id == rm_id)
                .all()
            )
            persisted_ids = {n.id for n in persisted}
            assert set(original_ids).issubset(persisted_ids)
            first = db.get(RoadmapNode, original_ids[0])
            assert first is not None and first.known == "learner"


def test_chat_tool_proposes_without_auto_mutating_and_score_triggers_repropose(app, clock):
    assert should_repropose_after_score(None, 55) is True
    assert should_repropose_after_score(90, 65) is True
    assert should_repropose_after_score(80, 85) is False

    with TestClient(app) as client:
        tok, uid = _register(client, "chat_tool@example.com")
        crs_id, rm_id, original_ids = _seed_course_roadmap(app, uid, "chat")

        with app.state.database.sessions() as db:
            before_count = db.query(RoadmapNode).filter(RoadmapNode.roadmap_id == rm_id).count()

        chat_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Please adjust roadmap to prepare for my Midterm exam",
                "mood": "neutral",
            },
        )
        assert chat_resp.status_code == 200, chat_resp.text
        reply = chat_resp.json()["reply"]
        assert "Roadmap proposal `prop_" in reply
        assert "roadmap:accept" in reply

        # Roadmap must NOT be mutated until explicit :accept
        with app.state.database.sessions() as db:
            after_count = db.query(RoadmapNode).filter(RoadmapNode.roadmap_id == rm_id).count()
            assert after_count == before_count
            first = db.get(RoadmapNode, original_ids[0])
            assert first.known is None and first.duration_minutes == 120

        # Also verify live LLM path with stubbed client
        class LiveStubLLM:
            def complete(self, prompt, **kwargs):
                return LLMResult(
                    text=json.dumps(
                        {
                            "summary": "Trimmed intro for fast review",
                            "changes": [
                                {
                                    "node_id": original_ids[0],
                                    "action": "adjust_minutes",
                                    "from_value": 120,
                                    "to_value": 75,
                                    "reason": "Matches your 5h/week budget.",
                                }
                            ],
                        }
                    ),
                    input_tokens=10,
                    output_tokens=20,
                    cost_usd=0.0,
                )

        proposal = propose_personalization(
            PersonalizeInput(
                course_title="DSA",
                stages=[
                    StageSnapshot(
                        node_id=original_ids[0],
                        title="Big-O",
                        kind="topic",
                        week=1,
                        duration_minutes=120,
                        known=None,
                    )
                ],
                weekly_hours=5,
                target_goal="Midterm prep",
                current_level="intermediate",
            ),
            llm=LiveStubLLM(),
        )
        assert proposal.provider == "llm"
        assert proposal.changes[0].to_value == 75
        assert proposal.changes[0].reason == "Matches your 5h/week budget."

        # Score trigger notification check on attempt endpoint
        import hashlib

        from app.catalog.exercises import quote_hash
        from assistant.backend.catalog_models import Exercise, NodeExercise
        from assistant.backend.models import Source

        page_text = "What is Big-O of binary search?\nA\nB\nAnswer: A"
        with app.state.database.sessions() as db:
            src = Source(
                id="src-reprop-1",
                course_id=crs_id,
                file_name="quiz.pdf",
                page=1,
                text=page_text,
                kind="material",
            )
            db.add(src)
            db.flush()
            ex = Exercise(
                id="ex-reprop-1",
                origin="user_material",
                source_id=src.id,
                page=1,
                owner_id=uid,
                type="mcq",
                prompt="What is Big-O of binary search?",
                choices='["A","B"]',
                answer="A",
                location="p.1",
                quote_hash=quote_hash("What is Big-O of binary search?", ["A", "B"], "A"),
                source_hash=hashlib.sha256(page_text.encode()).hexdigest(),
                license="user",
            )
            db.add(ex)
            db.flush()
            db.add(NodeExercise(node_id=original_ids[0], exercise_id=ex.id, role="practice"))
            db.commit()

        clock[0] += timedelta(minutes=1)
        att_resp = client.post(
            f"/api/v1/roadmap-nodes/{original_ids[0]}/exercises/ex-reprop-1/attempts",
            headers=_auth(tok),
            json={"response": "B"},
        )
        assert att_resp.status_code == 201, att_resp.text
        with app.state.database.sessions() as db:
            notifs = db.query(Notification).filter(Notification.user_id == uid).all()
            assert any("personalized roadmap proposal" in n.message for n in notifs)


def test_position_change_invalidates_proposal_snapshot(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "position_stale@example.com")
        crs_id, _rm_id, node_ids = _seed_course_roadmap(app, uid, "position-stale")
        response = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert response.status_code == 200, response.text
        proposal_id = response.json()["proposal_id"]
        with app.state.database.sessions() as db:
            first = db.get(RoadmapNode, node_ids[0])
            first.position = 1
            db.commit()
        accepted = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id, "accepted_change_indices": []},
        )
        assert accepted.status_code == 409
        assert accepted.json()["detail"] == "proposal_stale"


def test_new_proposal_prunes_expired_rows_for_same_course(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "prune_proposals@example.com")
        crs_id, rm_id, _ = _seed_course_roadmap(app, uid, "prune-proposals")
        with app.state.database.sessions() as db:
            db.add(RoadmapProposal(
                user_id=uid,
                course_id=crs_id,
                proposal_id="prop-expired-row",
                roadmap_id=rm_id,
                proposal="{}",
                snapshot_hash="0" * 64,
                applied_indices="[]",
                created_at=utcnow() - timedelta(days=2),
                expires_at=utcnow() - timedelta(days=1),
            ))
            db.commit()
        response = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert response.status_code == 200, response.text
        with app.state.database.sessions() as db:
            assert db.get(RoadmapProposal, (uid, crs_id, "prop-expired-row")) is None


def test_reorder_moves_topic_and_shifts_same_week_siblings(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "reorder@example.com")
        crs_id, rm_id, node_ids = _seed_course_roadmap(app, uid, "reorder")
        with app.state.database.sessions() as db:
            nodes = [db.get(RoadmapNode, node_id) for node_id in node_ids]
            nodes[1].week = nodes[0].week
            nodes[0].position, nodes[1].position = 1, 2
            nodes[2].position = 3
            proposal_id = "prop-reorder-regression"
            proposal = {"changes": [{"node_id": nodes[1].id,
                                      "action": "reorder_within_week",
                                      "to_value": {"position": 1}}]}
            db.add(RoadmapProposal(
                user_id=uid,
                course_id=crs_id,
                proposal_id=proposal_id,
                roadmap_id=rm_id,
                proposal=json.dumps(proposal),
                snapshot_hash=_snapshot_hash(nodes),
                applied_indices="[]",
                created_at=app.state.now(),
                expires_at=app.state.now() + timedelta(hours=1),
            ))
            db.commit()
        accepted = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id},
        )
        assert accepted.status_code == 200, accepted.text
        with app.state.database.sessions() as db:
            first, second, milestone = (db.get(RoadmapNode, node_id) for node_id in node_ids)
            assert (second.week, second.position) == (1, 1)
            assert (first.week, first.position) == (1, 2)
            assert milestone.week == 3


def test_accept_checks_completed_minutes_before_reducing_task_duration(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "completed_minutes@example.com")
        crs_id, rm_id, node_ids = _seed_course_roadmap(app, uid, "completed-minutes")
        with app.state.database.sessions() as db:
            node = db.get(RoadmapNode, node_ids[0])
            db.add(Task(
                owner_id=uid,
                assignee_id=uid,
                title=node.title,
                description="",
                duration_minutes=120,
                completed_minutes=60,
                priority=2,
                due_at=utcnow() + timedelta(days=1),
                status="in_progress",
                roadmap_node_id=node.id,
            ))
            proposal_id = "prop-completed-minutes"
            proposal = {"changes": [{"node_id": node.id,
                                      "action": "adjust_minutes",
                                      "to_value": 45}]}
            db.add(RoadmapProposal(
                user_id=uid,
                course_id=crs_id,
                proposal_id=proposal_id,
                roadmap_id=rm_id,
                proposal=json.dumps(proposal),
                snapshot_hash=_snapshot_hash([db.get(RoadmapNode, nid) for nid in node_ids]),
                applied_indices="[]",
                created_at=app.state.now(),
                expires_at=app.state.now() + timedelta(hours=1),
            ))
            db.commit()
        accepted = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id},
        )
        assert accepted.status_code == 422, accepted.text
        assert accepted.json()["detail"] == "duration_below_completed_minutes"


def test_accept_idempotent_retry_recovers_committed_result_after_response_loss(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "idem_retry@example.com")
        crs_id, rm_id, node_ids = _seed_course_roadmap(app, uid, "idem-retry")

        prop = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={
                "weekly_hours": 3,
                "target_goal": "Pass Midterm Exam with solid foundations",
                "current_level": "basic",
            },
        )
        assert prop.status_code == 200, prop.text
        proposal = prop.json()
        assert proposal["applied_indices"] == []
        assert proposal["applied_node_ids"] == []
        proposal_id = proposal["proposal_id"]

        # First commit succeeds (imagine HTTP response is dropped before reaching client).
        first = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={
                "proposal_id": proposal_id,
                "accepted_change_indices": [0],
                "idempotency_key": "retry-body-key-1",
            },
        )
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["applied_count"] == 1
        assert first_body["updated_node_ids"]

        with app.state.database.sessions() as db:
            count_after_first = (
                db.query(RoadmapNode).filter(RoadmapNode.roadmap_id == rm_id).count()
            )
            # Simulate another roadmap edit occurring before the client retries.
            second_node = db.get(RoadmapNode, node_ids[1])
            second_node.position = 2
            db.commit()

        # Retrying with the same idempotency_key deterministically recovers the exact result
        # without mutating the roadmap a second time, even though snapshot_hash changed.
        retry = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={
                "proposal_id": proposal_id,
                "accepted_change_indices": [0],
                "idempotency_key": "retry-body-key-1",
            },
        )
        assert retry.status_code == 200, retry.text
        assert retry.json() == first_body
        with app.state.database.sessions() as db:
            assert (
                db.query(RoadmapNode).filter(RoadmapNode.roadmap_id == rm_id).count()
                == count_after_first
            )

        # Reusing the same idempotency key with different indices must fail with 409.
        mismatch = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={
                "proposal_id": proposal_id,
                "accepted_change_indices": [],
                "idempotency_key": "retry-body-key-1",
            },
        )
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"] == "idempotency_key_mismatch"

        # Header Idempotency-Key works identically, and conflicting header/body keys return 422.
        prop2 = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 10, "target_goal": "Skip intro", "current_level": "advanced"},
        )
        assert prop2.status_code == 200, prop2.text
        pid2 = prop2.json()["proposal_id"]

        conflict = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers={**_auth(tok), "Idempotency-Key": "hdr-key-a"},
            json={
                "proposal_id": pid2,
                "accepted_change_indices": [0],
                "idempotency_key": "body-key-b",
            },
        )
        assert conflict.status_code == 422
        assert conflict.json()["detail"] == "idempotency_key_conflict"

        hdr_first = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers={**_auth(tok), "Idempotency-Key": "hdr-key-1"},
            json={"proposal_id": pid2, "accepted_change_indices": [0]},
        )
        assert hdr_first.status_code == 200, hdr_first.text
        hdr_retry = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers={**_auth(tok), "Idempotency-Key": "hdr-key-1"},
            json={"proposal_id": pid2, "accepted_change_indices": [0]},
        )
        assert hdr_retry.status_code == 200, hdr_retry.text
        assert hdr_retry.json() == hdr_first.json()


def test_proposal_readback_exposes_committed_indices_and_beats_stale_check(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "readback_recover@example.com")
        crs_id, _rm_id, node_ids = _seed_course_roadmap(app, uid, "readback-recover")

        prop = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 10, "target_goal": "Skip intro", "current_level": "advanced"},
        )
        assert prop.status_code == 200, prop.text
        proposal_id = prop.json()["proposal_id"]

        first = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id, "accepted_change_indices": [0]},
        )
        assert first.status_code == 200, first.text
        first_body = first.json()

        # Another mutation changes snapshot_hash after commit.
        with app.state.database.sessions() as db:
            node = db.get(RoadmapNode, node_ids[1])
            node.position = 3
            db.commit()

        # Retry without idempotency key still reports proposal_index_already_applied (not stale).
        retry = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id, "accepted_change_indices": [0]},
        )
        assert retry.status_code == 409
        assert retry.json()["detail"] == "proposal_index_already_applied"

        # Proposal read-back exposes committed indices and updated node IDs without internal fields.
        readback = client.get(
            f"/api/v1/courses/{crs_id}/roadmap:proposals/{proposal_id}",
            headers=_auth(tok),
        )
        assert readback.status_code == 200, readback.text
        rb_body = readback.json()
        assert rb_body["applied_indices"] == [0]
        assert rb_body["applied_node_ids"] == first_body["updated_node_ids"]
        assert "_idempotency_records" not in rb_body


def test_empty_accept_with_idempotency_keys_does_not_grow_replay_store(app):
    import json

    from assistant.backend.models import RoadmapProposal

    with TestClient(app) as client:
        tok, uid = _register(client, "empty_idem@example.com")
        crs_id, _rm_id, _node_ids = _seed_course_roadmap(app, uid, "empty-idem")

        prop = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 10, "target_goal": "Skip intro", "current_level": "advanced"},
        )
        assert prop.status_code == 200, prop.text
        proposal_id = prop.json()["proposal_id"]

        for i in range(3):
            res = client.post(
                f"/api/v1/courses/{crs_id}/roadmap:accept",
                headers={**_auth(tok), "Idempotency-Key": f"empty-key-{i}"},
                json={"proposal_id": proposal_id, "accepted_change_indices": []},
            )
            # A keyed empty accept is refused, so it neither grows the store nor binds the key.
            assert res.status_code == 422, res.text
            assert res.json()["detail"] == "idempotency_key_requires_changes"

        # Unkeyed, an empty accept still succeeds and changes nothing.
        res = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id, "accepted_change_indices": []},
        )
        assert res.status_code == 200, res.text
        assert res.json()["applied_count"] == 0

        with app.state.database.sessions() as db:
            row = db.get(RoadmapProposal, (uid, crs_id, proposal_id))
            assert row is not None
            stored = json.loads(row.proposal)
            assert "_idempotency_records" not in stored


def test_committed_accept_stays_recoverable_just_after_the_proposal_expires(app, clock):
    with TestClient(app) as client:
        tok, uid = _register(client, "idem_expiry@example.com")
        crs_id, _, _ = _seed_course_roadmap(app, uid, "idem-expiry")
        prop = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 3, "target_goal": "Pass Midterm Exam", "current_level": "basic"},
        )
        assert prop.status_code == 200, prop.text
        proposal_id = prop.json()["proposal_id"]
        accept = {"proposal_id": proposal_id, "accepted_change_indices": [0]}
        keyed = {**_auth(tok), "Idempotency-Key": "late-retry"}

        clock[0] += timedelta(hours=24) - timedelta(seconds=1)  # one second before expiry
        first = client.post(f"/api/v1/courses/{crs_id}/roadmap:accept", headers=keyed, json=accept)
        assert first.status_code == 200, first.text

        clock[0] += timedelta(seconds=2)  # the response was lost; retry after expiry
        retry = client.post(f"/api/v1/courses/{crs_id}/roadmap:accept", headers=keyed, json=accept)
        assert retry.status_code == 200, retry.text
        assert retry.json() == first.json()
        readback = client.get(
            f"/api/v1/courses/{crs_id}/roadmap:proposals/{proposal_id}", headers=_auth(tok)
        )
        assert readback.status_code == 200, readback.text
        assert readback.json()["applied_indices"] == [0]

        # Past expiry a mismatched replay finds the proposal gone, not a 409 or 422.
        for other in ([1], [99]):
            assert client.post(
                f"/api/v1/courses/{crs_id}/roadmap:accept",
                headers=keyed,
                json={"proposal_id": proposal_id, "accepted_change_indices": other},
            ).status_code == 404
        # A new change after expiry is refused, and the replay itself ends after the grace.
        fresh = {**_auth(tok), "Idempotency-Key": "new-after-expiry"}
        assert client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept", headers=fresh, json=accept
        ).status_code == 404
        clock[0] += timedelta(hours=1)
        assert client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept", headers=keyed, json=accept
        ).status_code == 404


def test_accept_that_waits_on_the_lock_past_expiry_is_refused(app, clock, monkeypatch):
    from sqlalchemy.orm import Session
    from sqlalchemy.sql.dml import Update

    with TestClient(app) as client:
        tok, uid = _register(client, "lock_wait_expiry@example.com")
        crs_id, _, _ = _seed_course_roadmap(app, uid, "lock-wait-expiry")
        prop = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 3, "target_goal": "Pass Midterm Exam", "current_level": "basic"},
        )
        assert prop.status_code == 200, prop.text
        proposal_id = prop.json()["proposal_id"]
        clock[0] += timedelta(hours=24) - timedelta(seconds=1)  # arrives just before expiry

        original_execute = Session.execute

        def _wait_past_expiry(self, statement, *args, **kwargs):
            # The proposal lock is granted only after the proposal has expired.
            if isinstance(statement, Update) and statement.table.name == "roadmap_proposals":
                clock[0] += timedelta(seconds=2)
            return original_execute(self, statement, *args, **kwargs)

        monkeypatch.setattr(Session, "execute", _wait_past_expiry)
        late = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id, "accepted_change_indices": [0]},
        )
        monkeypatch.undo()
        assert late.status_code == 404, late.text
        with app.state.database.sessions() as db:
            row = db.get(RoadmapProposal, (uid, crs_id, proposal_id))
            assert json.loads(row.applied_indices or "[]") == []

        # An exact replay that arrives inside the grace still recovers its committed result,
        # even if it gets the lock only after the grace has ended.
        keyed = {**_auth(tok), "Idempotency-Key": "grace-edge"}
        accept = {"proposal_id": proposal_id, "accepted_change_indices": [0]}
        clock[0] -= timedelta(seconds=10)  # back before expiry
        first = client.post(f"/api/v1/courses/{crs_id}/roadmap:accept", headers=keyed, json=accept)
        assert first.status_code == 200, first.text
        clock[0] += timedelta(hours=1, seconds=8)  # one second before the grace ends
        monkeypatch.setattr(Session, "execute", _wait_past_expiry)
        retry = client.post(f"/api/v1/courses/{crs_id}/roadmap:accept", headers=keyed, json=accept)
        monkeypatch.undo()
        assert retry.status_code == 200, retry.text
        assert retry.json() == first.json()


def test_cors_preflight_allows_idempotency_key_header(app):
    origin = app.state.settings.cors_origins[0]
    with TestClient(app) as client:
        resp = client.options(
            "/api/v1/courses/course-1/roadmap:accept",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type, Idempotency-Key",
            },
        )
        assert resp.status_code == 200, resp.text
        allow_headers = [
            h.strip().lower()
            for h in resp.headers.get("access-control-allow-headers", "").split(",")
            if h.strip()
        ]
        assert "idempotency-key" in allow_headers


def test_propose_enforces_per_user_rate_limit_and_skips_llm_calls(app, clock, monkeypatch):
    from assistant.backend import routes_core

    calls: list[int] = []

    with TestClient(app) as client:
        tok_a, uid_a = _register(client, "rate_limit_a@example.com")
        tok_b, uid_b = _register(client, "rate_limit_b@example.com")
        crs_a1, _, nodes_a1 = _seed_course_roadmap(app, uid_a, "rl-a1")
        crs_a2, _, nodes_a2 = _seed_course_roadmap(app, uid_a, "rl-a2")
        crs_b, _, nodes_b = _seed_course_roadmap(app, uid_b, "rl-b")

        class CountingStubLLM:
            def complete(self, prompt, **kwargs):
                calls.append(1)
                target_node = (
                    nodes_a1[0]
                    if nodes_a1[0] in prompt
                    else (nodes_a2[0] if nodes_a2[0] in prompt else nodes_b[0])
                )
                return LLMResult(
                    text=json.dumps(
                        {
                            "summary": "Trimmed intro for review",
                            "changes": [
                                {
                                    "node_id": target_node,
                                    "action": "adjust_minutes",
                                    "from_value": 120,
                                    "to_value": 90,
                                    "reason": "Fits weekly budget.",
                                }
                            ],
                        }
                    ),
                    input_tokens=10,
                    output_tokens=20,
                    cost_usd=0.0,
                )

        monkeypatch.setattr(routes_core, "get_client", lambda: CountingStubLLM())

        for idx in range(15):
            target_course = crs_a1 if idx % 2 == 0 else crs_a2
            resp = client.post(
                f"/api/v1/courses/{target_course}/roadmap:propose",
                headers=_auth(tok_a),
                json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
            )
            if idx < PROPOSALS_PER_MINUTE:
                assert resp.status_code == 200, resp.text
                assert resp.json()["provider"] == "llm"
            else:
                assert resp.status_code == 429, resp.text
                assert int(resp.headers["Retry-After"]) >= 1

        # External LLM provider must only be called for non-throttled requests.
        assert len(calls) == PROPOSALS_PER_MINUTE

        # Another user is unaffected by User A's rate limit.
        resp_b = client.post(
            f"/api/v1/courses/{crs_b}/roadmap:propose",
            headers=_auth(tok_b),
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert resp_b.status_code == 200, resp_b.text
        assert len(calls) == PROPOSALS_PER_MINUTE + 1

        # After the 1-minute window passes, User A can propose again.
        clock[0] += timedelta(seconds=61)
        resp_after = client.post(
            f"/api/v1/courses/{crs_a1}/roadmap:propose",
            headers=_auth(tok_a),
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert resp_after.status_code == 200, resp_after.text
        assert len(calls) == PROPOSALS_PER_MINUTE + 2


def test_propose_enforces_daily_quota_per_user_and_preserves_offline_mode(app, clock):
    with TestClient(app) as client:
        tok, uid = _register(client, "daily_quota@example.com")
        crs_id, rm_id, _ = _seed_course_roadmap(app, uid, "daily-quota")
        two_hours_ago = app.state.now() - timedelta(hours=2)
        with app.state.database.sessions() as db:
            for i in range(PROPOSALS_PER_DAY):
                db.add(
                    RoadmapProposal(
                        user_id=uid,
                        course_id=crs_id,
                        proposal_id=f"prop-daily-{i}",
                        roadmap_id=rm_id,
                        proposal="{}",
                        snapshot_hash="0" * 64,
                        applied_indices="[]",
                        created_at=two_hours_ago,
                        expires_at=two_hours_ago + timedelta(days=1),
                    )
                )
            db.commit()

        blocked = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert blocked.status_code == 429, blocked.text
        assert int(blocked.headers["Retry-After"]) > 60

        # Once the 24-hour window rolls over, deterministic offline proposals succeed again.
        clock[0] += timedelta(hours=23)
        allowed = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["provider"] == "offline"


def _seed_proposals(app, uid, crs_id, rm_id, ages):
    now = app.state.now()
    with app.state.database.sessions() as db:
        for i, age in enumerate(ages):
            created = now - age
            db.add(
                RoadmapProposal(
                    user_id=uid,
                    course_id=crs_id,
                    proposal_id=f"prop-seed-{uid}-{i}",
                    roadmap_id=rm_id,
                    proposal="{}",
                    snapshot_hash="0" * 64,
                    applied_indices="[]",
                    created_at=created,
                    expires_at=created + timedelta(days=1),
                )
            )
        db.commit()


def test_propose_retry_after_waits_for_every_blocked_window_and_the_right_row(app, clock):
    body = {"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"}
    with TestClient(app) as client:
        # Seven rows in the last minute: a slot frees when the third oldest (30 s ago) expires.
        tok, uid = _register(client, "retry_minute@example.com")
        crs_id, rm_id, _ = _seed_course_roadmap(app, uid, "retry-minute")
        seconds = (50, 40, 30, 20, 10, 5, 1)
        _seed_proposals(app, uid, crs_id, rm_id, [timedelta(seconds=s) for s in seconds])
        resp = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose", headers=_auth(tok), json=body
        )
        assert resp.status_code == 429, resp.text
        assert 29 <= int(resp.headers["Retry-After"]) <= 31

        # Minute and day both full: waiting out only the minute would be refused again.
        tok, uid = _register(client, "retry_both@example.com")
        crs_id, rm_id, _ = _seed_course_roadmap(app, uid, "retry-both")
        ages = [timedelta(hours=2)] * (PROPOSALS_PER_DAY - PROPOSALS_PER_MINUTE)
        ages += [timedelta(seconds=10)] * PROPOSALS_PER_MINUTE
        _seed_proposals(app, uid, crs_id, rm_id, ages)
        resp = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose", headers=_auth(tok), json=body
        )
        assert resp.status_code == 429, resp.text
        assert int(resp.headers["Retry-After"]) > 3600


def test_concurrent_proposals_cannot_both_pass_the_last_quota_slot(app, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    import pytest

    from assistant.backend import routes_core

    if app.state.database.engine.dialect.name != "postgresql":
        pytest.skip("the per-learner admission lock is PostgreSQL-only")
    reached, release = Event(), Event()
    calls: list[int] = []

    class PausingLLM:
        def complete(self, prompt, **kwargs):
            calls.append(1)
            reached.set()
            assert release.wait(5)
            return LLMResult(
                text='{"summary": "", "changes": []}',
                input_tokens=1,
                output_tokens=1,
                cost_usd=0.0,
            )

    monkeypatch.setattr(routes_core, "get_client", lambda: PausingLLM())
    body = {"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"}
    with TestClient(app) as client:
        tok, uid = _register(client, "race_quota@example.com")
        crs_id, rm_id, _ = _seed_course_roadmap(app, uid, "race-quota")
        recent = [timedelta(seconds=5)] * (PROPOSALS_PER_MINUTE - 1)
        _seed_proposals(app, uid, crs_id, rm_id, recent)

        def propose():
            return client.post(
                f"/api/v1/courses/{crs_id}/roadmap:propose", headers=_auth(tok), json=body
            )

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(propose)
                assert reached.wait(5)
                second = pool.submit(propose)
                # Unprotected, the second request reaches the provider while the first waits.
                Event().wait(0.5)
                calls_while_paused = len(calls)
                release.set()
                statuses = sorted(
                    [first.result(timeout=10).status_code, second.result(timeout=10).status_code]
                )
        finally:
            release.set()
    assert calls_while_paused == 1
    assert statuses == [200, 429]


def test_propose_samples_admission_clock_after_lock_and_exposes_cors_retry_after(app, clock, monkeypatch):
    from assistant.backend import personalize_repository

    # Simulate the clock advancing while waiting on the admission lock:
    # if a slot was 5 seconds from expiring when the request arrived, and the clock
    # advances 10 seconds during lock acquisition, the request should be admitted
    # and stored with the post-lock admission timestamp.
    with TestClient(app) as client:
        tok, uid = _register(client, "post_lock_clock@example.com")
        crs_id, rm_id, _ = _seed_course_roadmap(app, uid, "post-lock")
        _seed_proposals(
            app,
            uid,
            crs_id,
            rm_id,
            [timedelta(seconds=55)] + [timedelta(seconds=10)] * (PROPOSALS_PER_MINUTE - 1),
        )

        class _FakeDialect:
            name = "postgresql"

        class _FakeBind:
            dialect = _FakeDialect()

        original_enforce = personalize_repository._enforce_propose_rate_limit

        def _simulate_lock_wait(db, user_id, now=None, *, now_fn=None):
            orig_get_bind = db.get_bind
            orig_execute = db.execute

            def _fake_get_bind(*args, **kwargs):
                if not args and not kwargs:
                    return _FakeBind()
                return orig_get_bind(*args, **kwargs)

            def _advance_on_lock(stmt, *args, **kwargs):
                if "pg_advisory_xact_lock" in str(stmt):
                    clock[0] += timedelta(seconds=10)
                    monkeypatch.setattr(db, "get_bind", orig_get_bind)
                    return None
                return orig_execute(stmt, *args, **kwargs)

            monkeypatch.setattr(db, "get_bind", _fake_get_bind)
            monkeypatch.setattr(db, "execute", _advance_on_lock)
            return original_enforce(db, user_id, now, now_fn=now_fn)

        monkeypatch.setattr(
            personalize_repository, "_enforce_propose_rate_limit", _simulate_lock_wait
        )

        allowed = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers=_auth(tok),
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert allowed.status_code == 200, allowed.text

        with app.state.database.sessions() as db:
            row = (
                db.query(RoadmapProposal)
                .filter(
                    RoadmapProposal.user_id == uid,
                    RoadmapProposal.proposal_id == allowed.json()["proposal_id"],
                )
                .one()
            )
            assert row.created_at.replace(tzinfo=None) == clock[0].replace(tzinfo=None)

    # Restore and verify CORS exposes Retry-After on 429 for allowed origins.
    monkeypatch.undo()
    with TestClient(app) as client:
        tok, uid = _register(client, "cors_retry@example.com")
        crs_id, rm_id, _ = _seed_course_roadmap(app, uid, "cors-retry")
        _seed_proposals(
            app,
            uid,
            crs_id,
            rm_id,
            [timedelta(seconds=5)] * PROPOSALS_PER_MINUTE,
        )
        origin = app.state.settings.cors_origins[0]
        resp = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:propose",
            headers={**_auth(tok), "Origin": origin},
            json={"weekly_hours": 4, "target_goal": "Review", "current_level": "basic"},
        )
        assert resp.status_code == 429
        assert int(resp.headers["Retry-After"]) >= 1
        expose = resp.headers.get("access-control-expose-headers", "")
        assert "Retry-After" in expose


def test_mina_tool_admits_proposals_at_the_clock_read_after_the_lock(app, clock):
    from assistant.backend.models import User
    from assistant.backend.personalize_repository import propose_roadmap_change_tool

    with TestClient(app) as client:
        _, uid = _register(client, "mina_clock@example.com")
        crs_id, _, _ = _seed_course_roadmap(app, uid, "mina-clock")
        chat_started = app.state.now()
        admitted = chat_started + timedelta(seconds=30)
        with app.state.database.sessions() as db:
            user = db.get(User, uid)
            proposal = propose_roadmap_change_tool(
                db, user, crs_id, "Make room for review", now=chat_started, now_fn=lambda: admitted
            )
            assert proposal is not None and not proposal.get("rate_limited")
            row = db.get(RoadmapProposal, (uid, crs_id, proposal["proposal_id"]))
            assert row.created_at.replace(tzinfo=None) == admitted.replace(tzinfo=None)
