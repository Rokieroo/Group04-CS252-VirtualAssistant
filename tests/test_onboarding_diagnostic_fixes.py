"""Regression tests for onboarding diagnostic fixes (PR #372)."""
from __future__ import annotations

import json

import pytest

from app.llm import LLMResult
from app.onboarding.diagnostic import (
    _DIAGNOSTIC_BANK,
    DiagnosticQuestion,
    DiagnosticSession,
    grade_diagnostic_session,
    load_domain_framework,
    start_diagnostic_session,
)


def test_second_pass_fills_from_mapped_subjects_without_pulling_unmapped_courses():
    class StubLLM:
        def __init__(self, course_ids: list[str]) -> None:
            self._course_ids = course_ids

        def complete(self, prompt, **kwargs):
            return LLMResult(
                text=json.dumps({"course_ids": self._course_ids}),
                input_tokens=10,
                output_tokens=10,
                cost_usd=0.0,
            )

    # dsa expands with prereqs to (nmlt, ktlt, dsa) -> 6 mapped questions in bank.
    # Even for self_level="advanced", unmapped tier-3 courses (db, os) must NOT be pulled.
    for level in ("basic", "intermediate", "advanced"):
        session = start_diagnostic_session(
            track="it_cs",
            goal_text="Algorithms and data structures",
            self_level=level,
            llm=StubLLM(["dsa"]),
        )
        assert set(session.mapped_course_ids) == {"nmlt", "ktlt", "dsa"}
        assert 5 <= len(session.questions) <= 8
        assert len(session.questions) == 6
        assert {q.course_id for q in session.questions} <= set(session.mapped_course_ids)

    # 4 mapped courses (nmlt, ktlt, dsa, oop) -> 7 mapped questions; fill stops at 7 with zero unmapped.
    session_four = start_diagnostic_session(
        track="it_cs",
        goal_text="OOP and DSA",
        self_level="advanced",
        llm=StubLLM(["dsa", "oop"]),
    )
    assert set(session_four.mapped_course_ids) == {"nmlt", "ktlt", "dsa", "oop"}
    assert len(session_four.questions) == 7
    assert {q.course_id for q in session_four.questions} <= set(session_four.mapped_course_ids)


def test_small_mapped_pool_stays_scoped_without_unmapped_questions_or_subject_drift():
    class TwoCourseLLM:
        def __init__(self, course_ids: list[str]) -> None:
            self._course_ids = course_ids

        def complete(self, prompt, **kwargs):
            return LLMResult(
                text=json.dumps({"course_ids": self._course_ids}),
                input_tokens=10,
                output_tokens=10,
                cost_usd=0.0,
            )

    # Only 2 mapped courses in k12_vn (2 questions in bank): no unmapped subjects added.
    k12_session = start_diagnostic_session(
        track="k12_vn",
        goal_text="Lượng giác và dãy số",
        self_level="basic",
        llm=TwoCourseLLM(["m11_luong_giac", "m11_day_so"]),
    )
    assert k12_session.mapped_course_ids == ("m11_luong_giac", "m11_day_so")
    assert len(k12_session.questions) == 2
    assert {q.course_id for q in k12_session.questions} == {"m11_luong_giac", "m11_day_so"}

    # Only 2 mapped courses in it_cs (4 questions in bank): stays strictly within mapped courses.
    it_session = start_diagnostic_session(
        track="it_cs",
        goal_text="C basics and recursion",
        self_level="basic",
        llm=TwoCourseLLM(["nmlt", "ktlt"]),
    )
    assert it_session.mapped_course_ids == ("nmlt", "ktlt")
    assert len(it_session.questions) == 4
    assert {q.course_id for q in it_session.questions} == {"nmlt", "ktlt"}


