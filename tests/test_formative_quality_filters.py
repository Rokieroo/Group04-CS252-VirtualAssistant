"""Tests for stricter formative MCQ/T-F quality filters and generation prompts (#607)."""

import json
from dataclasses import dataclass

from app.formative import (
    FORMATIVE_MIXED_SYSTEM_PROMPT,
    FORMATIVE_SYSTEM_PROMPT,
    MIN_QUESTION_COUNT,
    SourcePassage,
    generate_formative_questions,
    has_duplicate_choices,
    has_placeholder_choice,
    has_position_dependent_choice,
    is_weak_prompt,
    verify_grounded_question,
)
from app.formative.filters import _choice_key
from app.formative.generator import FORMATIVE_OUTLINE_SYSTEM_PROMPT


@dataclass
class _StubLLMResult:
    text: str


class _StubLLM:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def complete(self, *_args, **_kwargs) -> _StubLLMResult:
        return _StubLLMResult(text=json.dumps(self._payload))


def _passage() -> SourcePassage:
    return SourcePassage(
        source_ref="notes.pdf · p.1",
        source_page=1,
        text="A stack follows last-in, first-out ordering for push and pop operations.",
        origin="ai_formative",
        is_paginated=True,
        source_id="src-1",
    )


def test_choice_key_strips_only_trailing_prose_punctuation():
    assert _choice_key("Binary search.") == "binary search"
    assert _choice_key("LAST-IN, FIRST-OUT.") == "last-in, first-out"
    assert _choice_key("n!") == "n!"
    assert _choice_key("0!") == "0!"
    assert _choice_key(".5") == ".5"
    assert _choice_key("!=") == "!="
    assert _choice_key(":=") == ":="
    assert _choice_key(".py") == ".py"
    assert _choice_key(".") == "."


def test_duplicate_choices_normalized():
    assert has_duplicate_choices(["Stack", "stack", "Queue"])
    assert has_duplicate_choices(["Binary search.", "binary  search", "Merge sort"])
    assert has_duplicate_choices(["\uff33tack", "stack", "Queue"])
    assert not has_duplicate_choices(["Stack", "Queue", "Heap"])


def test_position_dependent_choices():
    assert has_position_dependent_choice(["Stack", "Queue", "All of the above"])
    assert has_position_dependent_choice(["Stack", "Queue", "All of the above are correct"])
    assert has_position_dependent_choice(["Stack", "Queue", "None of the above."])
    assert has_position_dependent_choice(["Stack", "Queue", "Both A and B"])
    assert has_position_dependent_choice(["Stack", "Queue", "Neither A nor B"])
    assert has_position_dependent_choice(["Stack", "Queue", "All the above"])
    assert has_position_dependent_choice(["Stack", "Queue", "None the above"])
    assert has_position_dependent_choice(["Stack", "Queue", "C. All of the above"])
    assert has_position_dependent_choice(["Stack", "Queue", "\uff21ll of the above"])
    assert has_position_dependent_choice(["A", "B", "Tất cả đều đúng"])
    assert has_position_dependent_choice(["A", "B", "Tất cả các đáp án trên"])
    assert has_position_dependent_choice(["A", "B", "Tất cả các đáp án trên đều đúng"])
    assert has_position_dependent_choice(["X", "Y", "Không có phương án nào đúng"])
    assert has_position_dependent_choice(["X", "Y", "Cả A và B"])
    assert has_position_dependent_choice(["X", "Y", "Cả (A) và (B) đều đúng"])
    assert has_position_dependent_choice(["X", "Y", "Cả hai đáp án trên"])
    assert not has_position_dependent_choice(["a and b", "a or b", "not a"])
    assert not has_position_dependent_choice(["Stack", "Queue", "Hash table"])


