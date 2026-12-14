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
