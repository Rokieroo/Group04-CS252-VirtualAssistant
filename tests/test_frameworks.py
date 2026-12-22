"""Structural checks for data/domains/*.json (offline, stdlib only)."""

import json
from pathlib import Path

import pytest

from app.roadmap.pacing import ProgramCoursePlanInput, pace_program_courses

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
    codes = [n["code"] for n in fw["nodes"]]
    assert len(codes) == len(set(codes)), "duplicate course codes"
    edge_pairs = [(e["from"], e["to"]) for e in fw["edges"]]
    assert len(edge_pairs) == len(set(edge_pairs)), "duplicate course edges"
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


@pytest.mark.parametrize("path", FRAMEWORKS, ids=lambda p: p.name)
def test_every_course_has_enriched_topic_graph_and_source(path):
    """Issue #557: each course has 8-15 topics, est_minutes, intra-course prereq DAG, and source."""
    fw = json.loads(path.read_text(encoding="utf-8"))
    for n in fw["nodes"]:
        cid = n["id"]
        topics = n["topics"]
        assert 8 <= len(topics) <= 15, f"{cid}: expected 8..15 topics, got {len(topics)}"
        if "topics_vi" in n:
            assert len(n["topics_vi"]) == len(topics), f"{cid}: topics_vi length mismatch"
            assert all(isinstance(t, str) and t.strip() for t in n["topics_vi"]), cid

        source = n.get("source")
        assert isinstance(source, dict), f"{cid}: missing source attribution"
        assert source.get("reference", "").strip(), f"{cid}: missing source.reference"
        assert source.get("curriculum", "").strip(), f"{cid}: missing source.curriculum"
        for syl_id in source.get("syllabus_ids", ()):
            assert syl_id in SYLLABUS_IDS, f"{cid}: unknown syllabus_id {syl_id!r}"
        if n.get("syllabus_id"):
            assert n["syllabus_id"] in source.get("syllabus_ids", ()), (
                f"{cid}: syllabus_id {n['syllabus_id']!r} missing from source.syllabus_ids"
            )

        tg = n.get("topic_graph")
        assert isinstance(tg, dict), f"{cid}: missing topic_graph"
        tnodes = tg.get("nodes") or []
        tedges = tg.get("edges") or []
        assert len(tnodes) == len(topics), f"{cid}: topic_graph.nodes length mismatch"
        assert [t["title"] for t in tnodes] == topics, f"{cid}: topic_graph titles out of sync"
        if "topics_vi" in n:
            assert [t.get("title_vi") for t in tnodes] == n["topics_vi"], cid

        tids = [t["id"] for t in tnodes]
        assert len(tids) == len(set(tids)), f"{cid}: duplicate topic ids"
        tid_index = {tid: i for i, tid in enumerate(tids)}
        for t in tnodes:
            assert isinstance(t.get("est_minutes"), int), f"{cid}/{t['id']}: non-int est_minutes"
            assert 30 <= t["est_minutes"] <= 480, f"{cid}/{t['id']}: unrealistic est_minutes"

        min_edges = len(tnodes) - 1 if fw["domain"] == "it_cs" else len(tnodes) - 3
        assert len(tedges) >= min_edges, f"{cid}: too few intra-course topic prereq edges"
        tedge_pairs = [(e["from"], e["to"]) for e in tedges]
        assert len(tedge_pairs) == len(set(tedge_pairs)), f"{cid}: duplicate topic_graph edges"
        connected_tids: set[str] = set()
        for e in tedges:
            assert e["from"] in tid_index and e["to"] in tid_index, f"{cid}: dangling edge {e}"
            assert e["from"] != e["to"], f"{cid}: self-loop {e}"
            assert e.get("reason", "").strip(), f"{cid}: missing edge reason {e}"
            assert tid_index[e["from"]] < tid_index[e["to"]], (
                f"{cid}: topic edge not in topological order {e}"
            )
            connected_tids.add(e["from"])
            connected_tids.add(e["to"])
        assert connected_tids == set(tids), f"{cid}: isolated topic(s) {set(tids) - connected_tids}"
        assert not _has_cycle(tids, tedges), f"{cid}: intra-course topic cycle"


@pytest.mark.parametrize("self_level", ["basic", "intermediate", "advanced"])
def test_a_four_credit_it_course_takes_40_to_120_hours_at_every_level(self_level):
    nodes = json.loads((ROOT / "data" / "domains" / "it_cs.json").read_text(encoding="utf-8"))["nodes"]
    courses = [
        ProgramCoursePlanInput(
            course_id=n["id"], title=n["name"], tier=n["tier"], topics=tuple(n["topics"]), known=False,
            weak_topics=weak, topic_base_minutes={t["title"]: t["est_minutes"] for t in n["topic_graph"]["nodes"]},
        )
        for n in nodes
        for weak in ((), tuple(n["topics"]))  # nothing tested yet, and every topic missed
    ]
    assert {n["credits"] for n in nodes} == {4}
    for course in courses:
        paced = pace_program_courses([course], self_level=self_level).courses[course.course_id]
        assert 40 <= paced.estimated_hours <= 120, (course.course_id, paced.estimated_hours)


