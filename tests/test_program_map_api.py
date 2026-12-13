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
    assert pm["edges"][0]["origin"] == "user"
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
            gen = client.post(
                f"/api/v1/courses/{course['id']}/roadmap:generate",
                headers=headers,
                json={
                    "nodes": [
                        {"title": f"Topic {idx}.1", "week": 1, "type": "topic"},
                        {"title": f"Topic {idx}.2", "week": 2, "type": "topic"},
                    ]
                },
            )
            assert gen.status_code in (200, 201), gen.text
            assert len(gen.json()["nodes"]) == 2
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
    assert all(c["roadmap_id"] for c in pm_small["courses"])

    _add_courses(2, 8, last)
    q_large, elapsed_ms, pm_large = _count_queries()
    assert len(pm_large["courses"]) == 10
    assert all(c["roadmap_id"] for c in pm_large["courses"])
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


def test_personal_topics_stay_out_of_program_progress(client):
    headers = _auth(client, "progcustom@example.com")
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Databases"}).json()
    roadmap = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "SQL", "week": 1, "type": "topic"}]},
    ).json()
    sql = next(n for n in roadmap["nodes"] if n["title"] == "SQL")
    marked = client.patch(
        f"/api/v1/roadmap-nodes/{sql['id']}/progress", headers=headers, json={"status": "self_marked"}
    )
    assert marked.status_code == 200, marked.text
    added = client.post(
        f"/api/v1/roadmaps/{roadmap['id']}/custom-topics",
        headers=headers,
        json={"title": "My extra reading", "week": 2},
    )
    assert added.status_code == 201, added.text

    item = client.get("/api/v1/program-map", headers=headers).json()["courses"][0]
    assert (item["progress_pct"], item["status"]) == (100.0, "self_marked")


