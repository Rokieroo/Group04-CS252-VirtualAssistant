"""The syllabus F1 metric in eval/run_syllabus.py (#59), checked against the real gold files."""

import json
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1] / "eval"
sys.path.insert(0, str(EVAL))

from run_syllabus import DATASET, FIELDS, f1, score, similar


def as_parsed(gold: dict) -> dict:
    """What a perfect parser returns for a gold file: topics split at commas."""
    return {
        "weeks": [{"week": w["week"], "topics": w["topic"].split(", ")} for w in gold["weeks"]],
        "assessments": [{"title": a["name"], "weight": a["weight"], "due_week": a["due_week"]}
                        for a in gold["assessments"]],
    }


def test_a_perfect_parse_scores_one_on_every_gold_file():
    gold_files = sorted(DATASET.glob("*.gold.json"))
    assert len(gold_files) >= 10
    for gold_file in gold_files:
        gold = json.loads(gold_file.read_text(encoding="utf-8"))
        counts = score(as_parsed(gold), gold)
        assert all(f1(counts, name) == 1.0 for name in FIELDS), gold_file.name


def test_wrong_weights_and_missing_weeks_lower_the_score():
    gold = json.loads(next(DATASET.glob("01_*.gold.json")).read_text(encoding="utf-8"))
    parsed = as_parsed(gold)
    parsed["weeks"] = parsed["weeks"][:5]
    parsed["assessments"][0]["weight"] += 10
    counts = score(parsed, gold)
    assert f1(counts, "weeks") == 2 * 5 / (5 + 10)
    assert f1(counts, "weights") == 2 * 2 / (3 + 3)
    assert f1(counts, "milestones") == 1.0


def test_similar_ignores_case_punctuation_and_a_dropped_word():
    assert similar("System Architecture, API Design, Data Modeling, and Defensive Safeguards.",
                   "System architecture, API design, data modeling, defensive safeguards")
    assert not similar("Final Exam", "Midterm Project Milestone")


def test_an_undated_schedule_scores_topics_without_the_labellers_week_numbers():
    gold = json.loads(next(DATASET.glob("19_*.gold.json")).read_text(encoding="utf-8"))
    assert gold["weeks_inferred"]
    parsed = as_parsed(gold)
    for row in parsed["weeks"]:  # one unit more or less shifts every later number
        row["week"] += 1
    counts = score(parsed, gold)
    assert f1(counts, "topics") == 1.0 and counts["weeks_gold"] == 0

    gold["weeks_inferred"] = False  # a dated schedule still scores the week of a topic
    assert f1(score(parsed, gold), "topics") == 0.0


def test_an_unmigrated_corpus_stops_before_any_provider_call(tmp_path, monkeypatch, capsys):
    import run_syllabus

    (tmp_path / "a.gold.json").write_text(json.dumps({"id": "a", "input_type": "course_syllabus"}), encoding="utf-8")
    (tmp_path / "b.gold.json").write_text(json.dumps({"id": "b"}), encoding="utf-8")

    def no_provider():
        raise AssertionError("provider requested before the corpus was validated")

    monkeypatch.setattr(run_syllabus, "get_client", no_provider)
    monkeypatch.setattr(sys, "argv", ["run_syllabus.py", "--dir", str(tmp_path)])
    assert run_syllabus.main() == 1
    assert "b.gold.json" in capsys.readouterr().out