def test_placeholder_choices():
    assert has_placeholder_choice(["Stack", "Queue", "N/A"])
    assert has_placeholder_choice(["Stack", "Queue", "n.a."])
    assert has_placeholder_choice(["Stack", "Queue", "\uff2e/\uff21"])
    assert has_placeholder_choice(["Stack", "Queue", "Not applicable"])
    assert has_placeholder_choice(["Stack", "Queue", "TBD"])
    assert has_placeholder_choice(["Stack", "Queue", "Option A"])
    assert has_placeholder_choice(["Stack", "Queue", "..."])
    assert has_placeholder_choice(["Stack", "Queue", "--"])
    assert has_placeholder_choice(["Stack", "Queue", "__"])
    assert has_placeholder_choice(["Stack", "Queue", "??"])
    assert has_placeholder_choice(["Stack", "Queue", "…"])
    assert has_placeholder_choice(["Stack", "Queue", "Đáp án khác"])
    assert has_placeholder_choice(["Stack", "Queue", "Other option"])
    assert has_placeholder_choice(["Stack", "Queue", "Another answer"])
    assert not has_placeholder_choice(["Stack", "Queue", "Priority queue"])


def test_legitimate_cs_sql_math_k12_choices_accepted():
    valid_sets = [
        ["None", "0", "False"],
        ["NULL", "0", "Error"],
        ["TRUE", "FALSE", "UNKNOWN"],
        ["undefined", "NaN", "0"],
        ["other", "self", "super"],
        ["Na", "K", "Li"],
        ["n", "n!", "2^n"],
        [".5", "5", "50"],
        ["!=", "=", "=="],
        [":=", "=", "+="],
        [".py", "py", ".pyc"],
        [".", "*", "+", "?"],
    ]
    for choices in valid_sets:
        assert not has_placeholder_choice(choices), choices
        assert not has_position_dependent_choice(choices), choices
        assert not has_duplicate_choices(choices), choices


def test_weak_prompt_detection():
    assert is_weak_prompt("What is it?")
    assert is_weak_prompt("<b>What is it?</b>")
    assert is_weak_prompt('<span class="q">What is it?</span><br/>')
    assert not is_weak_prompt("Is x < y or y > z?")
    assert not is_weak_prompt("Does a < b mean b > a?")
    assert not is_weak_prompt("What does Map<String, Integer> map?")
    assert is_weak_prompt("Define LIFO")
    assert is_weak_prompt("  Short?  ")
    assert not is_weak_prompt("Which ordering rule does a stack follow?")
    assert is_weak_prompt("HTTP is stateless.")
    assert not is_weak_prompt("HTTP is stateless.", min_words=3)
    assert not is_weak_prompt("Quicksort is stable.", min_words=3)
    assert is_weak_prompt("Define HTTP.", min_words=3)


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


def test_concise_true_false_prompts_accepted_and_terse_rejected():
    http_passage = SourcePassage(
        source_ref="net.pdf · p.1",
        source_page=1,
        text="HTTP is stateless across independent client requests.",
    )
    sort_passage = SourcePassage(
        source_ref="algo.pdf · p.2",
        source_page=2,
        text="Quicksort is stable only with auxiliary memory; standard Quicksort is unstable.",
    )
    assert (
        verify_grounded_question(
            {
                "kind": "true_false",
                "prompt": "HTTP is stateless.",
                "choices": ["True", "False"],
                "correct_index": 0,
                "source_ref": "net.pdf · p.1",
                "source_page": 1,
                "quote": "HTTP is stateless across independent client requests.",
            },
            [http_passage],
        )
        is not None
    )
    assert (
        verify_grounded_question(
            {
                "kind": "true_false",
                "prompt": "Quicksort is stable.",
                "choices": ["True", "False"],
                "correct_index": 1,
                "source_ref": "algo.pdf · p.2",
                "source_page": 2,
                "quote": "Quicksort is stable only with auxiliary memory",
            },
            [sort_passage],
        )
        is not None
    )
    assert (
        verify_grounded_question(
            {
                "kind": "true_false",
                "prompt": "HTTP stateless?",
                "choices": ["True", "False"],
                "correct_index": 0,
                "source_ref": "net.pdf · p.1",
                "source_page": 1,
                "quote": "HTTP is stateless across independent client requests.",
            },
            [http_passage],
        )
        is None
    )


