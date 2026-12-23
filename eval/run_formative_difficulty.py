"""Evaluation harness for Issue #632 (formative reasoning, difficulty mix, grading, blind solve).

Usage:
    python eval/run_formative_difficulty.py --offline
    python eval/run_formative_difficulty.py --llm --json

Each case has a ``split``: "original" shipped with PR #654, "dev" shaped the current rules,
"heldout" and "fresh" were written before anyone looked at how the rules did on them and were
used to fix general bugs only after their first run (first-run numbers are in the note).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.formative import (
    SourcePassage,
    generate_formative_questions,
    grade_formative_answer,
    normalize_question_level,
    select_balanced_questions,
    target_level_mix,
    verify_grounded_question,
    verify_questions_with_llm,
)
from app.formative.generator import _answer_grounded, _extract_target_phrase
from app.formative.text import tokenize_content
from app.llm import FakeLLM, get_client

DATASET = ROOT / "eval" / "formative_difficulty.jsonl"


def _load_cases(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _blind_guess_choice(prompt: str, choices: list[str]) -> int:
    """Deterministic source-blind heuristic solver: length outlier or prompt-word overlap."""
    if not choices:
        return 0
    prompt_toks = tokenize_content(prompt)
    best_idx = 0
    best_score = (-1, -1)
    for idx, choice in enumerate(choices):
        overlap = len(tokenize_content(choice) & prompt_toks)
        score = (overlap, len(choice))
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def _blind_llm_choice(llm, prompt: str, choices: list[str]) -> int:
    schema = {
        "type": "object",
        "properties": {"choice_index": {"type": "integer"}},
        "required": ["choice_index"],
    }
    numbered = "\n".join(f"[{i}] {c}" for i, c in enumerate(choices))
    ask = f"Answer without any reference source:\n{prompt}\n{numbered}\nReturn choice_index."
    try:
        res = llm.complete(ask, json_schema=schema, max_tokens=64, temperature=0.0)
        data = json.loads(res.text)
        idx = data.get("choice_index")
        if isinstance(idx, int) and 0 <= idx < len(choices):
            return idx
    except (ValueError, TypeError, RuntimeError):
        return _blind_guess_choice(prompt, choices)
    return _blind_guess_choice(prompt, choices)


def run_eval(*, use_llm: bool = False) -> dict:
    cases = _load_cases(DATASET)
    llm = get_client() if use_llm else None

    # 1. Offline question check, per split and kind of defect. "accepted" is good only for "valid".
    checks: dict[str, Counter[str]] = {}
    accepted_questions = []
    for c in cases:
        if c["section"] != "reasoning_verify":
            continue
        passages = [SourcePassage(**p) for p in c["passages"]]
        q = verify_grounded_question(c["candidate"], passages)
        category = c.get("category") or ("valid" if c["expect_accept"] else "defect")
        count = checks.setdefault(f"{c.get('split', 'original')}/{category}", Counter())
        count["total"] += 1
        count["accepted"] += q is not None
        if c["expect_accept"] and q is not None:
            accepted_questions.append(q)

    # 2. Whether a rejecting verdict is obeyed. The verdicts are canned: this does not measure a model.
    audit_defect_total = audit_defect_accepted = 0
    for c in cases:
        if c["section"] != "tier2_audit":
            continue
        passages = [SourcePassage(**p) for p in c["passages"]]
        q = verify_grounded_question(c["candidate"], passages)
        if q is None:
            audit_defect_total += 1
            continue
        stub = FakeLLM({"Verify": json.dumps({"verdicts": [c["verdict"]]})})
        refs = {(p.source_ref, p.source_page): p.text for p in passages}
        kept, _ = verify_questions_with_llm([q], refs, stub, direct_grounded_fn=_answer_grounded)
        audit_defect_total += 1
        if kept:
            audit_defect_accepted += 1

    # 3. Short-answer grading: wrong answers let through, and right answers refused
    grades: dict[str, Counter[str]] = {}
    for c in cases:
        if c["section"] != "grading":
            continue
        passed = grade_formative_answer(
            "short_answer",
            answer_text=c["answer_text"],
            expected_answer=c["expected_answer"],
            quote=c.get("quote", ""),
            llm=llm if use_llm else None,
        )
        for key in (c.get("split", "original"), c["category"]):
            count = grades.setdefault(key, Counter())
            side = "right" if c["expect_correct"] else "wrong"
            count[side] += 1
            count[f"{side}_passed"] += passed

    # 4. Offline filler-word check + basic check_tier
    filler_total = filler_bad = 0
    for c in cases:
        if c["section"] != "offline_filler":
            continue
        filler_total += 1
        target = _extract_target_phrase(c["sentence"])
        low = (target or "").casefold()
        if "concepts" in c:
            filler_bad += bool(low) and not any(word in low for word in c["concepts"])
        else:
            filler_bad += low in {w.casefold() for w in c["forbidden"]}

    offline_sets_basic = 0
    offline_sets_total = 0
    offline_levels: Counter[str] = Counter()
    blind_scores: list[float] = []
    for c in cases:
        if c["section"] != "offline_set":
            continue
        passages = [SourcePassage(**p) for p in c["passages"]]
        res = generate_formative_questions(
            c["topic"],
            passages,
            llm=llm if use_llm else None,
            language=c["language"],
            count=5,
            mode="mixed",
        )
        offline_sets_total += 1
        if res.provider == "offline" and getattr(res, "check_tier", None) == "basic":
            offline_sets_basic += 1
        for q in res.questions:
            offline_levels[normalize_question_level(q.level)] += 1
        choice_qs = [q for q in res.questions if q.kind in ("multiple_choice", "true_false") and q.correct_index is not None]
        if choice_qs:
            hits = sum(
                1
                for q in choice_qs
                if (_blind_llm_choice(llm, q.prompt, q.choices) if use_llm else _blind_guess_choice(q.prompt, q.choices))
                == q.correct_index
            )
            blind_scores.append(100.0 * hits / len(choice_qs))

    # Source-blind check on accepted reasoning questions too
    if accepted_questions:
        hits = sum(
            1
            for q in accepted_questions
            if (_blind_llm_choice(llm, q.prompt, q.choices) if use_llm else _blind_guess_choice(q.prompt, q.choices))
            == q.correct_index
        )
        blind_scores.append(100.0 * hits / len(accepted_questions))

    # 5. Difficulty mix share across standard / advanced / k12 profiles
    mix_shares: dict[str, dict[str, float]] = {}
    for c in cases:
        if c["section"] != "level_mix":
            continue
        class _StubQ:
            def __init__(self, level: str, kind: str) -> None:
                self.level = normalize_question_level(level)
                self.kind = kind

        pool = [_StubQ(item["level"], item["kind"]) for item in c["candidates"]]
        mix = target_level_mix(c["count"], c["profile"])
        selected = select_balanced_questions(pool, c["count"], mix, mode="mixed")
        cnt = Counter(q.level for q in selected)
        total = max(1, len(selected))
        mix_shares[c["profile"]] = {
            lvl: round(100.0 * cnt.get(lvl, 0) / total, 1)
            for lvl in ("recall", "apply", "analyze")
        }

    blind_pass_80 = (
        round(100.0 * sum(1 for s in blind_scores if s >= 80.0) / len(blind_scores), 1)
        if blind_scores
        else 0.0
    )
    offline_level_total = max(1, sum(offline_levels.values()))
    return {
        "mode": "llm" if use_llm else "offline",
        "offline_check_accepted": {
            key: f"{count['accepted']}/{count['total']}" for key, count in sorted(checks.items())
        },
        "model_verdicts_ignored (canned verdicts)": f"{audit_defect_accepted}/{audit_defect_total}",
        "level_mix_shares_pct": mix_shares,
        "offline_generated_level_shares_pct": {
            lvl: round(100.0 * offline_levels.get(lvl, 0) / offline_level_total, 1)
            for lvl in ("recall", "apply", "analyze")
        },
        "source_blind_80_pass_rate_pct": blind_pass_80,
        "source_blind_sets_evaluated": len(blind_scores),
        "short_answers": {
            key: ", ".join(
                f"{side} answers passed {count[f'{side}_passed']}/{count[side]}"
                for side in ("wrong", "right")
                if count[side]
            )
            for key, count in grades.items()
        },
        "offline_filler_blank_rate": f"{filler_bad}/{filler_total}",
        "offline_sets_marked_basic": f"{offline_sets_basic}/{offline_sets_total}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate formative difficulty & grading (#632).")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--offline", action="store_true", help="Run deterministic offline eval (default).")
    group.add_argument("--llm", action="store_true", help="Include live LLM calls (requires API key).")
    parser.add_argument("--json", action="store_true", help="Output JSON.")
    args = parser.parse_args()

    report = run_eval(use_llm=args.llm)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"=== Formative Difficulty Eval ({report['mode']}) ===")
    for key, value in report.items():
        if key == "mode":
            continue
        if isinstance(value, dict):
            print(f"- {key}:")
            for name, entry in value.items():
                print(f"    {name}: {entry}")
        else:
            print(f"- {key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
