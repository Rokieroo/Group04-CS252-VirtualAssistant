"""Cross-course prerequisite DAG, curriculum import, and builder wiring tests (#329)."""

from __future__ import annotations

import json

import pytest
from conftest import register

from app.llm import FakeLLM, get_client
from app.llm.base import LLMClient, LLMResult


def _auth(client, email="dag329@example.com"):
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


class _LiveStub(LLMClient):
    def __init__(self, reply: str):
        self._reply = reply

    def complete(self, prompt: str, *, system: str = "", json_schema=None, max_tokens=1024, temperature=0.2, pdf=None) -> LLMResult:
        return LLMResult(text=self._reply, input_tokens=5, output_tokens=5, cost_usd=0.0)


def test_generate_roadmap_preserves_original_titles_and_wires_live_builder(app, client):
    headers = _auth(client, "builder329@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()
    raw = (
        "Week 1: Asymptotic Analysis & Recurrences (Big-O)\n"
        "Week 2: Divide-and-Conquer & Master Theorem\n"
        "Week 3: Dynamic Programming & Memoization\n"
    )
    client.post(
        f"/api/v1/courses/{course['id']}/syllabus",
        headers=headers,
        json={"raw_text": raw},
    )

    edge_payload = json.dumps(
        {
            "edges": [
                {
                    "parent_slug": "asymptotic-analysis-recurrences-big-o",
                    "child_slug": "divide-and-conquer-master-theorem",
                    "confidence": 0.9,
                    "reason": "Asymptotic recurrences prepare the Master Theorem analysis.",
                },
                {
                    "parent_slug": "divide-and-conquer-master-theorem",
                    "child_slug": "dynamic-programming-memoization",
                    "confidence": 0.85,
                    "reason": "Breaking problems into subproblems leads to DP.",
                },
            ]
        }
    )
    app.dependency_overrides[get_client] = lambda: _LiveStub(edge_payload)
    try:
        rm = client.post(
            f"/api/v1/courses/{course['id']}/roadmap:generate",
            headers=headers,
            json={},
        )
    finally:
        app.dependency_overrides.clear()

    assert rm.status_code == 201, rm.text
    body = rm.json()
    assert body["provider"] == "llm"
    assert body["fallback_reason"] is None

    # 100% original syllabus titles preserved cleanly
    titles = [n["title"] for n in body["nodes"] if n["type"] == "topic"]
    assert titles == [
        "Asymptotic Analysis & Recurrences (Big-O)",
        "Divide-and-Conquer & Master Theorem",
        "Dynamic Programming & Memoization",
    ]
    assert all(n["origin"] == "syllabus" for n in body["nodes"])

    graph = client.get(f"/api/v1/roadmaps/{body['id']}/graph", headers=headers).json()
    strict_edges = [e for e in graph["edges"] if e["kind"] == "strict" and e["origin"] == "llm"]
    assert len(strict_edges) == 2
    assert any("Master Theorem" in e["reason"] for e in strict_edges)


def test_program_curriculum_import_and_cross_course_prereq_proposal(client):
    headers = _auth(client, "curr329@example.com")

    curriculum_text = (
        "CS161: Introduction to Programming | 4 credits\n"
        "CS163: Data Structures and Algorithms | 4 credits | Prereq: CS161\n"
        "CS201: Operating Systems | 4 credits | Prereq: CS163\n"
    )
    imported = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={"raw_text": curriculum_text, "language": "en", "auto_link_prereqs": True},
    )
    assert imported.status_code == 201, imported.text
    pm = imported.json()
    by_code = {c["code"]: c for c in pm["courses"]}
    assert by_code["CS161"]["tier"] == 1
    assert by_code["CS163"]["tier"] == 2
    assert by_code["CS201"]["tier"] == 3
    assert any(
        e["parent_course_id"] == by_code["CS161"]["id"]
        and e["child_course_id"] == by_code["CS163"]["id"]
        for e in pm["edges"]
    )
    assert any(
        e["parent_course_id"] == by_code["CS163"]["id"]
        and e["child_course_id"] == by_code["CS201"]["id"]
        for e in pm["edges"]
    )

    # Also test cross-course prereq proposal with heuristic & cycle rejection
    headers2 = _auth(client, "propose329@example.com")
    c_calc = client.post(
        "/api/v1/courses",
        headers=headers2,
        json={"title": "Calculus I", "code": "MTH101", "language": "en"},
    ).json()
    c_ml = client.post(
        "/api/v1/courses",
        headers=headers2,
        json={"title": "Machine Learning", "code": "CS320", "language": "en"},
    ).json()
    # Add reverse edge first so proposing MTH101 -> CS320 would form a cycle and must be filtered
    client.post(
        f"/api/v1/courses/{c_calc['id']}/prereqs",
        headers=headers2,
        json={"parent_course_id": c_ml["id"], "origin": "user", "reason": "Manual reverse edge"},
    )
    prop_cycle = client.post("/api/v1/program-map/prereqs:propose", headers=headers2)
    assert prop_cycle.status_code == 200
    assert prop_cycle.json()["created_count"] == 0

    # Fresh user gets MTH101 -> CS320 inferred cleanly with reason
    headers3 = _auth(client, "propose_ok@example.com")
    mth = client.post(
        "/api/v1/courses",
        headers=headers3,
        json={"title": "Calculus I", "code": "MTH101", "language": "en"},
    ).json()
    ml = client.post(
        "/api/v1/courses",
        headers=headers3,
        json={"title": "Machine Learning", "code": "CS320", "language": "en"},
    ).json()
    prop_ok = client.post("/api/v1/program-map/prereqs:propose", headers=headers3)
    assert prop_ok.status_code == 200, prop_ok.text
    data = prop_ok.json()
    assert data["created_count"] == 1
    assert data["edges"][0]["parent_course_id"] == mth["id"]
    assert data["edges"][0]["child_course_id"] == ml["id"]
    assert data["edges"][0]["origin"] == "llm_inferred"
    assert data["edges"][0]["reason"]

    # Touch FakeLLM import cleanly to verify scripted LLM inference helper offline
    from app.roadmap import propose_course_prerequisites

    llm_edges, provider, _ = propose_course_prerequisites(
        [
            {"id": mth["id"], "code": "MTH101", "title": "Calculus I"},
            {"id": ml["id"], "code": "CS320", "title": "Machine Learning"},
        ],
        llm=FakeLLM(
            {
                "MTH101": json.dumps(
                    {
                        "edges": [
                            {
                                "parent_code": "MTH101",
                                "child_code": "CS320",
                                "reason": "Derivatives and gradients power ML optimization.",
                                "confidence": 0.92,
                            }
                        ]
                    }
                )
            }
        ),
    )
    assert provider == "offline"
    assert len(llm_edges) == 1
    assert "Derivatives" in llm_edges[0]["reason"]


