"""Regression tests for Knowledge Graph extraction quality and post-processing (#334)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "eval"
SYLLABI = EVAL / "syllabus"
GRAPHS = EVAL / "graphs"

if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))

from run_graph import score_graph

from app.concepts import extract_course_concepts
from app.llm import FakeLLM, LLMClient, LLMResult
from app.roadmap import (
    Edge,
    build_roadmap,
    find_cycles,
    parse_prerequisites,
    propose_prerequisites,
    remove_transitive_edges,
)
from app.syllabus import preview_syllabus


class _StubLiveLLM(LLMClient):
    """Non-FakeLLM test double simulating a configured live provider."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = 0

    def complete(self, prompt: str, **options) -> LLMResult:
        self.calls += 1
        return LLMResult(
            text=self.handler(prompt, options),
            input_tokens=100,
            output_tokens=50,
            cost_usd=0.0,
        )


def test_live_page_mentions_enrich_schedule_without_boilerplate_pollution():
    """Unmatched page-window mentions must not dilute concept precision on structured syllabi."""
    syllabus_text = (
        "COURSE SYLLABUS: CS202 Operating Systems\n"
        "Grading Policy: Homework 30%, Midterm 30%, Final 40%.\n"
        "Required Textbook: Silberschatz Operating System Concepts.\n"
        "Week 1: Operating System Architectures, System Calls\n"
        "Week 2: Process Management, Inter-Process Communication (IPC)\n"
        "Week 3: Threads, Concurrency, Multithreaded Models\n"
    )
    parsed = preview_syllabus([syllabus_text], None).parsed

    def handler(_prompt: str, _options: dict) -> str:
        return json.dumps(
            {
                "concepts": [
                    # Matches existing schedule concept -> should enrich summary/aliases, not duplicate
                    {
                        "slug": "threads",
                        "title": "Threads",
                        "summary": "Lightweight execution units inside a process.",
                        "bloom_level": "understand",
                        "source_pages": [1],
                    },
                    # Appears on page 1 in boilerplate/textbook, never in any week -> must be dropped
                    {
                        "slug": "silberschatz-textbook",
                        "title": "Silberschatz Operating System Concepts",
                        "summary": "Primary course textbook.",
                        "bloom_level": "remember",
                        "source_pages": [1],
                    },
                    {
                        "slug": "homework",
                        "title": "Homework",
                        "summary": "30% of course grade.",
                        "bloom_level": "apply",
                        "source_pages": [1],
                    },
                ]
            }
        )

    llm = _StubLiveLLM(handler)
    concepts = extract_course_concepts(parsed, [syllabus_text], llm=llm)
    titles = [c["title"] for c in concepts]

    assert llm.calls >= 1
    assert "Silberschatz Operating System Concepts" not in titles
    assert "Homework" not in titles
    threads = next(c for c in concepts if c["title"] == "Threads")
    assert threads["summary"] == "Lightweight execution units inside a process."


def test_k12_vietnamese_assessments_and_chapter_reviews_are_filtered():
    """Vietnamese THPT exams, reviews, and chapter-exercise lines must not become KG concepts."""
    path = SYLLABI / "33_k12_toan_11_teacher_plan.txt"
    pages = [path.read_text(encoding="utf-8")]
    parsed = preview_syllabus(pages, None).parsed
    concepts = extract_course_concepts(parsed, pages)

    assert len(concepts) >= 30
    titles_lower = [c["title"].casefold() for c in concepts]
    assert not any(t.startswith("kiểm tra") for t in titles_lower)
    assert not any(t.startswith(("ôn tập giữa kì", "ôn tập cuối")) for t in titles_lower)
    assert not any(t.startswith("bài tập cuối chương") for t in titles_lower)


def test_parse_prerequisites_resolves_titles_and_aliases():
    answer = json.dumps(
        {
            "prerequisites": [
                {
                    "parent_slug": "Relational Databases",
                    "child_slug": "Algebraic Query Operations",
                    "confidence": 0.91,
                    "reason": "Relational algebra operates on relations.",
                }
            ]
        }
    )
    edges = parse_prerequisites(
        answer,
        ["relational-databases", "relational-algebra"],
        aliases={
            "Relational Databases": "relational-databases",
            "Algebraic Query Operations": "relational-algebra",
        },
    )
    assert [(e.parent, e.child, e.confidence) for e in edges] == [
        ("relational-databases", "relational-algebra", 0.91)
    ]