def test_workspace_custom_topic_week_keeps_final_week_exposes_known_and_up_next_respects_gate(
    app, client
):
    from datetime import timedelta

    from assistant.backend.catalog_models import (
        Exercise,
        ExerciseAttempt,
        NodeExercise,
        RoadmapEdge,
    )
    from assistant.backend.models import RoadmapNode, Source, Task

    headers = _auth(client, "customfinal@example.com")
    c1 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures", "code": "CS202", "language": "en"},
    ).json()
    client.post(
        f"/api/v1/courses/{c1['id']}/syllabus",
        headers=headers,
        json={
            "raw_text": (
                "Week 1: Arrays\n"
                "Week 2: Linked Lists\n"
                "Final Exam: comprehensive exam\n"
            ),
            "assessments": [
                {"name": "Final Exam", "kind": "final", "weight": 100, "due_week": None},
            ],
        },
    )
    rm1 = client.post(
        f"/api/v1/courses/{c1['id']}/roadmap:generate", headers=headers, json={}
    ).json()

    now = app.state.now()
    with app.state.database.sessions() as db:
        nodes = [n for n in rm1["nodes"] if n["type"] == "topic"]
        n1_id = nodes[0]["id"]
        n2_id = nodes[1]["id"]
        # Mark n1 known="inferred" and add a Week 10 user_custom topic; Final must stay Week 3.
        db_n1 = db.get(RoadmapNode, n1_id)
        db_n1.known = "inferred"
        custom = RoadmapNode(
            id="nd-custom-w10",
            roadmap_id=rm1["id"],
            type="topic",
            origin="user_custom",
            title="Custom Practice Week 10",
            week=10,
        )
        db.add(custom)
        db.flush()
        # Strict lock: n1 -> n2, and n2 -> custom, while n2 is self_marked ONLY.
        db.add(
            RoadmapEdge(
                roadmap_id=rm1["id"],
                parent_id=n2_id,
                child_id=custom.id,
                kind="strict",
                origin="user",
                confidence=1.0,
                reason="Complete n2 test first.",
            )
        )
        db.add(
            Task(
                owner_id=rm1["user_id"],
                assignee_id=rm1["user_id"],
                title="Linked Lists",
                duration_minutes=45,
                due_at=now,
                status="completed",
                roadmap_node_id=n2_id,
            )
        )
        db.commit()

    ws = client.get(f"/api/v1/courses/{c1['id']}/workspace", headers=headers).json()
    stages_by_title = {s["title"]: s for s in ws["stages"]}
    assert stages_by_title["Final Exam"]["resolved_week"] == 3
    assert stages_by_title["Custom Practice Week 10"]["resolved_week"] == 10
    assert stages_by_title["Arrays"]["known"] == "inferred"
    assert stages_by_title["Linked Lists"]["known"] is None
    assert stages_by_title["Custom Practice Week 10"]["gate_locked"] is True

    # Add a second course whose pending node is unlocked; up_next must skip locked nodes in c1.
    c2 = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Discrete Math", "code": "CS101", "language": "en"},
    ).json()
    rm2 = client.post(
        f"/api/v1/courses/{c2['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Logic", "week": 1, "type": "topic"}]},
    ).json()
    with app.state.database.sessions() as db:
        # Also verify checkpoint score >= 70% updates program-map progress_pct/verified_passed.
        src = Source(
            id="src-chk-pm",
            course_id=c2["id"],
            file_name="logic.pdf",
            page=1,
            text="Propositional logic",
            kind="material",
        )
        ex = Exercise(
            id="ex-chk-pm",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=rm2["user_id"],
            type="mcq",
            prompt="P or not P?",
            choices='["T","F"]',
            answer="T",
            location="p.1",
            quote_hash="qh-pm",
            source_hash="sh-pm",
            license="user",
        )
        db.add(src)
        db.flush()
        db.add(ex)
        db.flush()
        db.add_all(
            [
                NodeExercise(node_id=rm2["nodes"][0]["id"], exercise_id=ex.id, role="checkpoint"),
                ExerciseAttempt(
                    id="att-pm-1",
                    user_id=rm2["user_id"],
                    exercise_id=ex.id,
                    node_id=rm2["nodes"][0]["id"],
                    response="T",
                    correct=True,
                    created_at=now - timedelta(minutes=1),
                ),
            ]
        )
        db.get(RoadmapNode, rm2["nodes"][0]["id"]).best_test_score = 100.0
        db.commit()

    pm = client.get("/api/v1/program-map", headers=headers).json()
    by_cid = {c["id"]: c for c in pm["courses"]}
    assert by_cid[c2["id"]]["status"] == "verified_passed"
    assert by_cid[c2["id"]]["progress_pct"] == 100.0
    # In c1, custom week 10 is locked by n2 (self_marked only), so up_next picks unlocked Final Exam (not locked custom node).
    assert pm["up_next"] is not None
    assert pm["up_next"]["node_id"] != "nd-custom-w10"


def test_workspace_duplicate_assessment_titles_and_matched_milestone_ordering(app, client):
    from assistant.backend.models import Assessment, RoadmapNode, Syllabus

    headers = _auth(client, "dup-assess@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS202", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Intro", "week": 1, "type": "topic"},
                {"title": "Graphs", "week": 4, "type": "topic"},
            ]
        },
    ).json()

    with app.state.database.sessions() as db:
        db.add_all(
            [
                RoadmapNode(
                    id="ms-midterm",
                    roadmap_id=rm["id"],
                    title="Midterm Exam",
                    type="milestone",
                    week=None,
                    due_at=None,
                    position=1,
                ),
                RoadmapNode(
                    id="ms-quiz",
                    roadmap_id=rm["id"],
                    title="Quiz",
                    type="milestone",
                    week=None,
                    due_at=None,
                    position=2,
                ),
                RoadmapNode(
                    id="ms-unmatched",
                    roadmap_id=rm["id"],
                    title="Unmatched Milestone",
                    type="milestone",
                    week=None,
                    due_at=None,
                    position=3,
                ),
                Syllabus(
                    id="syl-dup-1",
                    course_id=course["id"],
                    raw_text="",
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                Assessment(
                    id="as-midterm",
                    syllabus_id="syl-dup-1",
                    name="  midterm exam ",
                    weight=0.3,
                    due_week=2,
                ),
                Assessment(
                    id="as-quiz-1",
                    syllabus_id="syl-dup-1",
                    name="Quiz",
                    weight=0.1,
                    due_week=3,
                ),
                Assessment(
                    id="as-quiz-2",
                    syllabus_id="syl-dup-1",
                    name=" quiz ",
                    weight=0.1,
                    due_week=4,
                ),
            ]
        )
        db.commit()

    ws = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers)
    assert ws.status_code == 200, ws.text
    stages = ws.json()["stages"]
    titles = [s["title"] for s in stages]
    by_title = {s["title"]: s for s in stages}

    # Unique assessment matches Midterm Exam -> week 2, sorted before Week 4 Graphs.
    assert by_title["Midterm Exam"]["resolved_week"] == 2
    assert titles.index("Intro") < titles.index("Midterm Exam") < titles.index("Graphs")

    # Duplicate normalized "Quiz" assessments are ignored, so Quiz keeps fallback week (5) after Graphs.
    assert by_title["Quiz"]["resolved_week"] == 5
    assert by_title["Unmatched Milestone"]["resolved_week"] == 5
    assert titles.index("Graphs") < titles.index("Quiz") < titles.index("Unmatched Milestone")