def test_arrow_chains_fold_case_and_diacritics_into_one_course():
    from app.roadmap.program import extract_program_curriculum

    # The second line repeats "Toán 10" in lower case: one course, no KeyError (#365 review).
    courses, edges = extract_program_curriculum("Toán 10 -> Toán 11\ntoán 10 -> Toán 12")
    assert [c["code"] for c in courses] == ["TOAN10", "TOAN11", "TOAN12"]
    assert [(e["parent_course_code"], e["child_course_code"]) for e in edges] == [
        ("TOAN10", "TOAN11"),
        ("TOAN10", "TOAN12"),
    ]


def test_offline_progressions_match_whole_words_only():
    from app.roadmap.program import propose_course_prerequisites

    courses = [
        {"id": "dsa", "code": "CS163", "title": "Data Structures"},
        {"id": "phil", "code": "PHI101", "title": "Philosophy of Mind"},
        {"id": "os", "code": "CS202", "title": "Operating Systems"},
    ]
    edges, _, _ = propose_course_prerequisites(courses)
    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in edges}
    assert ("dsa", "os") in pairs
    assert ("dsa", "phil") not in pairs  # "os" inside "philosophy" is no prerequisite cue


def test_generate_roadmap_repairs_same_week_llm_cycles(app, client):
    from app.llm import get_client

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cycle-fix@example.com",
            "password": "Password123!",
            "name": "Cycle",
            "birth_year": 2002,
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Cycle Test Course", "code": "CS999", "language": "en"},
    ).json()
    syllabus = {
        "course": {"code": {"value": "CS999"}, "title": {"value": "Cycle Test Course"}},
        "weeks": [
            {"week": 1, "topics": ["Alpha Basics", "Beta Basics"]},
            {"week": 2, "topics": ["Gamma Advanced"]},
        ],
    }
    syl = client.post(
        f"/api/v1/courses/{course['id']}/syllabus",
        headers=headers,
        json={"raw_text": json.dumps(syllabus)},
    )
    assert syl.status_code == 201, syl.text

    fake = FakeLLM(
        {
            "Alpha Basics": json.dumps(
                {
                    "edges": [
                        {
                            "parent": "alpha-basics",
                            "child": "beta-basics",
                            "confidence": 0.9,
                            "reason": "Alpha introduces core terms.",
                        },
                        {
                            "parent": "beta-basics",
                            "child": "alpha-basics",
                            "confidence": 0.8,
                            "reason": "Cycle edge that should be repaired.",
                        },
                        {
                            "parent": "alpha-basics",
                            "child": "gamma-advanced",
                            "confidence": 0.95,
                            "reason": "Gamma builds on Alpha.",
                        },
                    ]
                }
            )
        }
    )
    app.dependency_overrides[get_client] = lambda: fake
    try:
        resp = client.post(
            f"/api/v1/courses/{course['id']}/roadmap:generate",
            headers=headers,
            json={"syllabus_id": syl.json()["id"]},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 201, resp.text
    roadmap_id = resp.json()["id"]
    graph = client.get(f"/api/v1/roadmaps/{roadmap_id}/graph", headers=headers)
    assert graph.status_code == 200, graph.text
    gdata = graph.json()
    id_to_title = {n["id"]: n["title"] for n in gdata["nodes"]}
    strict_pairs = {
        (id_to_title[e["parent"]], id_to_title[e["child"]])
        for e in gdata["edges"]
        if e["kind"] == "strict"
    }
    assert ("Alpha Basics", "Beta Basics") in strict_pairs
    assert ("Alpha Basics", "Gamma Advanced") in strict_pairs
    assert ("Beta Basics", "Alpha Basics") not in strict_pairs
    # Parsed JSON is not the original pages: no topic gets a made-up page-1 citation.
    assert all(n["source_page"] is None for n in resp.json()["nodes"] if n["type"] == "topic")


def test_curriculum_accepts_five_digit_course_codes():
    from app.roadmap.program import extract_program_curriculum

    courses, edges = extract_program_curriculum(
        "CSC10012: Programming Basics | 4 credits\n"
        "CSC10014: Introduction to Virtual Assistants | 4 credits | Prereq: CSC10012\n"
        "CS161: Introduction to Programming | 4 credits\n"
    )
    assert [c["code"] for c in courses] == ["CSC10012", "CSC10014", "CS161"]
    assert [(e["parent_course_code"], e["child_course_code"]) for e in edges] == [
        ("CSC10012", "CSC10014")
    ]


def test_arrow_chain_codes_never_merge_distinct_titles():
    from app.roadmap.program import extract_program_curriculum

    courses, edges = extract_program_curriculum(
        "Introduction to Programming I -> Introduction to Programming II"
    )
    assert [c["title"] for c in courses] == [
        "Introduction to Programming I",
        "Introduction to Programming II",
    ]
    assert len({c["code"] for c in courses}) == 2
    assert [(e["parent_course_code"], e["child_course_code"]) for e in edges] == [
        (courses[0]["code"], courses[1]["code"])
    ]

    # The same title gets the same code in a later import, whatever else it meets first.
    later, _ = extract_program_curriculum("Introduction to Programming II -> Capstone")
    assert later[0]["code"] == courses[1]["code"]

    # Titles that differ only past 80 characters are still two courses.
    long = "Advanced Topics in Computational Methods for Scientific and Engineering Applications"
    courses, edges = extract_program_curriculum(f"{long} I -> {long} II")
    assert len({c["code"] for c in courses}) == 2 and len(edges) == 1


def test_course_prereq_proposal_keeps_zero_confidence_and_survives_retryable_errors():
    from app.llm import RetryableError
    from app.roadmap.program import propose_course_prerequisites

    courses = [
        {"id": "a", "code": "ART101", "title": "Drawing"},
        {"id": "b", "code": "ART201", "title": "Painting"},
    ]
    reply = json.dumps(
        {"edges": [{"parent_code": "ART101", "child_code": "ART201", "reason": "r", "confidence": 0.0}]}
    )
    edges, provider, reason = propose_course_prerequisites(courses, llm=_LiveStub(reply))
    assert [e["confidence"] for e in edges] == [0.0]

    malformed = json.dumps(
        {"edges": [{"parent_code": "ART101", "child_code": "ART201", "reason": "r", "confidence": "high"}]}
    )
    edges, provider, _ = propose_course_prerequisites(courses, llm=_LiveStub(malformed))
    assert edges == [] and provider == "llm"
    assert (provider, reason) == ("llm", None)

    class _Exhausted(_LiveStub):
        def complete(self, *args, **kwargs):
            raise RetryableError("HTTP 503 from every model")

    dsa = [
        {"id": "p", "code": "CS161", "title": "Introduction to Programming"},
        {"id": "d", "code": "CS163", "title": "Data Structures"},
    ]
    edges, provider, reason = propose_course_prerequisites(dsa, llm=_Exhausted(""))
    assert (provider, reason) == ("offline", "provider_unavailable")
    assert [(e["parent_course_id"], e["child_course_id"]) for e in edges] == [("p", "d")]


def test_explicit_codes_never_claim_a_course_through_the_legacy_alias(client):
    headers = _auth(client, "legacy-alias@example.com")
    client.post("/api/v1/courses", headers=headers, json={"title": "CS 401", "code": "CS401"})
    payload = {
        "courses": [{"code": "CS402", "title": "CS 401"}],
        "edges": [{"parent_course_code": "CS401", "child_course_code": "CS402"}],
        "auto_link_prereqs": False,
    }
    res = client.post("/api/v1/program-map:import", headers=headers, json=payload)
    assert res.status_code == 201, res.text
    by_code = {c["code"]: c["id"] for c in client.get("/api/v1/courses", headers=headers).json()}
    assert by_code["CS401"] != by_code["CS402"]
    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in res.json()["edges"]}
    assert (by_code["CS401"], by_code["CS402"]) in pairs


