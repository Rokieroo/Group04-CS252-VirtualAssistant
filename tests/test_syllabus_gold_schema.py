"""Validate eval/syllabus/*.gold.json against gold.schema.json (offline)."""

import json
import re
from datetime import date
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from app.roadmap.nodes import resolve_week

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
        assert week["topic"] == "; ".join(t["title"] for t in week["topics"])
    for item in data["assessments"]:
        assert item["name"] == item["title"]
    if data["input_type"] == "program_curriculum":
        assert data["courses"] == data["program_courses"]


_PAGE_MARKER_RE = re.compile(r"(?:---\s*PAGE\s+(\d+)\s*---|\[Page\s+(\d+)\])", re.IGNORECASE)


def _iter_source_pages(value: object):
    """Yield every non-null ``source_page`` integer nested inside a gold record."""
    if isinstance(value, dict):
        page = value.get("source_page")
        if page is not None:
            yield page
        for child in value.values():
            yield from _iter_source_pages(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_source_pages(child)


def check_resolved_weeks(data: dict) -> None:
    """``resolved_week`` follows the SCHEMA.md derivation order."""
    week_numbers = [w["week"] for w in data["weeks"]]
    max_week = max(week_numbers) if week_numbers else None
    term_start = data["course_info"].get("term_start")
    for item in data["assessments"]:
        if item["due_week"] is not None:
            assert item["resolved_week"] == item["due_week"]
        elif item["due_date"] is not None and term_start is not None:
            # Week 1 starts on term_start, as app.roadmap.resolve_week counts it.
            days = (date.fromisoformat(item["due_date"]) - date.fromisoformat(term_start)).days
            assert item["resolved_week"] == (days // 7 + 1 if days >= 0 else None)
        else:
            expected = (max_week + 1) if max_week is not None else None
            assert item["resolved_week"] == expected


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.name)
def test_gold_resolved_week_matches_schema_rule(path):
    check_resolved_weeks(json.loads(path.read_text(encoding="utf-8")))


def _record(weeks, term_start, due_date, resolved):
    return {
        "weeks": [{"week": w} for w in weeks],
        "course_info": {"term_start": term_start},
        "assessments": [{"due_week": None, "due_date": due_date, "resolved_week": resolved}],
    }


@pytest.mark.parametrize(("due_date", "resolved"), [
    ("2025-08-24", None),
    ("2025-08-31", None),
    ("2025-09-01", 1),
    ("2025-09-07", 1),
    ("2025-09-08", 2),
])
def test_term_boundary(due_date, resolved):
    check_resolved_weeks(_record([10], "2025-09-01", due_date, resolved))


@pytest.mark.parametrize("resolved", [-1, 0, 1, 11])
def test_pre_term_date_is_unscheduled(resolved):
    with pytest.raises(AssertionError):
        check_resolved_weeks(_record([10], "2025-09-01", "2025-08-31", resolved))


def test_explicit_week_precedes_pre_term_date():
    record = _record([10], "2025-09-01", "2025-08-31", 4)
    record["assessments"][0]["due_week"] = 4
    check_resolved_weeks(record)


@pytest.mark.parametrize(("weeks", "term_start", "due_week", "due_date", "expected"), [
    ([10], "2025-09-01", None, "2025-08-24", None),
    ([10], "2025-09-01", None, "2025-08-31", None),
    ([10], "2025-09-01", None, "2025-09-01", 1),
    ([10], "2025-09-01", None, "2025-09-07", 1),
    ([10], "2025-09-01", None, "2025-09-08", 2),
    ([10], "2026-09-01", None, "2026-12-18", 16),
    ([10], "2025-09-01", 4, "2025-08-31", 4),
    ([10], None, None, "2025-10-15", 11),
    ([], None, None, None, None),
])
def test_schema_rule_matches_runtime_resolve_week(weeks, term_start, due_week, due_date, expected):
    """Gold-schema derivation stays in lockstep with app.roadmap.nodes.resolve_week."""
    actual = resolve_week(due_week, due_date=due_date, term_start=term_start, topic_weeks=weeks)
    assert actual == expected
    record = _record(weeks, term_start, due_date, actual)
    record["assessments"][0]["due_week"] = due_week
    check_resolved_weeks(record)


@pytest.mark.parametrize(("record", "valid"), [
    (_record([10], "2025-09-01", "2025-10-15", 7), True),  # date-derived: term start known
    (_record([10], "2025-09-01", "2025-10-15", 1), False),
    (_record([10], None, "2025-10-15", 7), False),  # no term start: the date cannot place it
    (_record([10], None, "2025-10-15", 11), True),
    (_record([15], None, None, 16), True),  # no due fields: after the last topic week
    (_record([], None, None, None), True),  # no topic weeks either: null
    (_record([], None, None, 1), False),
], ids=["date", "date-wrong-week", "date-no-term", "date-no-term-fallback", "fallback", "no-weeks-null", "no-weeks-week1"])
def test_resolved_week_rule_on_edge_records(record, valid):
    if valid:
        check_resolved_weeks(record)
    else:
        with pytest.raises(AssertionError):
            check_resolved_weeks(record)


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.name)
def test_gold_citations_and_program_curriculum_invariants(path):
    """Check program-curriculum flags and TXT-only page-citation bounds."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["input_type"] == "program_curriculum":
        assert data["weeks"] == []
        assert data.get("weeks_inferred") is not True

    stem = path.name.removesuffix(".gold.json")
    has_binary = any(path.with_name(stem + ext).is_file() for ext in (".pdf", ".docx"))
    txt_path = path.with_name(stem + ".txt")
    if not has_binary and txt_path.is_file():
        txt = txt_path.read_text(encoding="utf-8")
        pages = [int(a or b) for a, b in _PAGE_MARKER_RE.findall(txt)]
        max_page = max(pages) if pages else 1
        for page in _iter_source_pages(data):
            assert page <= max_page, f"{path.name}: source_page {page} exceeds {max_page}"