def test_syllabus_topic_weeks_excludes_user_custom():
    from types import SimpleNamespace

    from assistant.backend.syllabus_repository import _topic_weeks

    nodes = [
        SimpleNamespace(archived_at=None, type="topic", origin="syllabus", week=1),
        SimpleNamespace(archived_at=None, type="topic", origin="syllabus", week=5),
        SimpleNamespace(archived_at=None, type="topic", origin="user_custom", week=12),
        SimpleNamespace(archived_at="2026-01-01", type="topic", origin="syllabus", week=9),
        SimpleNamespace(archived_at=None, type="milestone", origin="syllabus", week=3),
    ]
    assert _topic_weeks(nodes) == [1, 5]


def test_program_map_metadata_credits_and_semester(client):
    headers = _auth(client, "pm-meta@example.com")

    empty = client.get("/api/v1/program-map", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["program"] == {
        "name": None,
        "source_file": None,
        "total_credits": None,
    }

    imported = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "program_name": "BSc Computer Science",
            "source_file": "bsc_cs.pdf",
            "courses": [
                {"code": "CS101", "title": "Intro to CS", "credits": 4, "semester": 1},
                {"code": "CS201", "title": "Algorithms", "credits": 3.5, "semester": "HK 3"},
                {"code": "CS301", "title": "Capstone"},
            ],
        },
    )
    assert imported.status_code == 201, imported.text
    body = imported.json()
    assert body["program"] == {
        "name": "BSc Computer Science",
        "source_file": "bsc_cs.pdf",
        "total_credits": 7.5,
    }
    by_code = {c["code"]: c for c in body["courses"]}
    assert by_code["CS101"]["credits"] == 4.0
    assert by_code["CS101"]["semester"] == 1
    assert by_code["CS201"]["credits"] == 3.5
    assert by_code["CS201"]["semester"] == 3
    assert by_code["CS301"]["credits"] is None
    assert by_code["CS301"]["semester"] is None

    # Re-import updates missing metadata and supports raw_text semester extraction.
    reimported = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={
            "raw_text": "CS301: Capstone | 5 TC | HK 6\nCS401: Systems | 3 TC | Semester 7",
            "auto_link_prereqs": False,
        },
    )
    assert reimported.status_code == 201, reimported.text
    pm = client.get("/api/v1/program-map", headers=headers).json()
    assert pm["program"] == {
        "name": "BSc Computer Science",
        "source_file": "bsc_cs.pdf",
        "total_credits": 15.5,
    }
    by_code_after = {c["code"]: c for c in pm["courses"]}
    assert by_code_after["CS301"]["credits"] == 5.0
    assert by_code_after["CS301"]["semester"] == 6
    assert by_code_after["CS401"]["credits"] == 3.0
    assert by_code_after["CS401"]["semester"] == 7