def test_import_keeps_courses_with_different_codes_and_resolves_newly_assigned_codes(client):
    headers = _auth(client, "import-codes@example.com")
    client.post("/api/v1/courses", headers=headers, json={"title": "Calculus I"})
    payload = {
        "courses": [
            {"code": "MTH101", "title": "Calculus I"},
            {"code": "CS320", "title": "Numerical Methods"},
            {"code": "CS401", "title": "Special Topics"},
            {"code": "CS402", "title": "Special Topics"},
        ],
        "edges": [
            {"parent_course_code": "MTH101", "child_course_code": "CS320"},
            {"parent_course_code": "CS401", "child_course_code": "CS402"},
        ],
        "auto_link_prereqs": False,
    }
    res = client.post("/api/v1/program-map:import", headers=headers, json=payload)
    assert res.status_code == 201, res.text
    courses = client.get("/api/v1/courses", headers=headers).json()
    by_code = {c["code"]: c["id"] for c in courses}
    assert {"MTH101", "CS320", "CS401", "CS402"} <= set(by_code)
    assert sum(c["title"] == "Calculus I" for c in courses) == 1
    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in res.json()["edges"]}
    assert (by_code["MTH101"], by_code["CS320"]) in pairs
    assert (by_code["CS401"], by_code["CS402"]) in pairs


