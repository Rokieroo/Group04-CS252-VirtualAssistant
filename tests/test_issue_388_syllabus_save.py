"""Regression tests for syllabus save sync transactions, locking, metadata, deadlines, and Mina latest score (#388)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from assistant.backend import routes_core, services, syllabus_repository
from assistant.backend.catalog_models import (
    CatalogEmbedding,
    Exercise,
    ExerciseAttempt,
    NodeExercise,
    NodeSourceStatus,
    NodeSubject,
)
from assistant.backend.gating_repository import submit_stage_assessment
from assistant.backend.models import (
    Course,
    CourseInfo,
    FormativeAssessment,
    NodeStatusEvent,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Source,
    Syllabus,
    Task,
    User,
)
from assistant.backend.schemas import PlanRequest

WEEK = timedelta(weeks=1)


def _auth(client: TestClient, email: str) -> tuple[dict[str, str], str]:
    body = register(client, email=email)
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _availability_windows(start_date: datetime, days: int = 90) -> list[dict[str, str]]:
    return [
        {
            "starts_at": f"{start_date + timedelta(days=d):%Y-%m-%d}T09:00:00+07:00",
            "ends_at": f"{start_date + timedelta(days=d):%Y-%m-%d}T21:00:00+07:00",
        }
        for d in range(days)
    ]


def _setup_dated_course(
    client: TestClient,
    headers: dict[str, str],
    *,
    num_roadmaps: int = 1,
    schedule: bool = True,
    parsed_raw: bool = True,
    term_start: str | None = "2030-01-07",
) -> tuple[str, str, list[str]]:
    course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS201", "language": "en"},
    ).json()["id"]

    if parsed_raw:
        raw_text = json.dumps(
            {
                "course": {
                    "title": {"value": "Algorithms"},
                    **({"term_start": {"value": term_start}} if term_start else {}),
                },
                "weeks": [
                    {"week": 1, "topics": ["Linked lists"]},
                    {"week": 9, "topics": ["Sorting algorithms"]},
                    {"week": 10, "topics": ["Binary trees"]},
                ],
                "assessments": [
                    {"name": "Final Exam", "kind": "final", "due_date": "2030-03-18"}
                ],
            }
        )
    else:
        raw_text = "Week 1: Linked lists\nWeek 9: Sorting algorithms\nWeek 10: Binary trees\n"

    course_info = {"title": "Algorithms"}
    if term_start is not None:
        course_info["term_start"] = term_start

    syl_resp = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": raw_text,
            "course_info": course_info,
            "assessments": [{"name": "Final Exam", "kind": "final", "due_date": "2030-03-18"}],
        },
    )
    assert syl_resp.status_code == 201, syl_resp.text
    syllabus_id = syl_resp.json()["id"]

    if schedule:
        avail = client.put(
            "/api/v1/availability",
            headers=headers,
            json={"windows": _availability_windows(datetime(2030, 1, 7))},
        )
        assert avail.status_code == 200, avail.text

    roadmap_ids: list[str] = []
    for i in range(num_roadmaps):
        rm = client.post(
            f"/api/v1/courses/{course_id}/roadmap:generate",
            headers=headers,
            json={"title": f"Algorithms Roadmap {i + 1}"},
        )
        assert rm.status_code == 201, rm.text
        rm_id = rm.json()["id"]
        roadmap_ids.append(rm_id)
        if schedule:
            sched = client.post(
                f"/api/v1/roadmaps/{rm_id}:schedule",
                headers=headers,
                json={"max_daily_minutes": 120},
            )
            assert sched.status_code == 200, sched.text

    return course_id, syllabus_id, roadmap_ids


def _snapshot_course_state(app, course_id: str, syllabus_id: str, roadmap_ids: list[str]) -> dict:
    with app.state.database.sessions() as db:
        info = db.get(CourseInfo, course_id)
        syl = db.get(Syllabus, syllabus_id)
        nodes = {}
        tasks = {}
        sessions = {}
        for rm_id in roadmap_ids:
            rm_nodes = list(
                db.scalars(
                    select(RoadmapNode)
                    .where(RoadmapNode.roadmap_id == rm_id)
                    .order_by(RoadmapNode.id)
                )
            )
            nodes[rm_id] = [(n.id, n.title, n.week, n.covers) for n in rm_nodes]
            node_ids = [n.id for n in rm_nodes]
            rm_tasks = list(
                db.scalars(
                    select(Task)
                    .where(Task.roadmap_node_id.in_(node_ids))
                    .order_by(Task.id)
                )
            )
            tasks[rm_id] = [(t.id, t.roadmap_node_id, t.due_at, t.status) for t in rm_tasks]
            task_ids = [t.id for t in rm_tasks]
            rm_sessions = list(
                db.scalars(
                    select(ScheduleEntry)
                    .where(ScheduleEntry.task_id.in_(task_ids))
                    .order_by(ScheduleEntry.task_id, ScheduleEntry.starts_at, ScheduleEntry.ends_at)
                )
            )
            sessions[rm_id] = [
                (s.task_id, s.starts_at, s.ends_at, s.status) for s in rm_sessions
            ]
        return {
            "term_start": info.term_start if info else None,
            "raw_text": syl.raw_text if syl else None,
            "nodes": nodes,
            "tasks": tasks,
            "sessions": sessions,
        }


# --- Item 1: Single-transaction syllabus save --------------------------------


def test_syllabus_save_rolls_back_atomically_when_second_roadmap_replan_fails(
    app, client, monkeypatch
):
    headers, _ = _auth(client, "tx-multi-rm@example.com")
    course_id, syllabus_id, roadmap_ids = _setup_dated_course(
        client, headers, num_roadmaps=2, schedule=True, parsed_raw=True
    )
    before = _snapshot_course_state(app, course_id, syllabus_id, roadmap_ids)

    real_replan = syllabus_repository.replan
    calls = 0

    def fail_on_second_roadmap(db, user, roadmap, now, *, commit, persist=None, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("simulated second roadmap failure")
        return real_replan(db, user, roadmap, now, commit=commit, persist=persist, **kwargs)

    monkeypatch.setattr(syllabus_repository, "replan", fail_on_second_roadmap)

    with pytest.raises(RuntimeError, match="simulated second roadmap failure"):
        client.put(
            f"/api/v1/courses/{course_id}/syllabus",
            headers=headers,
            json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
        )

    assert calls == 2
    # Nothing from CourseInfo, roadmap 1, roadmap 2, or parsed raw_text was committed.
    after_failure = _snapshot_course_state(app, course_id, syllabus_id, roadmap_ids)
    assert after_failure == before

    # Retry now sees the unchanged term_start and repairs both roadmaps + parsed copy.
    monkeypatch.setattr(syllabus_repository, "replan", real_replan)
    retry = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert retry.status_code == 200, retry.text

    after_retry = _snapshot_course_state(app, course_id, syllabus_id, roadmap_ids)
    assert after_retry["term_start"] == "2030-01-21"
    assert json.loads(after_retry["raw_text"])["course"]["term_start"]["value"] == "2030-01-21"
    for rm_id in roadmap_ids:
        final_node = next(n for n in after_retry["nodes"][rm_id] if n[1] == "Final Exam")
        assert final_node[2] == 9
        before_due = next(
            t[2] for t in before["tasks"][rm_id] if t[1] == final_node[0]
        )
        after_due = next(
            t[2] for t in after_retry["tasks"][rm_id] if t[1] == final_node[0]
        )
        assert after_due == before_due - 2 * WEEK


def test_syllabus_save_rolls_back_when_parsed_copy_sync_fails(app, client, monkeypatch):
    headers, _ = _auth(client, "tx-parsed-fail@example.com")
    course_id, syllabus_id, roadmap_ids = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=True, parsed_raw=True
    )
    before = _snapshot_course_state(app, course_id, syllabus_id, roadmap_ids)

    real_sync_parsed = routes_core._sync_parsed_rows

    def explode(*_args, **_kwargs):
        raise RuntimeError("simulated parsed copy failure")

    monkeypatch.setattr(routes_core, "_sync_parsed_rows", explode)
    with pytest.raises(RuntimeError, match="simulated parsed copy failure"):
        client.put(
            f"/api/v1/courses/{course_id}/syllabus",
            headers=headers,
            json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
        )

    assert _snapshot_course_state(app, course_id, syllabus_id, roadmap_ids) == before

    monkeypatch.setattr(routes_core, "_sync_parsed_rows", real_sync_parsed)
    retry = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert retry.status_code == 200, retry.text
    after = _snapshot_course_state(app, course_id, syllabus_id, roadmap_ids)
    assert after["term_start"] == "2030-01-21"
    assert json.loads(after["raw_text"])["course"]["term_start"]["value"] == "2030-01-21"


def test_make_plan_persist_without_commit_keeps_caller_transaction_control(app, client, clock):
    headers, user_id = _auth(client, "plan-persist-flag@example.com")
    now = clock[0]
    assert client.put(
        "/api/v1/availability",
        headers=headers,
        json={"windows": _availability_windows(now, days=7)},
    ).is_success
    created_task = client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "title": "Study Graphs",
            "duration_minutes": 60,
            "priority": 2,
            "due_at": (now + timedelta(days=3)).isoformat(),
        },
    ).json()

    req = PlanRequest(
        starts_at=now,
        ends_at=now + timedelta(days=3),
        commit=False,
    )
    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        # Default commit=False: preview only, no rows written.
        preview_plan = services.make_plan(db, user, req, now)
        assert preview_plan.committed is False
        assert preview_plan.entries
        assert db.scalars(select(ScheduleEntry).where(ScheduleEntry.task_id == created_task["id"])).all() == []

        # persist=True, commit=False: rows flushed in-session, rolled back on abort.
        staged_plan = services.make_plan(db, user, req, now, persist=True, commit=False)
        assert staged_plan.committed is False
        staged_rows = db.scalars(
            select(ScheduleEntry).where(ScheduleEntry.task_id == created_task["id"])
        ).all()
        assert len(staged_rows) == len(staged_plan.entries)
        db.rollback()

    with app.state.database.sessions() as db:
        assert (
            db.scalars(
                select(ScheduleEntry).where(ScheduleEntry.task_id == created_task["id"])
            ).all()
            == []
        )
        # Existing commit=True behavior stays unchanged.
        committed_plan = services.make_plan(
            db,
            db.get(User, user_id),
            req.model_copy(update={"commit": True}),
            now,
        )
        assert committed_plan.committed is True

    with app.state.database.sessions() as db:
        assert (
            len(
                db.scalars(
                    select(ScheduleEntry).where(ScheduleEntry.task_id == created_task["id"])
                ).all()
            )
            == len(committed_plan.entries)
        )


# --- Item 2: Lock order (Roadmap rows first, then User, before reads/writes) --


def test_sync_dated_milestone_weeks_acquires_roadmap_then_user_locks_before_mutations(
    app, client
):
    headers, user_id = _auth(client, "lock-order@example.com")
    course_id, _, roadmap_ids = _setup_dated_course(
        client, headers, num_roadmaps=2, schedule=True, parsed_raw=True
    )
    expected_roadmap_order = sorted(roadmap_ids)

    events: list[tuple[str, str | None]] = []
    recording = False
    real_sync = routes_core.sync_dated_milestone_weeks

    def trace_orm_execute(orm_state):
        if not recording:
            return
        stmt = orm_state.statement
        if orm_state.is_update and stmt.table.name == "roadmaps":
            rm_id = orm_state.parameters.get("id_1") if isinstance(orm_state.parameters, dict) else None
            if rm_id is None:
                compiled = stmt.compile()
                rm_id = next(iter(compiled.params.values()), None)
            events.append(("lock_roadmap", str(rm_id)))
        elif (
            orm_state.is_select
            and getattr(stmt, "_for_update_arg", None) is not None
            and any(getattr(col, "table", None) is not None and col.table.name == "users" for col in stmt.selected_columns)
        ):
            compiled = stmt.compile()
            uid = next(iter(compiled.params.values()), None)
            events.append(("lock_user", str(uid)))
        elif orm_state.is_select:
            table_names = {
                col.table.name
                for col in getattr(stmt, "selected_columns", ())
                if getattr(col, "table", None) is not None
            }
            if "tasks" in table_names:
                events.append(("read_tasks", None))
        elif orm_state.is_delete and stmt.table.name == "schedule_entries":
            events.append(("delete_schedule_entries", None))
        elif orm_state.is_update and stmt.table.name in {"roadmap_nodes", "tasks"}:
            events.append((f"update_{stmt.table.name}", None))

    def trace_cursor_execute(_conn, _cursor, statement, _parameters, _context, _executemany):
        if not recording:
            return
        sql = " ".join(statement.strip().split()).upper()
        if sql.startswith("UPDATE ROADMAP_NODES"):
            events.append(("update_roadmap_nodes", None))
        elif sql.startswith("UPDATE TASKS"):
            events.append(("update_tasks", None))

    def wrapped_sync(*args, **kwargs):
        nonlocal recording
        recording = True
        try:
            return real_sync(*args, **kwargs)
        finally:
            recording = False

    engine = app.state.database.engine
    event.listen(Session, "do_orm_execute", trace_orm_execute)
    event.listen(engine, "before_cursor_execute", trace_cursor_execute)
    old_sync = routes_core.sync_dated_milestone_weeks
    routes_core.sync_dated_milestone_weeks = wrapped_sync
    try:
        resp = client.put(
            f"/api/v1/courses/{course_id}/syllabus",
            headers=headers,
            json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
        )
        assert resp.status_code == 200, resp.text
    finally:
        routes_core.sync_dated_milestone_weeks = old_sync
        event.remove(Session, "do_orm_execute", trace_orm_execute)
        event.remove(engine, "before_cursor_execute", trace_cursor_execute)

    roadmap_locks = [e for e in events if e[0] == "lock_roadmap"]
    assert [rm_id for _, rm_id in roadmap_locks] == expected_roadmap_order

    last_roadmap_lock_idx = max(i for i, e in enumerate(events) if e[0] == "lock_roadmap")
    first_user_lock_idx = next(
        i for i, e in enumerate(events) if e == ("lock_user", user_id)
    )
    first_task_read_idx = next(i for i, e in enumerate(events) if e[0] == "read_tasks")
    first_node_update_idx = next(
        i for i, e in enumerate(events) if e[0] == "update_roadmap_nodes"
    )
    first_task_update_idx = next(i for i, e in enumerate(events) if e[0] == "update_tasks")
    first_session_delete_idx = next(
        i for i, e in enumerate(events) if e[0] == "delete_schedule_entries"
    )

    # All target Roadmap locks come before the User lock, which comes before task reads
    # and any node, task, or schedule-entry writes.
    assert last_roadmap_lock_idx < first_user_lock_idx
    assert first_user_lock_idx < first_task_read_idx
    assert first_user_lock_idx < first_node_update_idx
    assert first_user_lock_idx < first_task_update_idx
    assert first_user_lock_idx < first_session_delete_idx


# --- Item 3: Milestone coverage recomputation & planner prerequisites --------


def test_moved_milestone_recomputes_covers_and_drops_later_topic_from_planner_buffer(
    app, client
):
    headers, user_id = _auth(client, "covers-buffer@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=True, parsed_raw=True
    )

    with app.state.database.sessions() as db:
        nodes = {
            n.title: n
            for n in db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap_id))
        }
        sorting_id = nodes["Sorting algorithms"].id
        trees_id = nodes["Binary trees"].id
        final_id = nodes["Final Exam"].id
        tasks = list(
            db.scalars(
                select(Task).where(
                    Task.assignee_id == user_id,
                    Task.roadmap_node_id.in_([n.id for n in nodes.values()]),
                )
            )
        )
        task_by_node = {t.roadmap_node_id: t for t in tasks}
        rules_before = services._roadmap_rules(db, tasks)
        assert task_by_node[sorting_id].id in rules_before[task_by_node[final_id].id]["buffered_dependencies"]
        assert task_by_node[trees_id].id in rules_before[task_by_node[final_id].id]["buffered_dependencies"]

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text

    with app.state.database.sessions() as db:
        nodes = {
            n.title: n
            for n in db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap_id))
        }
        final_node = nodes["Final Exam"]
        assert final_node.week == 9
        covers_after = set(json.loads(final_node.covers or "[]"))
        assert sorting_id in covers_after
        assert trees_id not in covers_after

        tasks = list(
            db.scalars(
                select(Task).where(
                    Task.assignee_id == user_id,
                    Task.roadmap_node_id.in_([n.id for n in nodes.values()]),
                )
            )
        )
        task_by_node = {t.roadmap_node_id: t for t in tasks}
        rules_after = services._roadmap_rules(db, tasks)
        final_buffered = rules_after[task_by_node[final_id].id]["buffered_dependencies"]
        assert task_by_node[sorting_id].id in final_buffered
        assert task_by_node[trees_id].id not in final_buffered

        final_sessions = list(
            db.scalars(
                select(ScheduleEntry).where(
                    ScheduleEntry.task_id == task_by_node[final_id].id,
                    ScheduleEntry.status == "planned",
                )
            )
        )
        assert final_sessions
        assert all(s.ends_at <= task_by_node[final_id].due_at for s in final_sessions)


# --- Item 4: Refresh source metadata when milestone coverage changes ---------


def test_moved_milestone_refreshes_node_subjects_and_catalog_embedding_when_covers_change(
    app, client, clock
):
    headers, _ = _auth(client, "source-refresh@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=False, parsed_raw=True
    )

    with app.state.database.sessions() as db:
        nodes = {
            n.title: n
            for n in db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap_id))
        }
        final_id = nodes["Final Exam"].id
        topic_id = nodes["Sorting algorithms"].id
        subjects_before = set(
            db.scalars(select(NodeSubject.subject_id).where(NodeSubject.node_id == final_id))
        )
        emb_before = db.get(CatalogEmbedding, (final_id, "node"))
        assert emb_before is not None
        hash_before = emb_before.content_hash
        vector_before = emb_before.vector
        final_status_before = db.get(NodeSourceStatus, final_id).updated_at
        topic_status_before = db.get(NodeSourceStatus, topic_id).updated_at

    # Advance the clock so a refreshed NodeSourceStatus gets a strictly later updated_at.
    clock[0] += timedelta(days=1)
    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text

    with app.state.database.sessions() as db:
        subjects_after = set(
            db.scalars(select(NodeSubject.subject_id).where(NodeSubject.node_id == final_id))
        )
        emb_after = db.get(CatalogEmbedding, (final_id, "node"))
        assert emb_after is not None
        assert emb_after.content_hash != hash_before
        assert emb_after.vector != vector_before
        assert "ds.trees" in subjects_before
        assert "ds.trees" not in subjects_after
        assert subjects_after == {"ds.lists", "ds.algorithms"}
        # Untouched topic keeps its timestamp; the milestone whose covers changed was refreshed.
        assert db.get(NodeSourceStatus, final_id).updated_at != final_status_before
        assert db.get(NodeSourceStatus, topic_id).updated_at == topic_status_before


# --- Item 5: Task deadlines sync while preserving learner-edited deadlines ---


def test_moved_milestone_retimes_unedited_task_and_clears_proposed_changes(app, client):
    headers, _ = _auth(client, "retime-clean@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=True, parsed_raw=True
    )

    with app.state.database.sessions() as db:
        final_id = db.scalar(
            select(RoadmapNode.id).where(
                RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.title == "Final Exam"
            )
        )
        due_before = db.scalar(select(Task.due_at).where(Task.roadmap_node_id == final_id))

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text

    with app.state.database.sessions() as db:
        due_after = db.scalar(select(Task.due_at).where(Task.roadmap_node_id == final_id))
        assert due_after == due_before - 2 * WEEK

    changes = client.get(
        f"/api/v1/roadmaps/{roadmap_id}/syllabus-changes", headers=headers
    )
    assert changes.status_code == 200, changes.text
    assert changes.json()["changes"] == []


def test_moved_milestone_preserves_learner_edited_task_deadline(app, client):
    headers, _ = _auth(client, "preserve-edited-due@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=True, parsed_raw=True
    )

    with app.state.database.sessions() as db:
        final_node = db.scalar(
            select(RoadmapNode).where(
                RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.title == "Final Exam"
            )
        )
        final_id = final_node.id
        final_task = db.scalar(select(Task).where(Task.roadmap_node_id == final_id))
        final_task_id = final_task.id
        learner_due = final_task.due_at + 3 * WEEK

    patch_resp = client.patch(
        f"/api/v1/tasks/{final_task_id}",
        headers=headers,
        json={"due_at": learner_due.isoformat()},
    )
    assert patch_resp.status_code == 200, patch_resp.text

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text

    with app.state.database.sessions() as db:
        final_node = db.get(RoadmapNode, final_id)
        assert final_node.week == 9
        trees_id = db.scalar(
            select(RoadmapNode.id).where(
                RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.title == "Binary trees"
            )
        )
        assert trees_id not in json.loads(final_node.covers or "[]")
        # Learner-edited deadline stays untouched even though node.week and covers updated.
        assert db.get(Task, final_task_id).due_at == learner_due


def test_undated_milestone_becoming_dated_preserves_learner_edited_deadline(app, client):
    headers, _ = _auth(client, "preserve-undated-edited@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=True, parsed_raw=True, term_start=None
    )

    with app.state.database.sessions() as db:
        final_node = db.scalar(
            select(RoadmapNode).where(
                RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.title == "Final Exam"
            )
        )
        assert final_node.week is None
        final_id = final_node.id
        final_task = db.scalar(select(Task).where(Task.roadmap_node_id == final_id))
        final_task_id = final_task.id
        learner_due = final_task.due_at + 4 * WEEK

    assert (
        client.patch(
            f"/api/v1/tasks/{final_task_id}",
            headers=headers,
            json={"due_at": learner_due.isoformat()},
        ).status_code
        == 200
    )

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text

    with app.state.database.sessions() as db:
        assert db.get(RoadmapNode, final_id).week == 9
        assert db.get(Task, final_task_id).due_at == learner_due


def test_moved_milestone_keeps_deadlines_when_learner_shifted_every_task(app, client):
    headers, _ = _auth(client, "shift-all-deadlines@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=True, parsed_raw=True
    )

    with app.state.database.sessions() as db:
        final_id = db.scalar(
            select(RoadmapNode.id).where(
                RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.title == "Final Exam"
            )
        )
        node_ids = list(
            db.scalars(select(RoadmapNode.id).where(RoadmapNode.roadmap_id == roadmap_id))
        )
        edited = {
            task.id: task.due_at + 3 * WEEK
            for task in db.scalars(select(Task).where(Task.roadmap_node_id.in_(node_ids)))
        }
    assert len(edited) >= 4
    for task_id, due in edited.items():
        resp = client.patch(
            f"/api/v1/tasks/{task_id}", headers=headers, json={"due_at": due.isoformat()}
        )
        assert resp.status_code == 200, resp.text

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text

    with app.state.database.sessions() as db:
        assert db.get(RoadmapNode, final_id).week == 9
        # Every deadline was moved by the learner, so none of them is the planner's to move.
        for task_id, due in edited.items():
            assert db.get(Task, task_id).due_at == due


def test_moved_milestone_does_not_recreate_a_deleted_task(app, client):
    headers, _ = _auth(client, "deleted-final-task@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=True, parsed_raw=True
    )

    with app.state.database.sessions() as db:
        final_id = db.scalar(
            select(RoadmapNode.id).where(
                RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.title == "Final Exam"
            )
        )
        final_task_id = db.scalar(select(Task.id).where(Task.roadmap_node_id == final_id))
    assert client.delete(f"/api/v1/tasks/{final_task_id}", headers=headers).status_code == 204

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text

    with app.state.database.sessions() as db:
        assert db.get(RoadmapNode, final_id).week == 9
        assert db.scalar(select(Task.id).where(Task.roadmap_node_id == final_id)) is None


def test_source_refresh_runs_after_the_syllabus_save_commits(app, client, monkeypatch):
    headers, _ = _auth(client, "refresh-after-commit@example.com")
    course_id, _, [roadmap_id] = _setup_dated_course(
        client, headers, num_roadmaps=1, schedule=False, parsed_raw=True
    )

    seen: list[tuple[int | None, bool]] = []
    real_refresh = routes_core.refresh_node_sources

    def record_refresh(db, nodes, roadmap, course, now):
        # A fresh session sees the moved milestone only once the save has committed.
        with app.state.database.sessions() as other:
            week = other.scalar(
                select(RoadmapNode.week).where(
                    RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.title == "Final Exam"
                )
            )
        seen.append((week, db.in_transaction() and bool(db.dirty or db.new)))
        return real_refresh(db, nodes, roadmap, course, now)

    monkeypatch.setattr(routes_core, "refresh_node_sources", record_refresh)

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2030-01-21"}},
    )
    assert resp.status_code == 200, resp.text
    assert seen == [(9, False)]


# --- Item 6: Mina latest score uses NodeStatusEvent and compares timestamps --


def test_formative_assessment_retake_reports_latest_score_not_best_score(app, client, clock):
    headers, user_id = _auth(client, "mina-latest-retake@example.com")
    t0 = clock[0]

    with app.state.database.sessions() as db:
        course = Course(id="crs-fa", owner_id=user_id, title="DSA")
        db.add(course)
        db.flush()
        roadmap = Roadmap(id="rm-fa", course_id=course.id, user_id=user_id, title="DSA Roadmap")
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(
            id="nd-fa-1",
            roadmap_id=roadmap.id,
            type="topic",
            title="Recursion",
            week=1,
            duration_minutes=60,
        )
        db.add(node)
        db.flush()
        src = Source(
            id="src-fa-1",
            course_id=course.id,
            file_name="notes.pdf",
            page=1,
            text="Recursion needs a base case and recursive step.",
            kind="material",
        )
        db.add(src)
        db.flush()
        q1 = FormativeAssessment(
            id="fa-q1",
            node_id=node.id,
            user_id=user_id,
            question_index=0,
            prompt="What stops recursion?",
            choices_json='["Base case","Loop"]',
            correct_index=0,
            origin="ai_formative",
            source_ref="notes.pdf p.1",
            source_id=src.id,
            source_page=1,
            quote="Recursion needs a base case",
        )
        q2 = FormativeAssessment(
            id="fa-q2",
            node_id=node.id,
            user_id=user_id,
            question_index=1,
            prompt="What makes progress toward the base case?",
            choices_json='["Recursive step","Constant"]',
            correct_index=0,
            origin="ai_formative",
            source_ref="notes.pdf p.1",
            source_id=src.id,
            source_page=1,
            quote="and recursive step.",
        )
        db.add_all([q1, q2])
        db.commit()

    # First submission: 100% (2/2 correct).
    with app.state.database.sessions() as db:
        res1 = submit_stage_assessment(
            db,
            db.get(RoadmapNode, "nd-fa-1"),
            db.get(Roadmap, "rm-fa"),
            db.get(Course, "crs-fa"),
            db.get(User, user_id),
            [
                {"question_id": "fa-q1", "selected_index": 0},
                {"question_id": "fa-q2", "selected_index": 0},
            ],
            t0,
        )
        assert res1["score_pct"] == 100.0
        assert res1["best_test_score"] == 100.0

    # Second submission 10 minutes later: 50% (1/2 correct).
    t1 = t0 + timedelta(minutes=10)
    with app.state.database.sessions() as db:
        res2 = submit_stage_assessment(
            db,
            db.get(RoadmapNode, "nd-fa-1"),
            db.get(Roadmap, "rm-fa"),
            db.get(Course, "crs-fa"),
            db.get(User, user_id),
            [
                {"question_id": "fa-q1", "selected_index": 0},
                {"question_id": "fa-q2", "selected_index": 1},
            ],
            t1,
        )
        assert res2["score_pct"] == 50.0
        assert res2["best_test_score"] == 100.0

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, "nd-fa-1")
        assert node.best_test_score == 100.0
        assert node.status == "verified_passed"
        user = db.get(User, user_id)
        insight = services.course_insights(db, user, "crs-fa", t1)
        assert insight.last_test_score_pct == 50
        assert insight.verified_passed_count == 1
        snapshot = services._live_context_snapshot(db, user, "crs-fa", None, t1)
        assert snapshot["last_test_score_pct"] == 50
        assert snapshot["last_test_stage_title"] == "Recursion"

    # Mina chat sees the latest 50% score, not the historical 100% best score.
    clock[0] = t1
    chat = client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "Mình vừa làm lại bài kiểm tra xong", "course_id": "crs-fa"},
    )
    assert chat.status_code == 200, chat.text
    assert "50%" in chat.json()["reply"]
    assert "100%" not in chat.json()["reply"]


def test_insights_compares_exercise_attempt_and_assessment_event_timestamps(app, client, clock):
    _, user_id = _auth(client, "mina-compare-ts@example.com")
    t0 = clock[0]

    with app.state.database.sessions() as db:
        db.add(Course(id="crs-ts", owner_id=user_id, title="DSA"))
        db.flush()
        db.add(Roadmap(id="rm-ts", course_id="crs-ts", user_id=user_id, title="DSA"))
        db.flush()
        db.add_all(
            [
                RoadmapNode(
                    id="nd-ts-1", roadmap_id="rm-ts", type="topic", title="Arrays", week=1, duration_minutes=60
                ),
                RoadmapNode(
                    id="nd-ts-2", roadmap_id="rm-ts", type="topic", title="Trees", week=2, duration_minutes=60
                ),
                RoadmapNode(
                    id="nd-ts-3", roadmap_id="rm-ts", type="topic", title="Graphs", week=3, duration_minutes=60
                ),
            ]
        )
        db.add(
            Source(
                id="src-ts",
                course_id="crs-ts",
                file_name="notes.pdf",
                page=1,
                text="notes",
                kind="material",
            )
        )
        db.flush()
        ex1 = Exercise(
            id="ex-ts-1",
            origin="user_material",
            source_id="src-ts",
            page=1,
            owner_id=user_id,
            type="mcq",
            prompt="Q1",
            choices='["A","B"]',
            answer="A",
            location="p.1",
            quote_hash="qh-ts-1",
            source_hash="sh-ts-1",
            license="user",
        )
        ex2 = Exercise(
            id="ex-ts-2",
            origin="user_material",
            source_id="src-ts",
            page=1,
            owner_id=user_id,
            type="mcq",
            prompt="Q2",
            choices='["A","B"]',
            answer="A",
            location="p.1",
            quote_hash="qh-ts-2",
            source_hash="sh-ts-2",
            license="user",
        )
        db.add_all([ex1, ex2])
        db.flush()
        db.add_all(
            [
                NodeExercise(node_id="nd-ts-1", exercise_id="ex-ts-1", role="checkpoint"),
                NodeExercise(node_id="nd-ts-3", exercise_id="ex-ts-2", role="checkpoint"),
                # Older checkpoint ExerciseAttempt (100% on Arrays at t0)
                ExerciseAttempt(
                    id="att-ts-1",
                    user_id=user_id,
                    exercise_id="ex-ts-1",
                    node_id="nd-ts-1",
                    response="A",
                    correct=True,
                    created_at=t0,
                ),
                # Newer formative assessment NodeStatusEvent (50% on Trees at t0 + 1h)
                NodeStatusEvent(
                    id="ev-ts-1",
                    node_id="nd-ts-2",
                    user_id=user_id,
                    from_status="verified_passed",
                    to_status="verified_passed",
                    score_pct=50.0,
                    passed=False,
                    reason="assessment_submit",
                    created_at=t0 + timedelta(hours=1),
                ),
            ]
        )
        db.commit()

    # Assessment event is newer than ExerciseAttempt -> reports 50% on Trees.
    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        ins_assessment_newer = services.course_insights(db, user, "crs-ts", t0 + timedelta(hours=2))
        assert ins_assessment_newer.last_test_score_pct == 50
        assert "Trees" in ins_assessment_newer.message_vi
        snap = services._live_context_snapshot(db, user, "crs-ts", None, t0 + timedelta(hours=2))
        assert snap["last_test_score_pct"] == 50
        assert snap["last_test_stage_title"] == "Trees"

    # Now add a newer checkpoint ExerciseAttempt (0% on Graphs at t0 + 2h) -> exercise wins.
    with app.state.database.sessions() as db:
        db.add(
            ExerciseAttempt(
                id="att-ts-2",
                user_id=user_id,
                exercise_id="ex-ts-2",
                node_id="nd-ts-3",
                response="B",
                correct=False,
                created_at=t0 + timedelta(hours=2),
            )
        )
        db.commit()

    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        ins_exercise_newer = services.course_insights(db, user, "crs-ts", t0 + timedelta(hours=3))
        assert ins_exercise_newer.last_test_score_pct == 0
        assert "Graphs" in ins_exercise_newer.message_vi
        snap = services._live_context_snapshot(db, user, "crs-ts", None, t0 + timedelta(hours=3))
        assert snap["last_test_score_pct"] == 0
        assert snap["last_test_stage_title"] == "Graphs"

    # A later checkpoint reconciliation event re-scores old answers on Trees; it is not a
    # newer test, so the Graphs exercise result still stands.
    with app.state.database.sessions() as db:
        db.add(
            NodeStatusEvent(
                id="ev-ts-2",
                node_id="nd-ts-2",
                user_id=user_id,
                from_status="available",
                to_status="verified_passed",
                score_pct=100.0,
                passed=True,
                reason="checkpoint_attempts",
                created_at=t0 + timedelta(hours=4),
            )
        )
        db.commit()

    with app.state.database.sessions() as db:
        user = db.get(User, user_id)
        ins_reconciled = services.course_insights(db, user, "crs-ts", t0 + timedelta(hours=5))
        assert ins_reconciled.last_test_score_pct == 0
        assert "Graphs" in ins_reconciled.message_vi
