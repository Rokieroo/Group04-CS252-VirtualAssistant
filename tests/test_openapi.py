"""docs/openapi.json is the contract the UI codes against; it must match the app."""

import json
import re
from datetime import date
from pathlib import Path

from assistant.backend.config import Settings
from assistant.backend.main import create_app

CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
_RFC3339_DATETIME_RE = re.compile(
    r"\A(?P<year>\d{4})-(?P<month>0[1-9]|1[0-2])-(?P<day>\d{2})"
    r"[Tt](?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?"
    r"(?:[Zz]|[+-](?:[01]\d|2[0-3]):[0-5]\d)\Z",
    re.ASCII,
)


def _is_rfc3339_datetime(instance: object) -> bool:
    if not isinstance(instance, str):
        return True
    match = _RFC3339_DATETIME_RE.fullmatch(instance)
    if match is None:
        return False
    try:
        date(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
        )
    except ValueError:
        return False
    return True


def _openapi_format_checker():
    from jsonschema import Draft202012Validator, FormatChecker

    checker = FormatChecker(formats=())
    checker.checkers.update(Draft202012Validator.FORMAT_CHECKER.checkers)
    if "date-time" not in checker.checkers:
        checker.checks("date-time")(_is_rfc3339_datetime)
    return checker


def test_committed_openapi_matches_the_app():
    current = create_app(Settings(database_url="sqlite://")).openapi()
    assert json.loads(CONTRACT.read_text(encoding="utf-8")) == current, (
        "API changed: run `python scripts/export_openapi.py` and commit docs/openapi.json"
    )
    upload_file_schema = current["components"]["schemas"][
        "Body_upload_source_api_v1_courses__course_id__sources_post"
    ]["properties"]["file"]
    assert upload_file_schema.get("format") == "binary"
    assert upload_file_schema.get("contentMediaType") == "application/octet-stream"


def _response_validator(spec: dict, key: str):
    from jsonschema import Draft202012Validator

    method, path = key.split(" ", 1)
    path = "/api/v1" + path.split("?")[0]
    operation = next(
        operations[method.lower()]
        for pattern, operations in spec["paths"].items()
        if method.lower() in operations
        and re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", pattern), path)
    )
    responses = operation["responses"]
    success = next(
        value for status, value in responses.items() if status.startswith("2")
    )
    schema = success["content"]["application/json"]["schema"]
    return Draft202012Validator(
        {**schema, "components": spec["components"]},
        format_checker=_openapi_format_checker(),
    )


def test_pages_sample_matches_published_contract():
    import hashlib

    spec = json.loads(CONTRACT.read_text(encoding="utf-8"))
    snapshot = json.loads(
        (CONTRACT.parents[1] / "ui/src/demo-data/course.json").read_text(
            encoding="utf-8"
        )
    )
    assert (
        snapshot["schema"]
        == hashlib.sha256(CONTRACT.read_text(encoding="utf-8").encode()).hexdigest()
    )
    for key, response in snapshot["responses"].items():
        _response_validator(spec, key).validate(response)

    # Recorded /ask must return a substantive cited answer, not repeat the exercise prompt.
    ask_entries = [
        value
        for key, value in snapshot["responses"].items()
        if key.startswith("POST /roadmap-nodes/") and key.endswith("/ask")
    ]
    assert ask_entries
    for entry in ask_entries:
        assert not entry["answer"].startswith("Exercise 1:")
        assert "end users" in entry["answer"].lower()
        assert entry["citations"] and not entry["citations"][0]["quote"].startswith(
            "Exercise 1:"
        )


def test_pages_sample_contract_rejects_malformed_timestamps():
    import pytest
    from jsonschema import ValidationError

    spec = json.loads(CONTRACT.read_text(encoding="utf-8"))
    snapshot = json.loads(
        (CONTRACT.parents[1] / "ui/src/demo-data/course.json").read_text(
            encoding="utf-8"
        )
    )
    validator = _response_validator(spec, "GET /reviews/due")
    broken = [{**snapshot["responses"]["GET /reviews/due"][0], "due_at": "not-a-date"}]
    with pytest.raises(ValidationError):
        validator.validate(broken)


def test_pages_sample_contract_rejects_malformed_timestamps_without_rfc3339_validator(
    monkeypatch,
):
    import pytest
    from jsonschema import Draft202012Validator, ValidationError

    monkeypatch.delitem(
        Draft202012Validator.FORMAT_CHECKER.checkers, "date-time", raising=False
    )

    spec = json.loads(CONTRACT.read_text(encoding="utf-8"))
    snapshot = json.loads(
        (CONTRACT.parents[1] / "ui/src/demo-data/course.json").read_text(
            encoding="utf-8"
        )
    )
    validator = _response_validator(spec, "GET /reviews/due")
    assert "date-time" not in Draft202012Validator.FORMAT_CHECKER.checkers
    validator.validate(snapshot["responses"]["GET /reviews/due"])

    base = snapshot["responses"]["GET /reviews/due"][0]
    for valid_ts in (
        "2024-02-29T12:00:00Z",
        "2026-12-06T23:59:59+07:00",
        "2026-11-23t09:00:00.123456789z",
    ):
        validator.validate([{**base, "due_at": valid_ts}])

    for bad_ts in (
        "not-a-date",
        "2026-12-03",
        "2026-12-03T09:00:00",
        "2026-02-29T00:00:00Z",
        "2026-12-03T09:00:00Z\n",
        "0000-01-01T00:00:00Z",
    ):
        with pytest.raises(ValidationError):
            validator.validate([{**base, "due_at": bad_ts}])
