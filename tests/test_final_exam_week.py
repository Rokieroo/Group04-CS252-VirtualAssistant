"""Regression tests for #320: Final Exam without due_week must never fall back to Week 1."""

from datetime import UTC, datetime, timedelta

from app.roadmap import (
    build_roadmap,
    layers,
    resolve_week,
    review_weeks,
    task_due_at,
    task_release_at,
)
from app.roadmap.nodes import WEEK


def _auth(client, email: str = "final-exam@example.com") -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Student",
            "email": email,
            "password": "correct-horse-123",
            "birth_year": 2004,
        },
    )
    assert res.status_code == 201, res.text
    return {"Authorization": "Bearer " + res.json()["access_token"]}


def test_resolve_week_and_task_dates_never_default_to_week_1():
    now = datetime(2030, 1, 7, 8, 0, tzinfo=UTC)

    assert resolve_week(8, topic_weeks=[1, 2, 12]) == 8
    assert (
        resolve_week(
            None,
            due_date="2026-12-18",
            term_start="2026-09-07",
            topic_weeks=[1, 12],
        )
        == 15
    )
    assert resolve_week(None, topic_weeks=[1, 5, 12]) == 13
    assert resolve_week(None, topic_weeks=[]) is None
    assert resolve_week(None, is_milestone=False, topic_weeks=[1, 5]) is None

    assert task_due_at(None, None, now) is None
    assert task_due_at(None, None, now, resolved_week=13) == now + WEEK * 13
    assert task_release_at(None, now + WEEK * 13) is None
    assert task_release_at(None, now + WEEK * 13, resolved_week=13) == now + WEEK * 12

    assert review_weeks([{"title": "Final", "week": None}]) == set()
    assert review_weeks([{"title": "Final", "week": None, "resolved_week": 13}]) == {12}


def test_builder_and_layers_place_unweeked_final_exam_last():
    now = datetime(2030, 1, 7, 8, 0, tzinfo=UTC)
    topics = [
        {"title": f"Topic {w}", "week": w}
        for w in range(1, 5)
    ]
    roadmap = build_roadmap(
        topics,
        milestones=[
            {"title": "Final Exam", "week": None},
            {"title": "Midterm Exam", "week": 2},
        ],
        now=now,
    )
    assert [m.title for m in roadmap.milestones] == ["Midterm Exam", "Final Exam"]
    midterm, final = roadmap.milestones
    assert midterm.due_at == now + WEEK * 2
    assert final.due_at == now + WEEK * 5
    assert set(midterm.covers or []) == {"topic-1", "topic-2"}
    assert set(final.covers or []) == {"topic-3", "topic-4"}

    undated = build_roadmap(
        [{"title": "Intro Topic"}, {"title": "Core Topic"}],
        milestones=[{"title": "Final Exam"}],
        now=now,
    )
    assert undated.milestones[0].due_at is None

    layer_map = layers(
        [
            {"id": "t1", "type": "topic", "week": 1},
            {"id": "t3", "type": "topic", "week": 3},
            {"id": "final", "type": "milestone", "week": None},
        ],
        [],
    )
    assert layer_map["final"] == 4


