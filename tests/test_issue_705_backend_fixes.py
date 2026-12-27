"""Focused regression tests for Issue #705 backend fixes."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from assistant.backend.companion_service import companion_daily_minutes
from assistant.backend.models import (
    Availability,
    ChatMessage,
    Course,
    CourseInfo,
    CoursePrereq,
    CourseTextbook,
    DiagnosticSessionRow,
    FormativeAssessment,
    Job,
    NodeStatusEvent,
    PreparedCourseEnrollment,
    Roadmap,
    RoadmapNode,
    RoadmapProposal,
    Source,
    Task,
    User,
)


def _register(client, email: str) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123!",
            "name": "Test Learner",
            "birth_year": 2000,
        },
    )
    assert res.status_code == 201, res.text
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    return headers, user_id


def test_replan_preview_does_not_persist_synthesized_tasks(client, app, clock):
    headers, user_id = _register(client, "replan-preview@example.com")
    now = clock[0]
    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="Algorithms", level="undergrad")
        db.add(course)
        db.flush()
        roadmap = Roadmap(
            course_id=course.id, user_id=user_id, title="Algorithms Roadmap"
        )
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="Graph Search",
            week=1,
            duration_minutes=60,
            due_at=now + timedelta(days=5),
        )
        db.add(node)
        db.add(
            Availability(
                user_id=user_id,
                starts_at=now + timedelta(hours=1),
                ends_at=now + timedelta(hours=4),
            )
        )
        db.commit()
        roadmap_id = roadmap.id

    res = client.post(
        f"/api/v1/roadmaps/{roadmap_id}:replan",
        headers=headers,
        json={"commit": False},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["committed"] is False
    assert len(body["sessions"]) >= 1

    with app.state.database.sessions() as db:
        task_count = db.scalar(
            select(func.count(Task.id)).where(Task.owner_id == user_id)
        )
        assert task_count == 0


def test_search_resources_dedupes_same_node_and_day(client, app, clock):
    headers, user_id = _register(client, "search-dedupe@example.com")
    now = clock[0]
    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="OS", level="undergrad")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="OS Roadmap")
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="Virtual Memory",
            week=1,
            duration_minutes=60,
            due_at=now + timedelta(days=7),
        )
        db.add(node)
        db.commit()
        node_id = node.id

    first = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/resources:search", headers=headers
    )
    second = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/resources:search", headers=headers
    )
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["run_id"] == second.json()["run_id"]

    with app.state.database.sessions() as db:
        jobs = db.scalars(
            select(Job).where(Job.kind == "search_resources", Job.user_id == user_id)
        ).all()
        assert len(jobs) == 1
        assert jobs[0].dedupe_key == f"search_resources:{node_id}:{now.date().isoformat()}"


def test_dst_spring_forward_day_and_week_windows(client, app, clock):
    """America/New_York springs forward on 2026-03-08 (23-hour day).

    Local midnight of 2026-03-09 is 2026-03-09T04:00:00Z (EDT, UTC-4), NOT 05:00Z.
    A timestamp at 2026-03-09T04:30:00Z (00:30 EDT on March 9) must be excluded from
    both the 2026-03-08 daily window and the 2026-03-02..2026-03-08 weekly window.
    """
    clock[0] = datetime(2026, 3, 8, 18, 0, tzinfo=UTC)
    headers, user_id = _register(client, "dst-ny@example.com")
    patch = client.patch(
        "/api/v1/me", headers=headers, json={"timezone": "America/New_York"}
    )
    assert patch.status_code == 200, patch.text

    next_day_0030_edt = datetime(2026, 3, 9, 4, 30, tzinfo=UTC)
    same_day_2330_edt = datetime(2026, 3, 9, 3, 30, tzinfo=UTC)

    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="DST Course", level="undergrad")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="DST Roadmap")
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="Topic 1",
            week=1,
            duration_minutes=60,
            due_at=same_day_2330_edt,
        )
        db.add(node)
        db.flush()
        db.add_all(
            [
                Task(
                    owner_id=user_id,
                    assignee_id=user_id,
                    title="Inside Mar 8",
                    duration_minutes=30,
                    priority=2,
                    due_at=same_day_2330_edt,
                ),
                Task(
                    owner_id=user_id,
                    assignee_id=user_id,
                    title="Next day 00:30 EDT",
                    status="completed",
                    duration_minutes=30,
                    priority=2,
                    due_at=next_day_0030_edt,
                    roadmap_node_id=node.id,
                ),
                ChatMessage(
                    user_id=user_id,
                    mode="study_buddy",
                    role="user",
                    content="midnight msg 1",
                    created_at=next_day_0030_edt,
                ),
                ChatMessage(
                    user_id=user_id,
                    mode="study_buddy",
                    role="user",
                    content="midnight msg 2",
                    created_at=next_day_0030_edt + timedelta(minutes=2),
                ),
            ]
        )
        db.commit()

    # 1. GET /tasks?date=2026-03-08 excludes 00:30 EDT on March 9
    tasks_res = client.get("/api/v1/tasks?date=2026-03-08", headers=headers)
    assert tasks_res.status_code == 200
    assert [t["title"] for t in tasks_res.json()] == ["Inside Mar 8"]

    # 2. GET /reports/weekly?start_date=2026-03-02 excludes March 9 00:30 EDT task
    report_res = client.get(
        "/api/v1/reports/weekly?start_date=2026-03-02", headers=headers
    )
    assert report_res.status_code == 200
    report = report_res.json()
    assert report["total_tasks"] == 1
    assert report["completed_nodes"] == 0

    # 3. companion_daily_minutes on 2026-03-08 excludes March 9 00:30 EDT messages
    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        assert companion_daily_minutes(db, user, clock[0]) == 0.0


def test_gdpr_export_includes_new_tables_and_profile_fields(client, app, clock):
    headers, user_id = _register(client, "gdpr-705@example.com")
    now = clock[0]
    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        user.weekly_hours = 12
        user.max_daily_minutes = 150
        user.program_name = "BSc Computer Science"
        user.program_source_file = "cs_program.pdf"

        c1 = Course(owner_id=user_id, title="Intro CS", level="undergrad")
        c2 = Course(owner_id=user_id, title="Data Structures", level="undergrad")
        db.add_all([c1, c2])
        db.flush()
        roadmap = Roadmap(course_id=c1.id, user_id=user_id, title="Intro CS Map")
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="Recursion",
            week=1,
            duration_minutes=60,
            due_at=now + timedelta(days=7),
        )
        db.add(node)
        db.flush()

        db.add(
            CourseInfo(
                course_id=c1.id,
                code="CS101",
                title="Intro CS",
                credits=3.0,
                language="en",
            )
        )
        db.add(
            CourseTextbook(
                course_id=c1.id,
                title="SICP",
                authors="Abelson & Sussman",
                required=True,
            )
        )
        db.add(
            CoursePrereq(
                parent_course_id=c1.id,
                child_course_id=c2.id,
                reason="Foundations first",
                origin="user",
            )
        )
        db.add(
            FormativeAssessment(
                node_id=node.id,
                user_id=user_id,
                question_index=0,
                kind="multiple_choice",
                level="recall",
                prompt="What is a base case?",
                choices_json=json.dumps(["Stopping condition", "Loop"]),
                correct_index=0,
                origin="ai_formative",
                source_ref="syllabus.pdf#p1",
                source_page=1,
                quote="Every recursive function needs a base case.",
                created_at=now,
            )
        )
        db.add(
            NodeStatusEvent(
                node_id=node.id,
                user_id=user_id,
                from_status="not_started",
                to_status="verified_passed",
                score_pct=90.0,
                passed=True,
                reason="assessment_submit",
                result_json=json.dumps({"score": 90}),
                created_at=now,
            )
        )
        db.add(
            DiagnosticSessionRow(
                user_id=user_id,
                diagnostic_id="diag-1",
                track="cs",
                session=json.dumps({"questions": []}),
                answers=json.dumps({"q1": 0}),
                result=json.dumps({"level": "intermediate"}),
                created_at=now,
                expires_at=now + timedelta(hours=1),
                submitted_at=now,
            )
        )
        db.add(
            RoadmapProposal(
                user_id=user_id,
                course_id=c1.id,
                proposal_id="prop-1",
                roadmap_id=roadmap.id,
                proposal=json.dumps({"changes": []}),
                snapshot_hash="abc123",
                applied_indices=json.dumps([0]),
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        db.add(
            PreparedCourseEnrollment(
                user_id=user_id,
                prepared_course_id="cs-core-101",
                enrolled=True,
                updated_at=now,
            )
        )
        db.commit()

    exported = client.get("/api/v1/me/export", headers=headers)
    assert exported.status_code == 200, exported.text
    data = exported.json()

    assert data["user"]["weekly_hours"] == 12
    assert data["user"]["max_daily_minutes"] == 150
    assert data["user"]["program_name"] == "BSc Computer Science"
    assert data["user"]["program_source_file"] == "cs_program.pdf"

    assert len(data["course_info"]) == 1
    assert data["course_info"][0]["code"] == "CS101"
    assert len(data["course_textbooks"]) == 1
    assert data["course_textbooks"][0]["title"] == "SICP"
    assert len(data["course_prereqs"]) == 1
    assert data["course_prereqs"][0]["reason"] == "Foundations first"
    assert len(data["formative_assessments"]) == 1
    assert data["formative_assessments"][0]["prompt"] == "What is a base case?"
    assert len(data["node_status_events"]) == 1
    assert data["node_status_events"][0]["result"] == {"score": 90}
    assert len(data["diagnostic_sessions"]) == 1
    assert data["diagnostic_sessions"][0]["diagnostic_id"] == "diag-1"
    assert len(data["roadmap_proposals"]) == 1
    assert data["roadmap_proposals"][0]["proposal_id"] == "prop-1"
    assert len(data["prepared_course_enrollments"]) == 1
    assert data["prepared_course_enrollments"][0]["prepared_course_id"] == "cs-core-101"


def test_list_sources_pagination_and_include_text_false(client, app):
    headers, user_id = _register(client, "sources-page@example.com")
    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="Networks", level="undergrad")
        db.add(course)
        db.flush()
        for page in range(1, 5):
            db.add(
                Source(
                    course_id=course.id,
                    file_name="slides.pdf",
                    page=page,
                    text=f"Full text of page {page}",
                    kind="material",
                )
            )
        db.commit()
        course_id = course.id

    paged = client.get(
        f"/api/v1/courses/{course_id}/sources?limit=2&offset=1&include_text=false",
        headers=headers,
    )
    assert paged.status_code == 200, paged.text
    rows = paged.json()
    assert [r["page"] for r in rows] == [2, 3]
    assert all(r["text"] == "" for r in rows)
