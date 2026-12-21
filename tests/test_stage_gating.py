"""Stage gating, study open, progress transitions, and assessment submit tests (#323)."""

from __future__ import annotations

import json
from pathlib import Path

from alembic.config import Config
from conftest import register
from sqlalchemy import inspect, select

from alembic import command
from assistant.backend.catalog_models import Concept, Item
from assistant.backend.database import Database
from assistant.backend.models import (
    FormativeAssessment,
    NodeStatusEvent,
    ReviewCard,
    ReviewLog,
    RoadmapNode,
    Source,
)

ROOT = Path(__file__).resolve().parents[1]


def _auth(client, email="gate@example.com"):
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _setup_two_stage_course(client, headers, *, gating_mode="strict"):
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={
            "title": "Data Structures and Algorithms",
            "code": "CS163",
            "language": "en",
            "gating_mode": gating_mode,
        },
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Hash Tables", "week": 1, "type": "topic"},
                {"title": "Binary Search Trees", "week": 2, "type": "topic"},
            ]
        },
    ).json()
    node_a = next(n for n in rm["nodes"] if n["title"] == "Hash Tables")
    node_b = next(n for n in rm["nodes"] if n["title"] == "Binary Search Trees")
    edge = client.post(
        f"/api/v1/roadmaps/{rm['id']}/graph/edges",
        headers=headers,
        json={
            "parent": node_a["id"],
            "child": node_b["id"],
            "kind": "strict",
            "reason": "Hash Tables precede balanced trees",
        },
    )
    assert edge.status_code == 201, edge.text
    return course, rm, node_a, node_b