def test_import_skips_edge_endpoints_named_by_a_shared_title(client):
    headers = _auth(client, "ambiguous-title@example.com")
    payload = {
        "courses": [
            {"code": "CS401", "title": "Special Topics"},
            {"code": "CS402", "title": "Special Topics"},
            {"code": "CS499", "title": "Capstone"},
        ],
        "edges": [{"parent_course_code": "Special Topics", "child_course_code": "CS499"}],
        "auto_link_prereqs": False,
    }
    res = client.post("/api/v1/program-map:import", headers=headers, json=payload)
    assert res.status_code == 201, res.text
    assert res.json()["edges"] == []


def test_prereq_proposal_response_carries_confidence(client):
    headers = _auth(client, "propose-confidence@example.com")
    for title, code in (("Introduction to Programming", "CS161"), ("Data Structures", "CS163")):
        client.post("/api/v1/courses", headers=headers, json={"title": title, "code": code})
    res = client.post("/api/v1/program-map/prereqs:propose?persist=false", headers=headers)
    assert res.status_code == 200, res.text
    assert [e["confidence"] for e in res.json()["edges"]] == [0.9]


def test_generate_roadmap_keeps_the_stronger_of_two_opposite_proposals(app, client):
    headers = _auth(client, "opposite-proposals@example.com")
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Order"}).json()["id"]
    reply = json.dumps(
        {
            "edges": [
                {"parent": "alpha", "child": "beta", "confidence": 0.7, "reason": "Weaker."},
                {"parent": "beta", "child": "alpha", "confidence": 0.95, "reason": "Stronger."},
            ]
        }
    )
    app.dependency_overrides[get_client] = lambda: _LiveStub(reply)
    try:
        resp = client.post(
            f"/api/v1/courses/{course}/roadmap:generate",
            headers=headers,
            json={"nodes": [{"title": t, "week": 1} for t in ("Alpha", "Beta")]},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 201, resp.text
    graph = client.get(f"/api/v1/roadmaps/{resp.json()['id']}/graph", headers=headers).json()
    title = {n["id"]: n["title"] for n in graph["nodes"]}
    strict = {(title[e["parent"]], title[e["child"]]) for e in graph["edges"] if e["kind"] == "strict"}
    assert strict == {("Beta", "Alpha")}


def test_generate_roadmap_checks_proposals_against_persisted_edges(app, client):
    from sqlalchemy import text

    from assistant.backend.catalog_models import Concept

    headers = _auth(client, "persisted-cycle@example.com")
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Graph"}).json()["id"]
    with app.state.database.sessions() as db:
        db.add_all(
            [
                Concept(id="ca", course_id=course, slug="alpha", title="Alpha"),
                Concept(id="cb", course_id=course, slug="beta", title="Beta"),
            ]
        )
        db.flush()
        db.execute(
            text("INSERT INTO prereqs (parent_id,child_id,kind,confidence) VALUES ('ca','cb','strict',0.95)")
        )
        db.commit()
    reply = json.dumps(
        {
            "edges": [
                {"parent": "beta", "child": "alpha", "confidence": 0.9, "reason": "Closes a cycle."},
                {"parent": "alpha", "child": "gamma", "confidence": 0.95, "reason": "Independent."},
            ]
        }
    )
    app.dependency_overrides[get_client] = lambda: _LiveStub(reply)
    try:
        resp = client.post(
            f"/api/v1/courses/{course}/roadmap:generate",
            headers=headers,
            json={"nodes": [{"title": t, "week": 1} for t in ("Alpha", "Beta", "Gamma")]},
        )
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 201, resp.text
    graph = client.get(f"/api/v1/roadmaps/{resp.json()['id']}/graph", headers=headers).json()
    title = {n["id"]: n["title"] for n in graph["nodes"]}
    strict = {(title[e["parent"]], title[e["child"]]) for e in graph["edges"] if e["kind"] == "strict"}
    assert {("Alpha", "Beta"), ("Alpha", "Gamma")} <= strict
    assert ("Beta", "Alpha") not in strict


def test_generate_roadmap_reports_offline_when_prereq_call_fails_or_is_skipped(app, client):
    from app.llm import RetryableError

    class _Exhausted(_LiveStub):
        def complete(self, *args, **kwargs):
            raise RetryableError("HTTP 503 from every model")

    headers = _auth(client, "prereq-outcome@example.com")
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Outcome"}).json()["id"]
    cases = [
        (_Exhausted(""), ["Alpha", "Beta"], "provider_unavailable"),
        (_LiveStub('{"edges": []}'), ["Alpha"], "too_few_topics"),
        (_LiveStub('{"edges": []}'), [], "too_few_topics"),  # a milestone-only roadmap
    ]
    for llm, titles, reason in cases:
        app.dependency_overrides[get_client] = lambda llm=llm: llm
        nodes = [{"title": t, "week": 1} for t in titles] or [
            {"title": "Midterm", "type": "milestone", "week": 1}
        ]
        try:
            resp = client.post(
                f"/api/v1/courses/{course}/roadmap:generate",
                headers=headers,
                json={"nodes": nodes},
            )
        finally:
            app.dependency_overrides.clear()
        assert resp.status_code == 201, resp.text
        assert (resp.json()["provider"], resp.json()["fallback_reason"]) == ("offline", reason)


def test_arrow_chain_codes_distinguish_short_multi_token_titles():
    from app.roadmap.program import extract_program_curriculum

    courses, edges = extract_program_curriculum("AB C -> A BC")
    assert [c["title"] for c in courses] == ["AB C", "A BC"]
    assert len({c["code"] for c in courses}) == 2
    assert [(e["parent_course_code"], e["child_course_code"]) for e in edges] == [
        (courses[0]["code"], courses[1]["code"])
    ]

    later, _ = extract_program_curriculum("A BC -> Capstone")
    assert later[0]["code"] == courses[1]["code"]


def test_import_reuses_course_with_legacy_synthetic_code(client):
    headers = _auth(client, "legacy-synthetic-code@example.com")
    existing = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Introduction to Programming I", "code": "INTRODUCTIONTOPR"},
    ).json()

    res = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "raw_text": "Introduction to Programming I -> Introduction to Programming II",
            "auto_link_prereqs": False,
        },
    )
    assert res.status_code == 201, res.text

    courses = client.get("/api/v1/courses", headers=headers).json()
    intro1_courses = [c for c in courses if c["title"] == "Introduction to Programming I"]
    intro2_courses = [c for c in courses if c["title"] == "Introduction to Programming II"]
    assert len(intro1_courses) == 1
    assert intro1_courses[0]["id"] == existing["id"]
    assert len(intro2_courses) == 1

    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in res.json()["edges"]}
    assert (existing["id"], intro2_courses[0]["id"]) in pairs


