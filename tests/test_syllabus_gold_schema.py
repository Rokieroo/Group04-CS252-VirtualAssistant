"""Validate eval/syllabus/*.gold.json against gold.schema.json (stdlib only, offline)."""

import json
from pathlib import Path

import pytest

SYLLABUS_DIR = Path(__file__).resolve().parent.parent / "eval" / "syllabus"
SCHEMA = json.loads((SYLLABUS_DIR / "gold.schema.json").read_text(encoding="utf-8"))
GOLD_FILES = sorted(SYLLABUS_DIR.glob("*.gold.json"))

_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
          "array": list, "object": dict, "null": type(None)}


def _errors(value, schema, path="$"):
    errs = []
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in {schema['enum']}")
    t = schema.get("type")
    if t is not None:
        names = t if isinstance(t, list) else [t]
        if not any(isinstance(value, _TYPES[n]) and not (n in ("integer", "number") and isinstance(value, bool))
                   for n in names):
            return errs + [f"{path}: expected {names}, got {type(value).__name__}"]
    if isinstance(value, dict):
        errs += [f"{path}: missing '{k}'" for k in schema.get("required", []) if k not in value]
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                errs += _errors(value[k], sub, f"{path}.{k}")
    elif isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errs += _errors(item, schema["items"], f"{path}[{i}]")
    return errs


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.name)
def test_gold_matches_schema(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert _errors(data, SCHEMA) == []


def test_gold_files_exist():
    assert len(GOLD_FILES) >= 26
