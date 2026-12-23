"""Offline deterministic tests for Epic #557 (Goal-first Roadmap backend & AI logic)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from fastapi.testclient import TestClient

from app.llm import LLMResult
from app.onboarding.diagnostic import (
    _DIAGNOSTIC_BANK,
    _DIAGNOSTIC_BANK_EN,
    _map_goal_to_courses_with_details,
)
from app.onboarding.goal_mapper import GoalNotCoveredError
from app.roadmap.builder import build_roadmap
from app.roadmap.duration import within_term
from app.roadmap.nodes import WEEK, lead_weeks, task_release_at
from app.roadmap.personalize import ProgramCoursePlanInput, pace_program_courses
from assistant.backend.models import Course, CourseInfo, Roadmap, RoadmapNode, User

FIXED_NOW = datetime(2026, 9, 1, 9, 0, tzinfo=UTC)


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


def _answer_key() -> dict[str, int]:
    return {
        q.id: q.correct_index
        for qs in (*_DIAGNOSTIC_BANK.values(), *_DIAGNOSTIC_BANK_EN.values())
        for q in qs
    }


# ---------------------------------------------------------------------------
# 1. Real duration allocation in _build_roadmap (POST /courses/{id}/roadmap:generate)
# ---------------------------------------------------------------------------


def test_generate_roadmap_allocates_real_durations_from_course_credits_and_review_bonus(
    app,
):
    with TestClient(app) as client:
        tok, _ = _register(client, "dur_credits@example.com")
        course = client.post(
            "/api/v1/courses",
            headers=_auth(tok),
            json={"title": "Data Structures and Algorithms", "code": "CS163", "language": "en"},
        ).json()

        raw_weeks = "\n".join(
            f"Week {w}: Topic {w}A, Topic {w}B" if w % 2 == 0 else f"Week {w}: Topic {w}"
            for w in range(1, 11)
        )
        syl = client.post(
            f"/api/v1/courses/{course['id']}/syllabus",
            headers=_auth(tok),
            json={
                "raw_text": raw_weeks,
                "course_info": {"code": "CS163", "title": "DSA", "credits": 4.0},
                "outcomes": [
                    {"code": "CLO1", "description": "Analyze algorithm complexity", "bloom_level": "analyze"}
                ],
                "assessments": [
                    {"name": "Midterm Exam", "weight": 30, "due_week": 5},
                    {"name": "Final Exam", "weight": 50, "due_week": 10},
                ],
            },
        )
        assert syl.status_code == 201, syl.text

        gen = client.post(
            f"/api/v1/courses/{course['id']}/roadmap:generate",
            headers=_auth(tok),
            json={"syllabus_id": syl.json()["id"]},
        )
        assert gen.status_code == 201, gen.text
        nodes = gen.json()["nodes"]
        topics = [n for n in nodes if n["type"] == "topic"]
        assert len(topics) == 15

        # No topic stays at the old hardcoded 60 min for a 4-credit course (480 min/week).
        assert all(n["duration_minutes"] != 60 for n in topics)

        by_week: dict[int, int] = {}
        for t in topics:
            by_week[t["week"]] = by_week.get(t["week"], 0) + t["duration_minutes"]

        # Standard weeks sum to 4 * 120 = 480 min; weeks 4 & 9 (before W5/W10 exams) get +20% (576 min).
        for w in (1, 2, 3, 5, 6, 7, 8, 10):
            assert by_week[w] == 480, f"week {w} got {by_week[w]}"
        assert by_week[4] == 576
        assert by_week[9] == 576

        total_hours = sum(by_week.values()) / 60.0
        assert 40.0 <= total_hours <= 120.0


def test_generate_roadmap_prefers_user_weekly_hours_and_preserves_explicit_node_minutes(
    app,
):
    with TestClient(app) as client:
        tok, _ = _register(client, "dur_user_hours@example.com")
        pref = client.patch(
            "/api/v1/me/learning-preferences",
            headers=_auth(tok),
            json={"weekly_hours": 10},
        )
        assert pref.status_code == 200, pref.text

        course = client.post(
            "/api/v1/courses",
            headers=_auth(tok),
            json={"title": "Operating Systems", "code": "CS202", "language": "en"},
        ).json()
        syl = client.post(
            f"/api/v1/courses/{course['id']}/syllabus",
            headers=_auth(tok),
            json={
                "raw_text": "Week 1: Processes\nWeek 2: Threads, Scheduling",
                "course_info": {"code": "CS202", "title": "OS", "credits": 3.0},
            },
        )
        assert syl.status_code == 201, syl.text

        gen = client.post(
            f"/api/v1/courses/{course['id']}/roadmap:generate",
            headers=_auth(tok),
            json={"syllabus_id": syl.json()["id"]},
        )
        assert gen.status_code == 201, gen.text
        topics = [n for n in gen.json()["nodes"] if n["type"] == "topic"]
        w1_total = sum(n["duration_minutes"] for n in topics if n["week"] == 1)
        w2_total = sum(n["duration_minutes"] for n in topics if n["week"] == 2)
        # User's 10h/week (600 min/week) overrides the 3-credit (360 min/week) default.
        assert w1_total == 600
        assert w2_total == 600

        # Explicit est_minutes in data.nodes is preserved while omitted ones are allocated.
        explicit_gen = client.post(
            f"/api/v1/courses/{course['id']}/roadmap:generate",
            headers=_auth(tok),
            json={
                "nodes": [
                    {"title": "Custom timed topic", "week": 1, "est_minutes": 45},
                    {"title": "Auto timed topic", "week": 2},
                ]
            },
        )
        assert explicit_gen.status_code == 201, explicit_gen.text
        by_title = {n["title"]: n["duration_minutes"] for n in explicit_gen.json()["nodes"]}
        assert by_title["Custom timed topic"] == 45
        assert by_title["Auto timed topic"] == 600


def _start_diagnostic(client: TestClient, tok: str, weekly_hours: int) -> dict:
    start = client.post(
        "/api/v1/onboarding/diagnostic:start",
        headers=_auth(tok),
        json={
            "track": "it_cs",
            "goal_text": "Học cấu trúc dữ liệu và giải thuật",
            "self_level": "basic",
            "weekly_hours": weekly_hours,
        },
    )
    assert start.status_code == 200, start.text
    return start.json()


def _submit_unsure(client: TestClient, tok: str, start_body: dict) -> None:
    submit = client.post(
        f"/api/v1/onboarding/diagnostic/{start_body['diagnostic_id']}:submit",
        headers=_auth(tok),
        json={
            "answers": [
                {"question_id": q["id"], "selected_index": 0, "unsure": True}
                for q in start_body["questions"]
            ]
        },
    )
    assert submit.status_code == 200, submit.text


def test_abandoned_diagnostic_start_leaves_weekly_hours_unchanged(app):
    app.state.now = lambda: FIXED_NOW
    with TestClient(app) as client:
        tok, _ = _register(client, "abandon_hours@example.com")
        prefs = client.patch(
            "/api/v1/me/learning-preferences", headers=_auth(tok), json={"weekly_hours": 7}
        )
        assert prefs.status_code == 200, prefs.text
        _start_diagnostic(client, tok, weekly_hours=3)
        prefs = client.get("/api/v1/me/learning-preferences", headers=_auth(tok))
        assert prefs.json()["weekly_hours"] == 7


def test_diagnostic_submit_keeps_weekly_hours_edited_in_another_tab(app):
    app.state.now = lambda: FIXED_NOW
    with TestClient(app) as client:
        tok, _ = _register(client, "other_tab_hours@example.com")
        start_body = _start_diagnostic(client, tok, weekly_hours=3)
        edited = client.patch(
            "/api/v1/me/learning-preferences", headers=_auth(tok), json={"weekly_hours": 9}
        )
        assert edited.status_code == 200, edited.text
        _submit_unsure(client, tok, start_body)
        prefs = client.get("/api/v1/me/learning-preferences", headers=_auth(tok))
        assert prefs.json()["weekly_hours"] == 9


@pytest.mark.parametrize(("daily_minutes", "saved_hours"), [(30, 3), (50, 5), (480, 20), (None, 20)])
def test_diagnostic_submit_saves_no_more_hours_than_the_daily_limit_allows(
    app, daily_minutes, saved_hours
):
    """#678: the wizard caps the hours it saves instead of storing an impossible week."""
    app.state.now = lambda: FIXED_NOW
    with TestClient(app) as client:
        tok, _ = _register(client, "capped_hours@example.com")
        if daily_minutes:
            prefs = client.patch(
                "/api/v1/me/learning-preferences",
                headers=_auth(tok),
                json={"max_daily_minutes": daily_minutes},
            )
            assert prefs.status_code == 200, prefs.text
        _submit_unsure(client, tok, _start_diagnostic(client, tok, weekly_hours=20))
        prefs = client.get("/api/v1/me/learning-preferences", headers=_auth(tok)).json()
        assert (prefs["weekly_hours"], prefs["max_daily_minutes"]) == (saved_hours, daily_minutes)


