"""Tests for stricter formative MCQ/T-F quality filters and generation prompts (#607)."""

from app.formative import (
    FORMATIVE_MIXED_SYSTEM_PROMPT,
    FORMATIVE_SYSTEM_PROMPT,
    SourcePassage,
    has_duplicate_choices,
    has_placeholder_choice,
    has_position_dependent_choice,
    is_weak_prompt,
    verify_grounded_question,
)
from app.formative.generator import FORMATIVE_OUTLINE_SYSTEM_PROMPT


def _passage() -> SourcePassage:
    return SourcePassage(
        source_ref="notes.pdf · p.1",
        source_page=1,
        text="A stack follows last-in, first-out ordering for push and pop operations.",
        origin="ai_formative",
        is_paginated=True,
        source_id="src-1",
    )


def test_duplicate_choices_normalized():
    assert has_duplicate_choices(["Stack", "stack", "Queue"])
    assert has_duplicate_choices(["Binary search.", "binary  search", "Merge sort"])
    assert has_duplicate_choices(["\uff33tack", "stack", "Queue"])
    assert not has_duplicate_choices(["Stack", "Queue", "Heap"])


def test_position_dependent_choices():
    assert has_position_dependent_choice(["Stack", "Queue", "All of the above"])
    assert has_position_dependent_choice(["Stack", "Queue", "None of the above."])
    assert has_position_dependent_choice(["Stack", "Queue", "Both A and B"])
    assert has_position_dependent_choice(["A", "B", "Tất cả các đáp án trên"])
    assert has_position_dependent_choice(["X", "Y", "Không có phương án nào đúng"])
    assert has_position_dependent_choice(["X", "Y", "Cả A và B"])
    assert not has_position_dependent_choice(["Stack", "Queue", "Hash table"])


def test_placeholder_choices():
    assert has_placeholder_choice(["Stack", "Queue", "N/A"])
    assert has_placeholder_choice(["Stack", "Queue", "TBD"])
    assert has_placeholder_choice(["Stack", "Queue", "Option A"])
    assert has_placeholder_choice(["Stack", "Queue", "..."])
    assert has_placeholder_choice(["Stack", "Queue", "Đáp án khác"])
    assert not has_placeholder_choice(["Stack", "Queue", "Priority queue"])


def test_weak_prompt_detection():
    assert is_weak_prompt("What is it?")
    assert is_weak_prompt("Define LIFO")
    assert is_weak_prompt("  Short?  ")
    assert not is_weak_prompt("Which ordering rule does a stack follow?")


def test_verify_grounded_question_rejects_bad_items_and_accepts_valid():
    passage = _passage()
    base = {
        "kind": "multiple_choice",
        "prompt": "Which ordering rule does a stack follow?",
        "choices": ["last-in, first-out", "first-in, first-out", "random access"],
        "correct_index": 0,
        "source_ref": "notes.pdf · p.1",
        "source_page": 1,
        "quote": "A stack follows last-in, first-out ordering",
    }
    assert verify_grounded_question(base, [passage]) is not None
    assert verify_grounded_question(
        {**base, "choices": ["last-in, first-out", "LAST-IN, FIRST-OUT.", "first-in, first-out"]},
        [passage],
    ) is None
    assert verify_grounded_question(
        {**base, "choices": ["last-in, first-out", "first-in, first-out", "All of the above"]},
        [passage],
    ) is None
    assert verify_grounded_question(
        {**base, "choices": ["last-in, first-out", "first-in, first-out", "N/A"]},
        [passage],
    ) is None
    assert verify_grounded_question({**base, "prompt": "What is LIFO?"}, [passage]) is None


def test_all_formative_prompts_require_distractor_and_explanation_rigor():
    for prompt in (
        FORMATIVE_SYSTEM_PROMPT,
        FORMATIVE_MIXED_SYSTEM_PROMPT,
        FORMATIVE_OUTLINE_SYSTEM_PROMPT,
    ):
        assert "plausible" in prompt
        assert "All of the above" in prompt
        assert "explanation" in prompt