def test_syllabus_roadmap_graph_and_schedule_keep_unweeked_final_last(client, clock):
    headers = _auth(client)
    now = clock[0]
    course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures", "language": "en"},
    ).json()["id"]

    syl = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": (
                "Week 1: Arrays and Complexity\n"
                "Week 2: Linked Lists\n"
                "Week 3: Trees\n"
                "Week 4: Graphs\n"
            ),
            "learning_outcomes": ["Analyze asymptotic complexity", "Implement graphs"],
            "assessments": [
                {"name": "Final Exam", "weight": 60, "due_week": None},
                {"name": "Midterm Exam", "weight": 40, "due_week": 2},
            ],
        },
    )
    assert syl.status_code == 201, syl.text
    assessments = syl.json()["assessments"]
    assert [a["name"] for a in assessments] == ["Midterm Exam", "Final Exam"]
    assert assessments[0]["resolved_week"] == 2
    assert assessments[1]["due_week"] is None
    assert assessments[1]["resolved_week"] == 5

    gen = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers)
    assert gen.status_code == 201, gen.text
    roadmap = gen.json()
    nodes = roadmap["nodes"]
    assert nodes[-1]["title"] == "Final Exam"
    assert nodes[-1]["week"] is None
    assert nodes[-1]["resolved_week"] == 5

    listed = client.get(f"/api/v1/courses/{course_id}/roadmaps", headers=headers).json()
    assert listed[0]["nodes"][-1]["title"] == "Final Exam"
    assert listed[0]["nodes"][-1]["resolved_week"] == 5

    graph = client.get(f"/api/v1/roadmaps/{roadmap['id']}/graph", headers=headers).json()
    assert graph["nodes"][-1]["title"] == "Final Exam"
    assert graph["nodes"][-1]["resolved_week"] == 5
    assert graph["nodes"][-1]["layer"] == 5

    avail_res = client.put(
        "/api/v1/availability",
        headers=headers,
        json={
            "windows": [
                {
                    "starts_at": (now + timedelta(hours=10)).isoformat(),
                    "ends_at": (now + timedelta(hours=12)).isoformat(),
                },
                {
                    "starts_at": (now + timedelta(days=1, hours=10)).isoformat(),
                    "ends_at": (now + timedelta(days=1, hours=12)).isoformat(),
                },
            ]
        },
    )
    assert avail_res.status_code == 200

    sched = client.post(
        f"/api/v1/roadmaps/{roadmap['id']}:schedule",
        headers=headers,
        json={"max_daily_minutes": 120, "starts_at": now.isoformat()},
    )
    assert sched.status_code == 200, sched.text
    tasks_by_title = {t["title"]: t for t in sched.json()["tasks"]}
    final_due = datetime.fromisoformat(tasks_by_title["Final Exam"]["due_at"])
    w1_due = datetime.fromisoformat(tasks_by_title["Arrays and Complexity"]["due_at"])
    w4_due = datetime.fromisoformat(tasks_by_title["Graphs"]["due_at"])
    assert final_due > w4_due > w1_due

    today_data = client.get("/api/v1/today", headers=headers).json()
    assert all(
        "Final Exam" not in item["reason"]
        for item in today_data["items"]
        if "in " in item["reason"] and "day" in item["reason"]
    )


def test_due_date_only_milestone_and_undated_syllabus(client, clock):
    headers = _auth(client, "dated@example.com")
    now = clock[0]
    c1 = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Algorithms"}
    ).json()["id"]

    # Manual nodes with Final placed first and only carrying due_at (5 weeks from start)
    gen = client.post(
        f"/api/v1/courses/{c1}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {
                    "title": "Final Exam",
                    "type": "milestone",
                    "due_at": (now + timedelta(days=35)).isoformat(),
                },
                {"title": "Sorting", "week": 1},
                {"title": "Dynamic Programming", "week": 4},
            ]
        },
    )
    assert gen.status_code == 201, gen.text
    rm = gen.json()
    assert [n["title"] for n in rm["nodes"]] == [
        "Sorting",
        "Dynamic Programming",
        "Final Exam",
    ]
    assert rm["nodes"][-1]["resolved_week"] == 6

    graph = client.get(f"/api/v1/roadmaps/{rm['id']}/graph", headers=headers).json()
    assert graph["nodes"][-1]["title"] == "Final Exam"
    assert graph["nodes"][-1]["resolved_week"] == 6
    assert graph["nodes"][-1]["layer"] >= 6

    # Completely undated syllabus: resolved_week must stay null, never default to 1
    c2 = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Seminar"}
    ).json()["id"]
    syl = client.post(
        f"/api/v1/courses/{c2}/syllabus",
        headers=headers,
        json={
            "raw_text": "Course overview without weekly dates.",
            "learning_outcomes": ["Present survey paper"],
            "assessments": [{"name": "Final Presentation", "weight": 100, "due_week": None}],
        },
    )
    assert syl.status_code == 201, syl.text
    assert syl.json()["assessments"][0]["resolved_week"] is None

    rm2 = client.post(f"/api/v1/courses/{c2}/roadmap:generate", headers=headers).json()
    assert [n["title"] for n in rm2["nodes"]] == [
        "Present survey paper",
        "Final Presentation",
    ]
    assert all(n["resolved_week"] is None for n in rm2["nodes"])


