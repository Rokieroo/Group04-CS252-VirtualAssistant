"""Tests for stricter formative MCQ choice quality filters (#607)."""

from app.formative import (
    SourcePassage,
    has_duplicate_choices,
    has_position_dependent_choice,
    verify_grounded_question,
)


def test_duplicate_choices_normalized():
    assert has_duplicate_choices(["Stack", "stack", "Queue"])
    assert has_duplicate_choices(["Binary search.", "binary  search", "Merge sort"])
    assert not has_duplicate_choices(["Stack", "Queue", "Heap"])


def test_position_dependent_choices():
    assert has_position_dependent_choice(["Stack", "Queue", "All of the above"])
    assert has_position_dependent_choice(["A", "B", "Tất cả các đáp án trên"])
    assert has_position_dependent_choice(["X", "Y", "Cả A và B"])
    assert not has_position_dependent_choice(["Stack", "Queue", "Hash table"])


def test_verify_grounded_question_rejects_bad_choices():
    passage = SourcePassage(
        source_ref="notes.pdf · p.1",
        source_page=1,
        text="A stack follows last-in, first-out ordering for push and pop operations.",
        origin="ai_formative",
        is_paginated=True,
        source_id="src-1",
    )
    dup = {
        "kind": "multiple_choice",
        "prompt": "Which ordering rule does a stack follow?",
        "choices": ["last-in, first-out", "LAST-IN, FIRST-OUT.", "first-in, first-out"],
        "correct_index": 0,
        "source_ref": "notes.pdf · p.1",
        "source_page": 1,
        "quote": "A stack follows last-in, first-out ordering",
    }
    pos = {
        "kind": "multiple_choice",
        "prompt": "Which ordering rule does a stack follow?",
        "choices": ["last-in, first-out", "first-in, first-out", "All of the above"],
        "correct_index": 0,
        "source_ref": "notes.pdf · p.1",
        "source_page": 1,
        "quote": "A stack follows last-in, first-out ordering",
    }
    assert verify_grounded_question(dup, [passage]) is None
    assert verify_grounded_question(pos, [passage]) is None