# ---------------------------------------------------------------------------
# 2. weekly_hours persistence, tier/prereq deadline scheduling & pacing warning
# ---------------------------------------------------------------------------


def test_diagnostic_saves_weekly_hours_schedules_in_tier_order_and_warns_tight_deadline(
    app,
):
    app.state.now = lambda: FIXED_NOW
    with TestClient(app) as client:
        tok, uid = _register(client, "pacing_tight@example.com")
        # Tight deadline: only 10 days away for a multi-course goal at 4h/week.
        start = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok),
            json={
                "track": "it_cs",
                "goal_text": "Học cấu trúc dữ liệu, giải thuật và cơ sở dữ liệu backend",
                "self_level": "basic",
                "weekly_hours": 4,
                "target_deadline": "2026-09-11",
            },
        )
        assert start.status_code == 200, start.text
        start_body = start.json()

        # Starting the test alone leaves the profile untouched; submit saves it.
        prefs = client.get("/api/v1/me/learning-preferences", headers=_auth(tok))
        assert prefs.status_code == 200
        assert prefs.json()["weekly_hours"] is None

        submit = client.post(
            f"/api/v1/onboarding/diagnostic/{start_body['diagnostic_id']}:submit",
            headers=_auth(tok),
            json={
                "answers": [
                    {"question_id": q["id"], "selected_index": 0, "unsure": True}
                    for q in start_body["questions"]
                ]
            },
        )
        assert submit.status_code == 200, submit.text
        body = submit.json()
        summary = body["diagnostic_summary"]

        assert summary["weekly_hours"] == 4.0
        assert summary["target_deadline"] == "2026-09-11"
        assert summary["estimated_total_hours"] > 0
        assert summary["required_weekly_hours"] > 4.0
        assert body["pacing_warning"] is not None
        assert summary["pacing_warning"] == body["pacing_warning"]
        assert "cần " in body["pacing_warning"]
        assert "giờ/tuần" in body["pacing_warning"]

        courses = body["program_map"]["courses"]
        by_id = {c["id"]: c for c in courses}
        # Every prerequisite course is scheduled on or before its dependent course.
        for edge in body["program_map"]["edges"]:
            parent = by_id[edge["parent_course_id"]]
            child = by_id[edge["child_course_id"]]
            assert parent["scheduled_start_date"] is not None
            assert parent["scheduled_end_date"] is not None
            assert child["scheduled_start_date"] is not None
            assert parent["scheduled_end_date"] <= child["scheduled_start_date"]

        # DB checks: User.weekly_hours, CourseInfo schedule/rationale, RoadmapNode due_at order.
        with app.state.database.sessions() as db:
            user_row = db.get(User, uid)
            assert user_row is not None and user_row.weekly_hours == 4
            for edge in body["program_map"]["edges"]:
                p_rm = by_id[edge["parent_course_id"]]["roadmap_id"]
                c_rm = by_id[edge["child_course_id"]]["roadmap_id"]
                p_nodes = db.query(RoadmapNode).filter(RoadmapNode.roadmap_id == p_rm).all()
                c_nodes = db.query(RoadmapNode).filter(RoadmapNode.roadmap_id == c_rm).all()
                assert all(n.due_at is not None for n in p_nodes)
                assert all(n.due_at is not None for n in c_nodes)
                assert max(n.due_at for n in p_nodes) < min(n.due_at for n in c_nodes)
            for c in courses:
                info = db.get(CourseInfo, c["id"])
                assert info is not None
                assert info.term_start == c["scheduled_start_date"]
                assert info.term_end == c["scheduled_end_date"]
                assert info.description == c["selection_reason"]


