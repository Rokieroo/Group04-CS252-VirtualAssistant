"""AI-suggested sources and ungraded AI practice (#600)."""

import json

import pytest
from sqlalchemy import event, select
from test_lecturer_qa_backend import _goal_first_stage

from app.llm import LLMResult
from app.search.ai import AISearch
from assistant.backend import formative_repository
from assistant.backend.models import FormativeAssessment, RoadmapNode
from assistant.backend.resources import default_search


class Model:
    def __init__(self, pages):
        self.pages, self.prompts = pages, []

    def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        if isinstance(self.pages, Exception):
            raise self.pages
        return LLMResult(json.dumps({"pages": self.pages}), 1, 1, 0.0)


def page(url, title="T", language="en"):
    return {"url": url, "title": title, "language": language}


def test_only_deep_https_pages_become_candidates_and_the_model_is_asked_once():
    model = Model([
        page("https://en.wikipedia.org/wiki/Hash_table", "Hash table"),
        page("https://example.org/"), page("http://example.org/a"), page("javascript:alert(1)"),
        page("https://example.org/b", ""), "junk"])
    search = AISearch(lambda: model)
    found = search.search("Hash tables Data Structures")
    assert [(c.url, c.provider) for c in found] == [
        ("https://en.wikipedia.org/wiki/Hash_table", "ai")]
    assert search.search("Hash tables lecture notes") == []
    assert len(model.prompts) == 1


def test_a_failed_model_call_never_breaks_search():
    search = AISearch(lambda: Model(RuntimeError("quota")))
    assert search.search("Hash tables") == []
    assert search.last_error == "RuntimeError"


def test_the_production_search_asks_the_model_too():
    assert "ai" in [p.name for p in default_search(None, {}).providers]


def test_practice_is_cited_stored_nowhere_and_never_repeats_the_stage_check(
    client, app, headers, monkeypatch
):
    node = _goal_first_stage(client, headers)["up_next"]["node_id"]
    seen = {}

    def fake(title, passages, *, avoid_prompts, **kwargs):
        seen["avoid"] = list(avoid_prompts)
        p = passages[0]
        def q(prompt):
            return formative_repository.FormativeQuestion(
                prompt=prompt, choices=["a", "b", "c", "d"], correct_index=2,
                origin="ai_formative", source_ref=p.source_ref, source_page=1, quote=title,
                explanation="because", source_id=p.source_id)
        return type("R", (), {
            "questions": [q("New one?"), q("On the  check?")], "provider": "llm",
            "fallback_reason": None})

    monkeypatch.setattr(formative_repository, "generate_formative_questions", fake)
    with app.state.database.sessions() as db:
        user = db.scalar(select(formative_repository.User.id))
        db.add(FormativeAssessment(
            node_id=node, user_id=user, prompt="On the check?", choices_json="[]",
            correct_index=0, source_ref="x", source_page=1, quote="x"))
        db.commit()
    res = client.post(f"/api/v1/roadmap-nodes/{node}/practice:generate", headers=headers,
                      json={"avoid": ["Old one?"]})
    assert res.status_code == 200, res.text
    (question,) = res.json()["questions"]
    assert question["prompt"] == "New one?" and question["source_id"] and question["quote"]
    assert question["choices"][question["correct_index"]] == "c"
    assert question["origin"] == "ai_formative"
    assert set(seen["avoid"]) == {"On the check?", "Old one?"}
    with app.state.database.sessions() as db:
        assert len(db.scalars(select(FormativeAssessment)).all()) == 1
        assert db.get(RoadmapNode, node).best_test_score is None


def test_practice_belongs_to_the_owner(client, headers):
    node = _goal_first_stage(client, headers)["up_next"]["node_id"]
    other = client.post("/api/v1/auth/register", json={
        "email": "other@example.com", "password": "Password123", "name": "O", "birth_year": 2000})
    res = client.post(
        f"/api/v1/roadmap-nodes/{node}/practice:generate", json={},
        headers={"Authorization": f"Bearer {other.json()['access_token']}"})
    assert res.status_code == 404


def test_a_learners_job_runs_before_queued_upkeep(app, account, clock):
    from datetime import timedelta

    from assistant.backend.jobs import _claim, enqueue

    with app.state.database.sessions() as db:
        now = app.state.now()
        for n in range(6):
            enqueue(db, "ingest_catalog", {"n": n}, now=now - timedelta(hours=1), dedupe_key=f"i{n}")
        mine = enqueue(db, "search_resources", {"node_id": "x"}, now=now,
                       user_id=account["user"]["id"], dedupe_key="s")
        db.flush()
        assert _claim(db, now) == mine.id


def test_a_search_holds_no_write_while_it_waits_for_the_web(client, app, headers, monkeypatch):
    from assistant.backend import resources
    from assistant.backend.models import Roadmap

    node = _goal_first_stage(client, headers)["up_next"]["node_id"]
    open_writes = []

    def slow(target, learner, course, service):
        open_writes.append(bool(session.new or session.dirty or session.in_transaction_write))
        raise RuntimeError("stop here")

    with app.state.database.sessions() as session:
        session.in_transaction_write = False

        @event.listens_for(session, "after_flush")
        def wrote(*_):
            session.in_transaction_write = True

        @event.listens_for(session, "after_commit")
        def released(*_):
            session.in_transaction_write = False

        monkeypatch.setattr(resources, "_search", slow)
        monkeypatch.setattr(resources, "needs_external", lambda sources: True)
        session.get(Roadmap, session.get(RoadmapNode, node).roadmap_id).title = "touched"
        session.flush()
        with pytest.raises(RuntimeError, match="stop here"):
            resources.search_resources(session, {"node_id": node}, app.state.now())
    assert open_writes == [False]
