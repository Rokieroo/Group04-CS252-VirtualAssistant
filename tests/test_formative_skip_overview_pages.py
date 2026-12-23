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
            "choice_explanations": [f"Why {choice} fits or not." for choice in choices],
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
        "The outer cosine combines with the inner factor to yield 2x cos(x^2)."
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
    assert [p.source_id for p in passages] == ["src-lesson"]


@pytest.mark.parametrize(
    ("text", "ref"),
    [
        ("References\n1. Stewart, Calculus, 7th Edition.\n2. Apostol, Calculus Vol. 1.", "ch2.pdf · p.12"),
        ("Tài liệu tham khảo:\n[1] Giáo trình giải tích.\n[2] Bài tập toán cao cấp.", "notes.pdf · p.20"),
        ("Bibliography\nSmith (2020) Intro to Graphs.", "book.pdf · p.99"),
    ],
)
def test_reference_and_bibliography_pages_are_overview(text, ref):
    assert is_overview_page(text, ref)


def test_node_passages_falls_back_to_syllabus_when_no_content_material(app, client):
    token = register(client, email="fallback_syl@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Calculus", "code": "MTH251", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Derivatives Chain Rule", "week": 2, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    with app.state.database.sessions() as db:
        db.add(
            Source(
                id="src-syl-only",
                course_id=course["id"],
                kind="syllabus",
                file_name="Course syllabus_MTH251.docx",
                page=1,
                text=(
                    "Course description: Derivatives and chain rule fundamentals.\n"
                    "Course learning outcomes: Apply the chain rule to composite functions."
                ),
            )
        )
        db.commit()
        passages = _node_passages(db, node_id, "Derivatives Chain Rule", course["id"])
    assert [p.source_id for p in passages] == ["src-syl-only"]


def test_node_passages_round_robins_files_and_includes_suggested_and_visual_notes(app, client):
    from assistant.backend.catalog_models import NodeMaterial

    token = register(client, email="roundrobin@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Calculus", "code": "MTH251", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Chain Rule Derivatives", "week": 2, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    with app.state.database.sessions() as db:
        for i in range(1, 7):
            db.add(
                Source(
                    id=f"file-a-{i}",
                    course_id=course["id"],
                    kind="material",
                    file_name="lecture_a.pdf",
                    page=i,
                    text=f"Chain rule derivatives explanation and worked example {i}.",
                )
            )
        db.add(
            Source(
                id="file-b-1",
                course_id=course["id"],
                kind="material",
                file_name="slides_b.pdf",
                page=1,
                text="Overview diagram of composite functions.",
                visual_notes="Chain rule diagram showing outer and inner derivatives.",
            )
        )
        db.add(
            Source(
                id="file-c-1",
                course_id=course["id"],
                kind="material",
                file_name="exercises_c.pdf",
                page=1,
                text="Problem set 1: compute the rate of change for nested trigonometric curves.",
            )
        )
        db.flush()
        db.add(
            NodeMaterial(
                node_id=node_id,
                source_id="file-c-1",
                confidence=0.3,
                method="auto",
            )
        )
        db.commit()
        passages = _node_passages(db, node_id, "Chain Rule Derivatives", course["id"])
    assert len(passages) == 6
    file_names = {p.source_ref.split(" · ", 1)[0] for p in passages}
    assert file_names == {"lecture_a.pdf", "slides_b.pdf", "exercises_c.pdf"}
    visual_passage = next(p for p in passages if p.source_id == "file-b-1")
    assert "Chain rule diagram" in visual_passage.text


def test_offline_synthesis_spreads_questions_across_multiple_files():
    passages = [
        _passage(
            "lecture_a.pdf · p.1",
            1,
            (
                "The chain rule differentiates composite functions using outer and inner factors. "
                "Power rules compute polynomial derivatives quickly for monomial terms. "
                "Product rules differentiate multiplied functions with two symmetric terms."
            ),
            "a1",
        ),
        _passage(
            "slides_b.pdf · p.2",
            2,
            (
                "Implicit differentiation finds derivatives when variables appear inside equations. "
                "Logarithmic differentiation simplifies complex exponential products before taking slopes. "
                "Tangent lines approximate smooth curves linearly near a chosen point."
            ),
            "b1",
        ),
    ]
    result = generate_formative_questions(
        "Chain Rule Differentiation",
        passages,
        llm=None,
        language="en",
        count=4,
    )
    assert len(result.questions) == 4
    source_ids = {q.source_id for q in result.questions}
    assert source_ids == {"a1", "b1"}


def test_stage_assessment_cache_refreshes_on_new_material_and_upgrades_from_syllabus(app, client):
    from datetime import timedelta

    token = register(client, email="cache_upgrade@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS200", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Graph Traversal", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    base_time = app.state.now()

    # 1. Start with syllabus only -> quiz cites syllabus
    with app.state.database.sessions() as db:
        db.add(
            Source(
                id="syl-1",
                course_id=course["id"],
                kind="syllabus",
                file_name="syllabus.pdf",
                page=1,
                text=(
                    "Graph Traversal uses breadth-first search with a queue for shortest paths. "
                    "Depth-first search explores vertices recursively using a discovery stack. "
                    "Topological ordering sequences directed acyclic graphs in linear time."
                ),
                created_at=base_time - timedelta(minutes=10),
            )
        )
        db.commit()

    r1 = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert r1.status_code == 200
    q1 = r1.json()["questions"]
    assert len(q1) == 3
    assert all(q["source_id"] == "syl-1" for q in q1)

    # 2. Add real material A -> cached syllabus quiz must upgrade to material A
    with app.state.database.sessions() as db:
        db.add(
            Source(
                id="mat-a",
                course_id=course["id"],
                kind="material",
                file_name="notes_a.pdf",
                page=1,
                text=(
                    "Graph Traversal explores vertices across adjacency lists systematically. "
                    "Queues maintain frontier vertices during breadth-first search execution. "
                    "Stacks support backtracking during recursive depth-first graph exploration."
                ),
                created_at=base_time - timedelta(minutes=5),
            )
        )
        db.commit()

    r2 = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert r2.status_code == 200
    q2 = r2.json()["questions"]
    assert len(q2) == 3
    assert all(q["source_id"] == "mat-a" for q in q2)

    # 3. Simulate quiz q2 created earlier, then material B added before r3 (and before now)
    from sqlalchemy import update

    from assistant.backend.models import FormativeAssessment

    with app.state.database.sessions() as db:
        db.execute(
            update(FormativeAssessment)
            .where(FormativeAssessment.node_id == node_id)
            .values(created_at=base_time - timedelta(minutes=2))
        )
        db.add(
            Source(
                id="mat-b",
                course_id=course["id"],
                kind="material",
                file_name="notes_b.pdf",
                page=1,
                text=(
                    "Graph Traversal detects cycles using three-color vertex marking arrays. "
                    "Connected components partition undirected graphs into maximal reachable sets. "
                    "Topological sorting orders directed acyclic graphs without backward edges."
                ),
                created_at=base_time - timedelta(minutes=1),
            )
        )
        db.commit()

    r3 = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert r3.status_code == 200
    q3 = r3.json()["questions"]
    assert 3 <= len(q3) <= 5
    assert {q["source_id"] for q in q3} == {"mat-a", "mat-b"}

    # 4. Repeating GET with no newer sources serves the cached set (no regeneration)
    r4 = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert r4.status_code == 200
    q4 = r4.json()["questions"]
    assert [q["id"] for q in q4] == [q["id"] for q in q3]


GIT_COVER_P1 = (
    "CSC10014 · Git & GitHub for Team Projects\n"
    "CSC10014 · COMPUTATIONAL THINKING · 2026\n"
    "Git & GitHub\nfor Team Projects\n"
    "Practical Track · Lab 1–2 companion · Project: Smart Virtual Assistant\n"
    "Faculty of Information Technology · University of Science, VNU-HCM\n"
    "Instructor: Dr. LE Thanh Tung\n"
    "Page 1"
)
LAB2_COVER_P1 = (
    "CSC10014 · Lab 2 · Git Collaboration\n"
    "CSC10014 · PRACTICAL TRACK · 2026\n"
    "Lab 2\nGit Collaboration, Issues & Pull Requests\n"
    "Practical Track · Week 2 · 2.5–3 h · Team of 4\n"
    "Faculty of Information Technology · University of Science, VNU-HCM\n"
    "Instructor: Dr. LE Thanh Tung\n"
    "Page 1"
)
LAB2_BODY_P6 = (
    "Part A — From Charter to Backlog\n"
    "A project charter says what the team wants. A backlog says who does which small, checkable piece next.\n"
    "Decomposition is Computational Thinking applied to teamwork: split a large goal into parts that can be\n"
    "built, tested and tracked independently.\n"
    "Version control records every validated change so teammates can review diffs reliably.\n"
    "Pull requests isolate feature branches until automated checks pass."
)


def test_slide_cover_pages_are_overview():
    assert is_overview_page(GIT_COVER_P1, "2026_Git_GitHub_Tutorial.pdf · p.1")
    assert is_overview_page(LAB2_COVER_P1, "2026_Lab02_Git_Collaboration_Tutorial.pdf · p.1")
    assert not is_overview_page(LAB2_BODY_P6, "2026_Lab02_Git_Collaboration_Tutorial.pdf · p.6")


def test_offline_unwraps_pdf_lines_and_skips_dot_metadata():
    passages = [
        _passage("2026_Git_GitHub_Tutorial.pdf · p.1", 1, GIT_COVER_P1, "git-p1"),
        _passage("2026_Lab02_Git_Collaboration_Tutorial.pdf · p.1", 1, LAB2_COVER_P1, "lab-p1"),
        _passage("2026_Lab02_Git_Collaboration_Tutorial.pdf · p.6", 6, LAB2_BODY_P6, "lab-p6"),
    ]
    result = generate_formative_questions(
        "Foundations of Computational Thinking",
        passages,
        llm=None,
        language="en",
        count=4,
        mode="mixed",
    )
    assert len(result.questions) >= 3
    for q in result.questions:
        assert q.source_id == "lab-p6"
        assert "CSC10014" not in q.prompt
        assert "Track · Week 2" not in q.prompt
        assert not q.prompt.rstrip().endswith("that can be")
    assert any(
        "built, tested and tracked independently." in q.explanation for q in result.questions
    )


def test_is_quote_grounded_tolerates_curly_quotes_and_dashes():
    from app.formative.generator import is_quote_grounded

    passage = "It’s a “smart” range: weeks 1–2 — clear goals. Ill-de\ufb01ned problems."
    quote = "It's a \"smart\" range: weeks 1-2 - clear goals. Ill-defined problems."
    assert is_quote_grounded(quote, passage)


def test_running_slide_headers_and_agenda_pages_are_excluded():
    agenda = (
        "Dr. NGUYEN Tien Huy CSC10014 – Computational Thinking Page 2"
        "Dr. LE Thanh Tung CSC10014 – Computational Thinking Page 2\n"
        "Content\n1 Why this course?\n2 Positioning & outcomes\n3 The 8-week syllabus"
    )
    assert is_overview_page(agenda, "CSC10014_2026_Week01_Course_Orientation.pdf · p.2")

    slide_with_header = (
        "Dr. LE Thanh Tung CSC10014 – Computational Thinking Page 7"
        "Dr. LE Thanh Tung CSC10014 – Computational Thinking Page 7\n"
        "Decomposition breaks a complex software problem into independent modules.\n"
        "Automated tests verify edge cases before merging feature branches.\n"
        "Code reviews catch logic bugs and improve maintainability across teams."
    )
    result = generate_formative_questions(
        "Foundations of Computational Thinking",
        [_passage("CSC10014_2026_Week07_Testing_Evaluation.pdf · p.7", 7, slide_with_header, "w7")],
        llm=None,
        language="en",
        count=4,
        mode="mixed",
    )
    assert len(result.questions) >= 3
    for q in result.questions:
        combined = f"{q.prompt} {q.quote}"
        assert "LE Thanh Tung" not in combined
        assert "NGUYEN Tien Huy" not in combined
        assert "Page 7" not in combined


@pytest.mark.parametrize(
    "text",
    [
        "5. References\n[1] Cormen et al., Introduction to Algorithms.",
        "6. Tài liệu tham khảo\n[1] Giáo trình Cấu trúc dữ liệu.",
    ],
)
def test_numbered_references_headings_are_overview(text):
    assert is_overview_page(text, "lecture.pdf · p.18")


def test_unwrap_does_not_merge_across_blank_or_skipped_lines():
    from app.formative.generator import _unwrap_passage_lines

    text = (
        "First paragraph header without period\n"
        "\n"
        "continuation after blank line.\n"
        "Sentence before page footer\n"
        "Page 6\n"
        "lowercase after skipped footer.\n"
        "Label:\n"
        "lowercase after colon."
    )
    assert _unwrap_passage_lines(text) == [
        "First paragraph header without period",
        "continuation after blank line.",
        "Sentence before page footer",
        "lowercase after skipped footer.",
        "Label:",
        "lowercase after colon.",
    ]


def test_llm_prompt_includes_all_six_selected_passages():
    passages = [
        _passage(f"file_{i}.pdf · p.1", 1, f"Content passage number {i} on graphs.", f"s{i}")
        for i in range(1, 7)
    ]
    _, _, prompt = _build_llm_prompt("Graphs", passages, count=4, language="en", mode="mcq")
    assert "ref=file_6.pdf · p.1" in prompt
