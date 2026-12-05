"""Validate eval/syllabus/*.gold.json against gold.schema.json (offline)."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

SYLLABUS_DIR = Path(__file__).resolve().parent.parent / "eval" / "syllabus"
SCHEMA = json.loads((SYLLABUS_DIR / "gold.schema.json").read_text(encoding="utf-8"))
GOLD_FILES = sorted(SYLLABUS_DIR.glob("*.gold.json"))

Draft202012Validator.check_schema(SCHEMA)
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.name)
def test_gold_matches_schema(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    errors = sorted(VALIDATOR.iter_errors(data), key=lambda error: list(error.path))
    assert not errors, "\n".join(error.message for error in errors)


def test_gold_files_exist():
    assert len(GOLD_FILES) >= 26

def _legacy_views(data: dict) -> dict:
    """The legacy aliases, rebuilt from the canonical fields."""
    info = data["course_info"]
    return {
        "course_code": info["code"],
        "course_name": info["title"],
        "learning_outcomes": [
            {"code": o["code"], "description": o["text"], "bloom_level": o["bloom_level"]}
            for o in data["outcomes"]
        ],
    }


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.name)
def test_gold_aliases_match_canonical_fields(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    for key, expected in _legacy_views(data).items():
        assert data[key] == expected, f"{key} drifted from its canonical field"
    # weeks[].topic and assessments[].name mirror the canonical fields too.
    for week in data["weeks"]:
        assert week["topic"] == "; ".join(t["title"] for t in week["topics"]) or \
            week["topic"] in [t["title"] for t in week["topics"]]
    for item in data["assessments"]:
        assert item["name"] == item["title"]
    if data["input_type"] == "program_curriculum":
        assert data["courses"] == data["program_courses"]