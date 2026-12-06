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


def test_resolved_week_matches_gold_schema_rules():
    for gold_file in sorted(DATASET.glob("*.gold.json")):
        gold = json.loads(gold_file.read_text(encoding="utf-8"))
        max_topic_week = max((w["week"] for w in gold["weeks"]), default=None)
        for item in gold["assessments"]:
            resolved = item.get("resolved_week")
            assert resolved is None or (isinstance(resolved, int) and resolved >= 1), gold_file.name
            if item.get("due_week") is not None:
                assert resolved == item["due_week"], gold_file.name
            elif not item.get("due_date"):
                expected = None if max_topic_week is None else max_topic_week + 1
                assert resolved == expected, gold_file.name


def test_resolved_week_fallback_and_date_derived_cases():
    def _validate(gold: dict) -> None:
        max_topic_week = max((w["week"] for w in gold["weeks"]), default=None)
        for item in gold["assessments"]:
            resolved = item.get("resolved_week")
            if item.get("due_week") is not None:
                assert resolved == item["due_week"]
            elif not item.get("due_date"):
                expected = None if max_topic_week is None else max_topic_week + 1
                assert resolved == expected
            else:
                assert isinstance(resolved, int) and resolved >= 1

    # Date-derived week when due_week is null but due_date is present
    _validate({
        "weeks": [{"week": 10}],
        "assessments": [{"due_week": None, "due_date": "2025-10-15", "resolved_week": 7}],
    })
    # Fallback to max_topic_week + 1 when both due fields are null
    _validate({
        "weeks": [{"week": 15}],
        "assessments": [{"due_week": None, "due_date": None, "resolved_week": 16}],
    })
    # No topic weeks and both due fields null -> resolved_week must be null
    _validate({
        "weeks": [],
        "assessments": [{"due_week": None, "due_date": None, "resolved_week": None}],
    })


def test_main_fails_when_no_single_course_items_are_scored(tmp_path, monkeypatch):
    import run_syllabus

    from app.llm import FakeLLM

    monkeypatch.setattr(run_syllabus, "get_client", lambda: FakeLLM())

    # 1) Empty dataset directory must not pass with F1 = 1.0
    monkeypatch.setattr(sys, "argv", ["run_syllabus.py", "--dir", str(tmp_path)])
    assert run_syllabus.main() == 1

    # 2) Directory with only program_curriculum must not pass either
    curriculum = {
        "id": "curriculum_only",
        "input_type": "program_curriculum",
        "weeks": [],
        "assessments": [],
    }
    (tmp_path / "01_curriculum.gold.json").write_text(json.dumps(curriculum), encoding="utf-8")
    assert run_syllabus.main() == 1

    # 3) Single-course syllabus with empty weeks and assessments (scored == 0) must fail
    empty_course = {
        "id": "empty_course",
        "input_type": "course_syllabus",
        "weeks": [],
        "assessments": [],
    }
    (tmp_path / "02_empty.gold.json").write_text(json.dumps(empty_course), encoding="utf-8")
    (tmp_path / "02_empty.txt").write_text("Not a syllabus", encoding="utf-8")
    assert run_syllabus.main() == 1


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