def test_remove_transitive_edges_drops_shortcuts_and_preserves_weak_suggestions():
    edges = [
        Edge("a", "b", "strict", 0.92),
        Edge("b", "c", "strict", 0.90),
        Edge("a", "c", "strict", 0.85),  # redundant transitive shortcut -> drop
        Edge("c", "d", "strict", 0.50),  # below STRICT_CONFIDENCE -> suggestion only
        Edge("b", "d", "strict", 0.88),  # NOT transitively covered by enforced edges -> keep
        Edge("a", "d", "soft", 1.0),     # soft edge -> preserved
    ]
    reduced = remove_transitive_edges(edges)
    pairs = [(e.parent, e.child, e.kind) for e in reduced]
    assert ("a", "c", "strict") not in pairs
    assert ("a", "b", "strict") in pairs
    assert ("b", "c", "strict") in pairs
    assert ("b", "d", "strict") in pairs
    assert ("c", "d", "strict") in pairs
    assert ("a", "d", "soft") in pairs


def test_admin_only_schedule_keeps_page_concepts():
    page = "Week 1: Orientation\nBinary Trees are hierarchical data structures."
    parsed = {"weeks": [{"week": 1, "topics": ["Orientation"], "source_page": 1}]}

    def handler(_prompt: str, _options: dict) -> str:
        return json.dumps(
            {
                "concepts": [
                    {
                        "slug": "binary-trees",
                        "title": "Binary Trees",
                        "summary": "Hierarchical data structures.",
                        "bloom_level": "understand",
                        "source_pages": [1],
                    }
                ]
            }
        )

    titles = [c["title"] for c in extract_course_concepts(parsed, [page], llm=_StubLiveLLM(handler))]
    assert titles == ["Binary Trees"]


def test_schedule_topics_differing_in_a_meaningful_word_stay_separate():
    first = "Linear First-Order Differential Equations"
    second = "Linear Second-Order Differential Equations"
    parsed = {"weeks": [{"week": 1, "topics": [first, second], "source_page": 1}]}
    concepts = extract_course_concepts(parsed, [f"Week 1: {first}; {second}"], llm=None)
    assert [c["title"] for c in concepts] == [first, second]


def test_kiem_tra_danh_gia_is_an_assessment():
    topics = [
        "Kiểm tra đánh giá cuối học kỳ 1",
        "Kiểm tra kiểu (Type Checking)",
        "Kiểm tra đánh giá chất lượng phần mềm",
    ]
    parsed = {"weeks": [{"week": 1, "topics": topics, "source_page": 1}]}
    concepts = extract_course_concepts(parsed, ["Tuần 1: " + "; ".join(topics)], llm=None)
    assert [c["title"] for c in concepts] == [
        "Kiểm tra kiểu (Type Checking)",
        "Kiểm tra đánh giá chất lượng phần mềm",
    ]


@pytest.mark.parametrize("alias_a,alias_b", [("Search", "Search"), ("Search", "search")])
def test_an_alias_two_topics_share_resolves_to_neither(alias_a, alias_b):
    topics = [
        {"slug": "a", "title": "Graph Search", "week": 1, "aliases": [alias_a]},
        {"slug": "b", "title": "String Search", "week": 1, "aliases": [alias_b]},
        {"slug": "c", "title": "Shortest Paths", "week": 2},
    ]
    reply = json.dumps(
        {"prerequisites": [{"parent": "Search", "child": "c", "confidence": 0.9}]}
    )
    assert propose_prerequisites(FakeLLM({"candidates": reply}), topics) == []


def test_caller_cutoff_applies_before_transitive_reduction():
    topics = [
        {"slug": "a", "title": "A", "week": 1},
        {"slug": "b", "title": "B", "week": 2},
        {"slug": "c", "title": "C", "week": 3},
    ]
    reply = json.dumps(
        {
            "prerequisites": [
                {"parent_slug": "a", "child_slug": "b", "confidence": 0.70},
                {"parent_slug": "b", "child_slug": "c", "confidence": 0.70},
                {"parent_slug": "a", "child_slug": "c", "confidence": 0.95},
            ]
        }
    )
    edges = propose_prerequisites(FakeLLM({"candidates": reply}), topics, min_confidence=0.9)
    assert [(e.parent, e.child) for e in edges] == [("a", "c")]


