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


def test_pages_sample_matches_published_contract():
    import hashlib
    import re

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
    # Validate each recorded response against the matching OpenAPI operation.
    from jsonschema import Draft202012Validator

    for key, response in snapshot["responses"].items():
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
        Draft202012Validator({**schema, "components": spec["components"]}).validate(
            response
        )