def test_import_reuses_accent_folded_legacy_synthetic_course(client):
    headers = _auth(client, "legacy-vi-synthetic@example.com")
    existing = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Tin học 10", "code": "TINHOC10", "language": "vi"},
    ).json()

    res = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "raw_text": "Tin hoc 10 -> Tin hoc 11",
            "auto_link_prereqs": False,
        },
    )
    assert res.status_code == 201, res.text

    courses = client.get("/api/v1/courses", headers=headers).json()
    grade10 = [c for c in courses if "10" in c["title"]]
    grade11 = [c for c in courses if "11" in c["title"]]
    assert len(grade10) == 1
    assert grade10[0]["id"] == existing["id"]
    assert len(grade11) == 1
    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in res.json()["edges"]}
    assert (existing["id"], grade11[0]["id"]) in pairs


def test_import_scopes_auto_link_prereqs_to_imported_courses(client):
    headers = _auth(client, "scoped-autolink@example.com")
    c_old1 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Programming Fundamentals", "code": "CS101"},
    ).json()
    c_old2 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures and Algorithms", "code": "CS163"},
    ).json()

    res = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "raw_text": "HIST101: World History | 3 credits | prereqs: -",
            "auto_link_prereqs": True,
        },
    )
    assert res.status_code == 201, res.text
    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in res.json()["edges"]}
    # Pre-existing CS101 -> CS163 was NOT part of this import so auto_link must not link them.
    assert (c_old1["id"], c_old2["id"]) not in pairs


