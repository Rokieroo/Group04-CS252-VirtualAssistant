"""Every framework course can be assessed by the onboarding diagnostic (#557)."""

import json

import pytest

from app.llm import LLMResult
from app.onboarding.diagnostic import (
    _DIAGNOSTIC_BANK,
    _DIAGNOSTIC_BANK_EN,
    MIN_QUESTIONS_TO_SKIP_COURSE,
    grade_diagnostic_session,
    load_domain_framework,
    start_diagnostic_session,
)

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
    if q.origin == "ai_formative"
]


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
    """The bank holds enough; a session may still ask fewer (see the next test)."""
    for bank in _BANKS.values():
        for course_id in {q.course_id for q in bank if q.origin == "ai_formative"}:
            assert sum(q.course_id == course_id for q in bank) >= MIN_QUESTIONS_TO_SKIP_COURSE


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