def test_build_roadmap_resolves_alias_only_replies():
    reply = json.dumps(
        {"prerequisites": [{"parent_slug": "BFS", "child_slug": "Shortest Paths", "confidence": 0.9}]}
    )
    built = build_roadmap(
        [
            {"title": "Breadth-First Search", "week": 1, "aliases": ["BFS"]},
            {"title": "Shortest Paths", "week": 2},
        ],
        llm=FakeLLM({"candidates": reply}),
    )
    strict = [(e.parent, e.child) for e in built.edges if e.kind == "strict"]
    assert len(strict) == 1


def test_propose_prerequisites_resolves_bidirectional_cycles_and_transitive_shortcuts():
    topics = [
        {"slug": "limits", "title": "Giới hạn của dãy số", "week": 14, "aliases": ["Limits"]},
        {"slug": "fn-limits", "title": "Giới hạn của hàm số", "week": 15},
        {"slug": "continuity", "title": "Hàm số liên tục", "week": 15},
        {"slug": "derivatives", "title": "Định nghĩa đạo hàm", "week": 31},
    ]
    reply = json.dumps(
        {
            "prerequisites": [
                {"parent_slug": "limits", "child_slug": "fn-limits", "confidence": 0.93},
                # Bidirectional same-week pair: higher confidence (0.95) wins
                {"parent_slug": "fn-limits", "child_slug": "continuity", "confidence": 0.95},
                {"parent_slug": "continuity", "child_slug": "fn-limits", "confidence": 0.70},
                {"parent_slug": "fn-limits", "child_slug": "derivatives", "confidence": 0.94},
                # Redundant transitive shortcuts via fn-limits
                {"parent_slug": "limits", "child_slug": "continuity", "confidence": 0.80},
                {"parent_slug": "limits", "child_slug": "derivatives", "confidence": 0.82},
                # Backward week edge -> must be dropped
                {"parent_slug": "derivatives", "child_slug": "limits", "confidence": 0.99},
            ]
        }
    )
    edges = propose_prerequisites(FakeLLM({"candidates": reply}), topics)
    pairs = {(e.parent, e.child) for e in edges}
    assert pairs == {
        ("limits", "fn-limits"),
        ("fn-limits", "continuity"),
        ("fn-limits", "derivatives"),
    }
    assert find_cycles([t["slug"] for t in topics], edges) == []


