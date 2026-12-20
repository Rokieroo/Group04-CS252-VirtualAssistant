"""Offline 10-goal benchmark evaluator for domain framework course selection (Issue #557).

Usage::

    python eval/run_goal_selection.py

Evaluates ``app.onboarding.diagnostic.map_goal_to_courses`` (offline deterministic path,
no network or LLM quota) across the 10 Vietnamese & English learner goals in
``eval/goal_selection.jsonl``.

Metrics per case:
- target_recall: fraction of ``expected_course_ids`` present in mapped courses
- prereq_recall: fraction of ``expected_prereq_ids`` present in mapped courses
- precision: fraction of mapped courses in ``expected_course_ids | expected_prereq_ids``
- extra: count of mapped courses outside ``expected_course_ids | expected_prereq_ids``
- exclusion_violations: count of ``excluded_course_ids`` mistakenly mapped
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from app.onboarding.diagnostic import map_goal_to_courses

DATASET = ROOT / "eval" / "goal_selection.jsonl"


def load_goal_cases(path: Path = DATASET) -> list[dict[str, Any]]:
    """Load non-empty JSONL benchmark rows from ``eval/goal_selection.jsonl``."""
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def evaluate_goal_cases(path: Path = DATASET) -> dict[str, Any]:
    """Run offline course selection over every benchmark case and return summary metrics."""
    cases = load_goal_cases(path)
    results: list[dict[str, Any]] = []
    passed = 0
    for case in cases:
        mapped, provider, _ = map_goal_to_courses(
            case["track"],
            case["goal_text"],
            case["self_level"],
            llm=None,
        )
        mapped_set = set(mapped)
        expected = list(case["expected_course_ids"])
        prereqs = list(case["expected_prereq_ids"])
        excluded = list(case["excluded_course_ids"])

        missing_targets = [cid for cid in expected if cid not in mapped_set]
        missing_prereqs = [cid for cid in prereqs if cid not in mapped_set]
        violated_exclusions = [cid for cid in excluded if cid in mapped_set]

        target_recall = (
            (len(expected) - len(missing_targets)) / len(expected) if expected else 1.0
        )
        prereq_recall = (
            (len(prereqs) - len(missing_prereqs)) / len(prereqs) if prereqs else 1.0
        )
        relevant_set = set(expected) | set(prereqs)
        extra_courses = [cid for cid in mapped if cid not in relevant_set]
        precision = len(mapped_set & relevant_set) / len(mapped_set) if mapped_set else 1.0
        extra = len(extra_courses)
        ok = not missing_targets and not missing_prereqs and not violated_exclusions
        passed += int(ok)
        results.append(
            {
                "id": case["id"],
                "track": case["track"],
                "language": case["language"],
                "provider": provider,
                "mapped": mapped,
                "target_recall": target_recall,
                "prereq_recall": prereq_recall,
                "precision": precision,
                "extra": extra,
                "missing_targets": missing_targets,
                "missing_prereqs": missing_prereqs,
                "violated_exclusions": violated_exclusions,
                "passed": ok,
            }
        )

    total = len(results)
    return {
        "total": total,
        "passed": passed,
        "pass_rate": passed / total if total else 0.0,
        "mean_target_recall": (
            sum(r["target_recall"] for r in results) / total if total else 0.0
        ),
        "mean_prereq_recall": (
            sum(r["prereq_recall"] for r in results) / total if total else 0.0
        ),
        "mean_precision": (
            sum(r["precision"] for r in results) / total if total else 0.0
        ),
        "results": results,
    }


def main() -> int:
    summary = evaluate_goal_cases()
    for row in summary["results"]:
        status = "OK  " if row["passed"] else "FAIL"
        print(
            f"[{status}] {row['id']} ({row['track']}/{row['language']}) "
            f"target={row['target_recall']:.0%} prereq={row['prereq_recall']:.0%} "
            f"precision={row['precision']:.0%} extra={row['extra']} "
            f"mapped={row['mapped']}"
        )
        if row["missing_targets"]:
            print(f"       missing_targets={row['missing_targets']}")
        if row["missing_prereqs"]:
            print(f"       missing_prereqs={row['missing_prereqs']}")
        if row["violated_exclusions"]:
            print(f"       violated_exclusions={row['violated_exclusions']}")
    print(
        f"Summary: {summary['passed']}/{summary['total']} passed "
        f"(target_recall={summary['mean_target_recall']:.0%}, "
        f"prereq_recall={summary['mean_prereq_recall']:.0%}, "
        f"mean_precision={summary['mean_precision']:.0%})"
    )
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
