"""AI-drafted outline for a goal no course covers (#588)."""

import json

import pytest

from app.llm import LLMResult, RetryableError
from app.syllabus.ai_draft import GoalNotDraftable, draft_syllabus
from app.syllabus.preview_models import InvalidSyllabusResponse
from assistant.backend.rate_limit import SYLLABUS_PARSE_PER_MINUTE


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
    weeks = [{"topics": ["Opening principles", "x", "Second", "Third", "Fourth"]},
             {"topics": ["opening principles"]},
             *({"topics": [f"Topic {n}"]} for n in range(20))]
    result, model = draft(outline(weeks=weeks))
    assert result["weeks"][0] == {"week": 1, "topics": ["Opening principles", "Second"]}
    assert [w["week"] for w in result["weeks"]] == list(range(1, len(result["weeks"]) + 1))
    assert len(result["weeks"]) <= 12
    assert all(len(w["topics"]) <= 3 for w in result["weeks"])
    assert "<learning_goal>\ngrandmaster chess\n</learning_goal>" in model.calls[0][0]
    assert "plan 8 to 12 weeks" in model.calls[0][1]["system"]


@pytest.mark.parametrize(
    "bad",
    [
        outline(weeks=[{"topics": [f"Topic {n}"]} for n in range(7)]),  # below the 8-week minimum
        {"can_draft": True},
        ["x"],
        outline(can_draft="false"),
        outline(can_draft=0),
        outline(title=123),
        outline(outcomes="Win basic endgames"),
        outline(outcomes=["Valid", 42]),
        outline(weeks="week 1"),
        outline(weeks=["not-a-dict"]),
        outline(weeks=[{"topics": "Opening principles"}]),
        outline(weeks=[{"topics": ["Valid topic", 99]}]),
    ],
)
def test_malformed_llm_json_is_rejected(bad):
    with pytest.raises(InvalidSyllabusResponse):
        draft(bad)


def test_refused_and_age_blocked_goals():
    with pytest.raises(GoalNotDraftable):
        draft(outline(can_draft=False, title="", weeks=[]), goal="asdf qwer")
    for blocked in (
        "How to win at casino betting",
        "gambling strategy",
        "hoc danh bac online",
        "ca do bong da",
        "phim khieu dam",
        "cờ bạc",
        "xxx videos",
        "hentai art",
        "nude drawing",
        "18+ course",
    ):
        model = Model(outline())
        with pytest.raises(GoalNotDraftable):
            draft_syllabus(model, blocked, level="basic", weekly_hours=6, language="vi", k12=True)
        assert model.calls == [], f"{blocked!r} should be blocked before any LLM call"
    for allowed in ("solve 18+20", "grade 18+5"):
        result, model = draft(outline(), goal=allowed, k12=True)
        assert result["title"] == "Chess mastery"
        assert len(model.calls) == 1


@pytest.fixture
def live(monkeypatch, app):
    """The endpoint reads its client through routes_core, like the parser."""
    def use(answer, *, available=True):
        monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: Model(answer))
        monkeypatch.setattr(
            "assistant.backend.routes_core.get_client", lambda: Model(answer), raising=False)
        monkeypatch.setattr(
            "assistant.backend.routes_syllabus.can_invoke_llm", lambda c: available
        )
    return use


def request(client, headers, goal="grandmaster chess"):
    return client.post("/api/v1/syllabus:draft", headers=headers, json={"goal_text": goal})


def confirm_draft(client, headers, body, *, parsed=None):
    syllabus_payload = {
        "parsed": parsed
        if parsed is not None
        else {
            "course": {"title": {"value": body["title"]}},
            "outcomes": [],
            "weeks": body["weeks"],
            "assessments": [],
            "textbooks": [],
        }
    }
    return client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=headers,
        json={
            "title": body["title"],
            "level": body["level"],
            "language": body["language"],
            "syllabus": syllabus_payload,
        },
    )


