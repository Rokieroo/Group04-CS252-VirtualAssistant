"""Coverage gate for eval/syllabus/*.gold.json (#316, stdlib only, offline)."""

import json
from collections import Counter
from pathlib import Path

SYLLABUS_DIR = Path(__file__).resolve().parent.parent / "eval" / "syllabus"

INPUT_TYPES = ("detailed_weekly", "outcomes_or_topics", "program_curriculum")
MIN_ITCS_PER_TYPE = 3
MIN_K12_PER_TYPE = 1


def test_syllabus_coverage_minimums():
    counts = Counter()
    for path in sorted(SYLLABUS_DIR.glob("*.gold.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        counts[(data["input_type"], data["domain"])] += 1

    for input_type in INPUT_TYPES:
        itcs = counts[(input_type, "it_cs")]
        k12 = counts[(input_type, "k12")]
        assert itcs >= MIN_ITCS_PER_TYPE, (
            f"{input_type}: expected >= {MIN_ITCS_PER_TYPE} it_cs samples, got {itcs}"
        )
        assert k12 >= MIN_K12_PER_TYPE, (
            f"{input_type}: expected >= {MIN_K12_PER_TYPE} k12 samples, got {k12}"
        )
