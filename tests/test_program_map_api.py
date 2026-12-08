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


def test_workspace_best_test_score_retakes_and_strict_gate_lock(app, client):
    from datetime import timedelta

    from assistant.backend.catalog_models import (
        Exercise,
        ExerciseAttempt,
        NodeExercise,
    )
    from assistant.backend.models import Source, Task

    headers = _auth(client, "gate@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Systems", "code": "CS250", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Pointers", "week": 1, "type": "topic"},
                {"title": "Memory Safety", "week": 2, "type": "topic"},
            ]
        },
    ).json()
    parent = next(n for n in rm["nodes"] if n["title"] == "Pointers")
    child = next(n for n in rm["nodes"] if n["title"] == "Memory Safety")

    client.delete(
        f"/api/v1/roadmaps/{rm['id']}/graph/edges/{parent['id']}/{child['id']}",
        headers=headers,
    )
    edge_resp = client.post(
        f"/api/v1/roadmaps/{rm['id']}/graph/edges",
        headers=headers,
        json={
            "parent": parent["id"],
            "child": child["id"],
            "kind": "strict",
            "reason": "Must pass Pointers first.",
        },
    )
    assert edge_resp.status_code in (200, 201), edge_resp.text
    assert edge_resp.json()["kind"] == "strict"

    now = app.state.now()
    with app.state.database.sessions() as db:
        # Self-marking parent must NOT unlock strict child.
        db.add(
            Task(
                owner_id=rm["user_id"],
                assignee_id=rm["user_id"],
                title="Pointers",
                duration_minutes=45,
                due_at=now,
                status="completed",
                roadmap_node_id=parent["id"],
            )
        )
        src = Source(
            id="src-gate-1",
            course_id=course["id"],
            file_name="notes.pdf",
            page=1,
            text="Pointers and memory safety",
            kind="material",
        )
        db.add(src)
        db.flush()
        ex_prac = Exercise(
            id="ex-prac-1",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=rm["user_id"],
            type="mcq",
            prompt="Practice?",
            choices='["A","B"]',
            answer="A",
            location="p.1",
            quote_hash="qh-p1",
            source_hash="sh-p1",
            license="user",
        )
        ex_chk = Exercise(
            id="ex-chk-1",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=rm["user_id"],
            type="mcq",
            prompt="Checkpoint?",
            choices='["A","B"]',
            answer="A",
            location="p.2",
            quote_hash="qh-c1",
            source_hash="sh-c1",
            license="user",
        )
        db.add_all([ex_prac, ex_chk])
        db.flush()
        db.add_all(
            [
                NodeExercise(node_id=parent["id"], exercise_id=ex_prac.id, role="practice"),
                NodeExercise(node_id=parent["id"], exercise_id=ex_chk.id, role="checkpoint"),
                # Practice attempt alone does not set best_test_score or unlock gate.
                ExerciseAttempt(
                    id="att-p1",
                    user_id=rm["user_id"],
                    exercise_id=ex_prac.id,
                    node_id=parent["id"],
                    response="A",
                    correct=True,
                    created_at=now - timedelta(minutes=10),
                ),
            ]
        )
        db.commit()

    ws_locked = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    by_id = {s["node_id"]: s for s in ws_locked["stages"]}
    assert by_id[parent["id"]]["status"] == "self_marked"
    assert by_id[parent["id"]]["best_test_score"] is None
    assert by_id[child["id"]]["gate_locked"] is True
    assert by_id[child["id"]]["status"] == "locked"

    # Pass checkpoint (100%), then retake and fail (0%): best_test_score stays 100 and child unlocks.
    with app.state.database.sessions() as db:
        db.add_all(
            [
                ExerciseAttempt(
                    id="att-c1",
                    user_id=rm["user_id"],
                    exercise_id=ex_chk.id,
                    node_id=parent["id"],
                    response="A",
                    correct=True,
                    created_at=now - timedelta(minutes=5),
                ),
                ExerciseAttempt(
                    id="att-c2",
                    user_id=rm["user_id"],
                    exercise_id=ex_chk.id,
                    node_id=parent["id"],
                    response="B",
                    correct=False,
                    created_at=now,
                ),
            ]
        )
        db.commit()

    ws_unlocked = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    by_id = {s["node_id"]: s for s in ws_unlocked["stages"]}
    assert by_id[parent["id"]]["status"] == "verified_passed"
    assert by_id[parent["id"]]["best_test_score"] == 100.0
    assert by_id[child["id"]]["gate_locked"] is False
    assert by_id[child["id"]]["status"] == "available"