def _k12_headers(client):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "k12-draft@example.com",
            "password": "Password1",
            "name": "K12 Learner",
            "birth_year": 2010,
            "account_level": "k12",
        },
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "k12-draft@example.com", "password": "Password1"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_draft_returns_outline_without_creating_course_or_source(live, client, headers):
    live(outline())
    res = request(client, headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["title"], body["level"], body["language"]) == ("Chess mastery", "university", "en")
    assert len(body["weeks"]) == 8
    assert client.get("/api/v1/courses", headers=headers).json() == []


def test_confirm_draft_creates_marked_soft_course_and_failed_confirm_leaves_none(
    live, client, headers
):
    live(outline())
    bad = client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=headers,
        json={"title": "   ", "level": "university", "language": "en", "syllabus": {}},
    )
    assert bad.status_code == 422
    assert client.get("/api/v1/courses", headers=headers).json() == []

    body = request(client, headers).json()
    confirmed = confirm_draft(client, headers, body)
    assert confirmed.status_code == 201, confirmed.text
    course = confirmed.json()["course"]
    assert (course["title"], course["origin"], course["gating_mode"]) == (
        "Chess mastery", "ai_draft", "soft")
    base = f"/api/v1/courses/{course['id']}"
    assert client.get(f"{base}/sources", headers=headers).json() == []
    assert client.get(f"{base}/syllabus", headers=headers).status_code == 200


@pytest.mark.parametrize(("answer", "status", "detail"), [
    (outline(can_draft=False), 422, "goal_not_draftable"),
    ({"weeks": []}, 502, "invalid_llm_response"),
    (RetryableError("quota"), 503, "llm_unavailable")])
def test_a_failed_draft_leaves_no_course(live, client, headers, answer, status, detail):
    live(answer)
    res = request(client, headers)
    assert (res.status_code, res.json()["detail"]) == (status, detail)
    assert client.get("/api/v1/courses", headers=headers).json() == []


def test_draft_returns_503_when_llm_unavailable(live, client, headers):
    live(outline(), available=False)
    res = request(client, headers)
    assert (res.status_code, res.json()["detail"]) == (503, "llm_unavailable")
    assert client.get("/api/v1/courses", headers=headers).json() == []


def test_draft_rate_limits_on_syllabus_parse_bucket(live, client, headers):
    live(outline())
    for _ in range(SYLLABUS_PARSE_PER_MINUTE):
        assert request(client, headers).status_code == 200
    limited = request(client, headers)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1


def test_k12_endpoint_blocks_unaccented_harmful_goals_and_allows_math(live, client):
    k12 = _k12_headers(client)
    live(outline())
    for blocked in ("hoc danh bac online", "ca do bong da", "phim khieu dam"):
        res = request(client, k12, goal=blocked)
        assert (res.status_code, res.json()["detail"]) == (422, "goal_not_draftable")
    allowed = request(client, k12, goal="solve 18+20")
    assert allowed.status_code == 200, allowed.text


def test_the_outline_is_never_quoted_and_self_marking_opens_the_next_stage(live, client, headers):
    live(outline())
    body = request(client, headers).json()
    confirmed = confirm_draft(client, headers, body).json()
    course_id, syllabus_id = confirmed["course"]["id"], confirmed["syllabus"]["id"]
    base = f"/api/v1/courses/{course_id}"
    roadmap = client.post(
        f"{base}/roadmap:generate", headers=headers, json={"syllabus_id": syllabus_id})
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
    assert check.status_code == 200 and check.json()["questions"] == []
    assert any(s["gate_locked"] for s in stages)
    marked = client.patch(
        f"/api/v1/roadmap-nodes/{first}/progress", headers=headers, json={"status": "self_marked"})
    assert marked.status_code == 200, marked.text
    after = client.get(f"{base}/workspace", headers=headers).json()["stages"]
    assert sum(s["gate_locked"] for s in after) < sum(s["gate_locked"] for s in stages)


