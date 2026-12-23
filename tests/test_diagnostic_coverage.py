"""Every framework course can be assessed by the onboarding diagnostic (#557)."""

import json

import pytest

from app.llm import LLMResult
from app.onboarding.diagnostic import (
    _DIAGNOSTIC_BANK,
    _DIAGNOSTIC_BANK_EN,
    MIN_QUESTIONS_TO_SKIP_COURSE,
    DiagnosticQuestion,
    grade_diagnostic_session,
    load_domain_framework,
    start_diagnostic_session,
)
from app.onboarding.diagnostic_bank import validate_diagnostic_question_source

_BANKS = {
    ("it_cs", "vi"): _DIAGNOSTIC_BANK["it_cs"],
    ("it_cs", "en"): _DIAGNOSTIC_BANK_EN["it_cs"],
    ("k12_vn", "vi"): _DIAGNOSTIC_BANK["k12_vn"],
}
_GOALS = {"vi": "Tôi muốn học môn này", "en": "I want to learn this course"}
_COURSES = [
    (track, lang, node["id"])
    for track, lang in _BANKS
    for node in load_domain_framework(track)["nodes"]
]
_QUESTIONS = [
    pytest.param(q, id=q.id)
    for bank in _BANKS.values()
    for q in bank
]
# The 19 courses added in #557/#618 each have >= MIN_QUESTIONS_TO_SKIP_COURSE entries.
# Pre-existing courses (11 IT/CS with 1-2 entries and 9 K-12 Math with 1 entry) are tracked separately.
_MULTI_QUESTION_COURSES = {
    "discrete_math",
    "comp_networks",
    "computer_systems",
    "software_eng",
    "web_dev",
    "info_security",
    "cloud_devops",
    "p10_co_hoc",
    "p11_dao_dong_dien",
    "p12_nhiet_tu_hat_nhan",
    "c10_cau_tao_lien_ket",
    "c11_can_bang_huu_co",
    "c12_ester_dien_hoa",
    "inf10_mang_python",
    "inf11_csdl_thuat_toan",
    "inf12_mang_web_ai",
    "eng10_nen_tang",
    "eng11_giao_tiep_hoc_thuat",
    "eng12_on_tap_nang_cao",
}


class _StubLLM:
    def __init__(self, course_id: str) -> None:
        self._course_id = course_id

    def complete(self, prompt, **kwargs):
        return LLMResult(
            text=json.dumps({"course_ids": [self._course_id]}),
            input_tokens=10,
            output_tokens=10,
            cost_usd=0.0,
        )


def _start(track: str, lang: str, course_id: str, level: str = "basic"):
    session = start_diagnostic_session(
        track=track, goal_text=_GOALS[lang], self_level=level, llm=_StubLLM(course_id)
    )
    assert (session.language, session.provider) == (lang, "llm")
    return session


@pytest.mark.parametrize("level", ["basic", "intermediate", "advanced"])
@pytest.mark.parametrize(("track", "lang", "course_id"), _COURSES)
def test_every_framework_course_appears_in_a_diagnostic_session(track, lang, course_id, level):
    session = _start(track, lang, course_id, level)
    assert course_id in {q.course_id for q in session.questions}


@pytest.mark.parametrize("q", _QUESTIONS)
def test_formative_question_is_cited_and_does_not_leak_its_answer(q):
    assert q.source_ref and q.source_page >= 1
    assert q.quote.strip() and len(q.quote) <= 300  # ADR 004 quote limit
    assert len(set(q.choices)) == 4 and 0 <= q.correct_index < 4
    assert q.public_quote and q.public_quote != q.quote
    assert q.choices[q.correct_index].casefold() not in q.public_quote.casefold()


def test_courses_with_formative_questions_have_enough_in_the_bank_to_be_skipped():
    """The 19 courses added in #557/#618 hold enough; a session may still ask fewer (next test)."""
    for bank in _BANKS.values():
        present = {q.course_id for q in bank} & _MULTI_QUESTION_COURSES
        for course_id in present:
            assert sum(q.course_id == course_id for q in bank) >= MIN_QUESTIONS_TO_SKIP_COURSE


@pytest.mark.parametrize("q", _QUESTIONS)
def test_every_bank_entry_cites_a_registered_catalog_source(q):
    validate_diagnostic_question_source(q)


def test_unregistered_source_fails_bank_validation():
    bad = DiagnosticQuestion(
        id="dq_bad",
        course_id="nmlt",
        course_code="CS101",
        topic="Test",
        tier=1,
        prompt="Prompt?",
        choices=("a", "b", "c", "d"),
        correct_index=0,
        origin="ai_formative",
        source_provider="unregistered_publisher",
        source_ref="Unregistered Book §1",
        source_page=1,
        quote="Some quote.",
        public_quote="Other quote.",
        explanation="Explanation.",
    )
    with pytest.raises(ValueError, match="not registered"):
        validate_diagnostic_question_source(bad)

    catalog_entry = DiagnosticQuestion(
        id="dq_cat",
        course_id="nmlt",
        course_code="CS101",
        topic="Test",
        tier=1,
        prompt="Prompt?",
        choices=("a", "b", "c", "d"),
        correct_index=0,
        origin="catalog",
        source_provider="mit_ocw",
        source_ref="MIT 6.006 Lecture 3",
        source_page=1,
        quote="Some quote.",
        public_quote="Other quote.",
        explanation="Explanation.",
    )
    with pytest.raises(ValueError, match="disallowed"):
        validate_diagnostic_question_source(catalog_entry)


@pytest.mark.parametrize(
    ("track", "lang", "course_id"),
    [
        ("it_cs", "vi", "discrete_math"),
        ("it_cs", "en", "computer_systems"),
        ("k12_vn", "vi", "p10_co_hoc"),
    ],
)
def test_all_right_answers_mark_a_course_with_few_prerequisites_known(track, lang, course_id):
    """Not every course can be skipped: a session asks one question per mapped course first, so one
    with many prerequisites (web_dev, info_security, cloud_devops) gets fewer than it needs."""
    session = _start(track, lang, course_id)
    graded = grade_diagnostic_session(
        session,
        answers=[
            {"question_id": q.id, "selected_index": q.correct_index, "unsure": False}
            for q in session.questions
        ],
    )
    assert course_id in graded["known_course_ids"]