def test_postprocessing_meets_kg_quality_targets_under_noisy_simulated_llm():
    """With post-processing, realistic noisy LLM output (extra mentions + shortcuts) exceeds #334 targets."""
    gold = json.loads((GRAPHS / "04_cs202_operating_systems.gold.json").read_text(encoding="utf-8"))
    pages = [(SYLLABI / gold["source_file"]).read_text(encoding="utf-8")]
    parsed = preview_syllabus(pages, None).parsed

    # Simulate a noisy live LLM emitting boilerplate page mentions alongside true concepts
    # and emitting both direct edges AND redundant transitive/reverse shortcuts.
    def handler(prompt: str, options: dict) -> str:
        props = (options.get("json_schema") or {}).get("properties", {})
        if "concepts" in props:
            return json.dumps(
                {
                    "concepts": [
                        {
                            "slug": "course-policies",
                            "title": "Operating Systems Concepts",
                            "summary": "Course title header.",
                            "bloom_level": "remember",
                            "source_pages": [1],
                        },
                        {
                            "slug": "grading",
                            "title": "Grading Breakdown",
                            "summary": "Assessment weights.",
                            "bloom_level": "remember",
                            "source_pages": [1],
                        },
                    ]
                }
            )
        # Emit realistic direct prerequisites + transitive shortcuts + 1 reverse-week edge
        return json.dumps(
            {
                "prerequisites": [
                    {
                        "parent_slug": "Introduction to Operating System Architectures",
                        "child_slug": "Process Life Cycles",
                        "confidence": 0.95,
                    },
                    {
                        "parent_slug": "Process Life Cycles",
                        "child_slug": "Inter-Process Communication (IPC)",
                        "confidence": 0.91,
                    },
                    {
                        "parent_slug": "Process Life Cycles",
                        "child_slug": "Threads",
                        "confidence": 0.94,
                    },
                    {
                        "parent_slug": "Process Life Cycles",
                        "child_slug": "CPU Scheduling Algorithms (FCFS, SJF, Round Robin, MLQ)",
                        "confidence": 0.92,
                    },
                    {
                        "parent_slug": "Threads",
                        "child_slug": "Critical Section Problem",
                        "confidence": 0.95,
                    },
                    {
                        "parent_slug": "Critical Section Problem",
                        "child_slug": "Deadlocks",
                        "confidence": 0.93,
                    },
                    {
                        "parent_slug": "Process Life Cycles",
                        "child_slug": "Main Memory Organization",
                        "confidence": 0.89,
                    },
                    {
                        "parent_slug": "Main Memory Organization",
                        "child_slug": "Virtual Memory",
                        "confidence": 0.95,
                    },
                    {
                        "parent_slug": "Mass Storage Systems",
                        "child_slug": "File System Interface",
                        "confidence": 0.90,
                    },
                    # Noisy transitive shortcuts that post-processing must drop:
                    {
                        "parent_slug": "Introduction to Operating System Architectures",
                        "child_slug": "Threads",
                        "confidence": 0.80,
                    },
                    {
                        "parent_slug": "Process Life Cycles",
                        "child_slug": "Deadlocks",
                        "confidence": 0.78,
                    },
                    {
                        "parent_slug": "Process Life Cycles",
                        "child_slug": "Virtual Memory",
                        "confidence": 0.75,
                    },
                    # Reverse-week edge that post-processing must drop:
                    {
                        "parent_slug": "Virtual Memory",
                        "child_slug": "Process Life Cycles",
                        "confidence": 0.90,
                    },
                ]
            }
        )

    llm = _StubLiveLLM(handler)
    concepts = extract_course_concepts(parsed, pages, llm=llm)
    proposed = propose_prerequisites(llm, concepts)
    roadmap = build_roadmap(concepts, milestones=parsed.get("assessments", []), prereq_edges=proposed)
    metrics = score_graph(concepts, roadmap.edges, gold)

    assert metrics["concept_f1"] > 0.75, metrics
    assert metrics["strict_f1"] > 0.50, metrics
    assert metrics["cycles"] == 0


def test_vietnamese_subject_topic_starting_with_kiem_tra_is_preserved():
    """Subject topics like 'Kiểm tra kiểu (Type Checking)' must survive while assessments are filtered."""
    syllabus_text = (
        "Week 1: Kiểm tra kiểu (Type Checking), Kiểm tra giữa kì I, Kiểm tra, Bài kiểm tra 15 phút\n"
    )
    parsed = {"weeks": [{"week": 1, "topics": [
        "Kiểm tra kiểu (Type Checking)",
        "Kiểm tra giữa kì I",
        "Kiểm tra",
        "Bài kiểm tra 15 phút",
    ], "source_page": 1}]}
    concepts = extract_course_concepts(parsed, [syllabus_text], llm=None)
    titles = [c["title"] for c in concepts]
    assert titles == ["Kiểm tra kiểu (Type Checking)"]


def test_parse_prerequisites_resolves_long_aliases_sharing_80_char_slug_prefix():
    """Aliases > 80 chars sharing the same 80-char slugify prefix must resolve via comparison_key."""
    shared_prefix = "Foundations of Distributed Consensus Protocols and Fault Tolerant State Replication "
    assert len(shared_prefix) > 80
    alias_a = f"{shared_prefix}Part One Paxos"
    alias_b = f"{shared_prefix}Part Two Raft"
    answer = json.dumps(
        {
            "prerequisites": [
                {
                    "parent_slug": alias_a,
                    "child_slug": alias_b,
                    "confidence": 0.9,
                }
            ]
        }
    )
    edges = parse_prerequisites(
        answer,
        ["paxos", "raft"],
        aliases={alias_a: "paxos", alias_b: "raft"},
    )
    assert [(e.parent, e.child, e.confidence) for e in edges] == [("paxos", "raft", 0.9)]


