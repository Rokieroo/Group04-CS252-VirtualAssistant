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


def test_short_cs_aliases_gated_in_k12_and_non_cs_roadmaps():
    # Substring occurrences of short aliases never match CS concepts
    assert match_topic_concepts("Hàm bậc hai") == []
    assert "ds.trees-core" not in match_topic_concepts("Probability Tree")
    assert match_topic_concepts("Family Tree") == []
    assert match_topic_concepts("Tech Stack") == []
    assert match_topic_concepts("Feedback Loops") == []
    assert match_topic_concepts("Compost Heap") == []

    # Even exact short aliases are suppressed in K-12 or non-CS roadmaps without CS context
    assert match_topic_concepts("Hàm", account_level="k12") == []
    assert match_topic_concepts("Stacks", account_level="k12") == []
    assert (
        infer_prerequisites(
            [
                {"slug": "quad", "title": "Hàm bậc hai", "week": 1},
                {"slug": "rec", "title": "Đệ quy", "week": 2},
            ],
            account_level="k12",
        )
        == []
    )
    assert (
        infer_prerequisites(
            [
                {"slug": "loops", "title": "Loops", "week": 1},
                {"slug": "history", "title": "Modern History", "week": 2},
            ]
        )
        == []
    )

    # In a CS roadmap with unambiguous CS context, exact short titles still link
    cs_edges = infer_prerequisites(
        [
            {"slug": "vars", "title": "Variables and Data Types", "week": 1},
            {"slug": "loops", "title": "Loops", "week": 2},
            {"slug": "stacks", "title": "Stacks", "week": 3},
            {"slug": "dfs", "title": "Depth-First Search", "week": 4},
        ]
    )
    assert {
        ("vars", "loops"),
        ("stacks", "dfs"),
    }.issubset({(e.parent, e.child) for e in cs_edges})


def test_api_k12_vietnamese_roadmap_gates_cs_and_keeps_k12_edges(client):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "name": "An",
            "email": "an-k12@example.com",
            "password": "correct-horse-123",
            "birth_year": 2009,
            "account_level": "k12",
        },
    )
    assert reg.status_code == 201, reg.text
    k12_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    course_res = client.post(
        "/api/v1/courses",
        headers=k12_headers,
        json={"title": "Toán 12", "language": "vi", "level": "k12"},
    )
    assert course_res.status_code == 201, course_res.text
    course_id = course_res.json()["id"]

    syl_res = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=k12_headers,
        json={
            "raw_text": (
                "Week 1: Hàm bậc hai\n"
                "Week 2: Giới hạn của hàm số\n"
                "Week 3: Đạo hàm và ứng dụng\n"
                "Week 4: Nguyên hàm và tích phân"
            ),
        },
    )
    assert syl_res.status_code == 201, syl_res.text
    syllabus_id = syl_res.json()["id"]

    gen_res = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=k12_headers,
        json={"syllabus_id": syllabus_id},
    )
    assert gen_res.status_code == 201, gen_res.text
    graph_res = client.get(f"/api/v1/roadmaps/{gen_res.json()['id']}/graph", headers=k12_headers)
    assert graph_res.status_code == 200, graph_res.text
    graph = graph_res.json()

    id_by_title = {n["title"]: n["id"] for n in graph["nodes"]}
    strict_pairs = {(e["parent"], e["child"]) for e in graph["edges"] if e["kind"] == "strict"}
    assert (id_by_title["Giới hạn của hàm số"], id_by_title["Đạo hàm và ứng dụng"]) in strict_pairs
    assert (id_by_title["Đạo hàm và ứng dụng"], id_by_title["Nguyên hàm và tích phân"]) in strict_pairs
    # "Hàm bậc hai" must NOT match prog.functions or receive CS edges
    quad_id = id_by_title["Hàm bậc hai"]
    assert all(quad_id not in pair for pair in strict_pairs)


