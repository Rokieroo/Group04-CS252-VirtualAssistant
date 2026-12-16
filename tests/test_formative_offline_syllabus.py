"""Offline stage questions from a one-page syllabus ask about each stage's own content."""

from app.formative.generator import SourcePassage, generate_formative_questions

SYLLABUS = """Course: Database Systems and Architecture (CS102)
Credits: 4 (Lecture 3, Lab 1). Lecturer e-mail: lecturer@example.edu
Grading: Midterm 30%, Final 50%, Labs 20%.
- CLO1: Design entity-relationship (ER) models and map them to normalized relational schemas.
- CLO2: Formulate complex SQL queries including joins, nested subqueries, and window functions.
- CLO3: Explain how two-phase locking guarantees serializability of concurrent transactions.
Week 4: Relational normalization from first normal form to Boyce-Codd normal form.
Week 9: Transactions, Concurrency Control, and Isolation Levels."""

PASSAGES = [
    SourcePassage(
        source_ref="cs102.txt",
        source_page=1,
        text=SYLLABUS,
        origin="user_material",
        is_paginated=True,
        source_id="s1",
    )
]


def _offline(topic):
    result = generate_formative_questions(topic, PASSAGES, llm=None, language="en", count=4)
    assert result.provider == "offline"
    assert len(result.questions) >= 3
    return result.questions


def test_questions_skip_syllabus_header_and_grading_lines():
    for topic in ("Entity-Relationship Modeling", "Transactions and Concurrency Control"):
        for q in _offline(topic):
            text = " ".join([q.prompt, *q.choices]).casefold()
            assert "credits" not in text and "grading" not in text and "@" not in text


def test_each_stage_starts_from_its_own_sentence():
    er = _offline("Entity-Relationship Modeling")[0]
    tx = _offline("Transactions and Concurrency Control")[0]
    assert er.prompt != tx.prompt
    assert "relationship" in er.choices[er.correct_index].casefold()
    assert "transactions" in tx.choices[tx.correct_index].casefold()


def test_prompt_shows_the_sentence_with_a_blank_and_plain_choices():
    for q in _offline("SQL Queries"):
        answer = q.choices[q.correct_index]
        assert "____" in q.prompt
        assert answer.casefold() not in q.prompt.casefold()
        assert answer.casefold() not in q.quote.casefold()
        # Filling the blank with the answer gives back the syllabus sentence.
        cloze = q.prompt.split("“", 1)[1].rstrip("”")
        assert cloze.replace("____", answer, 1) in SYLLABUS
        assert all("(" not in choice for choice in q.choices)


VI_SYLLABUS = """Tên học phần: Nhập môn Trí tuệ nhân tạo
- CLO2: Cài đặt được các thuật toán tìm kiếm mù và tìm kiếm có thông tin như BFS, DFS, A*.
Tuần 1: Giới thiệu trí tuệ nhân tạo và lịch sử phát triển.
Tuần 5: Tìm kiếm đối kháng: minimax và cắt tỉa alpha-beta.
Tuần 6: Bài toán thỏa mãn ràng buộc trong lập lịch thi.
Tuần 10: Cây quyết định và đánh giá mô hình học máy."""


def test_vietnamese_blanks_a_whole_term_not_one_syllable():
    passages = [
        SourcePassage(
            source_ref="cs252.txt",
            source_page=1,
            text=VI_SYLLABUS,
            origin="user_material",
            is_paginated=True,
            source_id="s1",
        )
    ]
    result = generate_formative_questions(
        "Tìm kiếm đối kháng", passages, llm=None, language="vi", count=4
    )
    assert result.provider == "offline" and len(result.questions) >= 3
    for q in result.questions:
        if q.kind != "multiple_choice":
            continue
        answer = q.choices[q.correct_index]
        # Never blank a syllabus label such as "CLO2" as the answer.
        assert not answer.upper().startswith("CLO"), answer
        # An English term ("alpha-beta", "BFS") or at least two Vietnamese syllables.
        assert answer.isascii() or len(answer.split()) >= 2, answer
        cloze = q.prompt.split("“", 1)[1].rstrip("”")
        assert cloze.replace("____", answer, 1) in VI_SYLLABUS


def test_technical_weights_and_embedded_quotes_are_preserved():
    text = (
        'Week 7: Dijkstra finds shortest paths on graphs with non-negative "edge" weights.\n'
        "Week 8: Bellman-Ford handles negative edge weights and detects negative cycles.\n"
        "Week 9: Backpropagation adjusts neural network weights through gradient descent.\n"
    )
    passages = [
        SourcePassage(
            source_ref="cs163.txt",
            source_page=1,
            text=text,
            origin="user_material",
            is_paginated=True,
            source_id="s1",
        )
    ]
    result = generate_formative_questions(
        "Shortest paths", passages, llm=None, language="en", count=3
    )
    assert result.provider == "offline"
    assert len(result.questions) == 3
    assert any('"edge"' in q.prompt for q in result.questions)


def test_explanation_for_omits_page_note_when_source_page_is_none():
    from app.formative.generator import _explanation_for

    passage = SourcePassage(
        source_ref="OpenStax Calculus",
        source_page=None,
        text="A limit describes the value a function approaches.",
        origin="catalog",
        is_paginated=False,
    )
    vi = _explanation_for(passage, passage.text, "vi")
    en = _explanation_for(passage, passage.text, "en")
    assert "(tr.None)" not in vi and "OpenStax Calculus:" in vi
    assert "(p.None)" not in en and "OpenStax Calculus:" in en