def test_midterm_update_reschedules_unweeked_final_past_new_topics(client, clock):
    headers = _auth(client, "midterm-update@example.com")
    now = clock[0]
    course_id = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Algorithms"}
    ).json()["id"]

    client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": "Week 1: Arrays\nWeek 2: Trees\n",
            "assessments": [{"name": "Final Exam", "weight": 70, "due_week": None}],
        },
    )
    rm = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers).json()
    client.put(
        "/api/v1/availability",
        headers=headers,
        json={
            "windows": [
                {
                    "starts_at": (now + timedelta(days=d, hours=10)).isoformat(),
                    "ends_at": (now + timedelta(days=d, hours=12)).isoformat(),
                }
                for d in range(10)
            ]
        },
    )
    sched = client.post(
        f"/api/v1/roadmaps/{rm['id']}:schedule",
        headers=headers,
        json={"max_daily_minutes": 120, "starts_at": now.isoformat()},
    )
    assert sched.status_code == 200

    # Update syllabus to extend topics to Week 6 while Final still has due_week=None
    put = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": "Week 1: Arrays\nWeek 2: Trees\nWeek 6: Network Flow\n",
            "assessments": [{"name": "Final Exam", "weight": 70, "due_week": None}],
        },
    )
    assert put.status_code == 200
    changes = client.get(
        f"/api/v1/roadmaps/{rm['id']}/syllabus-changes", headers=headers
    ).json()["changes"]
    applied = client.post(
        f"/api/v1/roadmaps/{rm['id']}/syllabus-changes:apply",
        headers=headers,
        json={"accept": [c["key"] for c in changes]},
    )
    assert applied.status_code == 200, applied.text
    nodes = applied.json()["nodes"]
    assert nodes[-1]["title"] == "Final Exam"
    assert nodes[-1]["resolved_week"] == 7

    tasks_after = {
        t["title"]: datetime.fromisoformat(t["due_at"])
        for t in client.get("/api/v1/tasks", headers=headers).json()
    }
    assert tasks_after["Final Exam"] >= now + WEEK * 7


def test_review_time_and_prerequisite_layers_follow_the_resolved_final():
    now = datetime(2030, 1, 7, 8, 0, tzinfo=UTC)
    topics = [{"title": f"Topic {w}", "week": w} for w in range(1, 5)]

    def minutes(final_week):
        built = build_roadmap(
            topics, milestones=[{"title": "Final Exam", "week": final_week}], now=now,
            weekly_budget=120,
        )
        return {node.id: node.duration_minutes for node in built.topics}

    # An unweeked Final resolves to week 5, so week 4 earns the same review time.
    assert minutes(None) == minutes(5)

    layer_map = layers(
        [
            {"id": "t3", "type": "topic", "week": 3},
            {"id": "a", "type": "milestone", "week": None},
            {"id": "b", "type": "milestone", "week": None},
        ],
        [("a", "b")],
    )
    assert layer_map["a"] == 4
    assert layer_map["b"] > layer_map["a"]


def test_undated_final_sorts_after_undated_topics():
    from assistant.backend.models import RoadmapNode
    from assistant.backend.roadmap_repository import node_resolved_weeks, ordered_nodes

    nodes = [
        RoadmapNode(id="final", type="milestone", title="Final", week=None, due_at=None),
        RoadmapNode(id="b", type="topic", title="Topic B", week=None, due_at=None),
        RoadmapNode(id="a", type="topic", title="Topic A", week=1, due_at=None),
    ]
    assert [n.id for n in ordered_nodes(nodes, node_resolved_weeks(nodes))] == ["a", "b", "final"]


