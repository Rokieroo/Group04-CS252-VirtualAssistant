"""Roadmap personalize hardening from the PR #371 review backlog (#391)."""

import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import event
from test_roadmap_personalize import _auth, _register, _seed_course_roadmap

from app.roadmap.personalize import _validate_changes
from assistant.backend.models import Roadmap, RoadmapNode, RoadmapProposal, User
from assistant.backend.personalize_repository import _snapshot_hash
from assistant.backend.syllabus_repository import apply_changes


def test_validation_drops_milestone_reorders_but_keeps_topic_reorders():
    raw = [
        {"node_id": "t1", "action": "reorder_within_week", "to_value": 1, "reason": "Warm up first"},
        {"node_id": "m1", "action": "reorder_within_week", "to_value": 1, "reason": "Exam first"},
        {"node_id": "m1", "action": "adjust_minutes", "to_value": 45, "reason": "Shorter prep"},
    ]
    validated = _validate_changes(raw, {"t1", "m1"}, topic_node_ids={"t1"})
    assert [(c.node_id, c.action) for c in validated] == [
        ("t1", "reorder_within_week"),
        ("m1", "adjust_minutes"),
    ]


def _statements(engine):
    seen: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        seen.append(" ".join(statement.split()).lower())

    event.listen(engine, "before_cursor_execute", record)
    return seen, lambda: event.remove(engine, "before_cursor_execute", record)


def _first(seen: list[str], prefix: str) -> int:
    return next(i for i, sql in enumerate(seen) if sql.startswith(prefix))


def test_accept_takes_the_user_lock_before_reading_or_writing_nodes(app):
    """roadmap:accept locks the learner before any node, like syllabus apply does, so the
    two take their locks in one order (#371 review: accept/preview deadlock)."""
    with TestClient(app) as client:
        tok, uid = _register(client, "lock-order@example.com")
        crs_id, rm_id, node_ids = _seed_course_roadmap(app, uid, "lockorder")
        with app.state.database.sessions() as db:
            nodes = [db.get(RoadmapNode, node_id) for node_id in node_ids]
            nodes[1].week = nodes[0].week
            proposal = {"changes": [{"node_id": nodes[1].id,
                                      "action": "reorder_within_week",
                                      "to_value": {"position": 1}}]}
            db.add(RoadmapProposal(
                user_id=uid, course_id=crs_id, proposal_id="prop-lock-order", roadmap_id=rm_id,
                proposal=json.dumps(proposal), snapshot_hash=_snapshot_hash(nodes),
                applied_indices="[]", created_at=app.state.now(),
                expires_at=app.state.now() + timedelta(hours=1),
            ))
            db.commit()
        seen, stop = _statements(app.state.database.engine)
        try:
            accepted = client.post(
                f"/api/v1/courses/{crs_id}/roadmap:accept",
                headers=_auth(tok),
                json={"proposal_id": "prop-lock-order"},
            )
        finally:
            stop()
        assert accepted.status_code == 200, accepted.text
        # Authentication reads the user first; the lock is the read after the proposal lock.
        after_proposal = seen[_first(seen, "update roadmap_proposals"):]
        user_lock = _first(after_proposal, "select users.")
        assert user_lock < _first(after_proposal, "select roadmap_nodes.")
        assert user_lock < _first(after_proposal, "update roadmap_nodes")


def test_syllabus_apply_takes_the_user_lock_before_reading_nodes(app):
    with TestClient(app) as client:
        _, uid = _register(client, "apply-lock@example.com")
        _, rm_id, _ = _seed_course_roadmap(app, uid, "applylock")
        seen, stop = _statements(app.state.database.engine)
        try:
            with app.state.database.sessions() as db:
                user = db.get(User, uid)
                start = len(seen)
                apply_changes(db, user, db.get(Roadmap, rm_id), [], datetime.now(UTC))
                db.rollback()
        finally:
            stop()
        after = seen[start:]
        # The roadmap first, as roadmap:accept and undo lock it, then the learner, then nodes.
        assert _first(after, "update roadmaps") < _first(after, "select users.")
        assert _first(after, "select users.") < _first(after, "select roadmap_nodes.")