def test_diagnostic_feasible_deadline_has_no_warning_and_respects_deadline_bound(app):
    app.state.now = lambda: FIXED_NOW
    with TestClient(app) as client:
        tok, _ = _register(client, "pacing_feasible@example.com")
        start = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok),
            json={
                "track": "it_cs",
                "goal_text": "Learn algorithms and data structures",
                "self_level": "intermediate",
                "weekly_hours": 10,
                "target_deadline": "2027-03-01",
            },
        ).json()
        submit = client.post(
            f"/api/v1/onboarding/diagnostic/{start['diagnostic_id']}:submit",
            headers=_auth(tok),
            json={
                "answers": [
                    {"question_id": q["id"], "selected_index": 0, "unsure": True}
                    for q in start["questions"]
                ]
            },
        )
        assert submit.status_code == 200, submit.text
        body = submit.json()
        assert body["pacing_warning"] is None
        assert body["diagnostic_summary"]["pacing_warning"] is None
        assert body["diagnostic_summary"]["required_weekly_hours"] <= 10.0
        for c in body["program_map"]["courses"]:
            assert c["scheduled_end_date"] <= "2027-03-01"


def test_pace_program_courses_warns_in_english_and_scales_weeks_by_weekly_hours():
    courses = [
        ProgramCoursePlanInput(
            course_id="c1",
            title="Intro",
            tier=1,
            topics=("A", "B", "C", "D"),
            known=False,
        ),
        ProgramCoursePlanInput(
            course_id="c2",
            title="Core",
            tier=2,
            topics=("E", "F", "G", "H"),
            known=False,
            prereq_ids=("c1",),
        ),
    ]
    slow = pace_program_courses(
        courses,
        weekly_hours=3.0,
        self_level="basic",
        target_deadline="2026-09-15",
        today=FIXED_NOW.date(),
        language="en",
    )
    fast = pace_program_courses(
        courses,
        weekly_hours=12.0,
        self_level="basic",
        target_deadline="2026-10-30",
        today=FIXED_NOW.date(),
        language="en",
    )
    assert slow.pacing_warning is not None
    assert "h/week" in slow.pacing_warning
    assert slow.required_weekly_hours is not None and slow.required_weekly_hours > 3.0
    assert fast.pacing_warning is None
    assert slow.estimated_weeks > fast.estimated_weeks
    assert slow.courses["c1"].scheduled_end_date <= slow.courses["c2"].scheduled_start_date


# ---------------------------------------------------------------------------
# 3. Course selection rationale + offline BM25 fallback
# ---------------------------------------------------------------------------


