"""DB&Security contract gaps found while porting the Night UI (#430, #432, #433, #436)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import register
from sqlalchemy import select

PREPARED = "/api/v1/prepared-courses"
GETTING_STARTED = "builtin:getting-started:v1"


def _auth(client, email):
    return {"Authorization": "Bearer " + register(client, email=email)["access_token"]}


# --- #430: prepared courses ------------------------------------------------------


def test_prepared_course_enrollment_follows_the_learner_and_is_idempotent(client):
    headers = _auth(client, "prep_a@example.com")
    other = _auth(client, "prep_b@example.com")

    listed = client.get(PREPARED, headers=headers)
    assert listed.status_code == 200, listed.text
    [course] = listed.json()
    assert course["id"] == GETTING_STARTED
    assert course["title"] == "Getting Started"
    assert [lesson["title"] for lesson in course["lessons"]] == [
        "Add your syllabus",
        "Review before confirming",
        "Explore your roadmap",
        "Plan your study time",
    ]
    assert course["enrolled"] is True  # never chosen: enrolled, as in the classic UI

    enrollment = f"{PREPARED}/{GETTING_STARTED}/enrollment"
    for _ in range(2):  # leaving twice is not an error
        left = client.delete(enrollment, headers=headers)
        assert left.status_code == 200, left.text
        assert left.json()["enrolled"] is False
    # A fresh login (another device) reads the stored choice.
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "prep_a@example.com", "password": "correct-horse-123"},
    )
    device = {"Authorization": "Bearer " + login.json()["access_token"]}
    assert client.get(PREPARED, headers=device).json()[0]["enrolled"] is False
    # Another learner's choice is their own.
    assert client.get(PREPARED, headers=other).json()[0]["enrolled"] is True

    for _ in range(2):
        joined = client.put(enrollment, headers=headers)
        assert joined.status_code == 200, joined.text
        assert joined.json()["enrolled"] is True
    assert client.get(PREPARED, headers=device).json()[0]["enrolled"] is True


def test_prepared_course_enrollment_needs_a_known_course_and_a_login(client):
    headers = _auth(client, "prep_c@example.com")
    assert client.put(f"{PREPARED}/builtin:nope/enrollment", headers=headers).status_code == 404
    assert client.delete(f"{PREPARED}/builtin:nope/enrollment", headers=headers).status_code == 404
    assert client.get(PREPARED).status_code == 401
    assert client.put(f"{PREPARED}/{GETTING_STARTED}/enrollment").status_code == 401


# --- #432: stage sources, textbooks and insights ------------------------------------


def _ranked_stage(client, app, clock, email):
    from conftest import roadmap_with_catalog

    headers = _auth(client, email)
    _, node_id = roadmap_with_catalog(
        client,
        headers,
        app,
        clock[0],
        ["Binary search trees explained", "Binary search tree operations"],
    )
    ranked = client.get(f"/api/v1/concepts/{node_id}/sources", headers=headers)
    assert ranked.status_code == 200, ranked.text
    return headers, node_id, ranked.json()["sources"]


def test_ranked_sources_take_feedback_on_the_stage(app, client, clock):
    from sqlalchemy import select

    from assistant.backend.models import ResourceFeedback

    headers, node_id, sources = _ranked_stage(client, app, clock, "src_fb@example.com")
    assert len(sources) >= 2
    liked, disliked = sources[0]["id"], sources[1]["id"]
    url = f"/api/v1/roadmap-nodes/{node_id}/sources:feedback"

    up = client.post(url, headers=headers, json={"source_key": liked, "helpful": True})
    assert up.status_code == 200, up.text
    assert up.json() == {"status": "ok", "hidden": False}
    down = client.post(
        url, headers=headers, json={"source_key": disliked, "helpful": False, "reason": "off topic"}
    )
    assert down.status_code == 200, down.text
    assert down.json() == {"status": "ok", "hidden": True}

    with app.state.database.sessions() as db:
        ratings = {
            row.resource_id: (row.rating, row.comment)
            for row in db.scalars(select(ResourceFeedback))
        }
    assert ratings == {liked: (1, None), disliked: (0, "off topic")}
    states = {
        s["id"]: s["personal_state"]
        for s in client.get(f"/api/v1/concepts/{node_id}/sources", headers=headers).json()["sources"]
    }
    assert states.get(liked) == "none"
    assert disliked not in states or states[disliked] == "hidden"

    unknown = client.post(url, headers=headers, json={"source_key": "nope", "helpful": True})
    assert unknown.status_code == 404
    stranger = _auth(client, "src_fb_other@example.com")
    assert client.post(url, headers=stranger, json={"source_key": liked, "helpful": True}).status_code == 404


def test_curated_node_resources_can_be_pinned_and_rated(app, client, clock):
    import sys
    from pathlib import Path

    from assistant.backend.models import NodeResource

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
    from run_node_sources import add_verified

    headers, node_id, _ = _ranked_stage(client, app, clock, "src_pin@example.com")
    with app.state.database.sessions() as db:
        curated = add_verified(db, clock[0], "https://visualgo.net/en/heap", "Heaps visualised")
        db.add(NodeResource(node_id=node_id, resource_id=curated.id, status="shown"))
        db.commit()
        curated_id = curated.id

    pin = client.patch(
        f"/api/v1/concepts/{node_id}/library",
        headers=headers,
        json={"source_key": curated_id, "state": "pinned"},
    )
    assert pin.status_code == 204, pin.text
    library = client.get("/api/v1/me/library", headers=headers).json()
    assert [(i["source_key"], i["title"], i["state"]) for i in library] == [
        (curated_id, "Heaps visualised", "pinned")
    ]
    rated = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/sources:feedback",
        headers=headers,
        json={"source_key": curated_id, "helpful": True, "reason": "   "},
    )
    assert rated.status_code == 200, rated.text
    # Thumbs-down on a curated resource hides it from GET /roadmap-nodes/{id}/resources too.
    hidden = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/sources:feedback",
        headers=headers,
        json={"source_key": curated_id, "helpful": False, "reason": "outdated"},
    )
    assert hidden.status_code == 200 and hidden.json() == {"status": "ok", "hidden": True}
    curated_view = client.get(f"/api/v1/roadmap-nodes/{node_id}/resources", headers=headers).json()
    assert curated_id not in {r["id"] for r in curated_view["resources"]}
    # A resource that is neither ranked nor curated on this stage stays refused.
    assert client.patch(
        f"/api/v1/concepts/{node_id}/library",
        headers=headers,
        json={"source_key": "not-on-this-stage", "state": "pinned"},
    ).status_code == 404


def test_library_textbooks_carry_authors_and_required(app, client):
    from assistant.backend.models import CourseTextbook

    headers = _auth(client, "books@example.com")
    course_id = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Algorithms", "language": "en"}
    ).json()["id"]
    with app.state.database.sessions() as db:
        db.add_all(
            [
                CourseTextbook(course_id=course_id, title="CLRS", authors="Cormen et al.", required=True),
                CourseTextbook(course_id=course_id, title="Skiena", authors="", required=False),
            ]
        )
        db.commit()
    items = client.get(
        f"/api/v1/library?course_id={course_id}&kind=textbook", headers=headers
    ).json()["items"]
    assert {(i["title"], i["authors"], i["required"]) for i in items} == {
        ("CLRS", "Cormen et al.", True),
        ("Skiena", "", False),
    }


def test_course_insight_has_an_english_message(client):
    from app.companion.insights import build_course_insight

    headers = _auth(client, "insight_en@example.com")
    course_id = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Algorithms", "language": "en"}
    ).json()["id"]
    insight = client.get(f"/api/v1/courses/{course_id}/insights", headers=headers)
    assert insight.status_code == 200, insight.text
    assert insight.json()["message_en"].startswith("You are in Week 1")
    assert insight.json()["message_vi"].startswith("Bạn đang ở Tuần 1")

    base = {
        "course_id": "c",
        "current_week": 3,
        "total_stages": 4,
        "verified_passed_count": 1,
        "self_marked_count": 1,
        "remaining_to_pass_stage": 3,
        "avg_study_to_test_hours": None,
        "last_test_score_pct": None,
        "active_stage_title": "Heaps",
        "last_test_stage_title": "Arrays",
    }
    cases = [
        {"last_test_score_pct": 90},
        {"verified_passed_count": 4, "remaining_to_pass_stage": 0},
        {"last_test_score_pct": 50, "avg_study_to_test_hours": 30.0},
        {"self_marked_count": 3},
        {"avg_study_to_test_hours": 30.0},
        {},
    ]
    tones = []
    for change in cases:
        result = build_course_insight(**{**base, **change})
        tones.append(result["tone"])
        english = result["message_en"]
        assert english and not any(word in english for word in ("Bạn", "chặng", "Tuần"))
    assert tones == ["celebrate", "celebrate", "nudge", "nudge", "nudge", "encourage"]
    assert "90%" in build_course_insight(**{**base, "last_test_score_pct": 90})["message_en"]


# --- #436: idempotent roadmap generation ---------------------------------------


def _course(client, headers, title):
    created = client.post(
        "/api/v1/courses", headers=headers, json={"title": title, "language": "en"}
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


GEN_BODY = {"nodes": [{"title": "Arrays", "week": 1}, {"title": "Lists", "week": 2}]}


def test_roadmap_generate_replays_the_same_idempotency_key(client):
    headers = _auth(client, "gen_a@example.com")
    course = _course(client, headers, "Idempotent course")
    url = f"/api/v1/courses/{course}/roadmap:generate"
    keyed = {**headers, "Idempotency-Key": "gen-key-1"}

    first = client.post(url, headers=keyed, json=GEN_BODY)
    assert first.status_code == 201, first.text
    retry = client.post(url, headers=keyed, json=GEN_BODY)
    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] == first.json()["id"]
    assert [n["id"] for n in retry.json()["nodes"]] == [n["id"] for n in first.json()["nodes"]]
    listed = client.get(f"/api/v1/courses/{course}/roadmaps", headers=headers).json()
    assert [r["id"] for r in listed] == [first.json()["id"]]

    # A new key, or no key at all, still builds a fresh roadmap as before.
    fresh = client.post(url, headers={**headers, "Idempotency-Key": "gen-key-2"}, json=GEN_BODY)
    assert fresh.status_code == 201 and fresh.json()["id"] != first.json()["id"]
    plain = client.post(url, headers=headers, json=GEN_BODY)
    assert plain.status_code == 201
    assert len(client.get(f"/api/v1/courses/{course}/roadmaps", headers=headers).json()) == 3

    # The key belongs to the learner: someone else may use the same string.
    other = _auth(client, "gen_b@example.com")
    other_course = _course(client, other, "Their course")
    theirs = client.post(
        f"/api/v1/courses/{other_course}/roadmap:generate",
        headers={**other, "Idempotency-Key": "gen-key-1"},
        json=GEN_BODY,
    )
    assert theirs.status_code == 201, theirs.text
    assert theirs.json()["id"] != first.json()["id"]


def test_roadmap_generate_key_reused_for_another_course_or_blank_is_rejected(client):
    headers = _auth(client, "gen_c@example.com")
    course = _course(client, headers, "First")
    second = _course(client, headers, "Second")
    keyed = {**headers, "Idempotency-Key": "shared-key"}
    assert (
        client.post(f"/api/v1/courses/{course}/roadmap:generate", headers=keyed, json=GEN_BODY)
    ).status_code == 201
    clash = client.post(
        f"/api/v1/courses/{second}/roadmap:generate", headers=keyed, json=GEN_BODY
    )
    assert clash.status_code == 409, clash.text
    assert client.get(f"/api/v1/courses/{second}/roadmaps", headers=headers).json() == []

    blank = client.post(
        f"/api/v1/courses/{second}/roadmap:generate",
        headers={**headers, "Idempotency-Key": "   "},
        json=GEN_BODY,
    )
    assert blank.status_code == 422
    too_long = client.post(
        f"/api/v1/courses/{second}/roadmap:generate",
        headers={**headers, "Idempotency-Key": "k" * 129},
        json=GEN_BODY,
    )
    assert too_long.status_code == 422


def test_concurrent_roadmap_generate_with_one_key_builds_one_roadmap(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from fastapi.testclient import TestClient

    from assistant.backend.config import Settings
    from assistant.backend.main import create_app

    # A file database, so each request has its own connection as in production.
    settings = Settings(
        database_url="sqlite:///" + (tmp_path / "double-tap.db").as_posix(),
        session_minutes=43200,
    )
    with TestClient(create_app(settings)) as client:
        headers = _auth(client, "gen_d@example.com")
        course = _course(client, headers, "Double tap")
        keyed = {**headers, "Idempotency-Key": "double-tap"}
        url = f"/api/v1/courses/{course}/roadmap:generate"
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(
                workers.map(
                    lambda _: client.post(url, headers=keyed, json=GEN_BODY), range(4)
                )
            )
        assert sorted(r.status_code for r in results) == [200, 200, 200, 201], [
            r.text for r in results
        ]
        assert len({r.json()["id"] for r in results}) == 1
        roadmaps = client.get(f"/api/v1/courses/{course}/roadmaps", headers=headers).json()
        assert len(roadmaps) == 1


# --- #433: LLM cost by feature ---------------------------------------------------

SYLLABUS_TEXT = (
    Path(__file__).resolve().parents[1] / "eval/syllabus/01_csc10014_problem_framing.txt"
)


def _make_admin(app, email):
    from assistant.backend.models import User

    with app.state.database.sessions() as db:
        db.scalar(select(User).where(User.email == email)).role = "admin"
        db.commit()


def test_parse_and_ask_show_up_in_the_cost_report_by_feature(app, client, clock):
    headers = _auth(client, "cost_a@example.com")
    course = _course(client, headers, "CSC10014")
    parsed = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        headers=headers,
        json={"text": SYLLABUS_TEXT.read_text(encoding="utf-8")},
    )
    assert parsed.status_code == 200, parsed.text
    roadmap = client.post(
        f"/api/v1/courses/{course}/roadmap:generate", headers=headers, json=GEN_BODY
    ).json()
    asked = client.post(
        f"/api/v1/roadmap-nodes/{roadmap['nodes'][0]['id']}/ask",
        headers=headers,
        json={"question": "What is an array?"},
    )
    assert asked.status_code == 200, asked.text

    # A learner may not read the report.
    assert client.get("/api/v1/admin/costs", headers=headers).status_code == 403
    _make_admin(app, "cost_a@example.com")
    report = client.get("/api/v1/admin/costs?days=7", headers=headers)
    assert report.status_code == 200, report.text
    by_feature = {row["feature"]: row for row in report.json()["by_feature"]}
    # Offline: each use is logged at no cost.
    for feature in ("syllabus_parse", "roadmap_generate", "ask"):
        assert by_feature[feature]["uses"] == 1, by_feature
        assert by_feature[feature]["cost_usd"] == 0
    [today] = report.json()["daily"]
    assert today["day"] == clock[0].date().isoformat()
    assert today["searches"] == 0 and today["llm_cost_usd"] == 0


def test_feature_meter_counts_priced_calls_once_and_skips_search_spend(app, client):
    from app.llm import LLMClient, LLMResult
    from app.llm.usage import record_usage, untracked
    from assistant.backend.llm_usage import track_llm_usage
    from assistant.backend.models import LLMUsage

    class Priced(LLMClient):  # stands in for a provider adapter, which records each call
        def complete(self, prompt, **options):
            return record_usage(LLMResult("answer", 100, 20, 0.002))

    llm, now = Priced(), datetime(2030, 1, 7, tzinfo=UTC)
    with app.state.database.sessions() as db:
        with track_llm_usage(db, "ask", now) as meter:
            llm.complete("q")
            llm.complete("q")
            with untracked():  # a source search, billed on the search log instead
                llm.complete("q")
        assert (meter.calls, meter.input_tokens, meter.output_tokens) == (2, 200, 40)
        with track_llm_usage(db, "exercise_gen", now, keep_empty=False):
            pass  # served from the stored set: nothing logged
        with pytest.raises(RuntimeError), track_llm_usage(db, "companion", now):
            llm.complete("q")
            raise RuntimeError("the request failed")
        rows = db.scalars(select(LLMUsage)).all()
        assert [(r.feature, r.calls) for r in rows] == [("ask", 2)]
        assert rows[0].cost_usd == pytest.approx(0.004)
        assert llm.complete("q").cost_usd == 0.002  # outside a feature: not metered


def test_cost_report_adds_feature_spend_to_the_day_and_lists_search(app, client, clock):
    from assistant.backend.models import LLMUsage, ResourceSearch

    headers = _auth(client, "cost_b@example.com")
    _make_admin(app, "cost_b@example.com")
    now = clock[0]
    with app.state.database.sessions() as db:
        db.add_all(
            [
                LLMUsage(feature="ask", calls=1, input_tokens=100, output_tokens=20,
                         cost_usd=0.002, created_at=now),
                LLMUsage(feature="ask", calls=2, input_tokens=50, output_tokens=10,
                         cost_usd=0.001, created_at=now),
                LLMUsage(feature="companion", calls=1, input_tokens=10, output_tokens=5,
                         cost_usd=0.004, created_at=now - timedelta(days=1)),
                LLMUsage(feature="ask", calls=9, cost_usd=9.0,
                         created_at=now - timedelta(days=30)),  # outside the window
                ResourceSearch(node_title="Arrays", status="ready", llm_calls=3,
                               llm_cost_usd=0.03, search_cost_usd=0.005, created_at=now),
            ]
        )
        db.commit()
    report = client.get("/api/v1/admin/costs?days=7", headers=headers).json()
    by_feature = {row["feature"]: row for row in report["by_feature"]}
    assert set(by_feature) == {"ask", "companion", "search"}
    assert by_feature["ask"]["uses"] == 2 and by_feature["ask"]["llm_calls"] == 3
    assert (by_feature["ask"]["input_tokens"], by_feature["ask"]["output_tokens"]) == (150, 30)
    assert by_feature["ask"]["cost_usd"] == pytest.approx(0.003)
    assert by_feature["search"]["llm_calls"] == 3
    assert by_feature["search"]["cost_usd"] == pytest.approx(0.03)
    yesterday, today = report["daily"]
    assert yesterday["day"] == (now - timedelta(days=1)).date().isoformat()
    assert yesterday["searches"] == 0 and yesterday["llm_cost_usd"] == pytest.approx(0.004)
    assert yesterday["total_cost_usd"] == pytest.approx(0.004)
    assert today["searches"] == 1
    assert today["cost_usd"] == pytest.approx(0.035)  # the search's own spend, as before
    assert today["llm_cost_usd"] == pytest.approx(0.033)  # search LLM + ask
    # Exact non-double-counted daily total: search_api (0.005) + search_llm (0.03) + ask (0.003).
    assert today["total_cost_usd"] == pytest.approx(0.038)
    kpi_total = report["totals"]["search_cost_usd"] + sum(
        row["cost_usd"] for row in report["by_feature"]
    )
    assert sum(row["total_cost_usd"] for row in report["daily"]) == pytest.approx(kpi_total)


def test_llm_usage_persistence_failure_does_not_fail_request(app, monkeypatch):
    from assistant.backend.llm_usage import track_llm_usage

    now = datetime(2030, 1, 7, tzinfo=UTC)
    with app.state.database.sessions() as db:
        monkeypatch.setattr(db, "commit", lambda: (_ for _ in ()).throw(RuntimeError("db locked")))
        with track_llm_usage(db, "ask", now) as meter:
            value = "ok"
        assert value == "ok" and meter.calls == 0