def test_remove_transitive_edges_rejects_cyclic_strict_subgraph():
    """remove_transitive_edges must raise ValueError when enforced strict edges contain a cycle."""
    cyclic_edges = [
        Edge("a", "b", "strict", 0.9),
        Edge("b", "a", "strict", 0.9),
    ]
    with pytest.raises(ValueError, match="acyclic"):
        remove_transitive_edges(cyclic_edges)

    # A cycle only among weak/soft edges does not make the enforced strict subgraph cyclic.
    mixed_edges = [
        Edge("a", "b", "strict", 0.9),
        Edge("b", "c", "strict", 0.9),
        Edge("a", "c", "strict", 0.9),
        Edge("c", "a", "strict", 0.5),
    ]
    reduced = remove_transitive_edges(mixed_edges)
    assert [(e.parent, e.child, e.confidence) for e in reduced] == [
        ("a", "b", 0.9),
        ("b", "c", 0.9),
        ("c", "a", 0.5),
    ]


def test_clo_or_page_mention_does_not_merge_high_overlap_distinct_topics():
    """Distinct topics (e.g. First-Order vs Second-Order ODEs) must not merge via Dice overlap."""
    first = "Linear First-Order Differential Equations"
    second = "Linear Second-Order Differential Equations"
    page = f"Week 1: {first}\nCLO1: solve ({second}, Laplace Transform)."
    parsed = {
        "weeks": [{"week": 1, "topics": [first], "source_page": 1}],
        "outcomes": [{"code": "CLO1", "text": f"Solve ({second}, Laplace Transform)", "source_page": 1}],
    }
    titles = [c["title"] for c in extract_course_concepts(parsed, [page], llm=None)]
    assert first in titles
    assert second in titles


def test_roadmap_generate_preserves_direct_and_reverse_candidates_around_copied_prereqs(
    app, client
):
    from sqlalchemy import text

    from app.llm import get_client
    from assistant.backend.catalog_models import Concept, RoadmapEdge

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "name": "KG Learner",
            "email": "kg_reconcile@example.com",
            "password": "correct-horse-123",
            "birth_year": 2004,
        },
    ).json()
    headers = {"Authorization": f"Bearer {reg['access_token']}"}
    user_id = reg["user"]["id"]

    course = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Algorithms", "language": "en"}
    ).json()
    with app.state.database.sessions() as db:
        ca = Concept(course_id=course["id"], slug="alpha", title="Alpha")
        cb = Concept(course_id=course["id"], slug="beta", title="Beta")
        cc = Concept(course_id=course["id"], slug="gamma", title="Gamma")
        db.add_all([ca, cb, cc])
        db.flush()
        # Pre-existing copied concept prereq C -> B rules out LLM's B -> C.
        db.execute(
            text(
                "INSERT INTO prereqs (parent_id, child_id, kind, confidence) "
                "VALUES (:p, :c, 'strict', 0.99)"
            ),
            {"p": cc.id, "c": cb.id},
        )
        db.commit()

    def handler(_prompt: str, _options: dict) -> str:
        return json.dumps(
            {
                "prerequisites": [
                    # Direct A -> B and cycle-forming B -> C; A -> C must NOT be prematurely dropped as transitive!
                    {"parent_slug": "alpha", "child_slug": "beta", "confidence": 0.90},
                    {"parent_slug": "beta", "child_slug": "gamma", "confidence": 0.95},
                    {"parent_slug": "alpha", "child_slug": "gamma", "confidence": 0.85},
                ]
            }
        )

    app.dependency_overrides[get_client] = lambda: _StubLiveLLM(handler)
    try:
        resp = client.post(
            f"/api/v1/courses/{course['id']}/roadmap:generate",
            headers=headers,
            json={
                "nodes": [
                    {"title": "Alpha", "week": 1, "type": "topic"},
                    {"title": "Beta", "week": 2, "type": "topic"},
                    {"title": "Gamma", "week": 2, "type": "topic"},
                ]
            },
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 201, resp.text
    rm = resp.json()
    by_title = {n["title"]: n["id"] for n in rm["nodes"]}
    with app.state.database.sessions() as db:
        strict_pairs = {
            (e.parent_id, e.child_id)
            for e in db.query(RoadmapEdge).filter(
                RoadmapEdge.roadmap_id == rm["id"], RoadmapEdge.kind == "strict"
            )
        }
    assert (by_title["Gamma"], by_title["Beta"]) in strict_pairs
    assert (by_title["Alpha"], by_title["Gamma"]) in strict_pairs
    assert (by_title["Beta"], by_title["Gamma"]) not in strict_pairs

    # Opposing same-week pair: existing soft path YNode -> ZNode -> XNode makes
    # higher-confidence XNode -> YNode (0.95) cyclic, so lower-confidence YNode -> XNode (0.75)
    # survives when reconciling against the backend graph (and is not transitively redundant).
    course2 = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Systems", "language": "en"}
    ).json()
    with app.state.database.sessions() as db:
        cx = Concept(course_id=course2["id"], slug="x", title="XNode")
        cy = Concept(course_id=course2["id"], slug="y", title="YNode")
        cz = Concept(course_id=course2["id"], slug="z", title="ZNode")
        db.add_all([cx, cy, cz])
        db.flush()
        db.execute(
            text(
                "INSERT INTO prereqs (parent_id, child_id, kind, confidence) "
                "VALUES (:p1, :c1, 'soft', 0.99), (:p2, :c2, 'soft', 0.99)"
            ),
            {"p1": cy.id, "c1": cz.id, "p2": cz.id, "c2": cx.id},
        )
        db.commit()

    def handler2(_prompt: str, _options: dict) -> str:
        return json.dumps(
            {
                "prerequisites": [
                    {"parent_slug": "xnode", "child_slug": "ynode", "confidence": 0.95},
                    {"parent_slug": "ynode", "child_slug": "xnode", "confidence": 0.75},
                ]
            }
        )

    app.dependency_overrides[get_client] = lambda: _StubLiveLLM(handler2)
    try:
        resp2 = client.post(
            f"/api/v1/courses/{course2['id']}/roadmap:generate",
            headers=headers,
            json={
                "nodes": [
                    {"title": "XNode", "week": 1, "type": "topic"},
                    {"title": "YNode", "week": 1, "type": "topic"},
                    {"title": "ZNode", "week": 1, "type": "topic"},
                ]
            },
        )
    finally:
        app.dependency_overrides.clear()
    assert resp2.status_code == 201, resp2.text
    rm2 = resp2.json()
    by_title2 = {n["title"]: n["id"] for n in rm2["nodes"]}
    with app.state.database.sessions() as db:
        saved = [
            (e.parent_id, e.child_id)
            for e in db.query(RoadmapEdge).filter(
                RoadmapEdge.roadmap_id == rm2["id"], RoadmapEdge.kind == "strict"
            )
        ]
    assert (by_title2["YNode"], by_title2["XNode"]) in saved
    assert user_id and course["id"]