def test_offline_bm25_selects_web_mobile_and_k12_subjects_cleanly_with_rationales():
    expanded_it_framework = {
        "id": "it_cs",
        "nodes": [
            {
                "id": "nmlt",
                "name": "Introduction to Programming",
                "name_vi": "Nhập môn lập trình",
                "tier": 1,
                "topics": ["Variables", "Loops", "Functions"],
            },
            {
                "id": "web_dev",
                "name": "Web Application Development",
                "name_vi": "Phát triển ứng dụng Web",
                "tier": 2,
                "topics": ["HTML and CSS layouts", "JavaScript and React components", "REST APIs"],
            },
            {
                "id": "mobile_dev",
                "name": "Mobile Application Development",
                "name_vi": "Phát triển ứng dụng Di động",
                "tier": 2,
                "topics": ["Android Kotlin UI", "iOS Swift basics", "Flutter cross-platform"],
            },
            {
                "id": "ml",
                "name": "Machine Learning",
                "name_vi": "Máy học",
                "tier": 3,
                "topics": ["Regression", "Neural networks", "Regularization"],
            },
            {
                "id": "os",
                "name": "Operating Systems",
                "name_vi": "Hệ điều hành",
                "tier": 3,
                "topics": ["Processes", "Virtual memory", "File systems"],
            },
        ],
        "edges": [
            {"from": "nmlt", "to": "web_dev", "reason": "Programming fundamentals"},
            {"from": "nmlt", "to": "mobile_dev", "reason": "Programming fundamentals"},
            {"from": "nmlt", "to": "ml", "reason": "Programming fundamentals"},
            {"from": "nmlt", "to": "os", "reason": "Programming fundamentals"},
        ],
    }

    web_ids, _, web_reasons, provider, _ = _map_goal_to_courses_with_details(
        "it_cs",
        "Build modern frontend web apps with React, HTML and CSS",
        "basic",
        llm=None,
        framework=expanded_it_framework,
    )
    assert provider == "offline"
    assert web_ids == ["nmlt", "web_dev"]
    assert web_reasons.get("web_dev")
    assert "prerequisite" in web_reasons["nmlt"].lower()

    mob_ids, _, mob_reasons, _, _ = _map_goal_to_courses_with_details(
        "it_cs",
        "Build Android and iOS mobile applications with Flutter",
        "basic",
        llm=None,
        framework=expanded_it_framework,
    )
    assert mob_ids == ["nmlt", "mobile_dev"]
    assert mob_reasons["mobile_dev"]
    assert "prerequisite" in mob_reasons["nmlt"].lower()

    expanded_k12_framework = {
        "id": "k12_vn",
        "nodes": [
            {
                "id": "m12_oxyz",
                "name": "Phương pháp tọa độ trong không gian",
                "tier": 3,
                "topics": ["Phương trình mặt phẳng", "Phương trình đường thẳng"],
            },
            {
                "id": "m12_nguyen_ham_tich_phan",
                "name": "Nguyên hàm và tích phân",
                "tier": 3,
                "topics": ["Nguyên hàm", "Tích phân"],
            },
            {
                "id": "p11_co_hoc",
                "name": "Vật lý 11: Dao động và Sóng cơ",
                "tier": 1,
                "topics": ["Dao động điều hòa", "Sóng cơ học"],
            },
            {
                "id": "p12_dien_xoay_chieu",
                "name": "Vật lý 12: Dòng điện xoay chiều",
                "tier": 2,
                "topics": ["Mạch RLC", "Công suất điện xoay chiều"],
            },
            {
                "id": "c11_huu_co",
                "name": "Hóa học 11: Đại cương hóa hữu cơ",
                "tier": 1,
                "topics": ["Cấu tạo nguyên tử", "Hiđrocacbon"],
            },
            {
                "id": "c12_este",
                "name": "Hóa học 12: Este và Điện phân",
                "tier": 2,
                "topics": ["Este và Lipit", "Điện phân dung dịch"],
            },
            {
                "id": "e11_grammar",
                "name": "Tiếng Anh 11: Ngữ pháp và Từ vựng",
                "tier": 1,
                "topics": ["Các thì cơ bản", "Mệnh đề quan hệ"],
            },
            {
                "id": "e12_reading",
                "name": "Tiếng Anh 12: Đọc hiểu và IELTS Reading",
                "tier": 2,
                "topics": ["Kỹ năng đọc hiểu", "Từ vựng học thuật"],
            },
        ],
        "edges": [
            {"from": "p11_co_hoc", "to": "p12_dien_xoay_chieu", "reason": "Nền tảng dao động"},
            {"from": "c11_huu_co", "to": "c12_este", "reason": "Nền tảng hữu cơ"},
            {"from": "e11_grammar", "to": "e12_reading", "reason": "Nền tảng ngữ pháp"},
        ],
    }

    phy_ids, _, phy_reasons, _, _ = _map_goal_to_courses_with_details(
        "k12_vn",
        "Ôn thi THPT Vật lý: mạch RLC và dòng điện xoay chiều",
        "basic",
        llm=None,
        framework=expanded_k12_framework,
    )
    assert phy_ids == ["p11_co_hoc", "p12_dien_xoay_chieu"]
    assert phy_reasons["p12_dien_xoay_chieu"]
    assert "dao động" not in phy_reasons["p11_co_hoc"].lower()

    # Single Vietnamese syllables ("điện", "nguyên", "pháp") must not cross-match unrelated subjects.
    electrolysis_ids, _, _, _, _ = _map_goal_to_courses_with_details(
        "k12_vn",
        "Hóa học: điện phân dung dịch và cấu tạo nguyên tử",
        "basic",
        llm=None,
        framework=expanded_k12_framework,
    )
    assert electrolysis_ids == ["c11_huu_co", "c12_este"]

    chem_ids, _, _, _, _ = _map_goal_to_courses_with_details(
        "k12_vn",
        "Ôn thi Hóa học 12 phần este và điện phân",
        "basic",
        llm=None,
        framework=expanded_k12_framework,
    )
    assert chem_ids == ["c11_huu_co", "c12_este"]

    eng_ids, _, _, _, _ = _map_goal_to_courses_with_details(
        "k12_vn",
        "Luyện thi Tiếng Anh THPT: ngữ pháp và đọc hiểu IELTS Reading",
        "basic",
        llm=None,
        framework=expanded_k12_framework,
    )
    assert eng_ids == ["e11_grammar", "e12_reading"]


def test_topic_graph_code_and_est_minutes_are_honored_when_present():
    from app.onboarding.diagnostic import DiagnosticSession, grade_diagnostic_session

    fw_with_graph = {
        "id": "it_cs",
        "nodes": [
            {
                "id": "web_dev",
                "code": "WEB201",
                "name": "Web Development",
                "tier": 2,
                "topics": ["HTML & CSS", "React State"],
                "topic_graph": {
                    "nodes": [
                        {"id": "t1", "title": "HTML & CSS", "est_minutes": 75},
                        {"id": "t2", "title": "React State", "est_minutes": 150},
                    ],
                    "edges": [
                        {"parent": "t1", "child": "t2", "reason": "DOM basics precede React state"}
                    ],
                },
            }
        ],
        "edges": [],
    }
    session = DiagnosticSession(
        diagnostic_id="diag_tg",
        track="it_cs",
        goal_text="Build React web apps",
        self_level="intermediate",
        weekly_hours=6.0,
        provider="offline",
        fallback_reason="not_configured",
        framework=fw_with_graph,
        mapped_course_ids=("web_dev",),
        questions=(),
        language="en",
    )
    graded = grade_diagnostic_session(session, [], today=FIXED_NOW.date())
    course = graded["program_map"]["courses"][0]
    assert course["code"] == "WEB201"
    by_title = {t.title: t.duration_minutes for t in course["paced_topics"]}
    assert by_title["HTML & CSS"] == 75
    assert by_title["React State"] == 150
    assert course["topic_graph_edges"] == (
        ("HTML & CSS", "React State", "DOM basics precede React state"),
    )