def test_up_next_respects_milestone_strict_prereq_no_term_start_fallback_and_latest_roadmap(
    app, client
):
    from datetime import timedelta

    from assistant.backend.catalog_models import RoadmapEdge
    from assistant.backend.models import Roadmap, RoadmapNode

    headers = _auth(client, "upnext@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Software Engineering", "code": "CS300", "language": "en"},
    ).json()
    old_rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Legacy Topic", "week": 1, "type": "topic"}]},
    ).json()

    now = app.state.now()
    with app.state.database.sessions() as db:
        newer_rm = Roadmap(
            id="rm-newer-latest",
            course_id=course["id"],
            user_id=old_rm["user_id"],
            title="Newer",
            created_at=now + timedelta(minutes=5),
        )
        midterm = RoadmapNode(
            id="nd-midterm-1",
            roadmap_id=newer_rm.id,
            type="milestone",
            title="Midterm Exam",
            week=2,
        )
        testing = RoadmapNode(
            id="nd-testing-1",
            roadmap_id=newer_rm.id,
            type="topic",
            title="Testing",
            week=3,
        )
        db.add_all([newer_rm, midterm, testing])
        db.flush()
        db.add(
            RoadmapEdge(
                roadmap_id=newer_rm.id,
                parent_id=midterm.id,
                child_id=testing.id,
                kind="strict",
                origin="user",
                confidence=1.0,
                reason="Pass Midterm before Testing.",
            )
        )
        db.commit()

    pm = client.get("/api/v1/program-map", headers=headers).json()
    assert pm["courses"][0]["roadmap_id"] == "rm-newer-latest"
    assert pm["up_next"] is not None
    # Midterm is a strict prerequisite for Testing, so up_next must not skip Midterm.
    assert pm["up_next"]["node_id"] == "nd-midterm-1"

    # When a topic has due_at but week=None and the course has no term_start,
    # up_next must leave week as None instead of falling back to roadmap.created_at.
    course_undated = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Undated Course", "code": "CS301", "language": "en"},
    ).json()
    with app.state.database.sessions() as db:
        rm_undated = Roadmap(
            id="rm-undated-1",
            course_id=course_undated["id"],
            user_id=old_rm["user_id"],
            title="Undated",
            created_at=now,
        )
        undated_topic = RoadmapNode(
            id="nd-undated-1",
            roadmap_id=rm_undated.id,
            type="topic",
            title="Undated Topic",
            week=None,
            due_at=now + timedelta(days=10),
        )
        # Mark earlier course done via Task so up_next picks Undated Course.
        from assistant.backend.models import Task

        db.add_all(
            [
                rm_undated,
                undated_topic,
                Task(
                    owner_id=old_rm["user_id"],
                    assignee_id=old_rm["user_id"],
                    title="Midterm Exam",
                    duration_minutes=60,
                    due_at=now,
                    status="completed",
                    roadmap_node_id="nd-midterm-1",
                ),
                Task(
                    owner_id=old_rm["user_id"],
                    assignee_id=old_rm["user_id"],
                    title="Testing",
                    duration_minutes=60,
                    due_at=now,
                    status="completed",
                    roadmap_node_id="nd-testing-1",
                ),
            ]
        )
        db.commit()

    pm2 = client.get("/api/v1/program-map", headers=headers).json()
    assert pm2["up_next"] is not None
    assert pm2["up_next"]["node_id"] == "nd-undated-1"
    assert pm2["up_next"]["week"] is None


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