def test_ungrounded_schedule_topics_do_not_suppress_llm_page_concepts():
    """Ungrounded/out-of-bounds schedule topics must not block valid LLM page concepts."""
    page = "Week 1 covers Recursion and Dynamic Programming with grounded lecture exercises."
    parsed = {
        "weeks": [
            {"week": 1, "topics": ["Ghost Syllabus Topic Not In Page"], "source_page": 1},
            {"week": 2, "topics": ["Out Of Bounds Topic"], "source_page": 9},
        ],
        "outcomes": [],
    }
    handler = lambda _prompt, _opts: json.dumps(
        {
            "concepts": [
                {
                    "slug": "recursion",
                    "title": "Recursion",
                    "summary": "Recursive problem solving.",
                    "bloom_level": "understand",
                    "source_pages": [1],
                },
                {
                    "slug": "dynamic-programming",
                    "title": "Dynamic Programming",
                    "summary": "Optimal substructure.",
                    "bloom_level": "apply",
                    "source_pages": [1],
                },
            ]
        }
    )
    titles = [
        c["title"]
        for c in extract_course_concepts(parsed, [page], llm=_StubLiveLLM(handler))
    ]
    assert titles == ["Recursion", "Dynamic Programming"]

    # Contrast: once a real schedule topic IS grounded, unmatched boilerplate still drops.
    parsed_grounded = {
        "weeks": [{"week": 1, "topics": ["Recursion"], "source_page": 1}],
        "outcomes": [],
    }
    titles_grounded = [
        c["title"]
        for c in extract_course_concepts(parsed_grounded, [page], llm=_StubLiveLLM(handler))
    ]
    assert titles_grounded == ["Recursion"]