def test_llm_course_reasons_are_surfaced_when_provided():
    class ReasonLLM:
        def complete(self, prompt, **kwargs):
            return LLMResult(
                text=json.dumps(
                    {
                        "course_ids": ["db"],
                        "course_reasons": {
                            "db": "Directly teaches SQL and relational schema design for backend roles."
                        },
                    }
                ),
                input_tokens=10,
                output_tokens=20,
                cost_usd=0.0,
            )

    expanded, _, reasons, provider, _ = _map_goal_to_courses_with_details(
        "it_cs",
        "Backend SQL engineer",
        "intermediate",
        llm=ReasonLLM(),
    )
    assert provider == "llm"
    assert "db" in expanded
    assert reasons["db"] == "Directly teaches SQL and relational schema design for backend roles."
    # Prerequisite courses automatically receive prerequisite rationales.
    assert "prerequisite" in reasons["dsa"].lower()


# ---------------------------------------------------------------------------
# 4. Diagnostic results reshape the roadmap (same goal, different scores)
# ---------------------------------------------------------------------------


def test_same_goal_different_diagnostic_scores_reshape_roadmap_durations_and_mastery(
    app,
):
    app.state.now = lambda: FIXED_NOW
    key = _answer_key()
    shared_payload = {
        "track": "it_cs",
        "goal_text": "Learn data structures and algorithms",
        "self_level": "basic",
        "weekly_hours": 6,
        "target_deadline": "2027-01-15",
    }

    with TestClient(app) as client:
        # Learner A: gets every question wrong (explicit wrong choice).
        tok_a, uid_a = _register(client, "reshape_low@example.com")
        start_a = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok_a),
            json=shared_payload,
        ).json()
        answers_a = [
            {
                "question_id": q["id"],
                "selected_index": (key[q["id"]] + 1) % len(q["choices"]),
                "unsure": False,
            }
            for q in start_a["questions"]
        ]
        sub_a = client.post(
            f"/api/v1/onboarding/diagnostic/{start_a['diagnostic_id']}:submit",
            headers=_auth(tok_a),
            json={"answers": answers_a},
        )
        assert sub_a.status_code == 200, sub_a.text
        body_a = sub_a.json()

        # Learner B: answers DSA's 1st question right & 2nd wrong (partial course mastery),
        # and answers Tier-1 NMLT questions right!
        tok_b, uid_b = _register(client, "reshape_mid@example.com")
        start_b = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=_auth(tok_b),
            json=shared_payload,
        ).json()
        assert [q["id"] for q in start_b["questions"]] == [
            q["id"] for q in start_a["questions"]
        ]

        dsa_seen = 0
        answers_b = []
        correct_topic_b: tuple[str, str] | None = None
        wrong_topic_b: tuple[str, str] | None = None
        for q in start_b["questions"]:
            if q["course_code"] == "CS163":
                dsa_seen += 1
                if dsa_seen == 1:
                    answers_b.append(
                        {"question_id": q["id"], "selected_index": key[q["id"]], "unsure": False}
                    )
                    correct_topic_b = (q["course_code"], q["topic"])
                else:
                    answers_b.append(
                        {
                            "question_id": q["id"],
                            "selected_index": (key[q["id"]] + 1) % len(q["choices"]),
                            "unsure": False,
                        }
                    )
                    wrong_topic_b = (q["course_code"], q["topic"])
            elif q["course_code"] == "CS101":
                answers_b.append(
                    {"question_id": q["id"], "selected_index": key[q["id"]], "unsure": False}
                )
            else:
                answers_b.append(
                    {
                        "question_id": q["id"],
                        "selected_index": (key[q["id"]] + 1) % len(q["choices"]),
                        "unsure": False,
                    }
                )

        sub_b = client.post(
            f"/api/v1/onboarding/diagnostic/{start_b['diagnostic_id']}:submit",
            headers=_auth(tok_b),
            json={"answers": answers_b},
        )
        assert sub_b.status_code == 200, sub_b.text
        body_b = sub_b.json()

        # Every course includes a non-empty selection_reason.
        assert all(c["selection_reason"] for c in body_a["program_map"]["courses"])
        assert all(c["selection_reason"] for c in body_b["program_map"]["courses"])

        # Higher-scoring learner B needs measurably fewer total study hours than learner A.
        assert body_b["diagnostic_summary"]["score_pct"] > body_a["diagnostic_summary"]["score_pct"]
        assert (
            body_b["diagnostic_summary"]["estimated_total_hours"]
            < body_a["diagnostic_summary"]["estimated_total_hours"]
        )

        # Inspect persisted nodes for both learners.
        with app.state.database.sessions() as db:
            def _nodes_by_code_and_title(uid: str) -> dict[tuple[str, str], RoadmapNode]:
                courses = {
                    c.id: c.code
                    for c in db.query(Course).filter(Course.owner_id == uid).all()
                }
                roadmaps = db.query(Roadmap).filter(Roadmap.user_id == uid).all()
                rm_to_code = {r.id: courses[r.course_id] for r in roadmaps}
                nodes = (
                    db.query(RoadmapNode)
                    .filter(RoadmapNode.roadmap_id.in_(list(rm_to_code)))
                    .all()
                )
                return {(rm_to_code[n.roadmap_id], n.title): n for n in nodes}

            nodes_a = _nodes_by_code_and_title(uid_a)
            nodes_b = _nodes_by_code_and_title(uid_b)

            total_min_a = sum(n.duration_minutes or 0 for n in nodes_a.values())
            total_min_b = sum(n.duration_minutes or 0 for n in nodes_b.values())
            assert total_min_b < total_min_a

            # On partially-known DSA (1 right, 1 wrong), the right topic is marked known="tested"
            # with shortened duration, while the wrong topic gets extra review time + needs_review!
            assert correct_topic_b is not None and wrong_topic_b is not None
            dsa_correct_b = nodes_b[correct_topic_b]
            dsa_wrong_b = nodes_b[wrong_topic_b]
            dsa_same_topic_a = nodes_a[correct_topic_b]

            assert dsa_correct_b.known == "tested"
            assert dsa_correct_b.status == "verified_passed"
            assert dsa_wrong_b.known is None
            assert dsa_wrong_b.status == "needs_review"

            # Shortened duration for tested topic < normal untouched DSA topic < extra review wrong topic.
            untouched_dsa_b = next(
                n
                for (code, title), n in nodes_b.items()
                if code == "CS163"
                and (code, title) not in {correct_topic_b, wrong_topic_b}
            )
            assert dsa_correct_b.duration_minutes < untouched_dsa_b.duration_minutes
            assert untouched_dsa_b.duration_minutes < dsa_wrong_b.duration_minutes
            assert dsa_correct_b.duration_minutes < dsa_same_topic_a.duration_minutes


