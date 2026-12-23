"""Formative refresh holds no write lock while generating and replaces only the set it
read (#392, PR #361 review)."""

from __future__ import annotations

import json
import threading

from conftest import register
from sqlalchemy import select

from app.formative import SourcePassage, generate_formative_questions
from app.llm import FakeLLM
from assistant.backend import formative_repository
from assistant.backend.catalog_models import NodeMaterial
from assistant.backend.models import (
    FormativeAssessment,
    Roadmap,
    RoadmapNode,
    Source,
    utcnow,
)

_GRAPH_TEXT = (
    "Graph Traversal uses breadth-first search with a queue for shortest paths. "
    "Depth-first search explores vertices recursively using a discovery stack. "
    "Topological ordering sequences directed acyclic graphs in linear time."
)
_NOTES_TEXT = (
    "Graph Traversal visits reachable vertices systematically across edges. "
    "Adjacency lists store outgoing neighbors efficiently for sparse graphs. "
    "Connected components partition undirected graphs into maximal subgraphs."
)


def _stage(app, client, email):
    token = register(client, email=email)["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses", headers=headers,
        json={"title": "Algorithms", "code": "CS200", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate", headers=headers,
        json={"nodes": [{"title": "Graph Traversal", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    with app.state.database.sessions() as db:
        db.add(Source(id=f"{email}-syl", course_id=course["id"], kind="syllabus",
                      file_name="syllabus.pdf", page=1, text=_GRAPH_TEXT))
        db.commit()
    return headers, course["id"], node_id


def _patch_generator(monkeypatch, during):
    """Run ``during(call_number)`` inside generation, then generate for real."""
    calls = []

    def generate(*args, **kwargs):
        calls.append(1)
        during(len(calls))
        return generate_formative_questions(*args, **kwargs)

    monkeypatch.setattr(formative_repository, "generate_formative_questions", generate)
    return calls


def test_llm_questions_are_ai_formative_whatever_origin_they_claim():
    passages = [SourcePassage(source_ref="Slides · p.1", source_page=1, text=_GRAPH_TEXT)]
    items = [
        {
            "prompt": f"Which structure does graph traversal item {i} rely on?",
            "choices": ["A queue", "A heap", "A trie"],
            "choice_explanations": ["It visits level by level.", "A heap sorts.", "A trie stores words."],
            "correct_index": 0,
            "source_ref": "Slides · p.1",
            "source_page": 1,
            "origin": "catalog",
            "quote": "breadth-first search with a queue for shortest paths",
        }
        for i in range(3)
    ]
    res = generate_formative_questions(
        "Graph Traversal", passages, llm=FakeLLM({"Topic:": json.dumps({"questions": items})}),
        count=3,
    )
    assert len(res.questions) == 3
    assert {q.origin for q in res.questions} == {"ai_formative"}


def test_generation_runs_outside_any_transaction(app, client, monkeypatch):
    headers, _, node_id = _stage(app, client, "no-lock@example.com")
    sessions = []
    real_passages = formative_repository._node_passages

    def passages(db, *args):
        sessions.append(db)
        return real_passages(db, *args)

    monkeypatch.setattr(formative_repository, "_node_passages", passages)
    in_tx = []
    _patch_generator(monkeypatch, lambda _n: in_tx.append(sessions[-1].in_transaction()))
    res = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert res.status_code == 200, res.text
    assert in_tx == [False]


def test_refresh_serves_a_set_stored_concurrently_instead_of_deleting_it(app, client, monkeypatch):
    headers, course_id, node_id = _stage(app, client, "race@example.com")
    first = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers).json()
    with app.state.database.sessions() as db:  # make the stored set stale
        db.delete(db.get(Source, "race@example.com-syl"))
        db.add(Source(id="race-notes", course_id=course_id, kind="material",
                      file_name="notes.pdf", page=2, text=_NOTES_TEXT))
        db.commit()

    concurrent_ids: list[str] = []

    def other_request_refreshes(call):
        if call != 1:
            return
        # Another worker replaces the stale set while this request generates.
        with app.state.database.sessions() as db:
            db.execute(
                FormativeAssessment.__table__.delete().where(
                    FormativeAssessment.node_id == node_id
                )
            )
            user_id = db.get(Roadmap, db.get(RoadmapNode, node_id).roadmap_id).user_id
            for idx in range(3):
                row = FormativeAssessment(
                    node_id=node_id, user_id=user_id, question_index=idx,
                    prompt=f"Concurrent question {idx} about graph traversal?",
                    choices_json=json.dumps(["Edges", "Heaps", "Tries"]), correct_index=0,
                    origin="ai_formative", source_ref="notes.pdf · p.2",
                    source_id="race-notes", source_page=2,
                    quote="visits reachable vertices systematically across edges",
                    explanation="", provider="offline",
                )
                db.add(row)
                db.flush()
                concurrent_ids.append(row.id)
            db.commit()

    _patch_generator(monkeypatch, other_request_refreshes)
    res = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert res.status_code == 200, res.text
    assert [q["id"] for q in res.json()["questions"]] == concurrent_ids
    assert concurrent_ids != [q["id"] for q in first["questions"]]
    with app.state.database.sessions() as db:
        stored = db.scalars(
            select(FormativeAssessment.id).where(FormativeAssessment.node_id == node_id)
        ).all()
    assert sorted(stored) == sorted(concurrent_ids)


def test_source_rejected_mid_generation_selects_sources_again(app, client, monkeypatch):
    headers, course_id, node_id = _stage(app, client, "reject@example.com")
    with app.state.database.sessions() as db:
        db.add(Source(id="reject-notes-1", course_id=course_id, kind="material",
                      file_name="notes_a.pdf", page=1, text=_GRAPH_TEXT))
        db.add(Source(id="reject-notes-2", course_id=course_id, kind="material",
                      file_name="notes_b.pdf", page=2, text=_NOTES_TEXT))
        db.commit()

    def reject_first_material(call):
        if call == 1:
            with app.state.database.sessions() as db:
                db.add(NodeMaterial(node_id=node_id, source_id="reject-notes-1",
                                    confidence=0.0, method="manual"))
                db.commit()

    calls = _patch_generator(monkeypatch, reject_first_material)
    res = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert res.status_code == 200, res.text
    assert len(calls) == 2
    questions = res.json()["questions"]
    assert questions and all(q["source_id"] == "reject-notes-2" for q in questions)


def test_stage_archived_mid_generation_stores_nothing(app, client, monkeypatch):
    headers, _, node_id = _stage(app, client, "archived@example.com")

    def archive(_call):
        with app.state.database.sessions() as db:
            db.get(RoadmapNode, node_id).archived_at = utcnow()
            db.commit()

    _patch_generator(monkeypatch, archive)
    res = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert res.status_code == 404
    with app.state.database.sessions() as db:
        assert not db.scalars(
            select(FormativeAssessment).where(FormativeAssessment.node_id == node_id)
        ).all()


def test_concurrent_first_fetches_generate_once(app, client, monkeypatch):
    headers, _, node_id = _stage(app, client, "single-flight@example.com")
    entered, release = threading.Event(), threading.Event()

    def block_first(call):
        if call == 1:
            entered.set()
            release.wait(5)

    calls = _patch_generator(monkeypatch, block_first)
    real_lock = formative_repository._generation_lock
    lock_calls, queued = [], threading.Event()

    def lock(*args):
        lock_calls.append(1)
        if len(lock_calls) == 2:
            queued.set()
        return real_lock(*args)

    monkeypatch.setattr(formative_repository, "_generation_lock", lock)
    results = {}

    def fetch(name):
        results[name] = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)

    first = threading.Thread(target=fetch, args=("a",))
    first.start()
    assert entered.wait(5)
    second = threading.Thread(target=fetch, args=("b",))
    second.start()
    # b must read before a stores: on the shared in-memory SQLite connection a read during
    # a's commit could see a partial set, so wait until b queues on the lock, not a fixed time.
    assert queued.wait(5)
    release.set()
    first.join(5)
    second.join(5)
    assert results["a"].status_code == results["b"].status_code == 200
    assert len(calls) == 1
    ids = [[q["id"] for q in results[k].json()["questions"]] for k in ("a", "b")]
    assert ids[0] == ids[1]


def test_waiting_for_the_generation_lock_holds_no_connection(app, client, monkeypatch):
    headers, _, node_id = _stage(app, client, "lock-wait@example.com")
    sessions = []
    real_stored = formative_repository._stored_questions

    def stored(db, *args):
        sessions.append(db)
        return real_stored(db, *args)

    monkeypatch.setattr(formative_repository, "_stored_questions", stored)
    real_lock = formative_repository._generation_lock
    in_tx = []

    def lock(*args):
        in_tx.append(sessions[-1].in_transaction())
        return real_lock(*args)

    monkeypatch.setattr(formative_repository, "_generation_lock", lock)
    res = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert res.status_code == 200, res.text
    assert in_tx == [False]
