"""Focused offline tests for Issue #632: reasoning questions, level mix, verification, grading, UI API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic.config import Config
from conftest import register
from sqlalchemy import inspect, select

from alembic import command
from app.formative import (
    FormativeQuestion,
    SourcePassage,
    generate_formative_questions,
    grade_formative_answer,
    normalize_question_level,
    select_balanced_questions,
    select_difficulty_profile,
    target_level_mix,
    verify_grounded_question,
    verify_questions_with_llm,
)
from app.formative.generator import _answer_grounded, _extract_target_phrase
from app.formative.text import has_negation
from app.llm import FakeLLM, LLMClient, LLMResult
from assistant.backend import formative_repository
from assistant.backend.database import Database
from assistant.backend.models import FormativeAssessment, RoadmapNode

ROOT = Path(__file__).resolve().parents[1]

BS_PASSAGE = SourcePassage(
    source_ref="Slides · p.1",
    source_page=1,
    text=(
        "Binary search repeatedly halves a sorted array in O(log n) worst-case comparisons. "
        "It requires the input array to be sorted beforehand to discard half the search space each step."
    ),
)

BS_Q1_20 = {
    "kind": "multiple_choice",
    "level": "apply",
    "prompt": "A sorted array has 1,000,000 items. About how many comparisons are needed at most?",
    "choices": ["10", "20", "1,000", "500,000"],
    "choice_explanations": [
        "2^10 is only 1,024 items, far below 1,000,000.",
        "Correct: halving 1,000,000 items takes about log2(1,000,000) ≈ 20 steps.",
        "1,000 confuses log2(n) with sqrt(n).",
        "500,000 is the average for a linear scan, not binary search.",
    ],
    "correct_index": 1,
    "source_ref": "Slides · p.1",
    "source_page": 1,
    "quote": "Binary search repeatedly halves a sorted array in O(log n) worst-case comparisons.",
    "explanation": "Binary search halves the sorted array each step so O(log2(1,000,000)) is about 20 comparisons.",
}

BS_Q2_UNSORTED = {
    "kind": "multiple_choice",
    "level": "analyse",  # British spelling alias must normalize to "analyze"
    "prompt": "One unsorted record is added at the end. What happens if binary search runs now?",
    "choices": [
        "It may miss the record or return the wrong position",
        "It automatically re-sorts the array in O(log n)",
        "It always checks every element in linear time",
        "It deletes the unsorted record before searching",
    ],
    "choice_explanations": [
        "Correct: discarding half without sorted order can skip the target.",
        "Binary search does not modify or sort the array.",
        "Binary search only inspects midpoints, not every item.",
        "Binary search is read-only and never removes elements.",
    ],
    "correct_index": 0,
    "source_ref": "Slides · p.1",
    "source_page": 1,
    "quote": "It requires the input array to be sorted beforehand to discard half the search space each step.",
    "explanation": "Because the array is no longer sorted, discarding half the search space can skip the target and miss the record.",
}


def test_accepts_both_binary_search_reasoning_questions_and_normalizes_analyse():
    q1 = verify_grounded_question(BS_Q1_20, [BS_PASSAGE])
    q2 = verify_grounded_question(BS_Q2_UNSORTED, [BS_PASSAGE])
    assert q1 is not None and q1.level == "apply"
    assert q1.choices[q1.correct_index] == "20"
    assert len(q1.choice_explanations) == 4
    assert q2 is not None and q2.level == "analyze"
    assert q2.choices[q2.correct_index] == "It may miss the record or return the wrong position"
    assert len(q2.choice_explanations) == 4
    assert normalize_question_level("analyse") == "analyze"
    assert normalize_question_level(None) == "recall"


def test_rejects_unexplained_or_duplicate_numeric_reasoning_items():
    # No reasoning explanation -> reject worked-out answer
    no_exp = {**BS_Q1_20, "explanation": ""}
    assert verify_grounded_question(no_exp, [BS_PASSAGE]) is None
    # Duplicate numeric choices ("20" and "20.0") -> reject
    dup_num = {**BS_Q1_20, "choices": ["20", "20.0", "1,000", "500,000"], "correct_index": 0}
    assert verify_grounded_question(dup_num, [BS_PASSAGE]) is None
    # Still rejects fabricated recall jargon
    hash_passage = SourcePassage(
        source_ref="Slides · p.2",
        source_page=2,
        text="Separate chaining resolves hash collisions using linked lists.",
    )
    assert (
        verify_grounded_question(
            {
                "prompt": "How does separate chaining handle collisions?",
                "choices": ["Linked bucket quantum", "Binary heap", "Open array"],
                "correct_index": 0,
                "source_ref": "Slides · p.2",
                "source_page": 2,
                "quote": "Separate chaining resolves hash collisions using linked lists.",
            },
            [hash_passage],
        )
        is None
    )


def test_tier2_verifier_rejects_two_right_answers_and_wrong_math():
    q1 = verify_grounded_question(BS_Q1_20, [BS_PASSAGE])
    q2 = verify_grounded_question(BS_Q2_UNSORTED, [BS_PASSAGE])
    assert q1 is not None and q2 is not None
    refs = {(BS_PASSAGE.source_ref, BS_PASSAGE.source_page): BS_PASSAGE.text}

    verdict_stub = FakeLLM(
        {
            "Verify every question": json.dumps(
                {
                    "verdicts": [
                        {
                            "index": 0,
                            "supported": False,
                            "unique_answer": False,
                            "correct_index_matches": -1,
                            "reason": "Worked-out math wrong.",
                        },
                        {
                            "index": 1,
                            "supported": True,
                            "unique_answer": True,
                            "correct_index_matches": 0,
                            "reason": "Unique consequence supported.",
                        },
                    ]
                }
            )
        }
    )
    kept, rejected = verify_questions_with_llm(
        [q1, q2], refs, verdict_stub, direct_grounded_fn=_answer_grounded
    )
    assert rejected == 1
    assert [q.prompt for q in kept] == [q2.prompt]

    # Two right answers must be rejected
    two_right_stub = FakeLLM(
        {
            "Verify every question": json.dumps(
                {
                    "verdicts": [
                        {
                            "index": 0,
                            "supported": True,
                            "unique_answer": False,
                            "correct_index_matches": 0,
                            "reason": "Two choices are valid.",
                        }
                    ]
                }
            )
        }
    )
    kept2, rejected2 = verify_questions_with_llm(
        [q1], refs, two_right_stub, direct_grounded_fn=_answer_grounded
    )
    assert kept2 == [] and rejected2 == 1


def test_tier2_verifier_fails_closed_for_live_client_errors():
    class _FailingLiveLLM(LLMClient):
        def complete(self, prompt: str, **kwargs) -> LLMResult:
            raise RuntimeError("boom")

    q_worked = verify_grounded_question(BS_Q1_20, [BS_PASSAGE])
    q_direct = FormativeQuestion(
        prompt="What order does binary search require?",
        choices=["sorted array", "linked list", "random array", "hash map"],
        correct_index=0,
        origin="ai_formative",
        source_ref=BS_PASSAGE.source_ref,
        source_page=BS_PASSAGE.source_page,
        quote="Binary search repeatedly halves a sorted array in O(log n) worst-case comparisons.",
        explanation="Verbatim quote says sorted array.",
        level="recall",
    )
    assert q_worked is not None
    refs = {(BS_PASSAGE.source_ref, BS_PASSAGE.source_page): BS_PASSAGE.text}
    kept, rejected = verify_questions_with_llm(
        [q_worked, q_direct], refs, _FailingLiveLLM(), direct_grounded_fn=_answer_grounded
    )
    assert rejected == 1
    assert kept == [q_direct]


def test_difficulty_profiles_and_balanced_selection():
    assert select_difficulty_profile(course_level="university", user_account_level="university", best_test_score=None) == "standard"
    assert select_difficulty_profile(course_level="university", user_account_level="university", best_test_score=80.0) == "advanced"
    assert select_difficulty_profile(course_level="k12", user_account_level="k12", best_test_score=None) == "k12"
    assert select_difficulty_profile(course_level="k12", user_account_level="k12", best_test_score=85.0) == "standard"

    def _q(i: int, level: str, kind: str = "multiple_choice") -> FormativeQuestion:
        return FormativeQuestion(
            prompt=f"Q{i}",
            choices=["a", "b", "c"],
            correct_index=0,
            origin="ai_formative",
            source_ref="Slides · p.1",
            source_page=1,
            quote="Binary search halves a sorted array.",
            explanation="e",
            kind=kind,
            level=level,
        )

    pool = [
        _q(1, "recall"),
        _q(2, "recall"),
        _q(3, "recall"),
        _q(4, "apply"),
        _q(5, "apply"),
        _q(6, "analyze"),
        _q(7, "analyze"),
        _q(8, "analyze"),
    ]
    std = select_balanced_questions(pool, 5, target_level_mix(5, "standard"))
    assert sum(1 for q in std if q.level == "recall") <= 1
    assert sum(1 for q in std if q.level in ("apply", "analyze")) >= 4

    adv = select_balanced_questions(pool, 5, target_level_mix(5, "advanced"))
    assert sum(1 for q in adv if q.level == "recall") == 0
    assert sum(1 for q in adv if q.level == "analyze") >= 3

    # Thin-source fallback: when only 4 higher-order items exist, preserve a full 5-item set.
    thin_pool = [_q(1, "recall"), _q(2, "apply"), _q(3, "apply"), _q(4, "analyze"), _q(5, "analyze")]
    thin_adv = select_balanced_questions(thin_pool, 5, target_level_mix(5, "advanced"))
    assert len(thin_adv) == 5

    k12_pool = [_q(1, "recall"), _q(2, "recall"), _q(3, "apply"), _q(4, "apply"), _q(5, "apply"), _q(6, "analyze")]
    k12 = select_balanced_questions(k12_pool, 5, target_level_mix(5, "k12"))
    assert sum(1 for q in k12 if q.level == "apply") == 3
    assert sum(1 for q in k12 if q.level == "analyze") == 1


def test_strict_short_answer_grading_en_and_vi():
    # Vietnamese compound "không gian" must NOT trigger negation false positive.
    assert has_negation("Nó chia đôi không gian tìm kiếm mỗi bước.") is False
    assert has_negation("Nó không chia đôi mảng.") is True
    assert has_negation("nothing is discarded half") is True

    # Exact #632 contradicting answer must be rejected
    assert (
        grade_formative_answer(
            "short_answer",
            answer_text="Each comparison adds elements, so running time grows and nothing is discarded half",
            expected_answer="Each comparison discards half of the remaining items.",
            quote="It requires the input array to be sorted beforehand to discard half the search space each step.",
        )
        is False
    )
    # Keyword strings in EN and VI must be rejected
    assert (
        grade_formative_answer(
            "short_answer",
            answer_text="sorted, half, O(log n), array, comparisons",
            expected_answer=BS_PASSAGE.text,
        )
        is False
    )
    assert (
        grade_formative_answer(
            "short_answer",
            answer_text="sorted array half log comparisons",
            expected_answer=BS_PASSAGE.text,
        )
        is False
    )
    assert (
        grade_formative_answer(
            "short_answer",
            answer_text="mảng, sắp xếp, chia đôi, O(log n)",
            expected_answer="Tìm kiếm nhị phân yêu cầu mảng đã sắp xếp và chia đôi khoảng tìm kiếm mỗi bước.",
        )
        is False
    )
    # Genuine EN and VI paraphrases must pass
    assert (
        grade_formative_answer(
            "short_answer",
            answer_text="Every step cuts the ordered search space in two, taking logarithmic time.",
            expected_answer="Binary search repeatedly halves a sorted array in O(log n) worst-case comparisons.",
        )
        is True
    )
    assert (
        grade_formative_answer(
            "short_answer",
            answer_text="Nó cần mảng tăng dần và chia đôi không gian tìm kiếm mỗi lần so sánh.",
            expected_answer="Tìm kiếm nhị phân yêu cầu mảng đã sắp xếp và loại bỏ một nửa khoảng tìm kiếm sau mỗi bước.",
        )
        is True
    )


def test_offline_never_blanks_filler_words_and_marks_basic_check():
    target = _extract_target_phrase("Binary search repeatedly halves a sorted array.")
    assert target is not None
    assert target.casefold() not in {"repeatedly", "halves"}

    passages = [
        BS_PASSAGE,
        SourcePassage(
            source_ref="Slides · p.2",
            source_page=2,
            text="Hash tables map keys to buckets using a hash function. Separate chaining handles collisions with linked lists.",
        ),
        SourcePassage(
            source_ref="Slides · p.3",
            source_page=3,
            text="Merge sort divides the list in half recursively and merges sorted halves in O(n log n) worst-case time.",
        ),
    ]
    res = generate_formative_questions("Binary search", passages, llm=None, language="en", count=5, mode="mixed")
    assert res.provider == "offline"
    assert res.check_tier == "basic"
    assert all("repeatedly" not in q.expected_answer.casefold() for q in res.questions if q.kind == "fill_blank" and q.expected_answer)
    mcqs = [q for q in res.questions if q.kind == "multiple_choice"]
    assert mcqs and all(len(q.choice_explanations) == len(q.choices) for q in mcqs)


def test_api_anti_cheat_hides_choice_explanations_and_submit_returns_them(client):
    token = register(client, email="reasoning632@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()
    roadmap = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Binary search", "week": 1, "type": "topic"}]},
    ).json()
    node = roadmap["nodes"][0]
    upload = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={
            "file": (
                "bs.txt",
                (
                    b"Binary search repeatedly halves a sorted array in O(log n) worst-case comparisons. "
                    b"It requires the input array to be sorted beforehand to discard half the search space each step. "
                    b"A sorted structure allows skipping half the remaining candidates on every comparison."
                ),
                "text/plain",
            )
        },
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text

    res = client.get(f"/api/v1/roadmap-nodes/{node['id']}/assessment?mode=mixed", headers=headers)
    assert res.status_code == 200, res.text
    raw = res.text
    assert "correct_index" not in raw
    assert "explanation" not in raw
    body = res.json()
    assert body["check_tier"] == "basic"
    assert body["provider"] == "offline"
    assert len(body["questions"]) >= 3
    for q in body["questions"]:
        assert q["level"] in ("recall", "apply", "analyze")

    # Submit answers and verify choice_explanations + level are returned after grading.
    answers = [
        {"question_id": q["id"], "selected_index": 0}
        if q["kind"] in ("multiple_choice", "true_false")
        else {"question_id": q["id"], "answer_text": "halves sorted array each step"}
        for q in body["questions"]
    ]
    sub = client.post(
        f"/api/v1/roadmap-nodes/{node['id']}/assessment:submit",
        headers=headers,
        json={"answers": answers},
    )
    assert sub.status_code == 200, sub.text
    results = sub.json()["question_results"]
    assert any(r["level"] in ("recall", "apply", "analyze") for r in results)
    mcq_results = [r for r in results if r["selected_index"] is not None]
    assert any(len(r["choice_explanations"]) >= 2 for r in mcq_results)

    # Confirm DB columns persisted cleanly.
    with client.app.state.database.sessions() as db:
        rows = list(db.scalars(select(FormativeAssessment).where(FormativeAssessment.node_id == node["id"])))
        assert rows and all(r.level in ("recall", "apply", "analyze") for r in rows)
        node_row = db.get(RoadmapNode, node["id"])
        assert node_row is not None


def test_shuffled_keeps_choice_explanations_aligned_with_choices():
    q = FormativeQuestion(
        prompt="A sorted array has 1,000,000 items. About how many comparisons are needed at most?",
        choices=["10", "20", "1,000", "500,000"],
        correct_index=1,
        origin="ai_formative",
        source_ref="Slides · p.1",
        source_page=1,
        quote="Binary search halves a sorted array in O(log n) worst-case comparisons.",
        explanation="log2(1,000,000) is about 20.",
        kind="multiple_choice",
        level="apply",
        choice_explanations=[
            "exp for 10",
            "exp for 20 (correct)",
            "exp for 1,000",
            "exp for 500,000",
        ],
    )
    expected_map = dict(zip(q.choices, q.choice_explanations, strict=True))
    shuffled_choices, new_correct, shuffled_exps = formative_repository._shuffled(q)
    assert new_correct is not None
    assert shuffled_choices[new_correct] == "20"
    assert shuffled_exps[new_correct] == "exp for 20 (correct)"
    assert dict(zip(shuffled_choices, shuffled_exps, strict=True)) == expected_map


def test_retake_escalation_and_k12_mix_passed_to_generator(client, monkeypatch):
    seen_profiles: list[str] = []
    real_generate = formative_repository.generate_formative_questions

    def _spy(*args, **kwargs):
        seen_profiles.append(kwargs.get("difficulty_profile", "standard"))
        return real_generate(*args, **kwargs)

    monkeypatch.setattr(formative_repository, "generate_formative_questions", _spy)

    # (a) Fresh university node -> "standard", (b) retake after best_test_score >= 80 -> "advanced"
    uni_token = register(client, email="uni632@example.com")["access_token"]
    uni_headers = {"Authorization": f"Bearer {uni_token}"}
    uni_course = client.post(
        "/api/v1/courses",
        headers=uni_headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()
    uni_node = client.post(
        f"/api/v1/courses/{uni_course['id']}/roadmap:generate",
        headers=uni_headers,
        json={"nodes": [{"title": "Binary search", "week": 1, "type": "topic"}]},
    ).json()["nodes"][0]
    assert (
        client.post(
            f"/api/v1/courses/{uni_course['id']}/sources",
            headers=uni_headers,
            files={
                "file": (
                    "bs.txt",
                    (
                        b"Binary search repeatedly halves a sorted array in O(log n) worst-case comparisons. "
                        b"It requires the input array to be sorted beforehand to discard half the search space each step."
                    ),
                    "text/plain",
                )
            },
            data={"kind": "material"},
        ).status_code
        == 201
    )

    assert client.get(f"/api/v1/roadmap-nodes/{uni_node['id']}/assessment", headers=uni_headers).status_code == 200
    assert seen_profiles[-1] == "standard"

    with client.app.state.database.sessions() as db:
        row = db.get(RoadmapNode, uni_node["id"])
        assert row is not None
        row.best_test_score = 80.0
        db.commit()
    assert (
        client.post(
            f"/api/v1/roadmap-nodes/{uni_node['id']}/practice:generate",
            headers=uni_headers,
            json={"avoid": []},
        ).status_code
        == 200
    )
    assert seen_profiles[-1] == "advanced"

    # (c) Fresh K-12 node -> "k12", (d) K-12 node after best_test_score >= 80 -> "standard"
    k12_token = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Binh",
            "email": "k12_632@example.com",
            "password": "correct-horse-123",
            "birth_year": 2009,
            "account_level": "k12",
        },
    ).json()["access_token"]
    k12_headers = {"Authorization": f"Bearer {k12_token}"}
    k12_course = client.post(
        "/api/v1/courses",
        headers=k12_headers,
        json={"title": "Tin học 11", "code": "TIN11", "language": "vi"},
    ).json()
    k12_node = client.post(
        f"/api/v1/courses/{k12_course['id']}/roadmap:generate",
        headers=k12_headers,
        json={"nodes": [{"title": "Tìm kiếm nhị phân", "week": 1, "type": "topic"}]},
    ).json()["nodes"][0]
    assert (
        client.post(
            f"/api/v1/courses/{k12_course['id']}/sources",
            headers=k12_headers,
            files={
                "file": (
                    "bs_vi.txt",
                    (
                        "Tìm kiếm nhị phân yêu cầu mảng đã sắp xếp để chia đôi không gian tìm kiếm mỗi bước. "
                        "Độ phức tạp thời gian trong trường hợp xấu nhất là O(log n) phép so sánh."
                    ).encode(),
                    "text/plain",
                )
            },
            data={"kind": "material"},
        ).status_code
        == 201
    )

    assert client.get(f"/api/v1/roadmap-nodes/{k12_node['id']}/assessment", headers=k12_headers).status_code == 200
    assert seen_profiles[-1] == "k12"

    with client.app.state.database.sessions() as db:
        row = db.get(RoadmapNode, k12_node["id"])
        assert row is not None
        row.best_test_score = 85.0
        db.commit()
    assert (
        client.post(
            f"/api/v1/roadmap-nodes/{k12_node['id']}/practice:generate",
            headers=k12_headers,
            json={"avoid": []},
        ).status_code
        == 200
    )
    assert seen_profiles[-1] == "standard"


def test_migration_0054_upgrade_and_downgrade_roundtrip(tmp_path):
    db_file = tmp_path / "mig0054.db"
    database = Database(f"sqlite:///{db_file.as_posix()}")
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))

    with database.engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
        cols_after = {c["name"] for c in inspect(conn).get_columns("formative_assessments")}
        assert "level" in cols_after
        assert "choice_explanations_json" in cols_after

        command.downgrade(cfg, "0053_mina_story_achievements")
        cols_down = {c["name"] for c in inspect(conn).get_columns("formative_assessments")}
        assert "level" not in cols_down
        assert "choice_explanations_json" not in cols_down

        command.upgrade(cfg, "0054_formative_difficulty_meta")
        cols_reup = {c["name"] for c in inspect(conn).get_columns("formative_assessments")}
        assert "level" in cols_reup
        assert "choice_explanations_json" in cols_reup
    database.engine.dispose()


@pytest.mark.parametrize(
    "answer",
    [
        "Rotations restore the balance of a tree",
        "Quicksort partitions the array around a pivot",
        "Normalization removes redundant data from tables",
    ],
)
def test_the_expected_answer_word_for_word_always_passes(answer):
    # Their verbs are on no verb list, so they were taken for a keyword dump.
    assert grade_formative_answer(
        "short_answer", answer_text=answer, expected_answer=answer, quote=answer + "."
    )