def test_it_cs_coverage_and_backward_compatibility():
    """Issue #557: it_cs framework covers >= 15 courses while preserving original 11 IDs."""
    fw = json.loads((ROOT / "data" / "domains" / "it_cs.json").read_text(encoding="utf-8"))
    nodes = fw["nodes"]
    ids = {n["id"] for n in nodes}
    assert len(nodes) >= 15
    legacy_ids = {
        "nmlt",
        "ktlt",
        "calculus",
        "linear_algebra",
        "dsa",
        "oop",
        "prob_stats",
        "db",
        "os",
        "ml",
        "ai",
    }
    assert legacy_ids.issubset(ids)
    assert {n["tier"] for n in nodes} == {1, 2, 3}
    for n in nodes:
        assert n.get("code", "").strip(), n["id"]
        assert n.get("name_vi", "").strip(), n["id"]
        assert n.get("clos_vi") and all(c.strip() for c in n["clos_vi"]), n["id"]


def test_k12_vn_coverage_and_subjects():
    """Issue #557: k12_vn framework covers >= 3 subjects across grades 10-12 with GDPT 2018 notes."""
    fw = json.loads((ROOT / "data" / "domains" / "k12_vn.json").read_text(encoding="utf-8"))
    nodes = fw["nodes"]
    ids = {n["id"] for n in nodes}
    legacy_math_ids = {
        "m11_luong_giac",
        "m11_day_so",
        "m11_gioi_han",
        "m11_dao_ham",
        "m11_hinh_khong_gian",
        "m11_xac_suat",
        "m12_khao_sat_ham_so",
        "m12_nguyen_ham_tich_phan",
        "m12_oxyz",
    }
    assert legacy_math_ids.issubset(ids)
    subjects = {n.get("subject") for n in nodes}
    assert len(subjects) >= 3
    assert {"math", "physics", "chemistry", "informatics", "english"}.issubset(subjects)
    assert {n.get("grade") for n in nodes} == {10, 11, 12}
    for n in nodes:
        assert n.get("code", "").strip(), n["id"]
        assert n.get("subject_vi", "").strip(), n["id"]
        assert "GDPT 2018" in n["source"]["curriculum"], n["id"]


def test_goal_selection_benchmark_valid_and_passes_offline():
    """Issue #557: 10-goal VI/EN offline benchmark validates against frameworks and passes."""
    import importlib.util

    dataset = ROOT / "eval" / "goal_selection.jsonl"
    assert dataset.is_file()
    rows = [
        json.loads(line)
        for line in dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) >= 10

    fw_ids = {
        p.stem: {n["id"] for n in json.loads(p.read_text(encoding="utf-8"))["nodes"]}
        for p in FRAMEWORKS
    }
    seen_ids: set[str] = set()
    tracks: set[str] = set()
    languages: set[str] = set()
    levels: set[str] = set()

    for row in rows:
        gid = row["id"]
        assert gid not in seen_ids, f"duplicate goal id {gid}"
        seen_ids.add(gid)
        track = row["track"]
        assert track in fw_ids, f"{gid}: unknown track {track}"
        tracks.add(track)
        assert row["language"] in ("en", "vi")
        languages.add(row["language"])
        assert row["self_level"] in ("basic", "intermediate", "advanced")
        levels.add(row["self_level"])
        assert row["goal_text"].strip()
        assert row["expected_course_ids"]
        for field in ("expected_course_ids", "expected_prereq_ids", "excluded_course_ids"):
            for cid in row[field]:
                assert cid in fw_ids[track], f"{gid}: {field} contains unknown course {cid}"
        assert set(row["excluded_course_ids"]).isdisjoint(
            set(row["expected_course_ids"]) | set(row["expected_prereq_ids"])
        ), f"{gid}: excluded_course_ids overlaps expected courses or prereqs"

    assert tracks == {"it_cs", "k12_vn"}
    assert languages == {"en", "vi"}
    assert levels == {"basic", "intermediate", "advanced"}

    spec = importlib.util.spec_from_file_location(
        "eval_run_goal_selection", ROOT / "eval" / "run_goal_selection.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    summary = mod.evaluate_goal_cases(dataset)
    assert summary["passed"] == summary["total"] == len(rows), summary["results"]
    assert summary["mean_target_recall"] == 1.0
    assert summary["mean_prereq_recall"] == 1.0
    assert summary["mean_precision"] >= 0.90
