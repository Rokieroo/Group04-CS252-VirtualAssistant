"""Program Map and Course Workspace API tests (issue #322)."""

from __future__ import annotations

import time

from conftest import register
from sqlalchemy import event


def _auth(client, email="prog@example.com"):
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_program_map_tiers_up_next_k12_and_ownership(app, client):
    headers_a = _auth(client, "proga@example.com")
    headers_b = _auth(client, "progb@example.com")

    empty = client.get("/api/v1/program-map", headers=headers_a)
    assert empty.status_code == 200
    assert empty.json()["track"] == "it_cs"
    assert empty.json()["courses"] == []
    assert empty.json()["up_next"] is None
    assert [t["label"] for t in empty.json()["tiers"]] == [
        "Foundation",
        "Core",
        "Advanced",
    ]

    nmlt = client.post(
        "/api/v1/courses",
        headers=headers_a,
        json={"title": "Introduction to Programming", "code": "CS161", "language": "en"},
    ).json()
    dsa = client.post(
        "/api/v1/courses",
        headers=headers_a,
        json={"title": "Data Structures and Algorithms", "code": "CS163", "language": "en"},
    ).json()

    edge = client.post(
        f"/api/v1/courses/{dsa['id']}/prereqs",
        headers=headers_a,
        json={
            "parent_course_id": nmlt["id"],
            "origin": "llm_inferred",
            "reason": "Recursion and arrays are prerequisites for trees and graphs.",
        },
    )
    assert edge.status_code == 201, edge.text

    rm_nmlt = client.post(
        f"/api/v1/courses/{nmlt['id']}/roadmap:generate",
        headers=headers_a,
        json={
            "nodes": [
                {"title": "Variables & Loops", "week": 1, "type": "topic"},
                {"title": "Functions & Recursion", "week": 2, "type": "topic"},
            ]
        },
    ).json()
    client.post(
        f"/api/v1/courses/{dsa['id']}/roadmap:generate",
        headers=headers_a,
        json={"nodes": [{"title": "Trees & Graphs", "week": 1, "type": "topic"}]},
    )

    first_node = next(n for n in rm_nmlt["nodes"] if n["title"] == "Variables & Loops")
    second_node = next(n for n in rm_nmlt["nodes"] if n["title"] == "Functions & Recursion")
    from assistant.backend.models import Task

    with app.state.database.sessions() as db:
        db.add(
            Task(
                owner_id=rm_nmlt["user_id"],
                assignee_id=rm_nmlt["user_id"],
                title="Finish Loops",
                duration_minutes=45,
                due_at=app.state.now(),
                status="completed",
                roadmap_node_id=first_node["id"],
            )
        )
        db.commit()

    pm_resp = client.get("/api/v1/program-map", headers=headers_a)
    assert pm_resp.status_code == 200, pm_resp.text
    pm = pm_resp.json()
    by_code = {c["code"]: c for c in pm["courses"]}
    assert by_code["CS161"]["tier"] == 1
    assert by_code["CS161"]["status"] == "in_progress"
    assert by_code["CS161"]["progress_pct"] == 50.0
    assert by_code["CS163"]["tier"] == 2
    assert by_code["CS163"]["status"] == "available"
    assert pm["term_progress_pct"] == 25.0
    assert len(pm["edges"]) == 1
    assert pm["edges"][0]["parent_course_id"] == nmlt["id"]
    assert pm["edges"][0]["child_course_id"] == dsa["id"]
    assert pm["edges"][0]["origin"] == "llm_inferred"
    assert "Recursion" in pm["edges"][0]["reason"]
    assert pm["up_next"] is not None
    assert pm["up_next"]["node_id"] == second_node["id"]
    assert pm["up_next"]["week"] == 2

    # User isolation
    other_pm = client.get("/api/v1/program-map", headers=headers_b).json()
    assert other_pm["courses"] == []
    assert client.get(f"/api/v1/courses/{nmlt['id']}/workspace", headers=headers_b).status_code == 404

    # K-12 track uses friendly Vietnamese tier labels
    reg_k12 = client.post(
        "/api/v1/auth/register",
        json={
            "name": "An",
            "email": "k12prog@example.com",
            "password": "correct-horse-123",
            "birth_year": 2010,
            "account_level": "k12",
        },
    )
    assert reg_k12.status_code == 201, reg_k12.text
    headers_k12 = {"Authorization": f"Bearer {reg_k12.json()['access_token']}"}
    pm_k12 = client.get("/api/v1/program-map", headers=headers_k12).json()
    assert pm_k12["track"] == "k12_vn"
    assert [t["label"] for t in pm_k12["tiers"]] == [
        "Nền tảng",
        "Trọng tâm",
        "Vận dụng cao",
    ]


