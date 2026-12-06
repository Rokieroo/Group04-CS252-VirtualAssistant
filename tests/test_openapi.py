"""docs/openapi.json is the contract the UI codes against; it must match the app."""

import json
from pathlib import Path

from assistant.backend.config import Settings
from assistant.backend.main import create_app

CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"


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
    import re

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
        format_checker=Draft202012Validator.FORMAT_CHECKER,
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
