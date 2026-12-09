"""Stage gating hardening from the PR #362 review backlog (#392)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from conftest import register
from sqlalchemy import select

from assistant.backend import gating_repository
from assistant.backend.catalog_models import Concept, Item, NodeMaterial
from assistant.backend.gating_repository import (
    canonical_progress_pct,
    compute_roadmap_stage_states,
    submit_stage_assessment,
    update_stage_progress,
)
from assistant.backend.models import (
    Course,
    FormativeAssessment,
    NodeStatusEvent,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    Source,
    Task,
    User,
)

_HASHING = (
    b"Hash Tables use a compression map to index buckets evenly. "
    b"Separate chaining stores colliding keys inside dynamic linked lists at each bucket. "
    b"Universal hashing picks a hash function uniformly at random to guarantee O(1) expected chain length."
)


def _node(node_id, *, status="available", known=None, origin="syllabus"):
    return RoadmapNode(id=node_id, roadmap_id="r", type="topic", title=node_id, status=status,
                       known=known, origin=origin, best_test_score=None)


def test_inferred_placement_prerequisite_satisfies_a_strict_gate():
    nodes = [_node("placed", known="inferred"), _node("after_placed"),
             _node("self", status="self_marked"), _node("after_self")]
    edges = [("placed", "after_placed"), ("self", "after_self")]
    raw, locks, effective = compute_roadmap_stage_states(nodes, edges)
    assert raw["placed"] == raw["self"] == "self_marked"
    assert locks["after_placed"] is False  # placement evidence opens the gate
    assert locks["after_self"] is True  # a manual self-mark still does not
    assert effective["after_self"] == "locked"


def test_inferred_stage_keeps_its_own_lock_from_its_parents():
    nodes = [_node("parent"), _node("placed", known="inferred")]
    _, locks, _ = compute_roadmap_stage_states(nodes, [("parent", "placed")])
    assert locks["placed"] is True


def test_progress_keeps_credit_for_a_completed_stage_a_new_gate_locks():
    nodes = [_node("a"), _node("b", status="self_marked"), _node("own", origin="user_custom")]
    raw, _, effective = compute_roadmap_stage_states(nodes, [("a", "b")])
    assert effective["b"] == "locked"
    assert canonical_progress_pct(nodes, raw) == 50.0


def _two_stage_course(client, headers, *, gating_mode="strict"):
    course = client.post(
        "/api/v1/courses", headers=headers,
        json={"title": "Data Structures", "code": "CS163", "language": "en",
              "gating_mode": gating_mode},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate", headers=headers,
        json={"nodes": [{"title": "Hash Tables", "week": 1, "type": "topic"},
                        {"title": "Binary Search Trees", "week": 2, "type": "topic"}]},
    ).json()
    a = next(n for n in rm["nodes"] if n["title"] == "Hash Tables")
    b = next(n for n in rm["nodes"] if n["title"] == "Binary Search Trees")
    edge = client.post(
        f"/api/v1/roadmaps/{rm['id']}/graph/edges", headers=headers,
        json={"parent": a["id"], "child": b["id"], "kind": "strict", "reason": "order"},
    )
    assert edge.status_code == 201, edge.text
    return course, rm, a["id"], b["id"]


def _questions(app, client, headers, course_id, node_id):
    upload = client.post(
        f"/api/v1/courses/{course_id}/sources", headers=headers,
        files={"file": ("hashing.txt", _HASHING, "text/plain")}, data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text
    res = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert res.status_code == 200, res.text
    with app.state.database.sessions() as db:
        rows = db.scalars(
            select(FormativeAssessment).where(FormativeAssessment.node_id == node_id)
        ).all()
        return {row.id: (row.correct_index, len(json.loads(row.choices_json)))
                for row in rows}


def _answers(keys, *, correct):
    return [
        {"question_id": qid, "selected_index": key if correct else (key + 1) % n}
        for qid, (key, n) in keys.items()
    ]


def _unlock_events(app, node_id):
    with app.state.database.sessions() as db:
        return [
            (e.from_status, e.to_status, e.reason)
            for e in db.scalars(select(NodeStatusEvent).where(NodeStatusEvent.node_id == node_id))
            if e.reason.startswith("unlocked_by:")
        ]


def test_passing_records_the_unlock_of_a_gate_locked_stage(app, client):
    headers = {"Authorization": f"Bearer {register(client, email='unlock@example.com')['access_token']}"}
    course, _, a, b = _two_stage_course(client, headers)
    keys = _questions(app, client, headers, course["id"], a)
    res = client.post(f"/api/v1/roadmap-nodes/{a}/assessment:submit", headers=headers,
                      json={"answers": _answers(keys, correct=True)})
    assert res.status_code == 200, res.text
    assert res.json()["unlocked_next_node_ids"] == [b]
    # B was stored "available" and only gate-locked; its unlock is still audited.
    assert _unlock_events(app, b) == [("locked", "available", f"unlocked_by:{a}")]


def test_soft_mode_self_mark_records_the_unlock(app, client):
    headers = {"Authorization": f"Bearer {register(client, email='soft@example.com')['access_token']}"}
    _, _, a, b = _two_stage_course(client, headers, gating_mode="soft")
    res = client.patch(f"/api/v1/roadmap-nodes/{a}/progress", headers=headers,
                       json={"status": "self_marked"})
    assert res.status_code == 200, res.text
    assert _unlock_events(app, b) == [("locked", "available", f"unlocked_by:{a}")]


def test_roadmap_responses_count_completed_tasks(app, client):
    body = register(client, email="task-status@example.com")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    course, rm, a, b = _two_stage_course(client, headers, gating_mode="soft")
    with app.state.database.sessions() as db:
        db.add(Task(owner_id=body["user"]["id"], assignee_id=body["user"]["id"], title="Hash Tables",
                    duration_minutes=60, due_at=datetime.now(UTC) + timedelta(days=7),
                    status="completed", roadmap_node_id=a))
        db.commit()
    single = client.get(f"/api/v1/roadmaps/{rm['id']}", headers=headers).json()
    listed = client.get(f"/api/v1/courses/{course['id']}/roadmaps", headers=headers).json()[0]
    for payload in (single, listed):
        nodes = {n["id"]: n for n in payload["nodes"]}
        assert nodes[a]["status"] == "self_marked"
        assert nodes[b]["gate_locked"] is False  # soft gate: a completed parent opens it


def test_rejected_material_items_get_no_review_card(app, client):
    body = register(client, email="fsrs-reject@example.com")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    course, _, a, _ = _two_stage_course(client, headers)
    keys = _questions(app, client, headers, course["id"], a)
    with app.state.database.sessions() as db:
        source_id = db.scalars(
            select(FormativeAssessment.source_id).where(FormativeAssessment.node_id == a)
        ).first()
        concept = Concept(course_id=course["id"], slug="unrelated", title="Unrelated")
        db.add(concept)
        db.flush()
        item = Item(concept_id=concept.id, source_id=source_id, type="short",
                    prompt="Rejected page item", answer="x")
        db.add(item)
        db.add(NodeMaterial(node_id=a, source_id=source_id, confidence=0.0, method="manual"))
        db.commit()
        item_id = item.id
    res = client.post(f"/api/v1/roadmap-nodes/{a}/assessment:submit", headers=headers,
                      json={"answers": _answers(keys, correct=True)})
    assert res.status_code == 200, res.text
    with app.state.database.sessions() as db:
        assert db.get(ReviewCard, (body["user"]["id"], item_id)) is None


def test_submit_decides_on_the_state_a_concurrent_submission_committed(app, client):
    body = register(client, email="serial@example.com")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    course, rm, a, _ = _two_stage_course(client, headers)
    keys = _questions(app, client, headers, course["id"], a)
    with app.state.database.sessions() as stale:
        node = stale.get(RoadmapNode, a)  # read before the other submission commits
        assert node.best_test_score is None
        passed = client.post(f"/api/v1/roadmap-nodes/{a}/assessment:submit", headers=headers,
                             json={"answers": _answers(keys, correct=True)})
        assert passed.status_code == 200, passed.text
        out = submit_stage_assessment(
            stale, node, stale.get(Roadmap, rm["id"]), stale.get(Course, course["id"]),
            stale.get(User, body["user"]["id"]), _answers(keys, correct=False),
            datetime.now(UTC),
        )
    assert out["best_test_score"] == 100.0
    assert out["new_status"] == "verified_passed"
    with app.state.database.sessions() as db:
        stored = db.get(RoadmapNode, a)
        assert (stored.status, stored.best_test_score) == ("verified_passed", 100.0)


def test_concept_items_from_a_rejected_page_get_no_review_card(app, client):
    body = register(client, email="fsrs-concept@example.com")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    course, _, a, _ = _two_stage_course(client, headers)
    keys = _questions(app, client, headers, course["id"], a)
    with app.state.database.sessions() as db:
        rejected_source = db.scalars(
            select(FormativeAssessment.source_id).where(FormativeAssessment.node_id == a)
        ).first()
        other = Source(id="fsrs-concept-other", course_id=course["id"], kind="material",
                       file_name="other.txt", page=1, text="Hash tables recap")
        concept = Concept(course_id=course["id"], slug="hashing", title="Hashing")
        db.add_all([other, concept])
        db.flush()
        db.get(RoadmapNode, a).concept_id = concept.id
        rejected = Item(concept_id=concept.id, source_id=rejected_source, type="short",
                        prompt="Rejected page item", answer="x")
        unattached = Item(concept_id=concept.id, source_id=other.id, type="short",
                          prompt="Unattached page item", answer="y")
        db.add_all([rejected, unattached])
        db.add(NodeMaterial(node_id=a, source_id=rejected_source, confidence=0.0,
                            method="manual"))
        db.commit()
        rejected_id, unattached_id = rejected.id, unattached.id
    res = client.post(f"/api/v1/roadmap-nodes/{a}/assessment:submit", headers=headers,
                      json={"answers": _answers(keys, correct=True)})
    assert res.status_code == 200, res.text
    with app.state.database.sessions() as db:
        assert db.get(ReviewCard, (body["user"]["id"], rejected_id)) is None
        assert db.get(ReviewCard, (body["user"]["id"], unattached_id)) is not None


def test_waiting_for_the_stage_lock_holds_no_connection(app, client, monkeypatch):
    body = register(client, email="stage-wait@example.com")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    course, rm, a, _ = _two_stage_course(client, headers, gating_mode="soft")
    in_tx = []
    with app.state.database.sessions() as db:
        real = gating_repository._STAGE_LOCKS

        class Recording:
            def __init__(self, lock):
                self.lock = lock

            def __enter__(self):
                in_tx.append(db.in_transaction())
                return self.lock.__enter__()

            def __exit__(self, *exc):
                return self.lock.__exit__(*exc)

        monkeypatch.setattr(gating_repository, "_STAGE_LOCKS", tuple(Recording(lk) for lk in real))
        node = db.get(RoadmapNode, a)  # the route's ownership reads open a transaction
        assert db.in_transaction()
        update_stage_progress(
            db, node, db.get(Roadmap, rm["id"]), db.get(Course, course["id"]),
            db.get(User, body["user"]["id"]), "in_progress", datetime.now(UTC),
        )
    assert in_tx == [False]