# ---------------------------------------------------------------------------
# 5. PR #575 revision regressions: modular helpers, goal bugs, pacing, DB CAS
# ---------------------------------------------------------------------------


def test_single_root_course_and_goal_mapping_regressions():
    from app.onboarding import map_goal_to_courses

    dm_ids, prov, _ = map_goal_to_courses("it_cs", "discrete math", "intermediate", llm=None)
    assert prov == "offline"
    assert dm_ids == ["discrete_math"]

    phy_ids, _, _ = map_goal_to_courses("k12_vn", "Vật lí 10 cơ học", "basic", llm=None)
    assert phy_ids == ["p10_co_hoc"]

    inf_ids, _, _ = map_goal_to_courses(
        "k12_vn", "Ôn thi THPT môn Tin học và Python", "basic", llm=None
    )
    assert inf_ids
    assert not any(cid.startswith(("m10_", "m11_", "m12_")) for cid in inf_ids)
    assert "inf10_python_co_ban" in inf_ids

    img_ids, _, _ = map_goal_to_courses(
        "it_cs", "Train a classification model for images", "intermediate", llm=None
    )
    assert "ml" in img_ids
    assert "oop" not in img_ids


def test_llm_goal_mapping_prompt_localizes_vi_and_raises_max_tokens():
    captured: dict = {}

    class CapturingLLM:
        def complete(self, prompt, **kwargs):
            captured["prompt"] = prompt
            captured["kwargs"] = kwargs
            return LLMResult(
                text=json.dumps(
                    {
                        "course_ids": ["db"],
                        "course_reasons": {"db": "Học SQL và thiết kế CSDL."},
                    }
                ),
                input_tokens=10,
                output_tokens=20,
                cost_usd=0.0,
            )

    expanded, _, reasons, provider, _ = _map_goal_to_courses_with_details(
        "it_cs",
        "Học cơ sở dữ liệu SQL",
        "intermediate",
        llm=CapturingLLM(),
    )
    assert provider == "llm"
    assert "db" in expanded
    assert reasons["db"] == "Học SQL và thiết kế CSDL."
    assert "name_vi" in captured["prompt"]
    assert "Vietnamese" in captured["prompt"]
    assert captured["kwargs"]["max_tokens"] == 768


def test_diagnostic_up_next_node_id_and_tier_labels_reuse():
    from app.onboarding import (
        DiagnosticSession,
        grade_diagnostic_session,
        load_domain_framework,
    )

    fw = load_domain_framework("k12_vn")
    assert fw is load_domain_framework("k12_vn")  # lru_cache hit

    session = DiagnosticSession(
        diagnostic_id="diag_upnext",
        track="k12_vn",
        goal_text="Vật lí 10",
        self_level="basic",
        weekly_hours=6.0,
        provider="offline",
        fallback_reason="not_configured",
        framework={
            "id": "k12_vn",
            "nodes": [
                {
                    "id": "c1",
                    "code": "P10",
                    "name": "Physics 10",
                    "tier": 1,
                    "topics": ["Topic 1", "Topic 2", "Topic 3"],
                }
            ],
            "edges": [],
        },
        mapped_course_ids=("c1",),
        questions=(),
        language="vi",
    )
    graded = grade_diagnostic_session(session, [], today=FIXED_NOW.date())
    assert all("Lớp 11" not in str(t["label"]) for t in graded["program_map"]["tiers"])

    # Simulate first topic already known so up_next points at topic #2, not hardcoded _1.
    from app.onboarding.diagnostic_bank import DiagnosticQuestion

    q1 = DiagnosticQuestion(
        id="q1",
        course_id="c1",
        course_code="P10",
        topic="Topic 1",
        tier=1,
        prompt="Q?",
        choices=("A", "B"),
        correct_index=0,
        origin="catalog",
        source_ref="ref",
        source_page=1,
        quote="quote",
        explanation="exp",
    )
    session_with_q = DiagnosticSession(
        diagnostic_id="diag_upnext_2",
        track="it_cs",
        goal_text="Course",
        self_level="basic",
        weekly_hours=6.0,
        provider="offline",
        fallback_reason="not_configured",
        framework={
            "id": "it_cs",
            "nodes": [
                {
                    "id": "c1",
                    "code": "C1",
                    "name": "Course 1",
                    "tier": 1,
                    "topics": ["Topic 1", "Topic 2"],
                }
            ],
            "edges": [],
        },
        mapped_course_ids=("c1",),
        questions=(q1, DiagnosticQuestion(**{**q1.__dict__, "id": "q2", "topic": "Topic 2"})),
        language="en",
    )
    graded_partial = grade_diagnostic_session(
        session_with_q,
        [
            {"question_id": "q1", "selected_index": 0, "unsure": False},
            {"question_id": "q2", "selected_index": 1, "unsure": False},
        ],
        today=FIXED_NOW.date(),
    )
    assert graded_partial["program_map"]["up_next"]["node_id"] == "nd_c1_2"
    assert graded_partial["program_map"]["up_next"]["title"] == "Topic 2"