def test_add_roadmap_edges_does_not_commit_partial_soft_upgrades_on_cycle(app, client):
    import pytest

    from assistant.backend.catalog_models import RoadmapEdge
    from assistant.backend.models import Course, Roadmap, RoadmapNode, User
    from assistant.backend.roadmap_repository import (
        CycleError,
        _add_roadmap_edges,
        _EdgeSpec,
    )

    del client
    with app.state.database.sessions() as db:
        user = User(email="atomic@example.com", name="Atomic", password_hash="x", birth_year=2004)
        db.add(user)
        db.flush()
        course = Course(owner_id=user.id, title="Algo", code="CS100")
        db.add(course)
        db.flush()
        rm = Roadmap(course_id=course.id, user_id=user.id, title="Map")
        db.add(rm)
        db.flush()
        n1 = RoadmapNode(roadmap_id=rm.id, title="A", type="topic", week=1)
        n2 = RoadmapNode(roadmap_id=rm.id, title="B", type="topic", week=2)
        db.add_all([n1, n2])
        db.flush()
        soft = RoadmapEdge(
            roadmap_id=rm.id,
            parent_id=n1.id,
            child_id=n2.id,
            kind="soft",
            origin="week_order",
            confidence=1.0,
        )
        db.add(soft)
        db.commit()

        with pytest.raises(CycleError):
            _add_roadmap_edges(
                db,
                rm.id,
                [
                    _EdgeSpec(parent_id=n1.id, child_id=n2.id, kind="strict", origin="llm"),
                    _EdgeSpec(parent_id=n2.id, child_id=n1.id, kind="strict", origin="llm"),
                ],
            )
        assert soft.kind == "soft"
        db.commit()
        db.refresh(soft)
        assert soft.kind == "soft"