def test_api_roadmap_generate_explicit_nodes_skips_canonical_rules(client, headers):
    course_res = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "language": "en", "level": "university"},
    )
    assert course_res.status_code == 201, course_res.text
    course_id = course_res.json()["id"]

    client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"raw_text": "Week 1: Recursion\nWeek 2: Binary Trees"},
    )

    gen_res = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Recursion", "week": 1, "kind": "topic"},
                {"title": "Binary Trees", "week": 2, "kind": "topic"},
            ]
        },
    )
    assert gen_res.status_code == 201, gen_res.text
    graph = client.get(f"/api/v1/roadmaps/{gen_res.json()['id']}/graph", headers=headers).json()
    assert [e for e in graph["edges"] if e["kind"] == "strict"] == []


def test_api_roadmap_generate_propagates_db_persistence_error(client, headers, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    from assistant.backend import routes_core

    course_res = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "language": "en", "level": "university"},
    )
    assert course_res.status_code == 201, course_res.text
    course_id = course_res.json()["id"]

    syl_res = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"raw_text": "Week 1: Recursion\nWeek 2: Binary Trees"},
    )
    assert syl_res.status_code == 201, syl_res.text

    def _boom(*_args, **_kwargs):
        raise SQLAlchemyError("simulated_db_failure")

    monkeypatch.setattr(routes_core, "persist_built_edges", _boom)

    with pytest.raises(SQLAlchemyError, match="simulated_db_failure"):
        client.post(
            f"/api/v1/courses/{course_id}/roadmap:generate",
            headers=headers,
            json={"syllabus_id": syl_res.json()["id"]},
        )


def test_infer_prerequisites_preserves_none_weeks_without_clamping_to_week_one():
    topics_parent_dated = [
        {"slug": "recursion", "title": "Recursion", "week": 2},
        {"slug": "trees", "title": "Binary Trees", "week": None},
    ]
    assert [(e.parent, e.child) for e in infer_prerequisites(topics_parent_dated)] == [
        ("recursion", "trees")
    ]

    topics_child_dated = [
        {"slug": "recursion", "title": "Recursion", "week": None},
        {"slug": "trees", "title": "Binary Trees", "week": 2},
    ]
    assert [(e.parent, e.child) for e in infer_prerequisites(topics_child_dated)] == [
        ("recursion", "trees")
    ]


def test_week_two_to_none_survives_roadmap_generation(client, headers, monkeypatch):
    from app.roadmap.nodes import NodeSpec
    from assistant.backend import routes_core

    # Bidirectional equal-confidence edges: week=2 beats week=None instead of clamping None to 1.
    tie_llm = FakeLLM(
        {
            "candidates": json.dumps(
                {
                    "prerequisites": [
                        {"parent_slug": "binary-trees", "child_slug": "recursion", "confidence": 0.9},
                        {"parent_slug": "recursion", "child_slug": "binary-trees", "confidence": 0.9},
                    ]
                }
            )
        }
    )
    built = build_roadmap(
        [{"title": "Recursion", "week": 2}, {"title": "Binary Trees", "week": None}],
        llm=tie_llm,
    )
    strict_built = {(e.parent, e.child) for e in built.edges if e.kind == "strict"}
    assert ("recursion", "binary-trees") in strict_built
    assert ("binary-trees", "recursion") not in strict_built

    course_res = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "language": "en", "level": "university"},
    )
    assert course_res.status_code == 201, course_res.text
    course_id = course_res.json()["id"]

    syl_res = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"raw_text": "Week 2: Recursion\nCLO1: Binary Trees\nCLO2: Graphs"},
    )
    assert syl_res.status_code == 201, syl_res.text

    monkeypatch.setattr(
        routes_core,
        "syllabus_specs",
        lambda _db, _syl: [
            NodeSpec("topic", "Recursion", week=2),
            NodeSpec("topic", "Binary Trees", week=None),
            NodeSpec("topic", "Graphs", week=None),
        ],
    )

    gen_res = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=headers,
        json={"syllabus_id": syl_res.json()["id"]},
    )
    assert gen_res.status_code == 201, gen_res.text
    payload = gen_res.json()
    graph = client.get(f"/api/v1/roadmaps/{payload['id']}/graph", headers=headers).json()
    titles_by_id = {n["id"]: n["title"] for n in graph["nodes"]}
    strict_api = {
        (titles_by_id[e["parent"]], titles_by_id[e["child"]])
        for e in graph["edges"]
        if e["kind"] == "strict"
    }
    assert ("Recursion", "Binary Trees") in strict_api
    assert ("Binary Trees", "Graphs") in strict_api