def test_generate_formative_questions_filters_bad_llm_items_and_synthesizes_en_vi():
    en_passages = [
        SourcePassage(
            source_ref="js.pdf · p.1",
            source_page=1,
            text=(
                "In JavaScript, an uninitialized variable evaluates to undefined by default. "
                "In SQL databases, NULL represents a missing or unknown attribute value. "
                "Strict equality compares both value and type without implicit coercion."
            ),
            source_id="en-1",
        )
    ]
    bad_payload = {
        "questions": [
            {
                "prompt": "What value does an uninitialized JavaScript variable hold?",
                "choices": ["undefined", "NaN", "All of the above"],
                "correct_index": 0,
                "source_ref": "js.pdf · p.1",
                "source_page": 1,
                "quote": "an uninitialized variable evaluates to undefined by default.",
            },
            {
                "prompt": "What does NULL represent in relational SQL databases?",
                "choices": ["NULL", "0", "\uff2e/\uff21"],
                "correct_index": 0,
                "source_ref": "js.pdf · p.1",
                "source_page": 1,
                "quote": "NULL represents a missing or unknown attribute value.",
            },
            {
                "prompt": "What is strict?",
                "choices": ["strict equality", "loose equality", "assignment"],
                "correct_index": 0,
                "source_ref": "js.pdf · p.1",
                "source_page": 1,
                "quote": "Strict equality compares both value and type without implicit coercion.",
            },
            {
                "prompt": "Which value represents a missing SQL attribute?",
                "choices": ["NULL", "NULL.", "0"],
                "correct_index": 0,
                "source_ref": "js.pdf · p.1",
                "source_page": 1,
                "quote": "NULL represents a missing or unknown attribute value.",
            },
        ]
    }
    res_filtered = generate_formative_questions(
        "Variables and SQL NULL",
        en_passages,
        llm=_StubLLM(bad_payload),
        language="en",
    )
    assert len(res_filtered.questions) >= MIN_QUESTION_COUNT
    for q in res_filtered.questions:
        assert not has_placeholder_choice(q.choices)
        assert not has_position_dependent_choice(q.choices)
        assert not has_duplicate_choices(q.choices)

    res_en_offline = generate_formative_questions(
        "Variables and SQL NULL",
        en_passages,
        llm=None,
        language="en",
    )
    assert len(res_en_offline.questions) >= MIN_QUESTION_COUNT

    vi_passages = [
        SourcePassage(
            source_ref="csdl.pdf · p.1",
            source_page=1,
            text=(
                "Trong JavaScript, biến chưa được khởi tạo có giá trị mặc định là undefined. "
                "Trong cơ sở dữ liệu SQL, NULL biểu diễn một giá trị thuộc tính bị thiếu. "
                "Phép so sánh bằng nghiêm ngặt kiểm tra cả giá trị và kiểu dữ liệu."
            ),
            source_id="vi-1",
        )
    ]
    res_vi_offline = generate_formative_questions(
        "Biến và giá trị NULL",
        vi_passages,
        llm=None,
        language="vi",
    )
    assert len(res_vi_offline.questions) >= MIN_QUESTION_COUNT


def test_all_formative_prompts_require_distractor_and_explanation_rigor():
    for prompt in (
        FORMATIVE_SYSTEM_PROMPT,
        FORMATIVE_MIXED_SYSTEM_PROMPT,
        FORMATIVE_OUTLINE_SYSTEM_PROMPT,
    ):
        assert "plausible" in prompt
        assert "All of the above" in prompt
        assert "explanation" in prompt
