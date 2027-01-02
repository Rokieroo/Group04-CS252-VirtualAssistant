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


def test_search_resources_allows_manual_retry_after_terminal_job(client, app, clock):
    headers, user_id = _register(client, "search-retry@example.com")
    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="Graphs", level="undergrad")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="Graphs Roadmap")
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(roadmap_id=roadmap.id, title="Shortest paths", type="topic", week=1)
        db.add(node)
        db.commit()
        node_id = node.id

    first = client.post(f"/api/v1/roadmap-nodes/{node_id}/resources:search", headers=headers)
    assert first.status_code == 202
    first_id = first.json()["run_id"]

    # Active job is deduped.
    dup = client.post(f"/api/v1/roadmap-nodes/{node_id}/resources:search", headers=headers)
    assert dup.status_code == 202
    assert dup.json()["run_id"] == first_id

    # Mark first job done; a manual "Search again" on the same day must enqueue a new job.
    with app.state.database.sessions() as db:
        job = db.get(Job, first_id)
        job.status = "done"
        db.commit()

    retried = client.post(f"/api/v1/roadmap-nodes/{node_id}/resources:search", headers=headers)
    assert retried.status_code == 202
    assert retried.json()["run_id"] != first_id

    with app.state.database.sessions() as db:
        jobs = db.scalars(
            select(Job).where(Job.kind == "search_resources", Job.user_id == user_id)
        ).all()
        by_id = {job.id: job.dedupe_key for job in jobs}
        assert len(by_id) == 2
        assert by_id[first_id] == f"search_resources:{node_id}:{clock[0].date().isoformat()}"
        assert by_id[retried.json()["run_id"]].startswith(
            f"search_resources:{node_id}:{clock[0].date().isoformat()}:manual:"
        )


def test_map_materials_releases_db_txn_before_llm_calls(client, app, clock, monkeypatch):
    from assistant.backend import material_repository

    txn_states: list[bool] = []
    with app.state.database.sessions() as db:
        user = db.scalar(select(User))
        if user is None:
            user = User(
                email="maptxn@example.com",
                name="Map Txn",
                password_hash="x",
                timezone="UTC",
            )
            db.add(user)
            db.flush()
        course = Course(owner_id=user.id, title="Algorithms", level="undergrad")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user.id, title="Algo")
        db.add(roadmap)
        db.flush()
        db.add(RoadmapNode(roadmap_id=roadmap.id, title="Sorting", type="topic", week=1))
        db.add(
            Source(
                course_id=course.id,
                file_name="notes.pdf",
                page=1,
                text="Merge sort divides an array in half and merges sorted halves.",
                kind="material",
            )
        )
        db.commit()
        course_id = course.id

    with app.state.database.sessions() as db:
        def spy_map_pages(*args, **kwargs):
            txn_states.append(db.in_transaction())
            return []

        monkeypatch.setattr(material_repository, "map_pages", spy_map_pages)
        result = material_repository.map_materials(db, {"course_id": course_id}, clock[0])
        assert result["status"] == "done"
        assert txn_states == [False]


def test_provider_quota_reclaims_stale_reservations(client, app, clock, monkeypatch):
    from datetime import timedelta

    from assistant.backend.models import SearchRun
    from assistant.backend.provider_quota import RESERVED_STATUS, remaining_calls

    monkeypatch.setenv("PROVIDER_DAILY_QUOTA", "web=1")
    with app.state.database.sessions() as db:
        user = User(
            email="quota-stale@example.com",
            name="Quota",
            password_hash="x",
            timezone="UTC",
        )
        db.add(user)
        db.flush()
        db.add(
            SearchRun(
                user_id=user.id,
                query="__quota_reservation__",
                provider="web",
                status=RESERVED_STATUS,
                results_count=0,
                latency_ms=0,
                cost_usd=0.0,
                created_at=clock[0] - timedelta(minutes=11),
            )
        )
        db.commit()
        user_id = user.id

    with app.state.database.sessions() as db:
        left = remaining_calls(db, user_id, clock[0])
        db.commit()
        assert left == {"web": 1}