def test_import_normalized_match_registers_imported_title_for_explicit_edges(
    app, client, clock
):
    from assistant.backend.models import User
    from assistant.backend.program_repository import import_program_curriculum

    headers = _auth(client, "norm-alias-edge@example.com")
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    existing = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Cơ sở dữ liệu", "code": "COSODULIEU", "language": "vi"},
    ).json()

    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        result = import_program_curriculum(
            db,
            user,
            {
                "courses": [
                    {"code": "COSODULIEUABC", "title": "Co so du lieu", "synthetic": True},
                    {"code": "CAPSTONE", "title": "Capstone"},
                ],
                "edges": [
                    {"parent_course_code": "Co so du lieu", "child_course_code": "Capstone"}
                ],
                "auto_link_prereqs": False,
            },
            clock[0],
        )
    capstone = next(c for c in result["courses"] if c["code"] == "CAPSTONE")
    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in result["edges"]}
    assert (existing["id"], capstone["id"]) in pairs


def test_import_synthetic_code_match_registers_imported_title_for_explicit_edges(
    app, client, clock
):
    from assistant.backend.models import User
    from assistant.backend.program_repository import import_program_curriculum

    headers = _auth(client, "syn-code-alias@example.com")
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    existing = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Cơ sở dữ liệu", "code": "COSODULIEU", "language": "vi"},
    ).json()

    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        result = import_program_curriculum(
            db,
            user,
            {
                "courses": [
                    {"code": "COSODULIEU", "title": "Co so du lieu", "synthetic": True},
                    {"code": "CAPSTONE", "title": "Capstone"},
                ],
                "edges": [
                    {"parent_course_code": "Co so du lieu", "child_course_code": "Capstone"}
                ],
                "auto_link_prereqs": False,
            },
            clock[0],
        )
    capstone = next(c for c in result["courses"] if c["code"] == "CAPSTONE")
    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in result["edges"]}
    assert (existing["id"], capstone["id"]) in pairs


def test_propose_course_prerequisites_scopes_before_cycle_reconciliation():
    from app.llm import FakeLLM
    from app.roadmap.program import propose_course_prerequisites

    courses = [
        {"id": "c-a", "code": "CS101", "title": "Alpha"},
        {"id": "c-b", "code": "CS102", "title": "Beta"},
        {"id": "c-n", "code": "CS201", "title": "Gamma"},
    ]
    llm_reply = json.dumps(
        {
            "edges": [
                {"parent_code": "CS101", "child_code": "CS102", "confidence": 0.95},
                {"parent_code": "CS102", "child_code": "CS201", "confidence": 0.90},
                {"parent_code": "CS201", "child_code": "CS101", "confidence": 0.85},
            ]
        }
    )
    # Because CS101->CS102 does not touch scoped {c-n}, filtering before cycle check
    # preserves BOTH CS102->CS201 and CS201->CS101 as a valid acyclic chain.
    accepted, _, _ = propose_course_prerequisites(
        courses,
        scoped_course_ids={"c-n"},
        llm=FakeLLM({"CS101": llm_reply}),
    )
    pairs = [(e["parent_course_id"], e["child_course_id"]) for e in accepted]
    assert pairs == [("c-b", "c-n"), ("c-n", "c-a")]


@pytest.mark.parametrize("new_synthetic_code", ["CS101-2", "CS101-A1B2C3"])
@pytest.mark.parametrize("printed_first", [False, True])
def test_reimport_reconciles_displaced_synthetic_code(
    client,
    new_synthetic_code: str,
    printed_first: bool,
):
    email = f"reconcile-{new_synthetic_code.lower()}-{int(printed_first)}@example.com"
    headers = _auth(client, email)

    first = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "courses": [{"code": "CS101", "title": "CŚ101"}],
            "edges": [],
            "auto_link_prereqs": False,
        },
    )
    assert first.status_code == 201, first.text
    orig_id = next(c["id"] for c in first.json()["courses"] if c["title"] == "CŚ101")

    courses = [
        {"code": new_synthetic_code, "title": "CŚ101"},
        {"code": "CS101", "title": "Intro to CS"},
        {"code": "CS102", "title": "Data Structures"},
    ]
    if printed_first:
        courses = [courses[1], courses[0], courses[2]]

    revised_payload = {
        "courses": courses,
        "edges": [
            {"parent_course_code": "CS101", "child_course_code": "CS102"},
        ],
        "auto_link_prereqs": False,
    }
    second = client.post("/api/v1/program-map:import", headers=headers, json=revised_payload)
    assert second.status_code == 201, second.text
    body = second.json()
    assert len(body["courses"]) == 3

    by_title = {c["title"]: c for c in body["courses"]}
    assert by_title["CŚ101"]["id"] == orig_id
    assert by_title["CŚ101"]["code"] == new_synthetic_code
    assert by_title["Intro to CS"]["id"] != orig_id
    assert by_title["Intro to CS"]["code"] == "CS101"

    pairs = {(e["parent_course_id"], e["child_course_id"]) for e in body["edges"]}
    assert (by_title["Intro to CS"]["id"], by_title["Data Structures"]["id"]) in pairs
    assert (orig_id, by_title["Data Structures"]["id"]) not in pairs

    # Re-importing the exact same revised payload must remain idempotent.
    third = client.post("/api/v1/program-map:import", headers=headers, json=revised_payload)
    assert third.status_code == 201, third.text
    third_body = third.json()
    assert len(third_body["courses"]) == 3
    third_by_title = {c["title"]: c for c in third_body["courses"]}
    assert third_by_title["CŚ101"]["id"] == orig_id
    assert third_by_title["CŚ101"]["code"] == new_synthetic_code
    assert third_by_title["Intro to CS"]["id"] == by_title["Intro to CS"]["id"]
    assert {(e["parent_course_id"], e["child_course_id"]) for e in third_body["edges"]} == pairs


