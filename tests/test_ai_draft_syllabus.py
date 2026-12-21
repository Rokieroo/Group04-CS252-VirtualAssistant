"""AI-drafted outline for a goal no course covers (#588)."""

import json

import pytest

from app.llm import LLMResult, RetryableError
from app.syllabus.ai_draft import GoalNotDraftable, draft_syllabus
from app.syllabus.preview_models import InvalidSyllabusResponse


def outline(**changes):
    return {
        "can_draft": True,
        "title": "Chess mastery",
        "outcomes": ["Win basic endgames"],
        "weeks": [{"topics": [f"Topic {n} a", f"Topic {n} b"]} for n in range(1, 9)],
        **changes,
    }


class Model:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def complete(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        if isinstance(self.answer, Exception):
            raise self.answer
        return LLMResult(json.dumps(self.answer), 1, 1, 0.0)


def draft(answer, goal="grandmaster chess", **changes):
    model = Model(answer)
    args = {"level": "basic", "weekly_hours": 6, "language": "en", "k12": False, **changes}
    return draft_syllabus(model, goal, **args), model


def test_weeks_are_renumbered_and_repeated_or_empty_topics_dropped():
    weeks = [{"topics": ["Opening principles", "x"]}, {"topics": ["opening principles"]},
             *({"topics": [f"Topic {n}"]} for n in range(20))]
    result, model = draft(outline(weeks=weeks))
    assert result["weeks"][0] == {"week": 1, "topics": ["Opening principles"]}
    assert [w["week"] for w in result["weeks"]] == list(range(1, len(result["weeks"]) + 1))
    assert len(result["weeks"]) <= 12
    assert "<learning_goal>\ngrandmaster chess\n</learning_goal>" in model.calls[0][0]


def test_refused_unusable_and_age_blocked_goals():
    with pytest.raises(GoalNotDraftable):
        draft(outline(can_draft=False, title="", weeks=[]), goal="asdf qwer")
    for bad in (outline(weeks=[{"topics": ["Only one"]}]), {"can_draft": True}, ["x"]):
        with pytest.raises(InvalidSyllabusResponse):
            draft(bad)
    model = Model(outline())
    with pytest.raises(GoalNotDraftable):
        draft_syllabus(model, "How to win at casino betting", level="basic", weekly_hours=6,
                       language="en", k12=True)
    assert model.calls == []  # blocked before any call for a K-12 learner


@pytest.fixture
def live(monkeypatch, app):
    """The endpoint reads its client through routes_core, like the parser."""
    def use(answer):
        monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: Model(answer))
        monkeypatch.setattr(
            "assistant.backend.routes_core.get_client", lambda: Model(answer), raising=False)
        monkeypatch.setattr("assistant.backend.routes_syllabus.can_invoke_llm", lambda c: True)
    return use


def request(client, headers, goal="grandmaster chess"):
    return client.post("/api/v1/syllabus:draft", headers=headers, json={"goal_text": goal})


def test_draft_creates_a_marked_soft_course_but_no_syllabus_or_source(live, client, headers):
    live(outline())
    res = request(client, headers)
    assert res.status_code == 201, res.text
    body = res.json()
    course = body["course"]
    assert (course["title"], course["origin"], course["gating_mode"]) == (
        "Chess mastery", "ai_draft", "soft")
    assert len(body["weeks"]) == 8
    base = f"/api/v1/courses/{course['id']}"
    assert client.get(f"{base}/sources", headers=headers).json() == []
    assert client.get(f"{base}/syllabus", headers=headers).status_code == 404


@pytest.mark.parametrize(("answer", "status", "detail"), [
    (outline(can_draft=False), 422, "goal_not_draftable"),
    ({"weeks": []}, 502, "invalid_llm_response"),
    (RetryableError("quota"), 503, "llm_unavailable")])
def test_a_failed_draft_leaves_no_course(live, client, headers, answer, status, detail):
    live(answer)
    res = request(client, headers)
    assert (res.status_code, res.json()["detail"]) == (status, detail)
    assert client.get("/api/v1/courses", headers=headers).json() == []


def test_the_outline_is_never_quoted_and_self_marking_opens_the_next_stage(live, client, headers):
    live(outline())
    body = request(client, headers).json()
    base = f"/api/v1/courses/{body['course']['id']}"
    parsed = {
        "course": {"title": {"value": body["course"]["title"]}},
        "outcomes": [], "weeks": body["weeks"], "assessments": [], "textbooks": [],
    }
    saved = client.post(f"{base}/syllabus", headers=headers, json={"parsed": parsed})
    assert saved.status_code in (200, 201), saved.text
    roadmap = client.post(
        f"{base}/roadmap:generate", headers=headers, json={"syllabus_id": saved.json()["id"]})
    assert roadmap.status_code == 201, roadmap.text
    assert client.get("/api/v1/program-map", headers=headers).json()["courses"][0]["origin"] == (
        "ai_draft")
    stages = client.get(f"{base}/workspace", headers=headers).json()["stages"]
    first, second = stages[0]["node_id"], stages[1]["node_id"]
    edge = client.post(
        f"/api/v1/roadmaps/{roadmap.json()['id']}/graph/edges", headers=headers,
        json={"parent_id": first, "child_id": second, "kind": "strict"})
    assert edge.status_code == 201, edge.text
    stages = client.get(f"{base}/workspace", headers=headers).json()["stages"]
    check = client.get(f"/api/v1/roadmap-nodes/{first}/assessment", headers=headers)
    assert check.status_code != 200 or check.json()["questions"] == []
    assert any(s["gate_locked"] for s in stages)
    marked = client.patch(
        f"/api/v1/roadmap-nodes/{first}/progress", headers=headers, json={"status": "self_marked"})
    assert marked.status_code == 200, marked.text
    after = client.get(f"{base}/workspace", headers=headers).json()["stages"]
    assert sum(s["gate_locked"] for s in after) < sum(s["gate_locked"] for s in stages)


def test_uploading_a_real_syllabus_removes_the_ai_label(live, client, headers):
    live(outline())
    course = request(client, headers).json()["course"]["id"]
    for kind, origin in (("material", "ai_draft"), ("syllabus", "syllabus_import")):
        res = client.post(
            f"/api/v1/courses/{course}/sources", headers=headers, data={"kind": kind},
            files={"file": (f"{kind}.txt", b"Week 1: Openings\nWeek 2: Endgames", "text/plain")})
        assert res.status_code == 201, res.text
        assert client.get("/api/v1/courses", headers=headers).json()[0]["origin"] == origin
