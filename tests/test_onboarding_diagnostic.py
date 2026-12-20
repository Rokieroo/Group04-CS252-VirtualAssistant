"""Tests and 5-persona mini-eval for self-study onboarding diagnostic (#330)."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.llm import LLMResult
from app.onboarding.diagnostic import _DIAGNOSTIC_BANK, _DIAGNOSTIC_BANK_EN
from assistant.backend.models import Course, Roadmap, RoadmapNode


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(client: TestClient, email: str, **overrides) -> tuple[str, str]:
    payload = {
        "email": email,
        "password": "Password123",
        "name": "Learner",
        "account_level": "university",
        "birth_year": 2002,
        **overrides,
    }
    resp = client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["user"]["id"]


def test_diagnostic_start_has_5_to_8_cited_questions_and_never_leaks_answers(app):
    with TestClient(app) as client:
        tok, _ = _register(client, "diag_start@example.com")
        resp = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok),
            json={
                "track": "it_cs",
                "goal_text": "Build strong Computer Science fundamentals for backend and algorithms",
                "self_level": "basic",
                "weekly_hours": 6,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["track"] == "it_cs"
        assert 5 <= len(data["questions"]) <= 8
        for q in data["questions"]:
            assert "correct_index" not in q
            assert "answer" not in q
            assert "explanation" not in q
            assert q["source_ref"]
            assert isinstance(q["source_page"], int) and q["source_page"] >= 1
            assert q["quote"]


def test_different_personas_same_goal_receive_distinct_program_maps(app):
    answer_key = {
        q.id: q.correct_index
        for qs in (*_DIAGNOSTIC_BANK.values(), *_DIAGNOSTIC_BANK_EN.values())
        for q in qs
    }
    with TestClient(app) as client:
        # Persona A: basic learner gets answers wrong / unsure
        tok_a, uid_a = _register(client, "persona_basic@example.com")
        start_a = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok_a),
            json={
                "track": "it_cs",
                "goal_text": "Learn algorithms and backend databases",
                "self_level": "basic",
            },
        ).json()
        sub_a = client.post(
            f"/api/v1/onboarding/diagnostic/{start_a['diagnostic_id']}:submit",
            headers=_auth(tok_a),
            json={
                "answers": [
                    {"question_id": q["id"], "selected_index": 0, "unsure": True}
                    for q in start_a["questions"]
                ]
            },
        )
        assert sub_a.status_code == 200, sub_a.text
        map_a = sub_a.json()["program_map"]

        # Persona B: advanced learner answers Tier 1-2 correctly
        tok_b, uid_b = _register(client, "persona_adv@example.com")
        start_b = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok_b),
            json={
                "track": "it_cs",
                "goal_text": "Learn algorithms and backend databases",
                "self_level": "advanced",
            },
        ).json()
        sub_b = client.post(
            f"/api/v1/onboarding/diagnostic/{start_b['diagnostic_id']}:submit",
            headers=_auth(tok_b),
            json={
                "answers": [
                    {
                        "question_id": q["id"],
                        "selected_index": answer_key[q["id"]],
                        "unsure": False,
                    }
                    for q in start_b["questions"]
                ]
            },
        )
        assert sub_b.status_code == 200, sub_b.text
        map_b = sub_b.json()["program_map"]

        assert map_a["term_progress_pct"] == 0
        # One right answer per course proves that topic, not the whole course (#583).
        assert map_b["term_progress_pct"] > map_a["term_progress_pct"]
        assert map_b["term_progress_pct"] < 100
        assert map_b["up_next"] is not None
        assert any(c["status"] == "available" for c in map_a["courses"])
        # #557: the goal now also maps courses the entry test has no questions for
        # (Networks, Web); only courses the test actually covered may have progress.
        tested_codes = {q["course_code"] for q in start_b["questions"]}
        assert tested_codes
        for c in map_b["courses"]:
            assert c["status"] != "verified_passed", c
            assert (c["status"] == "in_progress") == (c["code"] in tested_codes), c
            assert (0 < c["progress_pct"] < 100) == (c["code"] in tested_codes), c

        # Seeded courses & roadmaps are persisted in DB for the learner
        with app.state.database.sessions() as db:
            courses_a = db.query(Course).filter(Course.owner_id == uid_a).all()
            roadmaps_b = db.query(Roadmap).filter(Roadmap.user_id == uid_b).all()
            nodes_b = (
                db.query(RoadmapNode)
                .filter(RoadmapNode.roadmap_id.in_([r.id for r in roadmaps_b]))
                .all()
            )
            assert len(courses_a) == len(map_a["courses"])
            assert len(roadmaps_b) == len(map_b["courses"])
            assert nodes_b
            tested_by_code: dict[str, set[str]] = {}
            for q in start_b["questions"]:
                tested_by_code.setdefault(q["course_code"], set()).add(q["topic"])
            roadmap_by_id = {c["roadmap_id"]: c for c in map_b["courses"]}
            for r in roadmaps_b:
                code = roadmap_by_id[r.id]["code"]
                expected_tested = tested_by_code.get(code, set())
                r_nodes = [n for n in nodes_b if n.roadmap_id == r.id]
                assert r_nodes
                for n in r_nodes:
                    expected_known = "tested" if n.title in expected_tested else None
                    assert n.known == expected_known
            db_roadmap_ids = [
                c["roadmap_id"] for c in map_b["courses"] if c["code"] == "CS201"
            ]
            assert db_roadmap_ids
            db_nodes = {n.title: n for n in nodes_b if n.roadmap_id == db_roadmap_ids[0]}
            assert db_nodes["Functional dependencies and normalization"].known == "tested"
            assert db_nodes["Functional dependencies and normalization"].week > 1
            assert db_nodes["B+ tree index"].known is None


def test_diagnostic_ownership_isolation_and_llm_goal_mapping(app):
    from app.onboarding import map_goal_to_courses

    class StubLLM:
        def complete(self, prompt, **kwargs):
            return LLMResult(
                text=json.dumps({"course_ids": ["db", "os"]}),
                input_tokens=10,
                output_tokens=10,
                cost_usd=0.0,
            )

    mapped, provider, reason = map_goal_to_courses(
        "it_cs", "Backend system engineering", "intermediate", llm=StubLLM()
    )
    assert provider == "llm" and reason is None
    # Prerequisite expansion includes foundational courses (nmlt, ktlt, dsa, oop) + db + os
    assert {"nmlt", "ktlt", "dsa", "db", "os"}.issubset(set(mapped))

    with TestClient(app) as client:
        tok_1, _ = _register(client, "diag_owner@example.com")
        tok_2, _ = _register(client, "diag_other@example.com")
        start = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok_1),
            json={"track": "it_cs", "goal_text": "Learn DSA", "self_level": "basic"},
        ).json()
        denied = client.post(
            f"/api/v1/onboarding/diagnostic/{start['diagnostic_id']}:submit",
            headers=_auth(tok_2),
            json={"answers": []},
        )
        assert denied.status_code == 404


@pytest.mark.parametrize(
    ("track", "account_level", "birth_year", "self_level", "goal_text", "expected_codes"),
    [
        ("it_cs", "university", 2004, "basic", "Học lập trình cơ bản và cấu trúc dữ liệu", {"CS101", "CS102", "CS163"}),
        ("it_cs", "university", 2003, "intermediate", "Backend engineering with databases and OOP", {"CS162", "CS201"}),
        ("it_cs", "university", 2001, "advanced", "Operating systems and database internals", {"CS201", "CS202"}),
        ("it_cs", "university", 2002, "intermediate", "Coding interview algorithms and graphs", {"CS163"}),
        ("k12_vn", "k12", 2010, "basic", "Ôn thi THPT môn Toán: đạo hàm, tích phân và Oxyz", {"TOAN11-DH", "TOAN12-TP", "TOAN12-OXYZ"}),
    ],
)
def test_five_persona_onboarding_eval(
    app, track, account_level, birth_year, self_level, goal_text, expected_codes
):
    with TestClient(app) as client:
        tok, _ = _register(
            client,
            f"eval_{track}_{self_level}_{hash(goal_text) & 0xFFFF}@example.com",
            account_level=account_level,
            birth_year=birth_year,
            parental_consent=account_level == "k12",
        )
        start = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok),
            json={"track": track, "goal_text": goal_text, "self_level": self_level},
        )
        assert start.status_code == 200, start.text
        start_body = start.json()
        assert 5 <= len(start_body["questions"]) <= 8

        submit = client.post(
            f"/api/v1/onboarding/diagnostic/{start_body['diagnostic_id']}:submit",
            headers=_auth(tok),
            json={"answers": []},
        )
        assert submit.status_code == 200, submit.text
        pm = submit.json()["program_map"]
        codes = {c["code"] for c in pm["courses"]}
        assert expected_codes.issubset(codes)
        assert pm["edges"]
        assert pm["up_next"] is not None


def test_basic_learner_keeps_tested_tier2_topics_and_submit_is_idempotent(app):
    from assistant.backend.diagnostic_repository import _get_session

    with TestClient(app) as client:
        tok, uid = _register(client, "basic_idempotent@example.com")
        start = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok),
            json={
                "track": "it_cs",
                "goal_text": "Learn algorithms, data structures, and backend",
                "self_level": "basic",
            },
        )
        assert start.status_code == 200, start.text
        start_body = start.json()
        assert all(q["source_id"] and q["location"] for q in start_body["questions"])

        with app.state.database.sessions() as db:
            session = _get_session(uid, start_body["diagnostic_id"], db)
        assert session is not None
        answers = [
            {"question_id": q.id, "selected_index": q.correct_index, "unsure": False}
            for q in session.questions
        ]

        first = client.post(
            f"/api/v1/onboarding/diagnostic/{start_body['diagnostic_id']}:submit",
            headers=_auth(tok),
            json={"answers": answers},
        )
        assert first.status_code == 200, first.text
        first_body = first.json()
        tier2_courses = [c for c in first_body["program_map"]["courses"] if c["tier"] >= 2]
        assert tier2_courses
        assert any(c["status"] == "in_progress" for c in tier2_courses)

        second = client.post(
            f"/api/v1/onboarding/diagnostic/{start_body['diagnostic_id']}:submit",
            headers=_auth(tok),
            json={"answers": answers},
        )
        assert second.status_code == 200, second.text
        assert second.json() == first_body

        courses_resp = client.get("/api/v1/courses", headers=_auth(tok))
        assert courses_resp.status_code == 200
        assert len(courses_resp.json()) == len(first_body["program_map"]["courses"])

        from assistant.backend import diagnostic_repository as repo

        initial_pool_size = len(repo._SUBMIT_LOCKS)
        for idx in range(5):
            missing = client.post(
                f"/api/v1/onboarding/diagnostic/missing-{idx}:submit",
                headers=_auth(tok),
                json={"answers": []},
            )
            assert missing.status_code == 404
        assert len(repo._SUBMIT_LOCKS) == initial_pool_size == repo._SUBMIT_LOCK_STRIPES


def test_submit_releases_auth_db_session_before_lock_wait_and_replay_works(app, monkeypatch):
    from assistant.backend import diagnostic_repository as repo
    from assistant.backend.dependencies import get_db

    waiting = threading.Event()
    release = threading.Event()
    sessions = []

    def tracked_db(request: Request):
        with request.app.state.database.sessions() as session:
            sessions.append(session)
            yield session

    class BlockingLock:
        def __enter__(self):
            waiting.set()
            assert release.wait(timeout=5)

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(repo, "_get_submit_lock", lambda key: BlockingLock())
    app.dependency_overrides[get_db] = tracked_db
    try:
        with TestClient(app) as client:
            token, _ = _register(client, "diag_lock_release@example.com")
            started = client.post(
                "/api/v1/onboarding/diagnostic:start",
                headers=_auth(token),
                json={"track": "it_cs", "goal_text": "Learn algorithms", "self_level": "basic"},
            )
            assert started.status_code == 200, started.text
            url = f"/api/v1/onboarding/diagnostic/{started.json()['diagnostic_id']}:submit"
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    client.post, url, headers=_auth(token), json={"answers": []}
                )
                assert waiting.wait(timeout=5)
                # This is the route's session after auth, while execution is
                # paused at the submit lock acquisition.
                auth_session = sessions[-1]
                assert not auth_session.in_transaction()
                release.set()
                response = future.result(timeout=10)
            assert response.status_code == 200, response.text

            # Cached idempotent replay also passes through the lock and returns
            # the original response successfully.
            replay = client.post(url, headers=_auth(token), json={"answers": []})
            assert replay.status_code == 200, replay.text
            assert replay.json() == response.json()
    finally:
        release.set()
        app.dependency_overrides.pop(get_db, None)


def test_diagnostic_bank_topics_match_framework_topics():
    from app.onboarding.diagnostic import (
        _DIAGNOSTIC_BANK,
        _DIAGNOSTIC_BANK_EN,
        load_domain_framework,
    )

    for track, questions in _DIAGNOSTIC_BANK.items():
        fw_topics = {
            node["id"]: set(node.get("topics_vi") or node.get("topics") or ())
            for node in load_domain_framework(track)["nodes"]  # type: ignore[arg-type]
        }
        for q in questions:
            assert q.topic in fw_topics.get(q.course_id, set()), (
                f"{track}/{q.id}: topic {q.topic!r} not in framework {q.course_id!r}"
            )

    for track, questions in _DIAGNOSTIC_BANK_EN.items():
        fw_topics = {
            node["id"]: set(node.get("topics") or ())
            for node in load_domain_framework(track)["nodes"]  # type: ignore[arg-type]
        }
        for q in questions:
            assert q.topic in fw_topics.get(q.course_id, set()), (
                f"{track}-en/{q.id}: topic {q.topic!r} not in framework {q.course_id!r}"
            )
