"""Regression tests for rate limits and LLM usage tracking on the 5 routes (#625)."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from test_rate_limits import (
    _CountingFakeLLM,
    _create_course,
    _event_count,
    _register,
    _tiny_pdf,
)

from app.llm import LLMClient, LLMResult, get_client, get_vision_client
from app.llm.usage import record_usage
from assistant.backend import llm_usage, rate_limit
from assistant.backend.config import Settings
from assistant.backend.jobs import run_once
from assistant.backend.main import create_app
from assistant.backend.models import (
    Base,
    FormativeAssessment,
    LLMUsage,
    RateLimitEvent,
    Source,
    User,
)


def test_llm_usage_features_include_new_routes():
    assert "concepts_propose" in llm_usage.FEATURES
    assert "diagnostic_start" in llm_usage.FEATURES
    assert "ask" in llm_usage.FEATURES
    assert "roadmap_generate" in llm_usage.FEATURES
    assert "exercise_gen" in llm_usage.FEATURES


def test_all_five_route_buckets_enforce_limits(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'five.db').as_posix()}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    buckets = (
        ("concepts_propose", rate_limit.CONCEPTS_PROPOSE_PER_MINUTE, rate_limit.CONCEPTS_PROPOSE_PER_DAY),
        ("roadmap_generate", rate_limit.ROADMAP_GENERATE_PER_MINUTE, rate_limit.ROADMAP_GENERATE_PER_DAY),
        ("diagnostic_start", rate_limit.DIAGNOSTIC_START_PER_MINUTE, rate_limit.DIAGNOSTIC_START_PER_DAY),
        ("ask", rate_limit.ASK_PER_MINUTE, rate_limit.ASK_PER_DAY),
        ("assessment_gen", rate_limit.ASSESSMENT_GEN_PER_MINUTE, rate_limit.ASSESSMENT_GEN_PER_DAY),
    )
    try:
        with Session(engine) as db:
            db.add(
                User(
                    id="u-five",
                    email="five@example.com",
                    password_hash="x",
                    name="Five",
                    birth_year=2000,
                    account_level="university",
                )
            )
            db.commit()
            for bucket, per_min, per_day in buckets:
                for _ in range(per_min):
                    rate_limit.enforce_rate_limit(
                        db,
                        "u-five",
                        bucket,
                        per_minute=per_min,
                        per_day=per_day,
                        detail=f"{bucket} limit",
                        now=now,
                    )
                with pytest.raises(HTTPException) as exc:
                    rate_limit.enforce_rate_limit(
                        db,
                        "u-five",
                        bucket,
                        per_minute=per_min,
                        per_day=per_day,
                        detail=f"{bucket} limit",
                        now=now,
                    )
                assert exc.value.status_code == 429
                assert "Retry-After" in exc.value.headers
            total = len(list(db.scalars(select(RateLimitEvent))))
            assert total == sum(per_min for _, per_min, _ in buckets)
    finally:
        engine.dispose()


# --- The routes themselves, through HTTP ------------------------------------------

GEN_BODY = {"nodes": [{"title": "Arrays", "week": 1}, {"title": "Lists", "week": 2}]}
PAGE = (
    "Binary search trees keep every smaller key in the left subtree. "
    "A balanced tree finds a key in logarithmic time. "
    "Rotations restore the balance of a tree after an insertion. "
    "An inorder traversal visits the keys in ascending order."
)
CONCEPTS = json.dumps(
    {
        "concepts": [
            {
                "slug": "bst",
                "title": "Binary search tree",
                "summary": "An ordered tree.",
                "bloom_level": "understand",
                "source_pages": [1],
            }
        ]
    }
)


def _add_page(app, course_id):
    with app.state.database.sessions() as db:
        db.add(
            Source(course_id=course_id, file_name="notes.pdf", page=1, text=PAGE, kind="material")
        )
        db.commit()


def _usage(app, feature):
    with app.state.database.sessions() as db:
        return list(db.scalars(select(LLMUsage.calls).where(LLMUsage.feature == feature)))


def _use(app, monkeypatch, llm):
    """``llm`` for every route, whether it takes the client by dependency or by import."""
    app.dependency_overrides[get_client] = lambda: llm
    for module in ("routes_placement", "routes_learning", "routes_core", "material_repository"):
        monkeypatch.setattr(f"assistant.backend.{module}.get_client", lambda: llm)
    monkeypatch.setattr("app.qa.answer.get_client", lambda: llm)


def _assert_limited(app, user_id, bucket, llm, send, limit):
    for _ in range(limit):
        assert send().status_code != 429
    before = llm.call_count
    blocked = send()
    assert blocked.status_code == 429, blocked.text
    assert int(blocked.headers["Retry-After"]) >= 1
    assert llm.call_count == before
    assert _event_count(app, user_id, bucket) == limit


def test_concepts_propose_is_limited_and_meters_its_worker_threads(app, client, monkeypatch):
    llm = _CountingFakeLLM(CONCEPTS)
    _use(app, monkeypatch, llm)
    headers, user_id = _register(client, "concepts@example.com")
    course = _create_course(client, headers)
    url = f"/api/v1/courses/{course}/concepts:propose"
    assert client.post(url, headers=headers).status_code == 404  # no file: nothing to charge
    assert _event_count(app, user_id, "concepts_propose") == 0
    _add_page(app, course)
    limit = rate_limit.CONCEPTS_PROPOSE_PER_MINUTE
    _assert_limited(
        app, user_id, "concepts_propose", llm, lambda: client.post(url, headers=headers), limit
    )
    assert _usage(app, "concepts_propose") == [1] * limit


def test_ask_is_limited(app, client, monkeypatch):
    llm = _CountingFakeLLM("{}")
    _use(app, monkeypatch, llm)
    headers, user_id = _register(client, "ask@example.com")
    course = _create_course(client, headers)
    _add_page(app, course)
    made = client.post(f"/api/v1/courses/{course}/roadmap:generate", headers=headers, json=GEN_BODY)
    url = f"/api/v1/roadmap-nodes/{made.json()['nodes'][0]['id']}/ask"
    question = {"question": "What does a balanced tree find?"}
    limit = rate_limit.ASK_PER_MINUTE
    _assert_limited(
        app, user_id, "ask", llm, lambda: client.post(url, headers=headers, json=question), limit
    )
    assert _usage(app, "ask") == [1] * limit


def test_diagnostic_start_is_limited_and_meters_a_goal_it_refuses(app, client, monkeypatch):
    llm = _CountingFakeLLM('{"in_scope": false, "course_ids": []}')
    _use(app, monkeypatch, llm)
    headers, user_id = _register(client, "diag@example.com")
    url = "/api/v1/onboarding/diagnostic:start"
    body = {"goal_text": "Cook a good bowl of pho", "self_level": "basic", "track": "it_cs"}
    limit = rate_limit.DIAGNOSTIC_START_PER_MINUTE

    def send():
        response = client.post(url, headers=headers, json=body)
        assert response.status_code in (422, 429)
        return response

    _assert_limited(app, user_id, "diagnostic_start", llm, send, limit)
    # The model answered each time, so a refused goal was billed too.
    assert _usage(app, "diagnostic_start") == [1] * limit


def test_roadmap_generate_is_limited_but_a_replay_is_free(app, client, monkeypatch):
    llm = _CountingFakeLLM('{"edges": []}')
    _use(app, monkeypatch, llm)
    headers, user_id = _register(client, "generate@example.com")
    url = f"/api/v1/courses/{_create_course(client, headers)}/roadmap:generate"
    keyed = {**headers, "Idempotency-Key": "k1"}
    limit = rate_limit.ROADMAP_GENERATE_PER_MINUTE
    assert client.post(url, headers=keyed, json=GEN_BODY).status_code == 201
    for _ in range(limit - 1):
        assert client.post(url, headers=headers, json=GEN_BODY).status_code == 201
    for extra in ({}, {"Idempotency-Key": "k2"}):
        blocked = client.post(url, headers={**headers, **extra}, json=GEN_BODY)
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
    assert client.post(url, headers=keyed, json=GEN_BODY).status_code == 200
    assert _event_count(app, user_id, "roadmap_generate") == limit


def test_concurrent_roadmap_retries_with_one_key_are_charged_once(tmp_path):
    class SlowLLM(_CountingFakeLLM):
        def complete(self, *args, **kwargs):
            time.sleep(0.3)  # the other requests arrive while the first one generates
            return super().complete(*args, **kwargs)

    app = create_app(Settings(database_url="sqlite:///" + (tmp_path / "keyed.db").as_posix()))
    app.dependency_overrides[get_client] = lambda: SlowLLM('{"edges": []}')
    with TestClient(app) as client:
        headers, user_id = _register(client, "keyed@example.com")
        url = f"/api/v1/courses/{_create_course(client, headers)}/roadmap:generate"
        keyed = {**headers, "Idempotency-Key": "double-tap"}
        with ThreadPoolExecutor(max_workers=4) as pool:
            codes = pool.map(
                lambda _: client.post(url, headers=keyed, json=GEN_BODY).status_code, range(4)
            )
        assert sorted(codes) == [200, 200, 200, 201]
        assert _event_count(app, user_id, "roadmap_generate") == 1


def test_assessment_charges_only_a_read_that_calls_the_model(app, client, monkeypatch):
    llm = _CountingFakeLLM("{}")  # unusable output: the set comes from the templates
    _use(app, monkeypatch, llm)
    headers, user_id = _register(client, "assess@example.com")
    course = _create_course(client, headers)
    made = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Binary search trees", "week": 1}]},
    )
    url = f"/api/v1/roadmap-nodes/{made.json()['nodes'][0]['id']}/assessment"
    limit = rate_limit.ASSESSMENT_GEN_PER_MINUTE
    calls = llm.call_count
    for _ in range(limit + 1):  # a stage without material has no test and asks no model
        empty = client.get(url, headers=headers)
        assert empty.status_code == 200, empty.text
        assert empty.json()["questions"] == []
    assert llm.call_count == calls
    assert _event_count(app, user_id, "assessment_gen") == 0

    _add_page(app, course)
    for _ in range(limit + 1):  # the first read makes the set, the others reuse it
        saved = client.get(url, headers=headers)
        assert saved.status_code == 200
        assert saved.json()["questions"]
    assert _event_count(app, user_id, "assessment_gen") == 1

    modes = ["mixed" if i % 2 == 0 else "mcq" for i in range(limit)]
    for mode in modes[:-1]:
        assert client.get(f"{url}?mode={mode}", headers=headers).status_code == 200
    blocked = client.get(f"{url}?mode={modes[-1]}", headers=headers)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert client.get(f"{url}?mode={modes[-2]}", headers=headers).status_code == 200


def _stage_with_set(app, client, headers, user_id, kinds):
    """A stage whose stored set has one question per kind; returns its URL and the ids."""
    course = _create_course(client, headers)
    made = client.post(f"/api/v1/courses/{course}/roadmap:generate", headers=headers, json=GEN_BODY)
    node_id = made.json()["nodes"][0]["id"]
    ids = [str(uuid4()) for _ in kinds]  # PostgreSQL keeps 36 characters
    with app.state.database.sessions() as db:
        for index, kind in enumerate(kinds):
            short = kind == "short_answer"
            db.add(
                FormativeAssessment(
                    id=ids[index],
                    node_id=node_id,
                    user_id=user_id,
                    question_index=index,
                    kind=kind,
                    prompt=f"Question {index}",
                    choices_json="[]" if short else '["A", "B"]',
                    correct_index=None if short else 0,
                    expected_answer="A rotation is used because it restores balance" if short else None,
                    origin="ai_formative",
                    source_ref="notes.pdf",
                    source_page=1,
                    quote=PAGE,
                    explanation="See page 1.",
                    provider="offline",
                )
            )
        db.commit()
    return f"/api/v1/roadmap-nodes/{node_id}/assessment:submit", ids


class _LiveJudge(LLMClient):
    """Counts as a live provider and accepts every answer it is asked about."""

    call_count = 0

    def complete(self, prompt, **options):
        self.call_count += 1
        return record_usage(LLMResult('{"correct": true}', 10, 2, 0.001))


@pytest.mark.parametrize("capped_by", ["learner", "shared"])
def test_submit_over_the_limit_is_graded_offline_not_refused(
    app, client, monkeypatch, capped_by
):
    headers, user_id = _register(client, "submit@example.com")
    url, ids = _stage_with_set(app, client, headers, user_id, ["short_answer"] * 5)
    judge = _LiveJudge()
    app.dependency_overrides[get_client] = lambda: judge
    allowed = rate_limit.ASSESSMENT_GRADE_PER_MINUTE // len(ids)
    if capped_by == "shared":
        monkeypatch.setenv(rate_limit.LLM_DAILY_QUOTA_ENV, "assessment_grade=5")
        allowed = 1
    # The offline rules cannot settle this wording, so only the model can accept it.
    paraphrase = "Turning nodes around keeps both sides equally deep"
    answers = {"answers": [{"question_id": i, "answer_text": paraphrase} for i in ids]}
    for _ in range(allowed):
        graded = client.post(url, headers=headers, json=answers)
        assert (graded.status_code, graded.json()["score_pct"]) == (200, 100)
    over = client.post(url, headers=headers, json=answers)
    assert over.status_code == 200, over.text
    assert over.json()["score_pct"] == 0
    assert over.json()["attempt_id"]  # stored like any other attempt
    assert judge.call_count == _event_count(app, user_id, "assessment_grade") == 5 * allowed
    assert _usage(app, "assessment_grade") == [5] * allowed
    assert "assessment_grade" in llm_usage.FEATURES


def test_submit_costs_nothing_when_the_rules_can_grade_it(app, client):
    headers, user_id = _register(client, "rules@example.com")
    url, ids = _stage_with_set(
        app, client, headers, user_id, ["multiple_choice", "multiple_choice", "short_answer"]
    )
    judge = _LiveJudge()
    app.dependency_overrides[get_client] = lambda: judge
    choices = [{"question_id": i, "selected_index": 0} for i in ids[:2]]
    exact = {"question_id": ids[2], "answer_text": "A rotation is used because it restores balance"}
    for answers in (choices, [*choices, exact]):
        graded = client.post(url, headers=headers, json={"answers": answers})
        assert graded.status_code == 200, graded.text
    assert graded.json()["score_pct"] == 100
    assert judge.call_count == _event_count(app, user_id, "assessment_grade") == 0
    assert _usage(app, "assessment_grade") == []


def test_the_other_llm_calls_of_625_record_usage(app, client, clock, monkeypatch):
    _use(app, monkeypatch, _CountingFakeLLM('{"edges": []}'))
    app.dependency_overrides[get_vision_client] = lambda: _CountingFakeLLM('{"pages": []}')
    headers, _ = _register(client, "usage@example.com")
    course = _create_course(client, headers)
    client.post(f"/api/v1/courses/{course}/roadmap:generate", headers=headers, json=GEN_BODY)
    steps = {
        "roadmap_propose": lambda: client.post(
            f"/api/v1/courses/{course}/roadmap:propose",
            headers=headers,
            json={"weekly_hours": 3, "target_goal": "Pass the midterm", "current_level": "basic"},
        ),
        "program_import": lambda: client.post(
            "/api/v1/program-map:import",
            headers=headers,
            json={
                "courses": [
                    {"code": "CS201", "title": "Data Structures"},
                    {"code": "CS202", "title": "Algorithms"},
                ],
                "auto_link_prereqs": True,
            },
        ),
        "program_prereqs": lambda: client.post(
            "/api/v1/program-map/prereqs:propose", headers=headers
        ),
        "source_upload": lambda: client.post(
            f"/api/v1/courses/{course}/sources",
            headers=headers,
            files={"file": ("slides.pdf", _tiny_pdf(), "application/pdf")},
        ),
    }
    for feature, send in steps.items():
        response = send()
        assert response.status_code in (200, 201), response.text
        assert _usage(app, feature) == [1], feature
        assert feature in llm_usage.FEATURES

    # A text file never reaches the vision model, so it is not a use of it.
    client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("notes.txt", PAGE.encode(), "text/plain")},
    )
    assert _usage(app, "source_upload") == [1]
    while run_once(app.state.database.sessions, clock[0]):
        pass
    assert sum(_usage(app, "map_materials")) > 0
    assert "map_materials" in llm_usage.FEATURES


def test_every_limited_route_declares_its_429():
    paths = create_app(Settings(database_url="sqlite://")).openapi()["paths"]
    for method, path in (
        ("post", "/courses/{course_id}/concepts:propose"),
        ("post", "/courses/{course_id}/roadmap:generate"),
        ("post", "/onboarding/diagnostic:start"),
        ("post", "/roadmap-nodes/{node_id}/ask"),
        ("get", "/roadmap-nodes/{node_id}/assessment"),
    ):
        declared = paths[f"/api/v1{path}"][method]["responses"]
        assert "Retry-After" in declared["429"]["headers"], path