def test_a_stage_check_opens_once_the_learner_adds_material(live, client, headers):
    live(outline(weeks=[{"topics": [topic]} for topic in (
        "Binary search trees", *(f"Topic {n}" for n in range(2, 9)))]))
    confirmed = confirm_draft(client, headers, request(client, headers).json()).json()
    base = f"/api/v1/courses/{confirmed['course']['id']}"
    nodes = client.post(f"{base}/roadmap:generate", headers=headers,
                        json={"syllabus_id": confirmed["syllabus"]["id"]}).json()["nodes"]
    stage = next(n["id"] for n in nodes if n["title"] == "Binary search trees")
    check = f"/api/v1/roadmap-nodes/{stage}/assessment"
    assert client.get(check, headers=headers).json()["questions"] == []

    notes = (
        "A binary search tree stores every smaller key in its left subtree. "
        "An inorder traversal of a binary search tree visits the keys in sorted order. "
        "Searching a balanced binary search tree takes logarithmic time in the number of keys. "
        "Deleting a node with two children replaces it with its inorder successor. "
        "An unbalanced binary search tree degenerates into a linked list with linear search time."
    )
    added = client.post(f"{base}/sources", headers=headers, data={"kind": "material"},
                        files={"file": ("notes.txt", notes.encode(), "text/plain")})
    assert added.status_code == 201, added.text
    questions = client.get(check, headers=headers).json()["questions"]
    assert questions and all(q["source_ref"].startswith("notes.txt") for q in questions)
    course = client.get("/api/v1/courses", headers=headers).json()[0]
    assert course["origin"] == "ai_draft"  # material does not verify the outline


def test_real_syllabus_confirmation_flips_ai_draft_to_strict_import(live, client, headers):
    live(outline())
    body = request(client, headers).json()
    course = confirm_draft(client, headers, body).json()["course"]["id"]
    base = f"/api/v1/courses/{course}"

    for kind in ("material", "syllabus"):
        res = client.post(
            f"{base}/sources", headers=headers, data={"kind": kind},
            files={"file": (f"{kind}.txt", b"Week 1: Openings\nWeek 2: Endgames", "text/plain")})
        assert res.status_code == 201, res.text
        listed = client.get("/api/v1/courses", headers=headers).json()[0]
        assert (listed["origin"], listed["gating_mode"]) == ("ai_draft", "soft")

    # Re-saving the AI draft (no uploaded file_name) keeps ai_draft/soft even with raw uploads.
    edit_res = client.put(
        f"{base}/syllabus",
        headers=headers,
        json={"parsed": {"file_name": "", "weeks": body["weeks"], "outcomes": []}},
    )
    assert edit_res.status_code == 200, edit_res.text
    listed = client.get("/api/v1/courses", headers=headers).json()[0]
    assert (listed["origin"], listed["gating_mode"]) == ("ai_draft", "soft")

    # Confirming a parsed syllabus backed by the uploaded syllabus file flips origin and gating_mode.
    real_res = client.post(
        f"{base}/syllabus",
        headers=headers,
        json={
            "parsed": {
                "file_name": "syllabus.txt",
                "weeks": [{"week": 1, "topics": ["Openings"]}],
                "outcomes": [],
            }
        },
    )
    assert real_res.status_code == 201, real_res.text
    listed = client.get("/api/v1/courses", headers=headers).json()[0]
    assert (listed["origin"], listed["gating_mode"]) == ("syllabus_import", "strict")


