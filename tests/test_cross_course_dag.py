"""Cross-course prerequisite DAG, curriculum import, and builder wiring tests (#329)."""

from __future__ import annotations

import json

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