def test_pace_program_courses_edge_cases():
    import math

    empty_res = pace_program_courses([], weekly_hours=math.nan, today=FIXED_NOW.date())
    assert empty_res.courses == {}
    assert empty_res.weekly_hours == 6.0
    assert empty_res.estimated_total_hours == 0.0
    assert empty_res.estimated_weeks == 0

    for bad_hours in (0, -4, math.nan, math.inf):
        res = pace_program_courses(
            [
                ProgramCoursePlanInput(
                    course_id="c1",
                    title="Empty",
                    tier=1,
                    topics=(),
                    known=False,
                ),
                ProgramCoursePlanInput(
                    course_id="c2",
                    title="Core",
                    tier=1,
                    topics=("Intro",),
                    known=False,
                ),
            ],
            weekly_hours=bad_hours,
            target_deadline="2026-08-01",
            today=FIXED_NOW.date(),
            language="en",
        )
        assert res.weekly_hours == 6.0
        assert res.courses["c1"].estimated_minutes == 0
        assert res.courses["c1"].estimated_hours == 0.0
        assert res.courses["c1"].scheduled_start_date is None
        assert res.courses["c1"].scheduled_end_date is None
        assert res.courses["c2"].scheduled_start_date == FIXED_NOW.date().isoformat()
        assert res.pacing_warning is not None
        assert "passed" in res.pacing_warning.lower()


def test_bloom_by_topic_title_helper():
    from types import SimpleNamespace

    from app.roadmap import bloom_by_topic_title

    outcomes = [
        SimpleNamespace(
            id="o1",
            code="CLO1",
            description="Analyze asymptotic algorithm complexity",
            bloom_level="analyze",
        ),
        SimpleNamespace(
            id="o2",
            code="CLO2",
            description="Evaluate algorithm complexity tradeoffs",
            bloom_level="evaluate",
        ),
    ]
    result = bloom_by_topic_title(["Algorithm complexity analysis", "Unrelated topic"], outcomes)
    assert result == {"Algorithm complexity analysis": "evaluate"}
    assert bloom_by_topic_title(["Anything"], []) == {}


def test_diagnostic_session_compact_storage_and_weekly_hours_clamping(app):
    from assistant.backend.diagnostic_repository import _decode_session, _encode_session
    from assistant.backend.models import DiagnosticSessionRow

    app.state.now = lambda: FIXED_NOW
    with TestClient(app) as client:
        tok_low, uid_low = _register(client, "clamp_low@example.com")
        start_low = _start_diagnostic(client, tok_low, weekly_hours=1)
        with app.state.database.sessions() as db:
            row = db.get(DiagnosticSessionRow, (uid_low, start_low["diagnostic_id"]))
            assert row is not None
            assert len(row.session.encode("utf-8")) < 10_000
            assert '"framework"' not in row.session
            decoded, prev_hours = _decode_session(row.session)
            assert prev_hours is None
            assert decoded.framework["nodes"]

        _submit_unsure(client, tok_low, start_low)
        prefs_low = client.get("/api/v1/me/learning-preferences", headers=_auth(tok_low))
        assert prefs_low.json()["weekly_hours"] == 2

        tok_high, _ = _register(client, "clamp_high@example.com")
        start_high = _start_diagnostic(client, tok_high, weekly_hours=50)
        _submit_unsure(client, tok_high, start_high)
        prefs_high = client.get("/api/v1/me/learning-preferences", headers=_auth(tok_high))
        assert prefs_high.json()["weekly_hours"] == 30

    # Custom framework dict differing from built-in is preserved on round-trip.
    from app.onboarding import DiagnosticSession

    custom_fw = {"id": "it_cs", "nodes": [{"id": "x", "name": "Custom", "tier": 1}], "edges": []}
    custom_sess = DiagnosticSession(
        diagnostic_id="diag_custom",
        track="it_cs",
        goal_text="Custom",
        self_level="basic",
        weekly_hours=5.0,
        provider="offline",
        fallback_reason="not_configured",
        framework=custom_fw,
        mapped_course_ids=("x",),
        questions=(),
    )
    encoded = _encode_session(custom_sess)
    assert '"framework"' in encoded
    rehydrated, _ = _decode_session(encoded)
    assert rehydrated.framework == custom_fw


# ---------------------------------------------------------------------------
# Whole-course hours, syllabus updates and everyday goal wording
# ---------------------------------------------------------------------------


def _four_credit_roadmap(client, token, weeks):
    course = client.post("/api/v1/courses", headers=_auth(token), json={"title": "DSA"}).json()["id"]
    body = {
        "raw_text": "\n".join(f"Week {w}: Topic {w}a, Topic {w}b" for w in range(1, weeks + 1)),
        "course_info": {"title": "DSA", "credits": 4},
        "assessments": [
            {"name": "Midterm", "weight": 40, "due_week": 8},
            {"name": "Final", "weight": 60, "due_week": weeks},
        ],
    }
    saved = client.post(f"/api/v1/courses/{course}/syllabus", headers=_auth(token), json=body)
    assert saved.status_code == 201, saved.text
    roadmap = client.post(f"/api/v1/courses/{course}/roadmap:generate", headers=_auth(token), json={})
    assert roadmap.status_code == 201, roadmap.text
    return course, body, roadmap.json()


@pytest.mark.parametrize(("weekly_hours", "weeks"), [(None, 10), (None, 15), (None, 16), (3, 15), (10, 15)])
def test_a_four_credit_syllabus_stays_between_40_and_120_hours(app, weekly_hours, weeks):
    with TestClient(app) as client:
        token, _ = _register(client, "term_hours@example.com")
        if weekly_hours:
            client.patch("/api/v1/me/learning-preferences", headers=_auth(token), json={"weekly_hours": weekly_hours})
        _, _, roadmap = _four_credit_roadmap(client, token, weeks)
    minutes = [n["duration_minutes"] for n in roadmap["nodes"] if n["type"] == "topic"]
    assert 40 <= sum(minutes) / 60 <= 120
    assert 60 not in minutes