def test_grade_diagnostic_score_pct_reflects_only_mapped_reported_courses():
    framework = load_domain_framework("it_cs")
    mapped_q = _DIAGNOSTIC_BANK["it_cs"][0]  # nmlt
    unmapped_q = _DIAGNOSTIC_BANK["it_cs"][-1]  # os
    assert mapped_q.course_id == "nmlt"
    assert unmapped_q.course_id == "os"

    session = DiagnosticSession(
        diagnostic_id="diag_consistency",
        track="it_cs",
        goal_text="Intro programming",
        self_level="basic",
        weekly_hours=6.0,
        provider="offline",
        fallback_reason="not_configured",
        framework=framework,
        mapped_course_ids=("nmlt",),
        questions=(mapped_q, unmapped_q),
    )

    graded = grade_diagnostic_session(
        session,
        answers=[
            {"question_id": mapped_q.id, "selected_index": mapped_q.correct_index, "unsure": False},
            {"question_id": unmapped_q.id, "selected_index": (unmapped_q.correct_index + 1) % 4, "unsure": False},
        ],
    )
    assert graded["diagnostic_summary"]["score_pct"] == 100.0
    assert [b["area"] for b in graded["diagnostic_summary"]["skill_bands"]] == [
        "Introduction to Programming (NMLT)"
    ]
    # One right answer proves its topic, not the course (#583).
    assert graded["known_course_ids"] == []
    (course,) = graded["program_map"]["courses"]
    assert course["framework_course_id"] == "nmlt"
    assert course["tested_topics"] == (mapped_q.topic,)
    assert course["status"] == "in_progress"


@pytest.mark.parametrize(
    ("qid", "forbidden_substrings"),
    [
        ("dq_nmlt_1", ("multiplies", "n^2")),
        ("dq_nmlt_2", ("constant time", "base address", "O(1)")),
        ("dq_ktlt_1", ("leaking memory", "memory leak")),
        ("dq_ktlt_2", ("base case", "trường hợp cơ sở")),
        ("dq_dsa_1", ("Theta(lg n)", "halves", "O(log n)")),
        ("dq_dsa_2", ("Breadth-first", "BFS")),
        ("dq_oop_1", ("Dynamic polymorphism", "Đa hình động")),
        ("dq_db_1", ("redundancy", "update anomalies")),
        ("dq_os_1", ("heap memory", "open files", "separate registers")),
        ("dq_m11_lg", ("[-1; 1]", "tập giá trị")),
        ("dq_m11_ds", ("(n - 1)d", "19")),
        ("dq_m11_gh", ("= 1",)),
        ("dq_m11_dh", ("n x^{n-1}", "bằng 0", "3x^2")),
        ("dq_m11_hkg", ("hai đường thẳng cắt nhau",)),
        ("dq_m11_xs", ("P(A) · P(B)", "P(AB)")),
        ("dq_m12_ks", ("đồng biến",)),
        ("dq_m12_tp", ("e^x + C", "x^2 + C")),
        ("dq_m12_oxyz", ("n = (A; B; C)", "(2; -3; 1)")),
    ],
)
def test_public_dict_retains_citations_without_leaking_answers(qid, forbidden_substrings):
    all_questions = {
        q.id: q for qs in _DIAGNOSTIC_BANK.values() for q in qs
    }
    q = all_questions[qid]
    payload = q.public_dict()

    assert payload["origin"] == q.origin
    assert payload["source_id"] == q.source_ref
    assert payload["location"] == f"p. {q.source_page}"
    assert payload["source_ref"] == q.source_ref
    assert payload["source_page"] == q.source_page
    assert isinstance(payload["quote"], str) and payload["quote"].strip()
    assert "correct_index" not in payload
    assert "explanation" not in payload

    quote_cf = payload["quote"].casefold()
    correct_choice = q.choices[q.correct_index].strip().casefold()
    assert correct_choice not in quote_cf
    for forbidden in forbidden_substrings:
        assert forbidden.casefold() not in quote_cf


def test_public_dict_sanitizes_custom_question_quote_without_public_quote():
    custom = DiagnosticQuestion(
        id="dq_custom",
        course_id="nmlt",
        course_code="CS101",
        topic="Mảng một chiều",
        tier=1,
        prompt="Độ phức tạp truy cập phần tử mảng?",
        choices=("O(1)", "O(n)", "O(log n)", "O(n^2)"),
        correct_index=0,
        origin="catalog",
        source_ref="Test Source §1",
        source_page=12,
        quote="Array access takes O(1) time.",
        explanation="O(1) direct indexing.",
    )
    payload = custom.public_dict()
    assert payload["source_ref"] == "Test Source §1"
    assert payload["source_page"] == 12
    assert payload["quote"]
    assert "O(1)" not in payload["quote"]