def test_reimport_does_not_migrate_printed_course_code(client):
    headers = _auth(client, "no-migrate-printed@example.com")
    first = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "courses": [{"code": "CS101", "title": "Intro to CS"}],
            "edges": [],
            "auto_link_prereqs": False,
        },
    )
    assert first.status_code == 201, first.text
    orig_id = first.json()["courses"][0]["id"]

    second = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "courses": [
                {"code": "CS101-2", "title": "Intro to CS"},
                {"code": "CS101", "title": "Other Course"},
            ],
            "edges": [],
            "auto_link_prereqs": False,
        },
    )
    assert second.status_code == 201, second.text
    by_id = {c["id"]: c for c in second.json()["courses"]}
    # Printed course CS101 is not a synthetic code for "Intro to CS", so it keeps CS101.
    assert by_id[orig_id]["code"] == "CS101"


def test_program_map_import_rejects_single_course_syllabus_with_no_courses(client):
    headers = _auth(client, "mismatch-cur@example.com")
    # Even with an existing course, importing a single-course syllabus as curriculum fails clearly.
    client.post("/api/v1/courses", headers=headers, json={"title": "Existing", "code": "CS100"})
    res = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "raw_text": "ĐỀ CƯƠNG HỌC PHẦN\nTuần 1: Mở đầu\nTuần 2: Biến\nGiữa kỳ: 30%\nCuối kỳ: 70%",
        },
    )
    assert res.status_code == 422
    assert res.json()["detail"] == "no_courses"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"raw_text": "   ", "program_name": "Should Not Persist"},
        {"courses": [{"title": "   ", "code": "CS101"}], "program_name": "Should Not Persist"},
    ],
)
def test_program_map_import_rejects_empty_payload_without_mutating_user(app, client, clock, payload):
    from assistant.backend.models import User
    from assistant.backend.program_repository import import_program_curriculum

    headers = _auth(client, "empty-cur@example.com")
    res = client.post("/api/v1/program-map:import", headers=headers, json=payload)
    assert res.status_code == 422
    if "courses" not in payload:
        assert res.json()["detail"] == "no_courses"
    else:
        user_id = client.get("/api/v1/me", headers=headers).json()["id"]
        with app.state.database.sessions() as db:
            user = db.get(User, user_id)
            with pytest.raises(ValueError, match="no_courses"):
                import_program_curriculum(db, user, payload, clock[0])

    program_map = client.get("/api/v1/program-map", headers=headers)
    assert program_map.status_code == 200
    assert program_map.json()["program"]["name"] is None


def test_program_import_limits_the_number_of_courses(client):
    """A list longer than any real curriculum is refused before a row is written (#638)."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "too_many_courses@example.com",
            "password": "Password123",
            "name": "Many",
            "account_level": "university",
            "birth_year": 2002,
        },
    )
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    courses = [{"code": f"C{n}", "title": f"Course {n}"} for n in range(501)]
    res = client.post("/api/v1/program-map:import", headers=headers, json={"courses": courses})
    assert res.status_code == 422
    assert res.json()["detail"][0]["loc"] == ["body", "courses"]
    assert client.get("/api/v1/courses", headers=headers).json() == []