def test_term_start_subtracts_each_task_s_own_week():
    from assistant.backend.models import RoadmapNode, Task
    from assistant.backend.syllabus_repository import _term_start

    term = datetime(2030, 1, 7, 8, 0, tzinfo=UTC)
    nodes = [
        RoadmapNode(id="t", type="topic", title="Topic", week=None, due_at=None),
        RoadmapNode(id="m1", type="milestone", title="Quiz", week=None, due_at=None),
        RoadmapNode(id="m2", type="milestone", title="Final", week=None, due_at=None),
    ]
    # As scheduling sets them: an undated topic in week 1, undated milestones in week 2.
    tasks = {"t": Task(due_at=term + WEEK), "m1": Task(due_at=term + WEEK * 2),
             "m2": Task(due_at=term + WEEK * 2)}
    assert _term_start(nodes, tasks) == term


def test_accepting_a_change_keeps_a_final_deadline_the_learner_set(client, clock):
    headers = _auth(client, "learner-deadline@example.com")
    now = clock[0]
    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Algorithms"}).json()["id"]
    syllabus = {"raw_text": "Week 1: Arrays\nWeek 2: Trees\n",
                "assessments": [{"name": "Final Exam", "weight": 70, "due_week": None}]}
    client.post(f"/api/v1/courses/{course_id}/syllabus", headers=headers, json=syllabus)
    rm = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers).json()
    client.put("/api/v1/availability", headers=headers, json={"windows": [
        {"starts_at": (now + timedelta(days=d, hours=10)).isoformat(),
         "ends_at": (now + timedelta(days=d, hours=12)).isoformat()} for d in range(10)]})
    assert client.post(f"/api/v1/roadmaps/{rm['id']}:schedule", headers=headers,
                       json={"max_daily_minutes": 120, "starts_at": now.isoformat()}).status_code == 200
    final = next(t for t in client.get("/api/v1/tasks", headers=headers).json() if t["title"] == "Final Exam")
    moved = now + WEEK * 10
    assert client.patch(f"/api/v1/tasks/{final['id']}", headers=headers,
                        json={"due_at": moved.isoformat()}).status_code == 200

    syllabus["raw_text"] = "Week 1: Arrays and Lists\nWeek 2: Trees\n"
    assert client.put(f"/api/v1/courses/{course_id}/syllabus", headers=headers, json=syllabus).status_code == 200
    changes = client.get(f"/api/v1/roadmaps/{rm['id']}/syllabus-changes", headers=headers).json()["changes"]
    assert changes
    applied = client.post(f"/api/v1/roadmaps/{rm['id']}/syllabus-changes:apply", headers=headers,
                          json={"accept": [c["key"] for c in changes]})
    assert applied.status_code == 200, applied.text
    after = next(t for t in client.get("/api/v1/tasks", headers=headers).json() if t["title"] == "Final Exam")
    assert datetime.fromisoformat(after["due_at"]) == moved


def test_unedited_undated_tasks_outvote_one_moved_deadline():
    from assistant.backend.models import RoadmapNode, Task
    from assistant.backend.syllabus_repository import _term_start

    term = datetime(2030, 1, 7, 8, 0, tzinfo=UTC)
    nodes = [
        RoadmapNode(id="w1", type="topic", title="Moved", week=1, due_at=None),
        RoadmapNode(id="u1", type="topic", title="Undated A", week=None, due_at=None),
        RoadmapNode(id="u2", type="topic", title="Undated B", week=None, due_at=None),
    ]
    tasks = {"w1": Task(due_at=term + WEEK * 10), "u1": Task(due_at=term + WEEK),
             "u2": Task(due_at=term + WEEK)}
    assert _term_start(nodes, tasks) == term


def test_invalid_topic_weeks_do_not_place_the_final_in_week_zero():
    from assistant.backend.models import RoadmapNode
    from assistant.backend.roadmap_repository import fallback_task_week

    final = RoadmapNode(id="f", type="milestone", title="Final", week=None, due_at=None)
    assert fallback_task_week(final, [-1]) == 2
    assert fallback_task_week(final, [-1, 4]) == 5