def test_strict_gating_fail_then_pass_unlocks_and_syncs_fsrs(app, client, clock):
    headers = _auth(client, "gate_flow@example.com")
    headers_b = _auth(client, "gate_other@example.com")
    course, rm, node_a, node_b = _setup_two_stage_course(client, headers)

    # Initial state: node_b is strict-locked across workspace, roadmaps, and graph
    ws0 = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    stages0 = {s["node_id"]: s for s in ws0["stages"]}
    assert stages0[node_a["id"]]["status"] == "available"
    assert stages0[node_a["id"]]["gate_locked"] is False
    assert stages0[node_b["id"]]["status"] == "locked"
    assert stages0[node_b["id"]]["gate_locked"] is True

    rm0 = client.get(f"/api/v1/roadmaps/{rm['id']}", headers=headers).json()
    rm_nodes0 = {n["id"]: n for n in rm0["nodes"]}
    assert rm_nodes0[node_b["id"]]["gate_locked"] is True

    gr0 = client.get(f"/api/v1/roadmaps/{rm['id']}/graph", headers=headers).json()
    gr_nodes0 = {n["id"]: n for n in gr0["nodes"]}
    assert gr_nodes0[node_b["id"]]["stage_status"] == "locked"
    assert gr_nodes0[node_b["id"]]["gate_locked"] is True

    # The program map reads the same statuses: nothing done, and a locked stage is never up next
    pm0 = client.get("/api/v1/program-map", headers=headers).json()
    assert next(c for c in pm0["courses"] if c["id"] == course["id"])["progress_pct"] == 0.0
    assert pm0["up_next"]["node_id"] == node_a["id"]

    # Locked node blocks manual progress and submit
    assert (
        client.patch(
            f"/api/v1/roadmap-nodes/{node_b['id']}/progress",
            headers=headers,
            json={"status": "in_progress"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/roadmap-nodes/{node_b['id']}/assessment:submit",
            headers=headers,
            json={"answers": []},
        ).status_code
        == 409
    )

    # Record study open timestamp
    assert (
        client.post(f"/api/v1/roadmap-nodes/{node_a['id']}/open", headers=headers).status_code
        == 204
    )
    with app.state.database.sessions() as db:
        opened_at = db.get(RoadmapNode, node_a["id"]).material_opened_at
        assert opened_at is not None

    # The stage test cites the learner's own slide (ADR 004 Option B)
    upload = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={"file": ("hashing.txt", (
            b"Hash Tables use a compression map to index buckets evenly. "
            b"Separate chaining stores colliding keys inside dynamic linked lists at each bucket. "
            b"Universal hashing picks a hash function uniformly at random to guarantee O(1) expected chain length."
        ), "text/plain")},
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text

    # Fetch stage assessment (anti-cheat check) and seed FSRS item for node_a
    assess = client.get(f"/api/v1/roadmap-nodes/{node_a['id']}/assessment", headers=headers)
    assert assess.status_code == 200
    questions = assess.json()["questions"]
    assert 3 <= len(questions) <= 5

    with app.state.database.sessions() as db:
        q_rows = list(
            db.scalars(
                select(FormativeAssessment)
                .where(FormativeAssessment.node_id == node_a["id"])
                .order_by(FormativeAssessment.question_index)
            )
        )
        # Ensure we have 5 questions or grade using exact answer key to test <80% then >=80%
        src = Source(
            course_id=course["id"],
            file_name="notes.txt",
            page=1,
            text="Hash tables notes",
            kind="material",
        )
        concept = Concept(
            course_id=course["id"],
            slug="hash-tables",
            title="Hash Tables",
        )
        db.add_all([src, concept])
        db.flush()
        node_obj = db.get(RoadmapNode, node_a["id"])
        node_obj.concept_id = concept.id
        db.add(
            Item(
                concept_id=concept.id,
                source_id=src.id,
                type="short",
                prompt="Define load factor",
                answer="n/m",
            )
        )
        db.commit()
        key_map = {row.id: row.correct_index for row in q_rows}
        choices_map = {row.id: len(json.loads(row.choices_json)) for row in q_rows}

    # Self-marking under strict gating does NOT unlock child stage
    self_mark = client.patch(
        f"/api/v1/roadmap-nodes/{node_a['id']}/progress",
        headers=headers,
        json={"status": "self_marked"},
    )
    assert self_mark.status_code == 200
    assert self_mark.json()["status"] == "self_marked"
    ws_sm = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    assert next(s for s in ws_sm["stages"] if s["node_id"] == node_b["id"])["gate_locked"] is True
    pm_sm = client.get("/api/v1/program-map", headers=headers).json()
    assert (pm_sm["up_next"] or {}).get("node_id") != node_b["id"]  # still locked

    # Submit failing answers (e.g. 1/3 = 33.3% < 80%) -> needs_review, basic, still locked
    fail_answers = [
        {
            "question_id": q["id"],
            "selected_index": (
                key_map[q["id"]] if idx == 0 else (key_map[q["id"]] + 1) % choices_map[q["id"]]
            ),
        }
        for idx, q in enumerate(questions)
    ]
    fail_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_a['id']}/assessment:submit",
        headers=headers,
        json={"answers": fail_answers},
    )
    assert fail_resp.status_code == 200, fail_resp.text
    fail_body = fail_resp.json()
    assert fail_body["passed"] is False
    assert fail_body["score_pct"] < 80.0
    assert fail_body["new_status"] == "needs_review"
    assert fail_body["recommended_level"] == "basic"
    assert fail_body["unlocked_next_node_ids"] == []
    assert len(fail_body["weak_topics"]) >= 1
    assert len(fail_body["question_results"]) == len(questions)

    # Submit passing answers (all correct = 100% >= 80%) -> verified_passed + unlocks node_b + FSRS card
    pass_answers = [
        {"question_id": q["id"], "selected_index": key_map[q["id"]]}
        for q in questions
    ]
    pass_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_a['id']}/assessment:submit",
        headers=headers,
        json={"answers": pass_answers},
    )
    assert pass_resp.status_code == 200, pass_resp.text
    pass_body = pass_resp.json()
    assert pass_body["passed"] is True
    assert pass_body["score_pct"] == 100.0
    assert pass_body["best_test_score"] == 100.0
    assert pass_body["new_status"] == "verified_passed"
    assert pass_body["recommended_level"] == "advanced"
    assert pass_body["unlocked_next_node_ids"] == [node_b["id"]]
    pm1 = client.get("/api/v1/program-map", headers=headers).json()
    assert next(c for c in pm1["courses"] if c["id"] == course["id"])["progress_pct"] == 50.0
    assert pm1["up_next"]["node_id"] == node_b["id"]
    assert pass_body["weak_topics"] == []

    # Manual self_marked on verified_passed NEVER downgrades it
    no_downgrade = client.patch(
        f"/api/v1/roadmap-nodes/{node_a['id']}/progress",
        headers=headers,
        json={"status": "self_marked"},
    )
    assert no_downgrade.status_code == 200
    assert no_downgrade.json()["status"] == "verified_passed"

    # Failing a retake (< 80%) on an already verified_passed stage keeps verified_passed,
    # preserves best_test_score, and keeps the child stage unlocked
    retake_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_a['id']}/assessment:submit",
        headers=headers,
        json={"answers": fail_answers},
    )
    assert retake_resp.status_code == 200, retake_resp.text
    retake_body = retake_resp.json()
    assert retake_body["passed"] is False
    assert retake_body["score_pct"] < 80.0
    assert retake_body["best_test_score"] == 100.0
    assert retake_body["new_status"] == "verified_passed"

    # Unified status & mastery reflected in workspace and graph
    ws_after = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    stages_after = {s["node_id"]: s for s in ws_after["stages"]}
    assert stages_after[node_a["id"]]["status"] == "verified_passed"
    assert stages_after[node_a["id"]]["mastery"] >= 0.8
    assert stages_after[node_b["id"]]["gate_locked"] is False
    assert stages_after[node_b["id"]]["status"] == "available"

    gr_after = client.get(f"/api/v1/roadmaps/{rm['id']}/graph", headers=headers).json()
    gr_nodes_after = {n["id"]: n for n in gr_after["nodes"]}
    assert gr_nodes_after[node_a["id"]]["stage_status"] == "verified_passed"
    assert gr_nodes_after[node_b["id"]]["gate_locked"] is False

    # Verify FSRS ReviewCard/ReviewLog & NodeStatusEvent persistence + user isolation
    with app.state.database.sessions() as db:
        assert len(list(db.scalars(select(ReviewCard).where(ReviewCard.node_id == node_a["id"])))) >= 1
        assert len(list(db.scalars(select(ReviewLog).where(ReviewLog.node_id == node_a["id"])))) >= 2
        assert (
            len(list(db.scalars(select(NodeStatusEvent).where(NodeStatusEvent.node_id == node_a["id"]))))
            >= 3
        )

    assert (
        client.patch(
            f"/api/v1/roadmap-nodes/{node_a['id']}/progress",
            headers=headers_b,
            json={"status": "in_progress"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/roadmap-nodes/{node_a['id']}/open",
            headers=headers_b,
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/roadmap-nodes/{node_a['id']}/assessment:submit",
            headers=headers_b,
            json={"answers": pass_answers},
        ).status_code
        == 404
    )


def test_soft_gating_mode_allows_self_marked_unlock(client):
    headers = _auth(client, "soft_gate@example.com")
    course, _, node_a, node_b = _setup_two_stage_course(
        client, headers, gating_mode="soft"
    )
    res = client.patch(
        f"/api/v1/roadmap-nodes/{node_a['id']}/progress",
        headers=headers,
        json={"status": "self_marked"},
    )
    assert res.status_code == 200
    ws = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    stages = {s["node_id"]: s for s in ws["stages"]}
    assert stages[node_b["id"]]["gate_locked"] is False
    assert stages[node_b["id"]]["status"] == "available"


def test_transitive_gate_lock_in_soft_mode_keeps_descendant_locked_when_ancestor_reverts():
    from app.roadmap.gating import compute_gate_locks

    # After transitive reduction of A -> B -> C (A -> C dropped), C must still lock if A is
    # not satisfied even when intermediate B was self_marked.
    locks = compute_gate_locks(
        ["A", "B", "C", "D"],
        [("A", "B"), ("B", "C"), ("C", "D")],
        {"A": "in_progress", "B": "self_marked", "C": "available", "D": "verified_passed"},
        gating_mode="soft",
    )
    assert locks["A"] is False
    assert locks["B"] is True
    assert locks["C"] is True
    assert locks["D"] is False

    unlocked = compute_gate_locks(
        ["A", "B", "C"],
        [("A", "B"), ("B", "C")],
        {"A": "self_marked", "B": "self_marked", "C": "available"},
        gating_mode="soft",
    )
    assert unlocked == {"A": False, "B": False, "C": False}


def test_migration_0030_downgrade_and_upgrade_roundtrip(tmp_path):
    db_path = tmp_path / "m30.db"
    database = Database(f"sqlite:///{db_path.as_posix()}")
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))

    with database.engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
        assert "node_status_events" in inspect(conn).get_table_names()
        rn_cols = {c["name"] for c in inspect(conn).get_columns("roadmap_nodes")}
        assert {"status", "best_test_score", "material_opened_at"} <= rn_cols

        command.downgrade(config, "0029_formative_assessments")
        assert "node_status_events" not in inspect(conn).get_table_names()

        command.upgrade(config, "0030_stage_gating")
        assert "node_status_events" in inspect(conn).get_table_names()
    database.engine.dispose()
