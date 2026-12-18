"""Stage Check asks about the subject, not a contents page or the syllabus (issue #532)."""

import json

import pytest

from app.formative import is_meta_question, is_overview_page
from app.formative.generator import (
    SourcePassage,
    _build_llm_prompt,
    generate_formative_questions,
)
from app.llm import FakeLLM

CONTENTS = """Chapter 2 Derivatives
Contents
2.1 Derivatives and rates of change ........ 45
2.2 The derivative as a function ........ 52
2.3 Differentiation formulas ........ 60
2.4 The chain rule ........ 68"""

CONTENTS_NO_HEADING = """2.1 Derivatives and rates of change 45
2.2 The derivative as a function 52
2.3 Differentiation formulas 60
2.4 The chain rule 68
2.5 Implicit differentiation 75"""

SYLLABUS = """Course description: This course covers limits, derivatives and integrals.
Course learning outcomes: CLO1 compute derivatives with the chain rule.
Textbooks: Stewart, Calculus."""

LESSON = """The chain rule states that the derivative of f(g(x)) is f'(g(x)) times g'(x).
To differentiate sin(x^2), treat x^2 as the inner function g(x).
The derivative of the outer function sin is cos, so the result is 2x cos(x^2)."""

EXERCISES = """1. Find f'(2) when f(x) = x^3 + 4
2. Differentiate sin(3x) at x = 0
3. Compute the slope of y = 2x + 1 at x = 5
4. Find the derivative of ln(x) at x = 1"""


@pytest.mark.parametrize(
    ("text", "ref"),
    [
        (CONTENTS, "Chapter 2.pdf · p.2"),
        (CONTENTS_NO_HEADING, "Chapter 2.pdf · p.2"),
        (SYLLABUS, "notes.pdf · p.1"),
        (LESSON, "Course syllabus_APCS_MTH251_HK1.2526.docx · p.2"),
        ("Mục lục\nBài 1 Giới hạn 5\nBài 2 Đạo hàm 12", "Toán 11.pdf · p.3"),
    ],
)
def test_contents_and_syllabus_pages_are_overview(text, ref):
    assert is_overview_page(text, ref)


@pytest.mark.parametrize("text", [LESSON, EXERCISES])
def test_lessons_and_exercises_are_not_overview(text):
    assert not is_overview_page(text, "Chapter 2.pdf · p.7")


@pytest.mark.parametrize(
    "prompt",
    [
        ("According to the Chapter 2 table of contents, which topic immediately follows "
        "'Derivatives and rate of change'?"),
        "According to the course syllabus, Newton's method is used to solve an equation.",
        "In Chapter 3, section 3.5 is titled 'The ____ rule'.",
        "Which specific techniques are mentioned in the syllabus for computing integrals?",
        "Theo đề cương, chương 2 học những nội dung nào?",
    ],
)
def test_questions_about_the_document_are_meta(prompt):
    assert is_meta_question(prompt)


@pytest.mark.parametrize(
    "prompt",
    [
        "What is the derivative of sin(x^2) by the chain rule?",
        "Which rule gives the derivative of a composite function f(g(x))?",
        "Theo quy tắc chuỗi, đạo hàm của sin(x^2) là gì?",
    ],
)
def test_questions_about_the_subject_are_kept(prompt):
    assert not is_meta_question(prompt)


def _passage(ref, page, text, source_id):
    return SourcePassage(source_ref=ref, source_page=page, text=text, source_id=source_id)


PASSAGES = [
    _passage("Chapter 2.pdf · p.2", 2, CONTENTS, "toc"),
    _passage("Course syllabus_MTH251.docx · p.2", 2, SYLLABUS, "syl"),
    _passage("Chapter 2.pdf · p.9", 9, LESSON, "lesson"),
]


def test_llm_prompt_shows_lesson_pages_before_contents_and_syllabus():
    from app.formative.generator import _content_first

    system, _, prompt = _build_llm_prompt(
        "Derivatives and Chain Rule", _content_first(PASSAGES), count=4,
        language="en", mode="mcq",
    )
    assert "table of contents" in system
    assert prompt.index("ref=Chapter 2.pdf · p.9") < prompt.index("ref=Chapter 2.pdf · p.2")


def _item(prompt, quote, answer, ref="Chapter 2.pdf · p.9", page=9):
    choices = [answer, "the quotient rule", "the power rule"]
    return {"prompt": prompt, "choices": choices, "correct_index": 0, "source_page": page,
            "source_ref": ref, "quote": quote, "explanation": "From the lesson."}


def test_llm_questions_about_headings_are_dropped(monkeypatch):
    quote = "The chain rule states that the derivative of f(g(x)) is f'(g(x)) times g'(x)."
    items = [
        _item("Which rule gives the derivative of f(g(x)) as f'(g(x)) times g'(x)?",
              quote, "The chain rule"),
        _item("According to the Chapter 2 table of contents, which section covers the chain "
              "rule?", "2.4 The chain rule ........ 68", "The chain rule",
              ref="Chapter 2.pdf · p.2", page=2),
        _item("In Chapter 2, section 2.4 is titled 'The ____ rule'.",
              "2.4 The chain rule ........ 68", "chain", ref="Chapter 2.pdf · p.2", page=2),
    ]
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    llm = FakeLLM({"": json.dumps({"questions": items})})
    result = generate_formative_questions(
        "Derivatives and Chain Rule", PASSAGES, llm=llm, language="en", count=4
    )
    assert result.questions
    assert not any(is_meta_question(q.prompt) for q in result.questions)


def test_offline_questions_never_blank_a_contents_line():
    result = generate_formative_questions(
        "Derivatives and Chain Rule", PASSAGES, llm=None, language="en", count=4
    )
    assert result.questions
    assert not any("........" in q.prompt for q in result.questions)
