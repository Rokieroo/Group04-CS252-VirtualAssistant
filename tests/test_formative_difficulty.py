"""Focused offline tests for stricter stage-test difficulty, quality gates, distractors, and 80% pass mark."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from conftest import register
from sqlalchemy import select

from app.formative import (
    DEFAULT_QUESTION_COUNT,
    FORMATIVE_MIXED_SYSTEM_PROMPT,
    FORMATIVE_OUTLINE_SYSTEM_PROMPT,
    FORMATIVE_SYSTEM_PROMPT,
    MAX_QUESTION_COUNT,
    MIN_QUESTION_COUNT,
    SourcePassage,
    are_near_duplicate_choices,
    generate_formative_questions,
    is_all_or_none_choice,
    is_length_giveaway,
    mcq_quality_issue,
    passes_mcq_quality_gate,
)
from app.formative.generator import _build_llm_prompt, _select_distractors
from app.llm import FakeLLM
from app.roadmap.gating import (
    PASS_THRESHOLD_PCT,
    evaluate_assessment_outcome,
    recommended_level_for_score,
    resolve_persisted_status,
)
from assistant.backend import formative_repository
from assistant.backend.models import FormativeAssessment, NodeStatusEvent, RoadmapNode


def _auth(client, email: str) -> dict[str, str]:
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Requirement 1: LLM prompt rigor & grounding invariants
# ---------------------------------------------------------------------------


def test_llm_prompts_demand_apply_analyze_and_anti_giveaway_rules_with_grounding():
    passage = SourcePassage(
        source_ref="lecture.pdf · p.4",
        source_page=4,
        text="Separate chaining resolves hash collisions using dynamic linked lists at each bucket.",
        source_id="src-1",
    )
    outline = SourcePassage(
        source_ref="syllabus.pdf · p.1",
        source_page=1,
        text="Week 4: Hash Tables and Collision Resolution",
        source_id="src-out",
        is_outline=True,
    )

    for system_prompt in (
        FORMATIVE_SYSTEM_PROMPT,
        FORMATIVE_MIXED_SYSTEM_PROMPT,
        FORMATIVE_OUTLINE_SYSTEM_PROMPT,
    ):
        low = system_prompt.casefold()
        assert "apply" in low and "analyze" in low
        assert "scenario" in low
        assert "wrong step" in low
        assert "all of the above" in low
        assert "source_page" in low and "quote" in low

    for mode, anchor in (
        ("mcq", None),
        ("mixed", None),
        ("mcq", (outline, "Week 4: Hash Tables and Collision Resolution")),
    ):
        _, _, user_prompt = _build_llm_prompt(
            "Hash Tables", [passage], count=5, language="en", mode=mode, anchor=anchor
        )
        low = user_prompt.casefold()
        assert "apply/analyze" in low
        assert "wrong step" in low
        assert "all/none of the above" in low
        assert "source_page" in low and "quote" in low


# ---------------------------------------------------------------------------
# Requirement 2: Deterministic MCQ quality gate (LLM + offline + fallback)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "choice",
    [
        "All of the above",
        "None of the above.",
        "All of the choices are correct",
        "None of these",
        "Both A and B",
        "A and B only",
        "Tất cả các đáp án trên",
        "Tất cả các phương án trên",
        "Tất cả đều đúng",
        "Không có đáp án nào đúng",
        "Không có phương án nào ở trên",
        "Cả hai phương án trên",
        "Tat ca cac dap an tren",
    ],
)
def test_quality_gate_rejects_all_or_none_choices_en_and_vi(choice):
    assert is_all_or_none_choice(choice) is True
    assert (
        mcq_quality_issue(["Linear probing", "Separate chaining", choice], 1)
        == "all_or_none_of_the_above"
    )
    assert not passes_mcq_quality_gate(["Linear probing", "Separate chaining", choice], 1)


def test_quality_gate_rejects_duplicate_and_near_duplicate_choices():
    # Exact normalized duplicate (punctuation/case)
    assert mcq_quality_issue(["Hash table", "hash table.", "Binary tree"], 0) == "duplicate_choice"
    # Article / hyphen / plural near-duplicates
    assert are_near_duplicate_choices("a queue", "queue")
    assert are_near_duplicate_choices("separate-chaining", "separate chaining")
    assert are_near_duplicate_choices("linked list", "linked lists")
    assert (
        mcq_quality_issue(
            ["Separate chaining", "separate-chaining", "Open addressing", "Double hashing"], 0
        )
        == "near_duplicate_choice"
    )
    assert (
        mcq_quality_issue(
            [
                "Stores colliding keys inside dynamic linked lists",
                "Stores colliding keys inside a dynamic linked list",
                "Probes consecutive slots in an open array",
                "Rehashes keys into a balanced binary tree",
            ],
            0,
        )
        == "near_duplicate_choice"
    )

    # Good parallel distractors and opposite polarity statements must NOT be rejected
    assert not are_near_duplicate_choices("O(1)", "O(n)")
    assert not are_near_duplicate_choices("BFS", "DFS")
    assert not are_near_duplicate_choices("First normal form", "Third normal form")
    assert not are_near_duplicate_choices("The chain rule", "The power rule")
    assert not are_near_duplicate_choices(
        "Binary search requires a sorted array",
        "Binary search does not require a sorted array",
    )
    assert passes_mcq_quality_gate(
        ["The chain rule", "The quotient rule", "The power rule", "The product rule"], 0
    )


def test_quality_gate_rejects_length_giveaway_without_starving_short_terms():
    # Obvious length giveaway: long explanatory answer vs terse distractors
    giveaway = [
        "Separate chaining stores colliding keys inside dynamic linked lists at each bucket",
        "Open array",
        "Binary heap",
        "Linear scan",
    ]
    assert is_length_giveaway(giveaway, 0) is True
    assert mcq_quality_issue(giveaway, 0) == "length_giveaway"
    assert not passes_mcq_quality_gate(giveaway, 0)

    # Balanced long choices pass
    balanced = [
        "Uses a priority queue to relax the nearest vertex first",
        "Uses a FIFO queue to explore every level uniformly",
        "Uses a stack to traverse deep graph branches first",
        "Sorts every graph edge once in ascending weight order",
    ]
    assert is_length_giveaway(balanced, 0) is False
    assert passes_mcq_quality_gate(balanced, 0) is True

    # Short complexity formulas / short terms must not be falsely flagged
    assert is_length_giveaway(["O(1)", "Theta(n log n)", "O(n^2)"], 1) is False
    assert is_length_giveaway(["FIFO", "LRU", "Round robin", "Banker"], 2) is False


def test_llm_pipeline_rejects_low_quality_mcqs_and_falls_back_cleanly():
    passages = [
        SourcePassage(
            source_ref="Slides · p.1",
            source_page=1,
            text=(
                "Quicksort partitions an array around a chosen pivot element during divide-and-conquer. "
                "Merge sort divides arrays in half and merges sorted runs in Theta(n log n) worst-case time. "
                "Binary search requires a sorted array and runs in O(log n) worst-case comparisons. "
                "Heapsort extracts the maximum element repeatedly from a binary heap in place."
            ),
            source_id="src-1",
        )
    ]
    # 4 grounded LLM items, but 3 fail the quality gate (all of the above, near-dup, length giveaway)
    payload = {
        "questions": [
            {
                "prompt": "Why does binary search reject an unsorted input array?",
                "choices": ["Sorted array", "Prime length", "Hash table", "All of the above"],
                "correct_index": 0,
                "source_ref": "Slides · p.1",
                "source_page": 1,
                "quote": "Binary search requires a sorted array and runs in O(log n)",
            },
            {
                "prompt": "Which choice describes how quicksort divides elements?",
                "choices": ["Pivot element", "pivot elements", "Hash bucket", "Radix queue"],
                "correct_index": 0,
                "source_ref": "Slides · p.1",
                "source_page": 1,
                "quote": "Quicksort partitions an array around a chosen pivot element",
            },
            {
                "prompt": "What guarantees merge sort's worst-case bound?",
                "choices": [
                    "Divides arrays in half and merges sorted runs in Theta(n log n) worst-case time",
                    "Hash table",
                    "Linear scan",
                    "Binary heap",
                ],
                "correct_index": 0,
                "source_ref": "Slides · p.1",
                "source_page": 1,
                "quote": "Merge sort divides arrays in half and merges sorted runs in Theta(n log n) worst-case time.",
            },
            {
                "prompt": "Which structure lets heapsort repeatedly remove the largest key in place?",
                "choices": ["Binary heap", "Hash bucket", "Linked list", "Radix queue"],
                "correct_index": 0,
                "source_ref": "Slides · p.1",
                "source_page": 1,
                "quote": "Heapsort extracts the maximum element repeatedly from a binary heap in place.",
            },
        ]
    }
    for item in payload["questions"]:
        item["choice_explanations"] = [f"Why {choice} fits or not." for choice in item["choices"]]
    res = generate_formative_questions(
        "Sorting & Searching",
        passages,
        llm=FakeLLM({"Topic:": json.dumps(payload)}),
        language="en",
        count=4,
    )
    # The 3 bad LLM items were rejected; the 1 clean LLM item survived and offline topped up the rest.
    assert len(res.questions) >= MIN_QUESTION_COUNT
    assert any("heapsort" in q.prompt.casefold() for q in res.questions)
    assert not any(
        any(is_all_or_none_choice(c) for c in q.choices) for q in res.questions
    )
    assert all(
        passes_mcq_quality_gate(q.choices, q.correct_index)
        for q in res.questions
        if q.kind == "multiple_choice"
    )


def test_offline_quality_gate_fallback_never_starves_sparse_passage():
    # Three valid sentences including a very long target word; even if length check is tight,
    # fallback guarantees a usable grounded test is still available.
    passages = [
        SourcePassage(
            source_ref="sparse.txt · p.1",
            source_page=1,
            text=(
                "Distributed systems rely on microarchitectural-synchronization across cluster nodes. "
                "Consensus protocols maintain state replication under network faults. "
                "Checkpointing snapshots durable memory state for fast crash recovery."
            ),
            source_id="src-sparse",
        )
    ]
    res = generate_formative_questions(
        "Distributed Systems", passages, llm=None, language="en", count=3
    )
    assert len(res.questions) == 3
    for q in res.questions:
        assert passes_mcq_quality_gate(q.choices, q.correct_index, check_length=False)


# ---------------------------------------------------------------------------
# Requirement 3: Offline distractor selection (same kind, similar length, same passage)
# ---------------------------------------------------------------------------


def test_offline_distractors_prefer_same_kind_same_passage_and_similar_length():
    # 1. Complexity target prefers other Big-O expressions, never prose words.
    picked_big_o = _select_distractors(
        "O(n log n)",
        "merge sort runs in o(n log n) worst-case time",
        ["compression", "chaining", "O(1)", "O(n^2)", "O(log n)", "hashing"],
        same_passage_terms={"compression", "chaining"},
        passage_terms_set={"compression", "chaining", "hashing"},
        limit=3,
    )
    assert picked_big_o == ["O(log n)", "O(n^2)", "O(1)"]

    # 2. Same-passage same-kind terms beat other-passage and fallback terms; closer length wins.
    picked_same_passage = _select_distractors(
        "quicksort",
        "quicksort partitions an array around a pivot",
        [
            "recursion",
            "iteration",
            "mergesort",
            "heapsort",
            "timsort",
            "extraordinarilylongterm",
            "hashing",
        ],
        same_passage_terms={"mergesort", "heapsort", "timsort", "extraordinarilylongterm"},
        passage_terms_set={"recursion", "iteration", "mergesort", "heapsort", "timsort"},
        limit=3,
    )
    assert picked_same_passage == ["mergesort", "heapsort", "timsort"]

    # 3. Deterministic end-to-end across two passages.
    passages = [
        SourcePassage(
            source_ref="sorting.pdf · p.1",
            source_page=1,
            text=(
                "Quicksort achieves average time complexity O(n log n) with random pivots. "
                "Bubblesort degrades to quadratic runtime O(n^2) on reversed inputs. "
                "Countingsort achieves linear time O(n) when keys span a bounded range. "
                "Binary search locates ordered targets in logarithmic time O(log n) steps."
            ),
            source_id="sort-1",
        ),
        SourcePassage(
            source_ref="graphs.pdf · p.2",
            source_page=2,
            text=(
                "Dijkstra relaxes outgoing edges using a priority queue continuously. "
                "Kruskal builds minimum spanning trees using disjoint set union structures."
            ),
            source_id="graph-2",
        ),
    ]
    run1 = generate_formative_questions("Sorting", passages, llm=None, language="en", count=4)
    run2 = generate_formative_questions("Sorting", passages, llm=None, language="en", count=4)
    assert [(q.prompt, q.choices, q.correct_index) for q in run1.questions] == [
        (q.prompt, q.choices, q.correct_index) for q in run2.questions
    ]
    big_o_questions = [
        q for q in run1.questions if q.choices[q.correct_index].startswith("O(")
    ]
    assert big_o_questions, "Expected Big-O cloze questions from sorting passage"
    for q in big_o_questions:
        assert all(c.startswith(("O(", "Theta(", "Omega(")) for c in q.choices), q.choices


# ---------------------------------------------------------------------------
# Requirement 4: Pass mark 80%, question count 5, legacy passed preserved, retakes
# ---------------------------------------------------------------------------


def test_pass_threshold_is_80_single_source_of_truth_and_preserves_passed_stages():
    assert PASS_THRESHOLD_PCT == 80
    assert formative_repository.THRESHOLD_PCT == PASS_THRESHOLD_PCT
    assert DEFAULT_QUESTION_COUNT == 5
    assert MIN_QUESTION_COUNT <= DEFAULT_QUESTION_COUNT <= MAX_QUESTION_COUNT

    # 75% fails under 80% threshold; 80% passes
    assert evaluate_assessment_outcome(75.0, "available") == ("needs_review", False)
    assert evaluate_assessment_outcome(79.9, "available") == ("needs_review", False)
    assert evaluate_assessment_outcome(80.0, "available") == ("verified_passed", True)
    # Already passed stays verified_passed even if a later attempt scores < 80%
    assert evaluate_assessment_outcome(75.0, "verified_passed") == ("verified_passed", False)

    # Mastery boundary follows PASS_THRESHOLD_PCT (0.80), while persisted verified_passed stays passed
    assert resolve_persisted_status("available", mastery=0.75) == "in_progress"
    assert resolve_persisted_status("available", mastery=0.80) == "verified_passed"
    assert resolve_persisted_status("verified_passed", mastery=0.75) == "verified_passed"

    assert recommended_level_for_score(75.0) == "basic"
    assert recommended_level_for_score(80.0) == "intermediate"
    assert recommended_level_for_score(85.0) == "advanced"


def test_stage_assessment_80_pct_threshold_legacy_passed_preservation_and_retake_novelty(
    app, client, clock
):
    headers = _auth(client, "difficulty_80@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Operating Systems", "code": "CS333", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Processes and Scheduling", "week": 1, "type": "topic"},
                {"title": "Virtual Memory", "week": 2, "type": "topic"},
                {"title": "Legacy Passed Stage", "week": 3, "type": "topic"},
            ]
        },
    ).json()
    node_a = next(n for n in rm["nodes"] if n["title"] == "Processes and Scheduling")
    node_b = next(n for n in rm["nodes"] if n["title"] == "Virtual Memory")
    legacy_node = next(n for n in rm["nodes"] if n["title"] == "Legacy Passed Stage")
    assert (
        client.post(
            f"/api/v1/roadmaps/{rm['id']}/graph/edges",
            headers=headers,
            json={
                "parent": node_a["id"],
                "child": node_b["id"],
                "kind": "strict",
                "reason": "Processes precede virtual memory",
            },
        ).status_code
        == 201
    )

    # 10 distinct sentences -> first fetch gets 5 questions, retake gets 5 brand-new unseen questions
    material = (
        b"Processes are active programs executing with isolated virtual address spaces. "
        b"Scheduling algorithms allocate processor cycles across competing ready processes. "
        b"Preemption interrupts running threads when a higher-priority task arrives. "
        b"Starvation occurs when low-priority jobs wait indefinitely for execution time. "
        b"Context switching preserves CPU registers inside each process control block. "
        b"Semaphores coordinate concurrent threads using atomic wait and signal counters. "
        b"Deadlocks happen when circular wait prevents any blocked thread from progressing. "
        b"Paging divides logical memory into fixed-size blocks mapped via page tables. "
        b"Thrashing degrades throughput whenever working sets exceed physical memory frames. "
        b"Interrupts notify the kernel immediately when external hardware events complete."
    )
    upload = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={"file": ("os_notes.txt", material, "text/plain")},
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text

    first_res = client.get(f"/api/v1/roadmap-nodes/{node_a['id']}/assessment", headers=headers)
    assert first_res.status_code == 200, first_res.text
    first_body = first_res.json()
    assert first_body["threshold_pct"] == 80
    first_qs = first_body["questions"]
    assert len(first_qs) == 5

    with app.state.database.sessions() as db:
        keys = {
            row.id: (row.correct_index, len(json.loads(row.choices_json)))
            for row in db.scalars(
                select(FormativeAssessment).where(FormativeAssessment.node_id == node_a["id"])
            )
        }

    # 3/5 = 60% fails (< 80%), keeping node_b locked
    answers_60 = [
        {
            "question_id": q["id"],
            "selected_index": keys[q["id"]][0]
            if idx < 3
            else (keys[q["id"]][0] + 1) % keys[q["id"]][1],
        }
        for idx, q in enumerate(first_qs)
    ]
    fail_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_a['id']}/assessment:submit",
        headers=headers,
        json={"answers": answers_60},
    )
    assert fail_resp.status_code == 200, fail_resp.text
    fail_body = fail_resp.json()
    assert fail_body["score_pct"] == 60.0
    assert fail_body["passed"] is False
    assert fail_body["threshold_pct"] == 80
    assert fail_body["new_status"] == "needs_review"
    assert fail_body["unlocked_next_node_ids"] == []

    # Retake serves 5 genuinely unseen questions (no "(item N)" copies of graded prompts)
    clock[0] += timedelta(minutes=2)
    retake_res = client.get(f"/api/v1/roadmap-nodes/{node_a['id']}/assessment", headers=headers)
    assert retake_res.status_code == 200, retake_res.text
    retake_qs = retake_res.json()["questions"]
    assert len(retake_qs) == 5
    first_prompts = {q["prompt"] for q in first_qs}
    retake_prompts = {q["prompt"] for q in retake_qs}
    assert retake_prompts.isdisjoint(first_prompts)
    assert not any("(item " in p for p in retake_prompts)

    # 4/5 = 80% passes (>= 80%), unlocking node_b with intermediate recommended_level
    with app.state.database.sessions() as db:
        retake_keys = {
            row.id: (row.correct_index, len(json.loads(row.choices_json)))
            for row in db.scalars(
                select(FormativeAssessment).where(FormativeAssessment.node_id == node_a["id"])
            )
        }
    answers_80 = [
        {
            "question_id": q["id"],
            "selected_index": retake_keys[q["id"]][0]
            if idx < 4
            else (retake_keys[q["id"]][0] + 1) % retake_keys[q["id"]][1],
        }
        for idx, q in enumerate(retake_qs)
    ]
    pass_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_a['id']}/assessment:submit",
        headers=headers,
        json={"answers": answers_80},
    )
    assert pass_resp.status_code == 200, pass_resp.text
    pass_body = pass_resp.json()
    assert pass_body["score_pct"] == 80.0
    assert pass_body["passed"] is True
    assert pass_body["threshold_pct"] == 80
    assert pass_body["new_status"] == "verified_passed"
    assert pass_body["recommended_level"] == "intermediate"
    assert pass_body["unlocked_next_node_ids"] == [node_b["id"]]

    # A legacy stage that already passed at 75% under the old 70% pass mark stays passed
    with app.state.database.sessions() as db:
        legacy = db.get(RoadmapNode, legacy_node["id"])
        user_id = db.scalar(
            select(NodeStatusEvent.user_id).where(NodeStatusEvent.node_id == node_a["id"]).limit(1)
        )
        legacy.status = "verified_passed"
        legacy.best_test_score = 75.0
        db.add(
            NodeStatusEvent(
                id="legacy-pass-75",
                node_id=legacy.id,
                user_id=user_id,
                from_status="available",
                to_status="verified_passed",
                score_pct=75.0,
                passed=True,
                reason="assessment_submit",
                result_json=json.dumps(
                    {
                        "attempt_id": "legacy-pass-75",
                        "submitted_at": clock[0].isoformat(),
                        "score_pct": 75.0,
                        "best_test_score": 75.0,
                        "passed": True,
                        "threshold_pct": 70,
                        "new_status": "verified_passed",
                        "unlocked_next_node_ids": [],
                        "weak_topics": [],
                        "recommended_level": "intermediate",
                        "question_results": [],
                        "recommended_resources": [],
                    }
                ),
                created_at=clock[0],
            )
        )
        db.commit()

    ws = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    legacy_stage = next(s for s in ws["stages"] if s["node_id"] == legacy_node["id"])
    assert legacy_stage["status"] == "verified_passed"

    hist = client.get(
        f"/api/v1/roadmap-nodes/{legacy_node['id']}/assessment/attempts", headers=headers
    ).json()
    assert hist["attempts"][0]["passed"] is True
    assert hist["attempts"][0]["score_pct"] == 75.0
    assert hist["attempts"][0]["threshold_pct"] == 70


# ---------------------------------------------------------------------------
# Requirement 5: Regression tests for unified quality gate & fallback order
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "choices",
    [
        ["n", "n!", "2^n"],
        [".5", "5", "50"],
        ["!=", "=", "=="],
        [":=", "=", "+="],
        [".py", "py", ".pyc"],
        [".", "*", "+", "?"],
        ["x + y", "x - y", "x * y"],
        ["-5", "5", "0"],
        ["a == b", "a != b", "a = b"],
        ["f(x)", "f'(x)", "g(x)"],
        ["[1, 2]", "(1, 2)", "{1, 2}"],
    ],
)
def test_quality_gate_preserves_pr610_and_math_operator_sets(choices):
    assert mcq_quality_issue(choices, 0) is None
    assert passes_mcq_quality_gate(choices, 0) is True
    for i in range(len(choices)):
        for j in range(i + 1, len(choices)):
            assert not are_near_duplicate_choices(choices[i], choices[j]), (
                choices[i],
                choices[j],
            )


def test_quality_gate_accepts_bare_a_and_b_and_sentence_substrings():
    assert not is_all_or_none_choice("A and B")
    assert passes_mcq_quality_gate(["A and B", "C and D", "E and F"], 0) is True

    sentence_choice = "All of the statements inside the try block execute"
    assert not is_all_or_none_choice(sentence_choice)
    assert (
        passes_mcq_quality_gate(
            [
                sentence_choice,
                "Only the first statement inside the try block runs",
                "None of the statements inside the catch block wait",
            ],
            0,
        )
        is True
    )


def test_quality_gate_rejects_placeholder_choices():
    assert mcq_quality_issue(["Stack", "Queue", "N/A"], 0) == "placeholder_choice"
    assert not passes_mcq_quality_gate(["Stack", "Queue", "N/A"], 0)


def test_offline_retake_exhausts_unseen_length_flagged_before_recycling_graded_prompts():
    # First 3 sentences pass strict length check; next 3 unseen sentences trigger length
    # giveaway on a very long technical token. Retake avoiding the first 3 must return
    # the 3 unseen sentences rather than recycling any already-graded prompt.
    passages = [
        SourcePassage(
            source_ref="notes.txt · p.1",
            source_page=1,
            text=(
                "Quicksort partitions arrays around a chosen pivot efficiently. "
                "Mergesort splits input arrays and merges sorted halves stably. "
                "Heapsort extracts extreme elements from a binary heap cleanly. "
                "Systems enforce microarchitectural-synchronization during failover. "
                "Kernels coordinate hypervisor-paravirtualization across guest cores. "
                "Databases apply serializable-snapshot-isolation across transactions."
            ),
            source_id="src-retake",
        )
    ]
    first = generate_formative_questions(
        "Systems Review", passages, llm=None, language="en", count=3
    )
    assert len(first.questions) == 3
    seen = [q.prompt for q in first.questions]

    retake = generate_formative_questions(
        "Systems Review",
        passages,
        llm=None,
        language="en",
        count=3,
        avoid_prompts=seen,
    )
    assert len(retake.questions) == 3
    assert set(seen).isdisjoint({q.prompt for q in retake.questions})


def test_outline_only_retains_length_flagged_llm_items_as_last_resort():
    outline = SourcePassage(
        source_ref="Pathly_course_outline.txt · p.1",
        source_page=1,
        text="1. Hash Tables and Collision Resolution",
        source_id="src-outline",
        is_outline=True,
    )
    long_items = {
        "questions": [
            {
                "prompt": f"Which statement best explains hashing property {idx} in practice?",
                "choices": [
                    f"Stores colliding entries inside dynamic linked lists at bucket {idx} with amortized lookup",
                    "Open array",
                    "Binary heap",
                    "Linear scan",
                ],
                "correct_index": 0,
                "source_ref": "Pathly_course_outline.txt · p.1",
                "source_page": 1,
                "quote": "1. Hash Tables and Collision Resolution",
                "explanation": f"Because property {idx} matches separate chaining behavior.",
            }
            for idx in range(1, 4)
        ]
    }
    res = generate_formative_questions(
        "Hash Tables and Collision Resolution",
        [outline],
        llm=FakeLLM({"Topic:": json.dumps(long_items)}),
        language="en",
        count=3,
    )
    assert len(res.questions) == 3
    assert all(q.origin == "ai_formative" for q in res.questions)
    assert all(passes_mcq_quality_gate(q.choices, q.correct_index, check_length=False) for q in res.questions)
    assert all(is_length_giveaway(q.choices, q.correct_index) for q in res.questions)