def test_an_undated_syllabus_does_not_borrow_weeks_from_an_older_roadmap(client):
    headers = _auth(client, "undated-syllabus@example.com")
    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Algorithms"}).json()["id"]
    final = [{"name": "Final Exam", "weight": 100, "due_week": None}]
    client.post(f"/api/v1/courses/{course_id}/syllabus", headers=headers,
                json={"raw_text": "Week 1: Arrays\nWeek 4: Graphs\n", "assessments": final})
    assert client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers).status_code == 201
    put = client.put(f"/api/v1/courses/{course_id}/syllabus", headers=headers,
                     json={"raw_text": "Arrays and graphs, in no set order.", "assessments": final})
    assert put.status_code == 200, put.text
    assessments = client.get(f"/api/v1/courses/{course_id}/syllabus", headers=headers).json()["assessments"]
    assert [a["resolved_week"] for a in assessments] == [None]


def test_archived_nodes_do_not_vote_on_the_term_start():
    from assistant.backend.models import RoadmapNode, Task
    from assistant.backend.syllabus_repository import _term_start

    term = datetime(2030, 1, 7, 8, 0, tzinfo=UTC)
    gone = datetime(2030, 1, 1, tzinfo=UTC)
    nodes = [RoadmapNode(id="a", type="topic", title="Live", week=1, due_at=None)] + [
        RoadmapNode(id=f"x{i}", type="topic", title=f"Archived {i}", week=1, due_at=None, archived_at=gone)
        for i in range(2)
    ]
    tasks = {"a": Task(due_at=term + WEEK), "x0": Task(due_at=term + WEEK * 9),
             "x1": Task(due_at=term + WEEK * 9)}
    assert _term_start(nodes, tasks) == term
    # With no live node left (restoring the last archived topic), archived votes still count,
    # but only weeked ones: three undated milestones must not outvote the topics.
    finals = [
        RoadmapNode(id=f"f{i}", type="milestone", title=f"Final {i}", week=None, due_at=None,
                    archived_at=gone)
        for i in range(3)
    ]
    tasks |= {f"f{i}": Task(due_at=term + WEEK * 12) for i in range(3)}
    assert _term_start(nodes[1:] + finals, tasks) == term + WEEK * 8


def test_pre_term_due_date_returns_none_without_falling_back_to_topic_weeks():
    assert (
        resolve_week(
            None,
            due_date="2026-09-01",
            term_start="2026-09-07",
            topic_weeks=[1, 5, 12],
            is_milestone=True,
        )
        is None
    )
    assert (
        resolve_week(
            None,
            due_date="2026-09-07",
            term_start="2026-09-07",
            topic_weeks=[1, 5, 12],
            is_milestone=True,
        )
        == 1
    )


def test_build_roadmap_preserves_dated_milestone_order_when_due_before_now():
    now = datetime(2030, 1, 7, 8, 0, tzinfo=UTC)
    topics = [
        {"title": "Intro", "week": 1},
        {"title": "Trees", "week": 5},
        {"title": "Graphs", "week": 12},
    ]
    milestones = [
        {"title": "Diagnostic Check", "due_at": now - timedelta(days=1)},
        {"title": "Midterm", "due_at": now + timedelta(days=42)},
    ]
    rm = build_roadmap(topics, milestones=milestones, now=now)
    assert [m.title for m in rm.milestones] == ["Diagnostic Check", "Midterm"]
    by_title = {m.title: m for m in rm.milestones}
    assert by_title["Diagnostic Check"].covers == []
    assert by_title["Midterm"].covers == ["intro", "trees"]

    # Explicit term_start places the earlier dated milestone accurately into Week 1.
    rm_term = build_roadmap(
        topics,
        milestones=milestones,
        now=now,
        term_start=now - timedelta(days=2),
    )
    by_term = {m.title: m for m in rm_term.milestones}
    assert by_term["Diagnostic Check"].covers == ["intro"]
    assert by_term["Midterm"].covers == ["trees"]


