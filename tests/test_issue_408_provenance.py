"""course_info provenance, term-start tie-break and dated milestone weeks (#408)."""

from datetime import UTC, datetime, timedelta

from conftest import register
from sqlalchemy import select

from assistant.backend.models import CourseInfo, Roadmap, RoadmapNode, Syllabus, Task
from assistant.backend.program_repository import _schedule_term_start
from assistant.backend.syllabus_repository import _term_start

WEEK = timedelta(weeks=1)
T = datetime(2026, 9, 7, tzinfo=UTC)


def _auth(client, email):
    return {"Authorization": f"Bearer {register(client, email=email)['access_token']}"}


def _course(client, headers):
    return client.post(
        "/api/v1/courses", headers=headers, json={"title": "Algorithms", "code": "CS201"}
    ).json()["id"]


def _syllabus(client, headers, course_id, term_start, **extra):
    resp = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": "Week 1: Sorting\nWeek 2: Graphs\n",
            "course_info": {"title": "Algorithms", "term_start": term_start},
            **extra,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_saving_an_older_syllabus_keeps_the_newer_course_info(app, client):
    headers = _auth(client, "ci-older@example.com")
    course_id = _course(client, headers)
    old_id = _syllabus(client, headers, course_id, "2026-09-01")
    new_id = _syllabus(client, headers, course_id, "2027-01-04")
    with app.state.database.sessions() as db:  # make the creation order unambiguous
        db.get(Syllabus, old_id).created_at = T - WEEK
        db.get(Syllabus, new_id).created_at = T
        db.commit()

    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus/{old_id}",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2025-01-06"}},
    )
    assert resp.status_code == 200, resp.text
    with app.state.database.sessions() as db:
        info = db.get(CourseInfo, course_id)
        assert info.term_start == "2027-01-04"
        assert info.syllabus_id == new_id

    # The latest syllabus still writes it.
    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus/{new_id}",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2027-01-11"}},
    )
    assert resp.status_code == 200, resp.text
    with app.state.database.sessions() as db:
        assert db.get(CourseInfo, course_id).term_start == "2027-01-11"


def _node(node_id, type_, week):
    return RoadmapNode(
        id=node_id, roadmap_id="r1", type=type_, title=node_id, week=week,
        origin="syllabus", due_at=None, archived_at=None,
    )


def test_one_topic_one_final_tie_follows_the_scheduling_origin():
    """The learner moved the topic's deadline a week; the Final is untouched. The tie
    must resolve to the untouched reading so the Final is still retimed."""
    nodes = [_node("topic", "topic", 1), _node("final", "milestone", 2)]
    tasks = {
        "topic": Task(id="t1", roadmap_node_id="topic", due_at=T + 2 * WEEK, created_at=T),
        "final": Task(id="t2", roadmap_node_id="final", due_at=T + 2 * WEEK, created_at=T),
    }
    assert _term_start(nodes, tasks) == T
    # Independent of vote order.
    assert _term_start(list(reversed(nodes)), dict(reversed(tasks.items()))) == T


def test_tie_without_creation_times_picks_the_earliest_reading():
    nodes = [_node("topic", "topic", 1), _node("final", "milestone", 2)]
    tasks = {
        "topic": Task(id="t1", roadmap_node_id="topic", due_at=T + 2 * WEEK),
        "final": Task(id="t2", roadmap_node_id="final", due_at=T + 2 * WEEK),
    }
    for task in tasks.values():
        task.created_at = None
    assert _term_start(nodes, tasks) == T


def test_dated_milestone_week_follows_a_term_start_change(app, client):
    headers = _auth(client, "ci-dated@example.com")
    course_id = _course(client, headers)
    _syllabus(
        client,
        headers,
        course_id,
        "2026-09-07",
        assessments=[{"name": "Final Exam", "kind": "final", "due_date": "2026-11-16"}],
    )
    resp = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers, json={})
    assert resp.status_code in (200, 201), resp.text

    def final_week():
        with app.state.database.sessions() as db:
            return db.scalar(
                select(RoadmapNode.week).where(
                    RoadmapNode.title == "Final Exam", RoadmapNode.type == "milestone"
                )
            )

    assert final_week() == 11  # 2026-11-16 is in week 11 from 2026-09-07
    resp = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={"course_info": {"title": "Algorithms", "term_start": "2026-09-21"}},
    )
    assert resp.status_code == 200, resp.text
    assert final_week() == 9
    ws = client.get(f"/api/v1/courses/{course_id}/workspace", headers=headers).json()
    final_stage = next(s for s in ws["stages"] if s["title"] == "Final Exam")
    final_item = next(a for a in ws["assessments"] if a["title"] == "Final Exam")
    assert final_stage["resolved_week"] == final_item["resolved_week"] == 9


def test_up_next_term_start_comes_from_the_task_deadlines(app, client):
    headers = _auth(client, "ci-upnext@example.com")
    course_id = _course(client, headers)
    rm = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Sorting", "week": 2, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    with app.state.database.sessions() as db:
        user_id = db.get(Roadmap, db.get(RoadmapNode, node_id).roadmap_id).user_id
        db.add(
            Task(owner_id=user_id, assignee_id=user_id, title="Sorting", duration_minutes=60,
                 due_at=T + 2 * WEEK, roadmap_node_id=node_id, created_at=T)
        )
        db.commit()
        assert _schedule_term_start(db, user_id, [db.get(RoadmapNode, node_id)]) == T
        assert _schedule_term_start(db, user_id, []) is None
