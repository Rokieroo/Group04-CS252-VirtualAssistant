"""Stage Check asks about the subject, not a contents page or the syllabus (issue #532)."""

import json
import unicodedata

import pytest
from conftest import register

from app.formative import (
    content_first,
    is_contents_line,
    is_meta_question,
    is_overview_page,
)
from app.formative.generator import (
    SourcePassage,
    _build_llm_prompt,
    generate_formative_questions,
)
from app.llm import FakeLLM
from assistant.backend.formative_repository import _node_passages
from assistant.backend.models import Source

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
        (LESSON, unicodedata.normalize("NFD", "Đề cương MTH251.docx · p.1")),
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
        "Mục 2.4 có tên là gì?",
        "Chương 3 có tiêu đề là gì?",
        "What is the title of section 2.3?",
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
        "Quy tắc đạo hàm hàm hợp có tên là gì?",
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
    assert is_contents_line("2.4 The chain rule ........ 68")
    assert not is_contents_line("1. Find f(2) when x = 4")
    result = generate_formative_questions(
        "Derivatives and Chain Rule", PASSAGES, llm=None, language="en", count=4
    )
    assert result.questions
    assert not any("........" in q.prompt for q in result.questions)


def test_offline_fallback_prefers_lesson_over_keyword_dense_syllabus():
    dense_syllabus = (
        "Course description: Overview of calculus concepts and assessment policies.\n"
        "Course learning outcomes: Apply derivatives, chain rule, implicit differentiation, "
        "and parametric slopes across composite functions.\n"
        "Textbooks: Stewart, Calculus."
    )
    lesson_body = (
        "The tangent slope measures the instantaneous rate of change along a smooth curve.\n"
        "To differentiate sin(x^2), treat x^2 as the inner function g(x) before multiplying.\n"
        "The outer cosine factor combines with the inner factor to yield 2x cos(x^2)."
    )
    passages = [
        _passage("Course syllabus_MTH251.docx · p.2", 2, dense_syllabus, "syl"),
        _passage("Chapter 2.pdf · p.9", 9, lesson_body, "lesson"),
    ]
    assert [p.source_id for p in content_first(passages)] == ["lesson", "syl"]
    result = generate_formative_questions(
        "Derivatives Chain Rule Implicit Differentiation",
        passages,
        llm=None,
        language="en",
        count=3,
    )
    assert len(result.questions) == 3
    assert {q.source_id for q in result.questions} == {"lesson"}


def test_node_passages_ranks_material_ahead_of_higher_hit_contents_and_syllabus(app, client):
    token = register(client, email="passages@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Calculus", "code": "MTH251", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Derivatives Chain Rule Differentiation", "week": 2, "type": "topic"}
            ]
        },
    ).json()
    node_id = rm["nodes"][0]["id"]
    with app.state.database.sessions() as db:
        db.add_all(
            [
                Source(
                    id="src-toc",
                    course_id=course["id"],
                    kind="material",
                    file_name="Chapter 2.pdf",
                    page=2,
                    text=CONTENTS,
                ),
                Source(
                    id="src-syl",
                    course_id=course["id"],
                    kind="syllabus",
                    file_name="Course syllabus_MTH251.docx",
                    page=1,
                    text=(
                        "Course description: Derivatives, chain rule, differentiation formulas.\n"
                        "Course learning outcomes: Apply derivatives and chain rule "
                        "differentiation.\n"
                        "Textbooks: Stewart, Calculus."
                    ),
                ),
                Source(
                    id="src-lesson",
                    course_id=course["id"],
                    kind="material",
                    file_name="Chapter 2.pdf",
                    page=9,
                    text=(
                        "The chain rule gives the rate of change of a composite function f(g(x)) "
                        "by multiplying the outer and inner factors."
                    ),
                ),
            ]
        )
        db.commit()
        passages = _node_passages(
            db, node_id, "Derivatives Chain Rule Differentiation", course["id"]
        )
    assert [p.source_id for p in passages] == ["src-lesson", "src-toc", "src-syl"]