def test_program_map_constant_query_count_and_latency(app, client):
    headers = _auth(client, "batch@example.com")

    def _add_courses(start_idx: int, count: int, parent_id: str | None) -> str | None:
        prev = parent_id
        for idx in range(start_idx, start_idx + count):
            course = client.post(
                "/api/v1/courses",
                headers=headers,
                json={"title": f"Course {idx}", "code": f"CS{100 + idx}"},
            ).json()
            client.post(
                f"/api/v1/courses/{course['id']}/roadmap:generate",
                headers=headers,
                json={
                    "nodes": [
                        {"title": f"Topic {idx}.1", "week": 1, "type": "topic"},
                        {"title": f"Topic {idx}.2", "week": 2, "type": "topic"},
                    ]
                },
            )
            if prev is not None and idx % 3 != 0:
                client.post(
                    f"/api/v1/courses/{course['id']}/prereqs",
                    headers=headers,
                    json={"parent_course_id": prev, "origin": "user", "reason": "Seq"},
                )
            prev = course["id"]
        return prev

    def _count_queries() -> tuple[int, float, dict]:
        queries: list[str] = []

        def _hook(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                queries.append(statement)

        event.listen(app.state.database.engine, "before_cursor_execute", _hook)
        try:
            t0 = time.perf_counter()
            resp = client.get("/api/v1/program-map", headers=headers)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert resp.status_code == 200
            return len(queries), elapsed_ms, resp.json()
        finally:
            event.remove(app.state.database.engine, "before_cursor_execute", _hook)

    last = _add_courses(0, 2, None)
    q_small, _, pm_small = _count_queries()
    assert len(pm_small["courses"]) == 2

    _add_courses(2, 8, last)
    q_large, elapsed_ms, pm_large = _count_queries()
    assert len(pm_large["courses"]) == 10
    # Strict O(1): adding 8 more courses & 16 more nodes executes zero extra queries.
    assert q_large == q_small
    assert q_large <= 12
    assert elapsed_ms < 300.0


def test_course_workspace_five_blocks_final_last_and_cross_roadmap_guard(client):
    headers = _auth(client, "ws@example.com")
    c1 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS201", "language": "en"},
    ).json()
    c2 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Databases", "code": "CS202", "language": "en"},
    ).json()

    syl = client.post(
        f"/api/v1/courses/{c1['id']}/syllabus",
        headers=headers,
        json={
            "raw_text": (
                "Course Code: CS201\n"
                "Course Title: Algorithms\n"
                "Week 1: Asymptotic Analysis\n"
                "Week 2: Divide and Conquer\n"
                "Midterm Exam Week 2\n"
                "Final Exam: comprehensive written exam\n"
                "Textbook: Introduction to Algorithms - Cormen\n"
            ),
            "course_info": {
                "code": "CS201",
                "title": "Algorithms",
                "credits": 4,
                "language": "en",
                "term_start": "2026-09-01",
                "description": "Core algorithms course.",
                "source_page": 1,
            },
            "outcomes": [
                {
                    "code": "CLO1",
                    "description": "Analyze asymptotic analysis and divide conquer",
                    "bloom_level": "analyze",
                    "source_page": 1,
                }
            ],
            "assessments": [
                {"name": "Midterm Exam", "kind": "midterm", "weight": 30, "due_week": 2},
                {"name": "Final Exam", "kind": "final", "weight": 70, "due_week": None},
            ],
            "textbooks": [
                {
                    "title": "Introduction to Algorithms",
                    "authors": "Cormen et al.",
                    "required": True,
                    "source_page": 2,
                }
            ],
        },
    )
    assert syl.status_code == 201, syl.text

    rm1 = client.post(
        f"/api/v1/courses/{c1['id']}/roadmap:generate", headers=headers, json={}
    ).json()
    rm2 = client.post(
        f"/api/v1/courses/{c2['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Relational Algebra", "week": 1, "type": "topic"}]},
    ).json()

    ws_resp = client.get(f"/api/v1/courses/{c1['id']}/workspace", headers=headers)
    assert ws_resp.status_code == 200, ws_resp.text
    ws = ws_resp.json()
    assert ws["roadmap_id"] == rm1["id"]
    assert ws["course_info"]["code"] == "CS201"
    assert ws["course_info"]["credits"] == 4
    assert ws["outcomes"][0]["code"] == "CLO1"
    assert "asymptotic analysis" in ws["outcomes"][0]["text"].lower()
    assert ws["textbooks"][0]["title"] == "Introduction to Algorithms"
    assert ws["assessments"][-1]["title"] == "Final Exam"
    assert ws["assessments"][-1]["resolved_week"] == 3

    stages = ws["stages"]
    assert stages[-1]["title"] == "Final Exam"
    assert stages[-1]["type"] == "milestone"
    assert stages[-1]["week"] is None
    assert stages[-1]["resolved_week"] == 3
    assert any("CLO1" in s["outcome_codes"] for s in stages if s["type"] == "topic")
    assert len(ws["edges"]) >= 1
    assert ws["edges"][0]["parent_node_id"]
    assert ws["edges"][0]["child_node_id"]

    # Cross-roadmap graph edge creation stays forbidden (edge_crosses_roadmap)
    cross = client.post(
        f"/api/v1/roadmaps/{rm1['id']}/graph/edges",
        headers=headers,
        json={
            "parent": rm1["nodes"][0]["id"],
            "child": rm2["nodes"][0]["id"],
            "kind": "strict",
        },
    )
    assert cross.status_code in (400, 404, 422)


def test_workspace_assessments_match_the_syllabus_for_an_undated_syllabus(client):
    # The roadmap has weeks, the syllabus has none: like GET .../syllabus (#320), the
    # workspace must leave the final unresolved instead of borrowing roadmap weeks.
    headers = _auth(client, "undated-ws@example.com")
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Networks"}).json()
    client.post(
        f"/api/v1/courses/{course['id']}/syllabus",
        headers=headers,
        json={"raw_text": "Networks overview", "assessments": [{"name": "Final Exam", "weight": 100}]},
    )
    client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Routing", "week": 4, "type": "topic"}]},
    )
    syllabus = client.get(f"/api/v1/courses/{course['id']}/syllabus", headers=headers).json()
    ws = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    assert [a["resolved_week"] for a in syllabus["assessments"]] == [None]
    assert [a["resolved_week"] for a in ws["assessments"]] == [None]