def test_k12_cannot_bypass_safety_via_direct_confirm(client):
    k12_headers = _k12_headers(client)

    bad_title = client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=k12_headers,
        json={
            "title": "Hoc danh bac online",
            "level": "university",
            "language": "vi",
            "syllabus": {"parsed": {"weeks": [{"week": 1, "topics": ["Basics"]}], "outcomes": []}},
        },
    )
    assert bad_title.status_code == 422
    assert bad_title.json()["detail"] == "goal_not_draftable"

    bad_topic = client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=k12_headers,
        json={
            "title": "Drawing club",
            "level": "k12",
            "language": "en",
            "syllabus": {"parsed": {"weeks": [{"week": 1, "topics": ["hentai art"]}], "outcomes": []}},
        },
    )
    assert bad_topic.status_code == 422
    assert bad_topic.json()["detail"] == "goal_not_draftable"
    assert client.get("/api/v1/courses", headers=k12_headers).json() == []

    # Even if a K-12 user passes level="university", the created course stays level="k12".
    ok = client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=k12_headers,
        json={
            "title": "Math practice",
            "level": "university",
            "language": "en",
            "syllabus": {"parsed": {"weeks": [{"week": 1, "topics": ["Solve 18+20"]}], "outcomes": []}},
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["course"]["level"] == "k12"


def test_k12_draft_rejects_blocked_llm_output_for_innocent_goal():
    for bad in (
        outline(title="Casino mastery"),
        outline(outcomes=["Learn ca do bong da"]),
        outline(weeks=[{"topics": ["Opening principles", "hentai art"]}, *({"topics": [f"Topic {n}"]} for n in range(2, 9))]),
    ):
        with pytest.raises(GoalNotDraftable):
            draft(bad, goal="study skills", k12=True)


def test_draft_strips_nul_characters_from_llm_output():
    result, _ = draft(
        outline(
            title="Chess\x00 mastery",
            outcomes=["Win\x00 endgames"],
            weeks=[{"topics": ["Opening\x00 principles"]}, *({"topics": [f"Topic {n}"]} for n in range(2, 9))],
        )
    )
    assert "\x00" not in json.dumps(result)
    assert result["title"] == "Chess mastery"
    assert result["outcomes"] == ["Win endgames"]
    assert result["weeks"][0]["topics"] == ["Opening principles"]


def test_k12_locally_blocked_goal_does_not_consume_rate_limit_quota(live, client):
    k12 = _k12_headers(client)
    live(outline())
    for _ in range(SYLLABUS_PARSE_PER_MINUTE + 2):
        res = request(client, k12, goal="hoc danh bac online")
        assert (res.status_code, res.json()["detail"]) == (422, "goal_not_draftable")
    allowed = request(client, k12, goal="solve 18+20")
    assert allowed.status_code == 200, allowed.text


@pytest.mark.parametrize(
    "syllabus_payload",
    [
        {"parsed": {"outcomes": "hoc danh bac online", "weeks": "not-a-list"}},
        {"parsed": {"weeks": "not-a-list", "course": {"title": {"value": "casino betting"}}}},
        {"learning_outcomes": [{"code": "CLO1", "description": "hentai art"}]},
        {"raw_text": "Learn ca do bong da"},
        {"assessments": [{"name": "gambling quiz"}]},
        {"textbooks": [{"title": "xxx videos guide"}]},
    ],
)
def test_k12_confirm_recursively_scans_payload_without_500(client, syllabus_payload):
    k12 = _k12_headers(client)
    res = client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=k12,
        json={
            "title": "Safe title",
            "level": "k12",
            "language": "vi",
            "syllabus": syllabus_payload,
        },
    )
    assert (res.status_code, res.json()["detail"]) == (422, "goal_not_draftable")
    assert client.get("/api/v1/courses", headers=k12).json() == []


def test_k12_confirm_handles_innocent_non_list_parsed_weeks(client):
    k12 = _k12_headers(client)
    res = client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=k12,
        json={
            "title": "Math practice",
            "level": "k12",
            "language": "en",
            "syllabus": {"parsed": {"outcomes": "Solve equations", "weeks": "not-a-list"}},
        },
    )
    assert res.status_code == 201, res.text


def test_nul_character_rejected_in_draft_and_confirm_schemas(live, client, headers):
    live(outline())
    bad_draft = request(client, headers, goal="chess\x00mastery")
    assert bad_draft.status_code == 422

    bad_confirm = client.post(
        "/api/v1/syllabus:draft/confirm",
        headers=headers,
        json={
            "title": "Chess\x00mastery",
            "level": "university",
            "language": "en",
            "syllabus": {},
        },
    )
    assert bad_confirm.status_code == 422
    assert client.get("/api/v1/courses", headers=headers).json() == []
