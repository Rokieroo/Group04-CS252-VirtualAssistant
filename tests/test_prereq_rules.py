"""Tests for deterministic canonical prerequisite rules (Issue #438)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.llm import FakeLLM
from app.roadmap import (
    Edge,
    build_roadmap,
    default_prerequisite_rules,
    find_cycles,
    infer_prerequisites,
    load_prerequisite_rules,
    match_topic_concepts,
)


def test_default_prerequisites_yaml_is_valid_dag():
    rules = default_prerequisite_rules()
    assert len(rules.concepts) > 30
    assert len(rules.edges) > 40
    edge_objs = [Edge(r.parent, r.child, "strict", r.confidence, r.reason) for r in rules.edges]
    assert find_cycles(list(rules.concepts), edge_objs) == []


@pytest.mark.parametrize(
    ("yaml_text", "match"),
    [
        (
            "concepts:\n  - id: bad.item\n    subject_id: nonexistent.subject\n    name: X\nedges: []\n",
            "unknown_subject_id",
        ),
        (
            "concepts: []\nedges:\n  - parent: unknown.a\n    child: ds.lists\n    confidence: 0.9\n",
            "unknown_prerequisite_parent",
        ),
        (
            "concepts: []\nedges:\n  - parent: ds.lists\n    child: ds.lists\n    confidence: 0.9\n",
            "self_loop_prerequisite",
        ),
        (
            "concepts: []\nedges:\n  - parent: ds.lists\n    child: ds.trees\n    confidence: 1.5\n",
            "invalid_prerequisite_confidence",
        ),
        (
            (
                "concepts: []\nedges:\n"
                "  - parent: ds.lists\n    child: ds.trees\n    confidence: 0.9\n"
                "  - parent: ds.trees\n    child: ds.lists\n    confidence: 0.9\n"
            ),
            "prerequisite_rules_cycle",
        ),
    ],
)
def test_load_prerequisite_rules_rejects_invalid_definitions(tmp_path: Path, yaml_text: str, match: str):
    bad_file = tmp_path / "bad_prereqs.yaml"
    bad_file.write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_prerequisite_rules(bad_file)


def test_longest_phrase_wins_and_bilingual_matching():
    # "Binary Search Trees" should resolve specifically to ds.bst, not ds.searching or ds.trees-core
    assert match_topic_concepts("Binary Search Trees") == ["ds.bst"]

    # Vietnamese diacritics and 'đ' normalize cleanly
    assert match_topic_concepts("Con trỏ và cấp phát động") == ["prog.pointers"]
    assert match_topic_concepts("Danh sách liên kết đơn") == ["ds.linked-lists"]
    assert match_topic_concepts("Đệ quy") == ["prog.recursion"]
    assert match_topic_concepts("Quy hoạch động") == ["ds.dp"]

    # Multi-concept titles match each distinct canonical concept
    matched = set(match_topic_concepts("Graphs: BFS and DFS"))
    assert {"ds.graphs-core", "ds.bfs", "ds.dfs"}.issubset(matched)

    # Generic admin labels do not fire false matches
    assert match_topic_concepts("Course Orientation") == []
    assert match_topic_concepts("Midterm Review") == []


def test_build_roadmap_builds_branching_dsa_dag_without_llm():
    topics = [
        {"title": "Pointers and Dynamic Memory", "week": 1},
        {"title": "Linked Lists", "week": 2},
        {"title": "Queues", "week": 3},
        {"title": "Recursion", "week": 3},
        {"title": "Binary Trees", "week": 4},
        {"title": "Binary Search Trees", "week": 5},
        {"title": "Heaps and Priority Queues", "week": 5},
        {"title": "Graphs", "week": 6},
        {"title": "Breadth-First Search", "week": 7},
        {"title": "Shortest Paths (Dijkstra)", "week": 8},
        {"title": "Dynamic Programming", "week": 9},
    ]
    milestones = [
        {"title": "Midterm Exam", "week": 5},
        {"title": "Final Exam", "week": 10},
    ]

    roadmap = build_roadmap(topics, milestones=milestones, llm=None)

    assert roadmap.cycles == []
    assert len(roadmap.order) == len(topics) + len(milestones)

    strict_pairs = {(e.parent, e.child) for e in roadmap.edges if e.kind == "strict"}
    assert ("pointers-and-dynamic-memory", "linked-lists") in strict_pairs
    assert ("recursion", "binary-trees") in strict_pairs
    assert ("binary-trees", "binary-search-trees") in strict_pairs
    assert ("binary-trees", "heaps-and-priority-queues") in strict_pairs
    assert ("queues", "breadth-first-search") in strict_pairs
    assert ("graphs", "breadth-first-search") in strict_pairs
    assert ("breadth-first-search", "shortest-paths-dijkstra") in strict_pairs
    assert ("heaps-and-priority-queues", "shortest-paths-dijkstra") in strict_pairs
    assert ("recursion", "dynamic-programming") in strict_pairs


def test_bridged_two_hop_inference_and_transitive_pruning():
    # Without "Binary Trees", Recursion (W2) bridges across omitted ds.trees-core -> Graphs (W6)
    without_trees = [
        {"slug": "recursion", "title": "Recursion", "week": 2},
        {"slug": "graphs", "title": "Graphs", "week": 6},
    ]
    bridged = infer_prerequisites(without_trees)
    assert [(e.parent, e.child) for e in bridged] == [("recursion", "graphs")]

    # With "Binary Trees" in W4, transitive reduction drops recursion -> graphs
    with_trees = [
        {"slug": "recursion", "title": "Recursion", "week": 2},
        {"slug": "trees", "title": "Binary Trees", "week": 4},
        {"slug": "graphs", "title": "Graphs", "week": 6},
    ]
    pruned = infer_prerequisites(with_trees)
    assert {(e.parent, e.child) for e in pruned} == {
        ("recursion", "trees"),
        ("trees", "graphs"),
    }


def test_week_order_and_opt_out_and_llm_merge():
    # Backward week ordering is never violated by canonical rules
    reversed_weeks = [
        {"slug": "graphs", "title": "Graphs", "week": 1},
        {"slug": "trees", "title": "Binary Trees", "week": 4},
    ]
    assert infer_prerequisites(reversed_weeks) == []

    # Opting out of canonical rules leaves only soft week-order edges when llm=None
    topics = [
        {"title": "Recursion", "week": 1},
        {"title": "Binary Trees", "week": 2},
    ]
    soft_only = build_roadmap(topics, llm=None, use_canonical_rules=False)
    assert [(e.parent, e.child, e.kind) for e in soft_only.edges] == [
        ("recursion", "binary-trees", "soft"),
    ]

    # Merging canonical rules + LLM adds niche LLM edges while pruning transitive shortcuts
    merged_topics = [
        {"title": "Recursion", "week": 1},
        {"title": "Binary Trees", "week": 2},
        {"title": "Custom Course Capstone", "week": 3},
    ]
    llm_reply = json.dumps(
        {
            "prerequisites": [
                {
                    "parent_slug": "binary-trees",
                    "child_slug": "custom-course-capstone",
                    "confidence": 0.85,
                    "reason": "Capstone implements a tree index",
                },
                {
                    "parent_slug": "recursion",
                    "child_slug": "custom-course-capstone",
                    "confidence": 0.75,
                    "reason": "Transitive shortcut to prune",
                },
            ]
        }
    )
    merged = build_roadmap(merged_topics, llm=FakeLLM({"candidates": llm_reply}))
    strict_pairs = {(e.parent, e.child) for e in merged.edges if e.kind == "strict"}
    assert strict_pairs == {
        ("recursion", "binary-trees"),
        ("binary-trees", "custom-course-capstone"),
    }


def test_vietnamese_k12_and_computational_thinking_graphs_offline():
    k12_topics = [
        {"slug": "limits", "title": "Giới hạn của hàm số", "week": 1},
        {"slug": "derivatives", "title": "Đạo hàm và ứng dụng", "week": 5},
        {"slug": "integrals", "title": "Nguyên hàm và tích phân", "week": 10},
    ]
    k12_edges = infer_prerequisites(k12_topics)
    assert {(e.parent, e.child) for e in k12_edges} == {
        ("limits", "derivatives"),
        ("derivatives", "integrals"),
    }

    ct_topics = [
        {"slug": "framing", "title": "Problem Framing", "week": 1},
        {"slug": "reqs", "title": "Requirements Engineering", "week": 2},
        {"slug": "arch", "title": "System Architecture", "week": 5},
        {"slug": "deploy", "title": "Deployment", "week": 9},
    ]
    ct_edges = infer_prerequisites(ct_topics)
    assert {(e.parent, e.child) for e in ct_edges} == {
        ("framing", "reqs"),
        ("reqs", "arch"),
        ("arch", "deploy"),
    }


def test_api_roadmap_generate_persists_canonical_strict_edges_offline(client, headers):
    course_res = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures and Algorithms", "language": "en", "level": "university"},
    )
    assert course_res.status_code == 201, course_res.text
    course_id = course_res.json()["id"]

    syl_res = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": (
                "Week 1: Pointers and Dynamic Memory\n"
                "Week 2: Linked Lists\n"
                "Week 3: Recursion\n"
                "Week 4: Binary Trees\n"
                "Week 5: Binary Search Trees"
            ),
            "assessments": [{"name": "Final Exam", "due_week": 6}],
        },
    )
    assert syl_res.status_code == 201, syl_res.text
    syllabus_id = syl_res.json()["id"]

    # Mirrors the real UI flow: generate directly from the saved syllabus (no LLM needed).
    gen_res = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=headers,
        json={"syllabus_id": syllabus_id},
    )
    assert gen_res.status_code == 201, gen_res.text
    roadmap_id = gen_res.json()["id"]

    graph_res = client.get(f"/api/v1/roadmaps/{roadmap_id}/graph", headers=headers)
    assert graph_res.status_code == 200, graph_res.text
    graph = graph_res.json()

    id_by_title = {n["title"]: n["id"] for n in graph["nodes"]}
    strict_pairs = {
        (e["parent"], e["child"]) for e in graph["edges"] if e["kind"] == "strict"
    }
    assert (id_by_title["Pointers and Dynamic Memory"], id_by_title["Linked Lists"]) in strict_pairs
    assert (id_by_title["Recursion"], id_by_title["Binary Trees"]) in strict_pairs
    assert (id_by_title["Binary Trees"], id_by_title["Binary Search Trees"]) in strict_pairs
