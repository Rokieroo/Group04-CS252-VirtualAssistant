"""Structural checks for data/domains/*.json (offline, stdlib only)."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAMEWORKS = sorted((ROOT / "data" / "domains").glob("*.json"))
SYLLABUS_IDS = {
    json.loads(p.read_text(encoding="utf-8"))["id"]
    for p in (ROOT / "eval" / "syllabus").glob("*.gold.json")
}


def _has_cycle(nodes, edges):
    graph = {n: [] for n in nodes}
    for e in edges:
        graph[e["from"]].append(e["to"])
    state = {}

    def visit(n):
        if state.get(n) == 1:
            return True
        if state.get(n) == 2:
            return False
        state[n] = 1
        if any(visit(m) for m in graph[n]):
            return True
        state[n] = 2
        return False

    return any(visit(n) for n in nodes)


def test_frameworks_exist():
    assert len(FRAMEWORKS) >= 2


@pytest.mark.parametrize("path", FRAMEWORKS, ids=lambda p: p.name)
def test_framework_is_valid_dag(path):
    fw = json.loads(path.read_text(encoding="utf-8"))
    ids = [n["id"] for n in fw["nodes"]]
    assert len(ids) == len(set(ids)), "duplicate node ids"
    for e in fw["edges"]:
        assert e["from"] in ids and e["to"] in ids, f"dangling edge {e}"
    assert not _has_cycle(ids, fw["edges"]), "prerequisite cycle"
    for n in fw["nodes"]:
        assert n["tier"] in (1, 2, 3)
        if n.get("syllabus_id"):
            assert n["syllabus_id"] in SYLLABUS_IDS
    tiers = {n["id"]: n["tier"] for n in fw["nodes"]}
    for e in fw["edges"]:
        assert tiers[e["from"]] <= tiers[e["to"]], f"prerequisite in higher tier {e}"


@pytest.mark.parametrize("path", FRAMEWORKS, ids=lambda p: p.name)
def test_framework_has_the_content_316_asks_for(path):
    """Each course lists its main topics (IT/CS also a CLO summary); each edge says why."""
    fw = json.loads(path.read_text(encoding="utf-8"))
    for n in fw["nodes"]:
        assert n["topics"] and all(t.strip() for t in n["topics"]), n["id"]
        if fw["domain"] == "it_cs":
            assert n["clos"] and all(c.strip() for c in n["clos"]), n["id"]
    for e in fw["edges"]:
        assert e["reason"].strip(), e