def test_gdpr_export_includes_all_remaining_user_tables(client, app, clock):
    from datetime import timedelta

    from assistant.backend.models import (
        Availability,
        BusyBlock,
        SearchRun,
        Team,
    )
    from assistant.backend.provider_quota import RESERVED_STATUS

    headers, user_id = _register(client, "gdpr-extra@example.com")
    now = clock[0]
    with app.state.database.sessions() as db:
        db.add(Availability(user_id=user_id, starts_at=now, ends_at=now + timedelta(hours=2)))
        db.add(BusyBlock(user_id=user_id, starts_at=now, ends_at=now + timedelta(hours=1), title="Lab"))
        db.add(Team(owner_id=user_id, name="Study Group"))
        db.add(
            SearchRun(
                user_id=user_id,
                query="binary search",
                provider="web",
                status="ok",
                results_count=3,
                latency_ms=100,
                cost_usd=0.0,
                created_at=now,
            )
        )
        db.add(
            SearchRun(
                user_id=user_id,
                query="__quota_reservation__",
                provider="web",
                status=RESERVED_STATUS,
                results_count=0,
                latency_ms=0,
                cost_usd=0.0,
                created_at=now,
            )
        )
        db.commit()

    resp = client.get("/api/v1/me/export", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    for key in (
        "availability",
        "busy_blocks",
        "recommendations",
        "recommendation_events",
        "resource_searches",
        "search_runs",
        "teams",
        "memberships",
        "roadmap_undo",
        "jobs",
    ):
        assert key in data, key
    assert len(data["availability"]) == 1
    assert len(data["busy_blocks"]) == 1
    assert len(data["teams"]) == 1
    # Temporary reservation rows are never exported as learner searches.
    assert [r["query"] for r in data["search_runs"]] == ["binary search"]


def test_gdpr_export_strips_unsubmitted_answer_keys(client, app, clock):
    headers, user_id = _register(client, "gdpr-answers@example.com")
    now = clock[0]
    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="Algorithms", level="undergrad")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="Algo Map")
        db.add(roadmap)
        db.flush()
        node_pending = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="Pending Topic",
            week=1,
            duration_minutes=60,
            due_at=now + timedelta(days=7),
        )
        node_done = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="Done Topic",
            week=2,
            duration_minutes=60,
            due_at=now + timedelta(days=14),
        )
        db.add_all([node_pending, node_done])
        db.flush()

        db.add_all(
            [
                FormativeAssessment(
                    node_id=node_pending.id,
                    user_id=user_id,
                    question_index=0,
                    kind="multiple_choice",
                    level="recall",
                    prompt="Pending question?",
                    choices_json=json.dumps(["A", "B"]),
                    choice_explanations_json=json.dumps(["Secret A", "Secret B"]),
                    correct_index=1,
                    expected_answer="B",
                    explanation="Secret explanation",
                    origin="ai_formative",
                    source_ref="s.pdf#p1",
                    source_page=1,
                    quote="Quote pending.",
                    created_at=now,
                ),
                FormativeAssessment(
                    id="fa-done-graded",
                    node_id=node_done.id,
                    user_id=user_id,
                    question_index=0,
                    kind="multiple_choice",
                    level="recall",
                    prompt="Done question?",
                    choices_json=json.dumps(["X", "Y"]),
                    choice_explanations_json=json.dumps(["Why X", "Why Y"]),
                    correct_index=0,
                    expected_answer="X",
                    explanation="Full explanation",
                    origin="ai_formative",
                    source_ref="s.pdf#p2",
                    source_page=2,
                    quote="Quote done.",
                    created_at=now,
                ),
                # A question the graded submit never covered (as after a retake, whose set gets
                # new ids): its keys stay hidden although the stage has a score.
                FormativeAssessment(
                    id="fa-done-retake",
                    node_id=node_done.id,
                    user_id=user_id,
                    question_index=1,
                    kind="multiple_choice",
                    level="recall",
                    prompt="Retake question?",
                    choices_json=json.dumps(["P", "Q"]),
                    choice_explanations_json=json.dumps(["Why P", "Why Q"]),
                    correct_index=1,
                    expected_answer="Q",
                    explanation="Retake explanation",
                    origin="ai_formative",
                    source_ref="s.pdf#p2",
                    source_page=2,
                    quote="Quote retake.",
                    created_at=now + timedelta(minutes=2),
                ),
                NodeStatusEvent(
                    node_id=node_pending.id,
                    user_id=user_id,
                    from_status="not_started",
                    to_status="in_progress",
                    score_pct=None,
                    passed=None,
                    reason="manual_progress",
                    created_at=now,
                ),
                NodeStatusEvent(
                    node_id=node_done.id,
                    user_id=user_id,
                    from_status="not_started",
                    to_status="verified_passed",
                    score_pct=100.0,
                    passed=True,
                    reason="assessment_submit",
                    result_json=json.dumps(
                        {"score": 100, "question_results": [{"question_id": "fa-done-graded", "correct": True}]}
                    ),
                    created_at=now,
                ),
                DiagnosticSessionRow(
                    user_id=user_id,
                    diagnostic_id="diag-open",
                    track="cs",
                    session=json.dumps(
                        {
                            "questions": [
                                {
                                    "id": "q1",
                                    "prompt": "Open Q?",
                                    "choices": ["0", "1"],
                                    "correct_index": 1,
                                    "explanation": "Hidden",
                                }
                            ]
                        }
                    ),
                    created_at=now,
                    expires_at=now + timedelta(hours=1),
                    submitted_at=None,
                ),
                DiagnosticSessionRow(
                    user_id=user_id,
                    diagnostic_id="diag-done",
                    track="cs",
                    session=json.dumps(
                        {
                            "questions": [
                                {
                                    "id": "q2",
                                    "prompt": "Done Q?",
                                    "choices": ["0", "1"],
                                    "correct_index": 0,
                                    "explanation": "Shown",
                                }
                            ]
                        }
                    ),
                    answers=json.dumps({"q2": 0}),
                    result=json.dumps({"level": "beginner"}),
                    created_at=now + timedelta(minutes=1),
                    expires_at=now + timedelta(hours=1),
                    submitted_at=now + timedelta(minutes=5),
                ),
            ]
        )
        db.commit()
        pending_id, done_id = node_pending.id, node_done.id

    resp = client.get("/api/v1/me/export", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    by_node = {item["node_id"]: item for item in data["formative_assessments"] if item["node_id"] == pending_id}
    by_id = {item["id"]: item for item in data["formative_assessments"]}
    pending = by_node[pending_id]
    assert pending["correct_index"] is None
    assert pending["expected_answer"] is None
    assert pending["choice_explanations"] == []
    assert pending["explanation"] is None

    done = by_id["fa-done-graded"]
    assert done["node_id"] == done_id
    assert done["correct_index"] == 0
    assert done["expected_answer"] == "X"
    assert done["choice_explanations"] == ["Why X", "Why Y"]
    assert done["explanation"] == "Full explanation"

    # The retake shares the graded stage but was never submitted: its keys stay hidden.
    retake = by_id["fa-done-retake"]
    assert retake["correct_index"] is None
    assert retake["expected_answer"] is None
    assert retake["choice_explanations"] == []
    assert retake["explanation"] is None

    by_diag = {item["diagnostic_id"]: item for item in data["diagnostic_sessions"]}
    open_q = by_diag["diag-open"]["session"]["questions"][0]
    assert "correct_index" not in open_q
    assert "explanation" not in open_q
    assert open_q["prompt"] == "Open Q?"

    done_q = by_diag["diag-done"]["session"]["questions"][0]
    assert done_q["correct_index"] == 0
    assert done_q["explanation"] == "Shown"


def test_gdpr_export_strips_all_diagnostic_unsubmitted_answer_fields(client, app, clock):
    headers, user_id = _register(client, "gdpr-diag-all@example.com")
    now = clock[0]
    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="Graphs", level="undergrad")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="Graphs Map")
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="BFS",
            week=1,
            duration_minutes=60,
            due_at=now + timedelta(days=7),
        )
        db.add(node)
        db.flush()
        db.add(
            FormativeAssessment(
                id="fa-spoiling-quote",
                node_id=node.id,
                user_id=user_id,
                question_index=0,
                kind="short_answer",
                level="recall",
                prompt="Which traversal uses a FIFO queue?",
                choices_json=json.dumps([]),
                choice_explanations_json=json.dumps([]),
                correct_index=None,
                expected_answer="Breadth-first search",
                explanation="FIFO implies BFS.",
                origin="ai_formative",
                source_ref="s.pdf#p1",
                source_page=1,
                quote="Breadth-first search explores vertices using a FIFO queue.",
                created_at=now,
            )
        )
        db.add_all(
            [
                DiagnosticSessionRow(
                    user_id=user_id,
                    diagnostic_id="diag-unsubmitted-all",
                    track="cs",
                    session=json.dumps(
                        {
                            "questions": [
                                {
                                    "id": "q-open",
                                    "prompt": "Complexity of binary search?",
                                    "choices": ["O(n)", "O(log n)"],
                                    "quote": "Binary search runs in O(log n) time.",
                                    "correct_index": 1,
                                    "expected_answer": "O(log n)",
                                    "explanation": "Halves the range.",
                                    "choice_explanations": ["Linear", "Logarithmic"],
                                    "answer": "O(log n)",
                                    "hint_answer": "log",
                                    "solution": "Divide by 2",
                                    "rubric_answer": "O(log n)",
                                }
                            ]
                        }
                    ),
                    created_at=now,
                    expires_at=now + timedelta(hours=1),
                    submitted_at=None,
                ),
                DiagnosticSessionRow(
                    user_id=user_id,
                    diagnostic_id="diag-submitted-ok",
                    track="cs",
                    session=json.dumps(
                        {
                            "questions": [
                                {
                                    "id": "q-closed",
                                    "prompt": "Stack order?",
                                    "choices": ["FIFO", "LIFO"],
                                    "correct_index": 1,
                                    "explanation": "Last in first out.",
                                }
                            ]
                        }
                    ),
                    answers=json.dumps({"q-closed": 1}),
                    result=json.dumps({"level": "beginner"}),
                    created_at=now + timedelta(minutes=1),
                    expires_at=now + timedelta(hours=1),
                    submitted_at=now + timedelta(minutes=2),
                ),
            ]
        )
        db.commit()

    resp = client.get("/api/v1/me/export", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    by_diag = {item["diagnostic_id"]: item for item in data["diagnostic_sessions"]}
    open_q = by_diag["diag-unsubmitted-all"]["session"]["questions"][0]
    for forbidden_key in (
        "correct_index",
        "expected_answer",
        "explanation",
        "choice_explanations",
        "answer",
        "hint_answer",
        "solution",
        "rubric_answer",
    ):
        assert forbidden_key not in open_q, forbidden_key
    assert open_q["quote"] is None

    closed_q = by_diag["diag-submitted-ok"]["session"]["questions"][0]
    assert closed_q["correct_index"] == 1
    assert closed_q["explanation"] == "Last in first out."

    fa_by_id = {item["id"]: item for item in data["formative_assessments"]}
    spoiling = fa_by_id["fa-spoiling-quote"]
    assert spoiling["quote"] is None
    assert spoiling["source_ref"] == "s.pdf#p1"
    assert spoiling["source_page"] == 1


def test_gdpr_export_never_leaks_credentials_and_matches_cascade_tables(client, app, clock):
    import ast
    import inspect
    from pathlib import Path

    from assistant.backend import routes_auth

    headers, _ = _register(client, "gdpr-parity@example.com")
    resp = client.get("/api/v1/me/export", headers=headers)
    assert resp.status_code == 200, resp.text
    payload = resp.json()

    # 1. Recursive credential-key scan across the entire export payload.
    forbidden_substrings = ("password", "token_hash", "secret", "salt", "session_token", "reset_token")
    found: list[str] = []

    def walk(obj, path: str = "") -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                key_lower = str(k).lower()
                if any(sub in key_lower for sub in forbidden_substrings):
                    found.append(f"{path}.{k}")
                walk(v, f"{path}.{k}")
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                walk(item, f"{path}[{idx}]")

    walk(payload)
    assert found == [], f"Unexpected credential keys in GDPR export: {found}"

    # 2. Every table touched by _cascade_delete_user is exported or explicitly internal.
    src = Path(inspect.getsourcefile(routes_auth)).read_text(encoding="utf-8")
    tree = ast.parse(src)
    cascade_fn = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_cascade_delete_user"
    )
    cascade_models: set[str] = set()
    for node in ast.walk(cascade_fn):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "delete"
            and node.args
            and isinstance(node.args[0], ast.Name)
        ):
            cascade_models.add(node.args[0].id)

    model_to_export_key = {
        "ResourceFeedback": "resource_feedback",
        "RecommendationEvent": "recommendation_events",
        "Recommendation": "recommendations",
        "ReviewLog": "review_logs",
        "ExerciseAttempt": "exercise_attempts",
        "PointerReview": "pointer_reviews",
        "Placement": "placements",
        "FormativeAssessment": "formative_assessments",
        "NodeStatusEvent": "node_status_events",
        "ReviewCard": "review_cards",
        "ScheduleEntry": "schedule_entries",
        "Task": "tasks",
        "Membership": "memberships",
        "Team": "teams",
        "Goal": "goals",
        "Availability": "availability",
        "BusyBlock": "busy_blocks",
        "Job": "jobs",
        "MinaStoryChoice": "mina_story_choices",
        "MinaAchievement": "mina_achievements",
        "ChatMessage": "chat_messages",
        "Notification": "notifications",
        "Roadmap": "roadmaps",
        "Course": "courses",
        "User": "user",
    }
    non_personal_internal_tables = {
        "AuthSession",  # Contains opaque session token hashes; never export credentials.
    }
    unmapped = cascade_models - set(model_to_export_key) - non_personal_internal_tables
    assert unmapped == set(), f"Unmapped cascade-delete models: {unmapped}"
    for model_name, export_key in model_to_export_key.items():
        if model_name in cascade_models:
            assert export_key in payload, f"Missing export key {export_key} for {model_name}"