@pytest.mark.parametrize(
    "goal_text",
    [
        "Ôn thi THPT Quốc gia môn Toán, đặc biệt là hình học không gian Oxyz",
        "THPT Mathematics Oxyz",
    ],
)
def test_explicit_goal_course_oxyz_prioritized_over_8_course_cap_with_prereqs(goal_text):
    expected_topological = tuple(
        n["id"]
        for n in load_domain_framework("k12_vn")["nodes"]
        if n.get("subject", "math") == "math"
    )
    assert len(expected_topological) > 8
    assert expected_topological[-1] == "m12_oxyz"

    session = start_diagnostic_session(
        track="k12_vn",
        goal_text=goal_text,
        self_level="basic",
        llm=None,
    )
    assert session.mapped_course_ids == expected_topological
    assert 5 <= len(session.questions) <= 8
    assert len(session.questions) == 8

    selected_courses = {q.course_id for q in session.questions}
    assert "m12_oxyz" in selected_courses
    assert "m11_hinh_khong_gian" in selected_courses
    # Prerequisite foundation courses are also covered within the 8-question limit.
    assert len(selected_courses - {"m12_oxyz", "m11_hinh_khong_gian"}) == 6


def test_llm_explicit_goal_courses_prioritized_when_expanded_exceeds_eight():
    class OxyzLLM:
        def complete(self, prompt, **kwargs):
            return LLMResult(
                text=json.dumps(
                    {
                        "course_ids": [
                            "m12_khao_sat_ham_so",
                            "m12_nguyen_ham_tich_phan",
                            "m12_oxyz",
                            "m11_xac_suat",
                        ]
                    }
                ),
                input_tokens=10,
                output_tokens=10,
                cost_usd=0.0,
            )

    expected_topological = tuple(
        n["id"]
        for n in load_domain_framework("k12_vn")["nodes"]
        if n.get("subject", "math") == "math"
    )
    session = start_diagnostic_session(
        track="k12_vn",
        goal_text="Ôn thi THPT Toán 12 và xác suất, trọng tâm Oxyz",
        self_level="intermediate",
        llm=OxyzLLM(),
    )
    assert session.mapped_course_ids == expected_topological
    assert 5 <= len(session.questions) <= 8
    assert len(session.questions) == 8

    selected_courses = {q.course_id for q in session.questions}
    assert {
        "m12_khao_sat_ham_so",
        "m12_nguyen_ham_tich_phan",
        "m12_oxyz",
        "m11_xac_suat",
    }.issubset(selected_courses)
    # Remaining 4 slots cover prerequisite courses in topological mapped_course_ids order.
    assert {"m11_luong_giac", "m11_day_so", "m11_gioi_han", "m11_dao_ham"}.issubset(
        selected_courses
    )


def test_tier2_stays_locked_when_prereq_unsatisfied_and_up_next_prefers_in_progress():
    framework = load_domain_framework("it_cs")
    bank = {q.course_id: q for q in _DIAGNOSTIC_BANK["it_cs"]}
    nmlt_q = bank["nmlt"]
    ktlt_q = bank["ktlt"]
    session = DiagnosticSession(
        diagnostic_id="diag_prereq_lock",
        track="it_cs",
        goal_text="Programming fundamentals",
        self_level="basic",
        weekly_hours=6.0,
        provider="offline",
        fallback_reason="not_configured",
        framework=framework,
        mapped_course_ids=("nmlt", "ktlt"),
        questions=(nmlt_q, ktlt_q),
    )

    # Wrong on nmlt (Tier 1), 1 right answer on ktlt (Tier 2): ktlt must stay locked.
    locked_res = grade_diagnostic_session(
        session,
        answers=[
            {"question_id": nmlt_q.id, "selected_index": (nmlt_q.correct_index + 1) % 4},
            {"question_id": ktlt_q.id, "selected_index": ktlt_q.correct_index},
        ],
    )
    by_id = {c["framework_course_id"]: c for c in locked_res["program_map"]["courses"]}
    assert by_id["nmlt"]["status"] == "available"
    assert by_id["ktlt"]["status"] == "locked"
    assert locked_res["program_map"]["up_next"]["course_id"] == "crs_nmlt"

    # Right on nmlt (1 right -> in_progress, unlocks ktlt) and skip ktlt: up_next picks nmlt.
    in_prog_res = grade_diagnostic_session(
        session,
        answers=[
            {"question_id": nmlt_q.id, "selected_index": nmlt_q.correct_index},
            {"question_id": ktlt_q.id, "selected_index": None, "unsure": True},
        ],
    )
    by_id = {c["framework_course_id"]: c for c in in_prog_res["program_map"]["courses"]}
    assert by_id["nmlt"]["status"] == "in_progress"
    assert by_id["ktlt"]["status"] == "available"
    assert in_prog_res["program_map"]["up_next"]["course_id"] == "crs_nmlt"