@pytest.mark.parametrize(
    ("weeks", "added", "low", "high"),
    [
        (10, "\nWeek 11: New a, New b", 240, 240),  # 4 credits x 120 min, split over two topics
        (15, "\nWeek 16: New a, New b", 200, 240),  # a full course may pass its term total
        (15, ", New a", 150, 170),  # a third topic in the last week gets a third of it
    ],
)
def test_a_syllabus_update_times_only_the_new_topics(app, weeks, added, low, high):
    with TestClient(app) as client:
        token, _ = _register(client, "update_minutes@example.com")
        course, body, roadmap = _four_credit_roadmap(client, token, weeks)
        body["raw_text"] += added
        assert client.put(f"/api/v1/courses/{course}/syllabus", headers=_auth(token), json=body).is_success
        url = f"/api/v1/roadmaps/{roadmap['id']}/syllabus-changes"
        changes = client.get(url, headers=_auth(token)).json()["changes"]
        applied = client.post(f"{url}:apply", headers=_auth(token), json={"accept": [c["key"] for c in changes]})
        assert applied.status_code == 200, applied.text
    minutes = {n["title"]: n["duration_minutes"] for n in applied.json()["nodes"]}
    before = {n["title"]: n["duration_minutes"] for n in roadmap["nodes"]}
    new = {title: value for title, value in minutes.items() if title not in before}
    assert new and all(low <= value <= high for value in new.values()), new
    assert {title: minutes[title] for title in before} == before


def test_the_term_cap_is_exact_and_ignores_unusable_credits():
    course = {str(i): 500 + i for i in range(17)}
    assert sum(within_term(course, 4).values()) == 4 * 120 * 15
    for credits in (None, 0, float("nan"), float("inf")):
        assert within_term(course, credits) == course
    roadmap = build_roadmap([{"title": f"T{w}", "week": w} for w in range(1, 21)], credits=4)
    assert sum(node.duration_minutes for node in roadmap.nodes if node.kind == "topic") == 7200


@pytest.mark.parametrize("weekly_hours", [2, 3, 4, 6, 10, 20])
def test_a_topic_never_starts_in_a_week_after_it_is_due(weekly_hours):
    topics = tuple(f"T{i}" for i in range(12))
    course = ProgramCoursePlanInput(
        course_id="c", title="C", tier=1, topics=topics, known=False,
        topic_base_minutes=dict.fromkeys(topics, 310),
    )
    paced = pace_program_courses([course], weekly_hours=weekly_hours).courses["c"].topics
    assert paced[0].week == 1
    assert all(topic.week <= topic.program_week for topic in paced)
    # Each topic starts in the week the one before it ends, or the week after.
    assert all(0 <= after.week - before.program_week <= 1 for before, after in pairwise(paced))


@pytest.mark.parametrize(
    ("goal", "course_id"),
    [
        ("Học làm website bán hàng", "web_dev"),
        ("Tạo website cá nhân", "web_dev"),
        ("Ethical hacking and penetration testing", "info_security"),
        ("Trở thành hacker mũ trắng", "info_security"),
    ],
)
def test_offline_mapping_understands_everyday_wording(goal, course_id):
    assert course_id in _map_goal_to_courses_with_details("it_cs", goal, "intermediate")[1]


def test_offline_mapping_ignores_the_same_words_in_other_goals():
    with pytest.raises(GoalNotCoveredError):
        _map_goal_to_courses_with_details("it_cs", "Growth hacking cho startup", "intermediate")
    for goal in ("Đọc website tài liệu để học SQL", "Tôi không muốn học website, chỉ muốn học máy học"):
        assert "web_dev" not in _map_goal_to_courses_with_details("it_cs", goal, "intermediate")[0]


def test_only_a_self_paced_topic_opens_earlier_than_its_week():
    due = datetime(2030, 3, 1, tzinfo=UTC)
    goal_topic = RoadmapNode(type="topic", week=1, due_at=due, duration_minutes=480)
    assert lead_weeks(goal_topic, 3) == 4  # 8 hours at 3 h/week: three weeks and one spare
    assert lead_weeks(goal_topic, 10) == 2
    assert lead_weeks(goal_topic, None) == 1
    assert lead_weeks(RoadmapNode(type="topic", week=1, duration_minutes=480), 3) == 1
    assert lead_weeks(RoadmapNode(type="milestone", due_at=due, duration_minutes=480), 3) == 1
    assert task_release_at(1, due, lead_weeks=4) == due - 4 * WEEK
    assert task_release_at(1, due) == due - WEEK


def test_a_goal_roadmap_fits_the_hours_the_learner_asked_for(app):
    with TestClient(app) as client:
        token, _ = _register(client, "fits557@example.com")
        evenings = [datetime(2030, 1, 7, 18) + timedelta(days=day) for day in range(84)]
        windows = [
            {"starts_at": f"{start.isoformat()}+07:00",
             "ends_at": f"{(start + timedelta(minutes=90)).isoformat()}+07:00"}
            for start in evenings if start.weekday() < 4
        ]
        saved = client.put("/api/v1/availability", headers=_auth(token), json={"windows": windows})
        assert saved.is_success, saved.text
        started = client.post(
            "/api/v1/onboarding/diagnostic:start", headers=_auth(token),
            json={"track": "it_cs", "goal_text": "Học cấu trúc dữ liệu và giải thuật",
                  "self_level": "intermediate", "weekly_hours": 6},
        ).json()
        program = client.post(
            f"/api/v1/onboarding/diagnostic/{started['diagnostic_id']}:submit",
            headers=_auth(token),
            json={"answers": [{"question_id": question["id"], "selected_index": 0, "unsure": True}
                              for question in started["questions"]]},
        ).json()["program_map"]
        roadmap_id = program["courses"][0]["roadmap_id"]
        plan = client.post(
            f"/api/v1/roadmaps/{roadmap_id}:schedule",
            headers=_auth(token), json={"max_daily_minutes": 180},
        )
        assert plan.is_success, plan.text
        assert plan.json()["unscheduled"] == []
