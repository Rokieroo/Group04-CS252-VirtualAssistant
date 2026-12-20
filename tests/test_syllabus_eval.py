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


def test_main_fails_when_no_single_course_items_are_scored(tmp_path, monkeypatch, capsys):
    import run_syllabus

    from app.llm import FakeLLM

    monkeypatch.setattr(run_syllabus, "get_client", lambda: FakeLLM())

    # 1) Empty dataset directory must not pass with F1 = 1.0
    monkeypatch.setattr(sys, "argv", ["run_syllabus.py", "--dir", str(tmp_path)])
    assert run_syllabus.main() == 1

    # 2) Directory with only program_curriculum must not pass either (even when classification succeeds)
    curriculum_response = json.dumps({
        "document_kind": "program_curriculum",
        "course": {"code": "CS", "title": "Program Curriculum", "language": "en", "source_page": 1},
        "textbooks": [],
        "outcomes": [{"code": "CLO1", "text": "Program overview", "bloom_level": "apply", "source_page": 1}],
        "weeks": [{"week": 1, "topics": ["Program overview"], "readings": [], "source_page": 1}],
        "assessments": [],
    })
    monkeypatch.setattr(run_syllabus, "get_client", lambda: FakeLLM({"<document_text>": curriculum_response}))
    curriculum = {
        "id": "curriculum_only",
        "input_type": "program_curriculum",
        "weeks": [],
        "assessments": [],
    }
    (tmp_path / "01_curriculum.gold.json").write_text(json.dumps(curriculum), encoding="utf-8")
    (tmp_path / "01_curriculum.txt").write_text("Program Curriculum\nWeek 1: Program overview\nCLO1: Program overview", encoding="utf-8")
    capsys.readouterr()
    assert run_syllabus.main() == 1
    assert "Classification accuracy: 1/1 (100.0%)" in capsys.readouterr().out

    # 3) Single-course syllabus with empty weeks and assessments (scored == 0) must fail
    monkeypatch.setattr(run_syllabus, "get_client", lambda: FakeLLM())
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


def test_extract_with_retry_handles_transient_429_and_skips_daily_quota(monkeypatch):
    import pytest
    import run_syllabus

    from app.llm import RetryableError

    slept: list[float] = []
    calls = 0

    def flaky_extract(llm, pages):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise RetryableError("Gemini HTTP 429", retry_after=10.0)
        return "ok-draft"

    monkeypatch.setattr(run_syllabus, "extract_syllabus", flaky_extract)
    assert run_syllabus._extract_with_retry(None, ["p"], max_retries=2, sleep_fn=slept.append) == "ok-draft"
    assert slept == [15.0, 30.0]

    slept.clear()
    monkeypatch.setattr(
        run_syllabus,
        "extract_syllabus",
        lambda llm, pages: (_ for _ in ()).throw(RetryableError("Gemini HTTP 429", retry_after=3600.0)),
    )
    with pytest.raises(RetryableError):
        run_syllabus._extract_with_retry(None, ["p"], max_retries=2, sleep_fn=slept.append)
    assert slept == []

    from app.llm import ModelNotFoundError

    calls_404 = 0

    def missing_model(llm, pages):
        nonlocal calls_404
        calls_404 += 1
        raise ModelNotFoundError("Gemini model unavailable (HTTP 404)")

    monkeypatch.setattr(run_syllabus, "extract_syllabus", missing_model)
    with pytest.raises(ModelNotFoundError):
        run_syllabus._extract_with_retry(None, ["p"], max_retries=2, sleep_fn=slept.append)
    assert calls_404 == 1
    assert slept == []


def test_extract_with_retry_retries_when_model_a_503_and_model_b_404(monkeypatch):
    from types import SimpleNamespace

    import run_syllabus

    from app.llm.gemini import GeminiClient

    valid_json = json.dumps({
        "document_kind": "syllabus",
        "input_type": "detailed_weekly",
        "confidence": 0.95,
        "guidance_message": "x",
        "course": {"code": "CS101", "title": "CS101", "source_page": 1},
        "outcomes": [],
        "weeks": [
            {"week": 1, "topics": ["Intro"], "readings": [], "estimated": False, "source_page": 1},
            {"week": 2, "topics": ["Trees"], "readings": [], "estimated": False, "source_page": 1},
        ],
        "assessments": [],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    })

    calls: list[str] = []

    class MixedModels:
        def generate_content(self, *, model, **kwargs):
            from google.genai.errors import ClientError

            calls.append(model)
            if model == "model-b":
                raise ClientError(404, {"error": {"message": "Model not found"}})
            if len([m for m in calls if m == "model-a"]) == 1:
                raise RetryableError("Gemini HTTP 503")
            return SimpleNamespace(text=valid_json, usage_metadata=None)

    from app.llm import RetryableError

    client = GeminiClient("test-key", ["model-a", "model-b"])
    client._client = SimpleNamespace(models=MixedModels())
    monkeypatch.setattr("app.llm.gemini.time.sleep", lambda _: None)

    slept: list[float] = []
    draft = run_syllabus._extract_with_retry(
        client,
        ["ĐỀ CƯƠNG CS101\nWeek 1: Intro\nWeek 2: Trees"],
        max_retries=2,
        sleep_fn=slept.append,
    )
    assert draft.input_type == "detailed_weekly"
    assert slept == [15.0]
    assert calls == ["model-a", "model-b", "model-a"]





def test_validation_keeps_the_gold_answers_of_real_pdf_and_docx_syllabi():
    # #556: Gemini read real PDFs right; validation dropped CLOs and weights the text layer
    # broke across lines. No LLM here, so the regression runs in CI.
    import run_syllabus

    golds = [(f, json.loads(f.read_text(encoding="utf-8"))) for f in sorted(DATASET.glob("*.gold.json"))]
    assert sum(run_syllabus.document_for(f).suffix != ".txt" for f, _ in golds) >= 15
    assert run_syllabus.ground_gold(golds) == 0