def test_dst_spring_forward_and_fall_back_window_boundaries(client, app, clock):
    """America/New_York falls back on 2026-11-01 (25-hour day).

    Local midnight of 2026-11-02 is 2026-11-02T05:00:00Z (EST, UTC-5), NOT 04:00Z (EDT).
    2026-11-02T04:30:00Z (23:30 EST on Nov 1) MUST be included in Nov 1's window, while
    2026-11-02T05:30:00Z (00:30 EST on Nov 2) MUST be excluded.
    """
    clock[0] = datetime(2026, 11, 1, 18, 0, tzinfo=UTC)
    headers, user_id = _register(client, "dst-fallback@example.com")
    patch = client.patch(
        "/api/v1/me", headers=headers, json={"timezone": "America/New_York"}
    )
    assert patch.status_code == 200, patch.text

    same_day_2330_est = datetime(2026, 11, 2, 4, 30, tzinfo=UTC)
    next_day_0030_est = datetime(2026, 11, 2, 5, 30, tzinfo=UTC)

    with app.state.database.sessions() as db:
        db.add_all(
            [
                Task(
                    owner_id=user_id,
                    assignee_id=user_id,
                    title="Late Nov 1 EST",
                    duration_minutes=30,
                    priority=2,
                    due_at=same_day_2330_est,
                ),
                Task(
                    owner_id=user_id,
                    assignee_id=user_id,
                    title="Early Nov 2 EST",
                    duration_minutes=30,
                    priority=2,
                    due_at=next_day_0030_est,
                ),
                ChatMessage(
                    user_id=user_id,
                    mode="study_buddy",
                    role="user",
                    content="late nov 1 a",
                    created_at=same_day_2330_est,
                ),
                ChatMessage(
                    user_id=user_id,
                    mode="study_buddy",
                    role="user",
                    content="late nov 1 b",
                    created_at=same_day_2330_est + timedelta(minutes=2),
                ),
                ChatMessage(
                    user_id=user_id,
                    mode="study_buddy",
                    role="user",
                    content="early nov 2 a",
                    created_at=next_day_0030_est,
                ),
            ]
        )
        db.commit()

    tasks_res = client.get("/api/v1/tasks?date=2026-11-01", headers=headers)
    assert tasks_res.status_code == 200
    assert [t["title"] for t in tasks_res.json()] == ["Late Nov 1 EST"]

    report_res = client.get(
        "/api/v1/reports/weekly?start_date=2026-10-26", headers=headers
    )
    assert report_res.status_code == 200
    assert report_res.json()["total_tasks"] == 1

    with app.state.database.sessions() as db:
        from app.companion import compute_daily_chat_minutes

        user = db.get(User, user_id)
        expected_nov1 = compute_daily_chat_minutes(
            [same_day_2330_est, same_day_2330_est + timedelta(minutes=2)]
        )
        assert expected_nov1 > 0
        assert companion_daily_minutes(db, user, clock[0]) == expected_nov1

