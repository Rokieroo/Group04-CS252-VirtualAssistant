"""#230: a mid-term syllabus update keeps progress, replans the rest, and can be undone."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, text

from assistant.backend.catalog_models import NodeSourceStatus
from assistant.backend.models import ReviewLog, RoadmapNode, ScheduleEntry, Task

API = "/api/v1"
SYLLABUS = {
    "raw_text": "Week 1: Recursion\nWeek 2: Sorting algorithms\nWeek 3: Graph search\n"
    "Week 4: Hashing",
    "outcomes": [{"code": "CLO1", "description": "Design recursive algorithms"}],
    "assessments": [{"name": "Midterm exam", "weight": 40, "due_week": 3}],
}
# Recursion renamed, Graph search dropped, Dynamic programming added, the exam a week later.
UPDATED = {
    **SYLLABUS,
    "raw_text": "Week 1: Recursion and backtracking\nWeek 2: Sorting algorithms\n"
    "Week 4: Hashing\nWeek 5: Dynamic programming",
    "assessments": [{"name": "Midterm exam", "weight": 40, "due_week": 4}],
}


def scheduled_course(client, headers):
    course = client.post(
        f"{API}/courses", headers=headers, json={"title": "Algorithms", "language": "en"}
    ).json()["id"]
    days = [datetime(2030, 1, 7) + timedelta(days=d) for d in range(60)]
    windows = [
        {"starts_at": f"{d:%Y-%m-%d}T09:00:00+07:00", "ends_at": f"{d:%Y-%m-%d}T21:00:00+07:00"}
        for d in days
    ]
    assert client.put(f"{API}/availability", headers=headers, json={"windows": windows}).is_success
    assert client.post(f"{API}/courses/{course}/syllabus", headers=headers, json=SYLLABUS).is_success
    roadmap = client.post(f"{API}/courses/{course}/roadmap:generate", headers=headers, json={})
    assert roadmap.status_code == 201, roadmap.text
    roadmap = roadmap.json()
    scheduled = client.post(
        f"{API}/roadmaps/{roadmap['id']}:schedule", headers=headers, json={"max_daily_minutes": 120}
    )
    assert scheduled.status_code == 200, scheduled.text
    return course, roadmap


def review_every_topic(db, course, roadmap):
    """One quoted item per topic, reviewed once: a card and a log on the node."""
    owner = db.scalar(text("SELECT owner_id FROM courses WHERE id = :c"), {"c": course})
    topics = [node for node in roadmap["nodes"] if node["type"] == "topic"]
    for page, node in enumerate(topics, start=1):
        concept, source, item = str(uuid4()), str(uuid4()), str(uuid4())
        db.execute(
            text("INSERT INTO concepts (id, course_id, slug, title, source_pages) "
                 "VALUES (:id, :c, :id, :title, '[1]')"),
            {"id": concept, "c": course, "title": node["title"]},
        )
        db.execute(
            text("INSERT INTO sources (id, course_id, file_name, page, text) "
                 "VALUES (:id, :c, 'notes.pdf', :page, 'notes')"),
            {"id": source, "c": course, "page": page},
        )
        db.execute(
            text("INSERT INTO items (id, concept_id, source_id, type, prompt, answer, status) "
                 "VALUES (:id, :concept, :source, 'short', 'Why?', 'Because.', 'ready')"),
            {"id": item, "concept": concept, "source": source},
        )
        values = {"user": owner, "item": item, "node": node["id"]}
        db.execute(
            text("INSERT INTO review_cards (user_id, item_id, node_id, due_at, stability, "
                 "difficulty, state, step, last_review) VALUES (:user, :item, :node, "
                 "'2030-01-20 00:00:00', 9.5, 4.2, 2, 0, '2030-01-09 00:00:00')"),
            values,
        )
        db.execute(
            text("INSERT INTO review_logs (id, user_id, item_id, node_id, rating, reviewed_at, "
                 "elapsed_days, scheduled_days, stability, difficulty) VALUES (:id, :user, "
                 ":item, :node, 3, '2030-01-09 00:00:00', 0, 11, 9.5, 4.2)"),
            {**values, "id": str(uuid4())},
        )
    db.commit()


def review_logs(db):
    return sorted(
        (log.id, log.node_id, log.item_id, log.rating, log.stability, log.difficulty)
        for log in db.scalars(select(ReviewLog))
    )


def sessions(db, now, *, past):
    rows = db.scalars(select(ScheduleEntry).where(
        ScheduleEntry.starts_at < now if past else ScheduleEntry.starts_at >= now
    ))
    if past:
        return sorted((r.id, r.task_id, r.starts_at, r.ends_at, r.status) for r in rows)
    return sorted((r.task_id, r.starts_at, r.ends_at) for r in rows if r.status == "planned")


def tasks(db):
    return sorted((t.id, t.title, t.due_at, t.status) for t in db.scalars(select(Task)))


def mastery(client, headers, roadmap_id):
    graph = client.get(f"{API}/roadmaps/{roadmap_id}/graph", headers=headers).json()
    return {node["id"]: node["mastery"] for node in graph["nodes"]}


def test_update_keeps_progress_replans_the_rest_and_undoes(app, client, headers, clock):
    course, roadmap = scheduled_course(client, headers)
    roadmap_id = roadmap["id"]
    by_title = {node["title"]: node["id"] for node in roadmap["nodes"]}
    clock[0] += timedelta(days=3)
    now = clock[0]
    with app.state.database.sessions() as db:
        # The sessions already past were studied.
        for entry in db.scalars(select(ScheduleEntry).where(ScheduleEntry.starts_at < now)):
            entry.status = "done"
        db.commit()
        review_every_topic(db, course, roadmap)
        logs_before = review_logs(db)
        past_before = sessions(db, now, past=True)
        future_before = sessions(db, now, past=False)
        tasks_before = tasks(db)
    assert past_before, "the test needs sessions that already happened"
    mastery_before = mastery(client, headers, roadmap_id)
    assert all(mastery_before[by_title[t]] > 0 for t in ("Recursion", "Sorting algorithms"))
    roadmap_before = client.get(f"{API}/roadmaps/{roadmap_id}", headers=headers).json()
    edges_before = client.get(f"{API}/roadmaps/{roadmap_id}/edges", headers=headers).json()

    assert client.put(f"{API}/courses/{course}/syllabus", headers=headers, json=UPDATED).is_success
    proposal = client.get(f"{API}/roadmaps/{roadmap_id}/syllabus-changes", headers=headers)
    assert proposal.status_code == 200, proposal.text
    proposal = proposal.json()
    assert {(c["action"], c["node_id"], c["title"], c["week"]) for c in proposal["changes"]} == {
        ("update", by_title["Recursion"], "Recursion and backtracking", 1),
        ("drop", by_title["Graph search"], "Graph search", 3),
        ("add", None, "Dynamic programming", 5),
        ("update", by_title["Midterm exam"], "Midterm exam", 4),
    }
    assert "Dynamic programming" in proposal["schedule"]["added"]
    assert "Graph search" in proposal["schedule"]["dropped"]
    assert proposal["can_undo"] is False
    # The preview saved nothing.
    assert client.get(f"{API}/roadmaps/{roadmap_id}", headers=headers).json() == roadmap_before

    stale = client.post(f"{API}/roadmaps/{roadmap_id}/syllabus-changes:apply", headers=headers,
                        json={"accept": ["add:new:topic:9:Not proposed"]})
    assert stale.status_code == 409
    applied = client.post(f"{API}/roadmaps/{roadmap_id}/syllabus-changes:apply", headers=headers,
                          json={"accept": [c["key"] for c in proposal["changes"]]})
    assert applied.status_code == 200, applied.text
    nodes = {node["title"]: node for node in applied.json()["nodes"]}
    assert nodes["Recursion and backtracking"]["id"] == by_title["Recursion"]
    assert nodes["Midterm exam"]["week"] == 4
    assert "Graph search" not in nodes and "Dynamic programming" in nodes
    midterm_covers = set(nodes["Midterm exam"]["covers"])
    assert midterm_covers == {nodes[t]["id"] for t in
                              ("Recursion and backtracking", "Sorting algorithms", "Hashing")}

    with app.state.database.sessions() as db:
        # Every review log is kept as it was, the dropped topic's too: 100 %.
        assert review_logs(db) == logs_before
        assert db.get(RoadmapNode, by_title["Graph search"]) is None  # hidden from reads...
        assert db.scalar(text("SELECT archived_at FROM roadmap_nodes WHERE id = :id"),
                         {"id": by_title["Graph search"]})  # ...but not deleted
        assert sessions(db, now, past=True) == past_before
        planned = {task_id for task_id, *_ in sessions(db, now, past=False)}
        dropped_task = next(t for t in db.scalars(select(Task))
                            if t.roadmap_node_id == by_title["Graph search"])
        assert dropped_task.status == "cancelled" and dropped_task.id not in planned
        exam_task = next(t for t in db.scalars(select(Task))
                         if t.roadmap_node_id == by_title["Midterm exam"])
        exam_before = next(t for t in tasks_before if t[0] == exam_task.id)
        assert exam_task.due_at - exam_before[2] == timedelta(weeks=1)
    mastery_after = mastery(client, headers, roadmap_id)
    for title in ("Recursion", "Sorting algorithms", "Hashing"):
        assert mastery_after[by_title[title]] == mastery_before[by_title[title]]

    undone = client.post(f"{API}/roadmaps/{roadmap_id}/syllabus-changes:undo", headers=headers)
    assert undone.status_code == 200, undone.text
    assert undone.json() == roadmap_before
    assert client.get(f"{API}/roadmaps/{roadmap_id}/edges", headers=headers).json() == edges_before
    assert mastery(client, headers, roadmap_id) == mastery_before
    with app.state.database.sessions() as db:
        assert sessions(db, now, past=False) == future_before
        assert sessions(db, now, past=True) == past_before
        assert {t for t in tasks(db) if t[0] in {b[0] for b in tasks_before}} == set(tasks_before)
        assert review_logs(db) == logs_before
    again = client.post(f"{API}/roadmaps/{roadmap_id}/syllabus-changes:undo", headers=headers)
    assert again.status_code == 404


def test_undo_never_discards_a_later_plan(app, client, headers, clock):
    course, roadmap = scheduled_course(client, headers)
    base = f"{API}/roadmaps/{roadmap['id']}/syllabus-changes"
    client.put(f"{API}/courses/{course}/syllabus", headers=headers, json=UPDATED)
    keys = [c["key"] for c in client.get(base, headers=headers).json()["changes"]]
    assert client.post(f"{base}:apply", headers=headers, json={"accept": keys}).is_success
    assert client.get(base, headers=headers).json()["can_undo"] is True

    replanned = client.post(f"{API}/roadmaps/{roadmap['id']}:replan", headers=headers,
                            json={"commit": True, "max_daily_minutes": 60})
    assert replanned.status_code == 200, replanned.text
    with app.state.database.sessions() as db:
        later_plan = sessions(db, clock[0], past=False)
    assert client.get(base, headers=headers).json()["can_undo"] is False
    stale = client.post(f"{base}:undo", headers=headers)
    assert (stale.status_code, stale.json()["detail"]) == (409, "undo_stale")
    with app.state.database.sessions() as db:
        assert sessions(db, clock[0], past=False) == later_plan


def test_undo_keeps_a_task_finished_since(app, client, headers):
    course, roadmap = scheduled_course(client, headers)
    base = f"{API}/roadmaps/{roadmap['id']}/syllabus-changes"
    sorting = next(n["id"] for n in roadmap["nodes"] if n["title"] == "Sorting algorithms")
    client.put(f"{API}/courses/{course}/syllabus", headers=headers, json=UPDATED)
    keys = [c["key"] for c in client.get(base, headers=headers).json()["changes"]]
    assert client.post(f"{base}:apply", headers=headers, json={"accept": keys}).is_success
    with app.state.database.sessions() as db:
        db.scalar(select(Task).where(Task.roadmap_node_id == sorting)).status = "completed"
        db.commit()

    assert client.post(f"{base}:undo", headers=headers).status_code == 200
    with app.state.database.sessions() as db:
        assert db.scalar(select(Task.status).where(Task.roadmap_node_id == sorting)) == "completed"


def reselected(app, clock, action):
    """Nodes whose sources ``action`` selected again: their status row was rewritten.
    Sources are matched on a node's title and a milestone's covered topics (#92)."""

    def selected_at():
        with app.state.database.sessions() as db:
            return dict(db.execute(select(NodeSourceStatus.node_id, NodeSourceStatus.updated_at)).all())

    before = selected_at()
    clock[0] += timedelta(days=1)
    assert action().status_code == 200
    return {node for node, at in selected_at().items() if before.get(node) != at}


def test_nodes_matched_on_new_text_get_their_sources_selected_again(app, client, headers, clock):
    course, roadmap = scheduled_course(client, headers)
    base = f"{API}/roadmaps/{roadmap['id']}/syllabus-changes"
    by_title = {node["title"]: node["id"] for node in roadmap["nodes"]}
    client.put(f"{API}/courses/{course}/syllabus", headers=headers, json=UPDATED)
    keys = [c["key"] for c in client.get(base, headers=headers).json()["changes"]]

    applied = reselected(
        app, clock, lambda: client.post(f"{base}:apply", headers=headers, json={"accept": keys})
    )
    added = {n["id"] for n in client.get(f"{API}/roadmaps/{roadmap['id']}", headers=headers)
             .json()["nodes"] if n["title"] == "Dynamic programming"}
    # Renamed, added, and the exam whose covered topics changed; not untouched topics.
    assert applied == {by_title["Recursion"], by_title["Midterm exam"], *added}
    undone = reselected(app, clock, lambda: client.post(f"{base}:undo", headers=headers))
    assert undone == {by_title["Recursion"], by_title["Midterm exam"]}


def test_renaming_only_a_covered_topic_reselects_the_milestone_too(app, client, headers, clock):
    course, roadmap = scheduled_course(client, headers)
    base = f"{API}/roadmaps/{roadmap['id']}/syllabus-changes"
    by_title = {node["title"]: node["id"] for node in roadmap["nodes"]}
    client.put(f"{API}/courses/{course}/syllabus", headers=headers, json=UPDATED)
    rename = next(c["key"] for c in client.get(base, headers=headers).json()["changes"]
                  if c["node_id"] == by_title["Recursion"])

    # The exam's covered topic ids stay the same; one of their titles does not.
    expected = {by_title["Recursion"], by_title["Midterm exam"]}
    assert reselected(
        app, clock, lambda: client.post(f"{base}:apply", headers=headers, json={"accept": [rename]})
    ) == expected
    assert reselected(app, clock, lambda: client.post(f"{base}:undo", headers=headers)) == expected


def test_partial_accept_and_no_changes(client, headers):
    course, roadmap = scheduled_course(client, headers)
    roadmap_id = roadmap["id"]
    empty = client.get(f"{API}/roadmaps/{roadmap_id}/syllabus-changes", headers=headers).json()
    assert empty["changes"] == [] and empty["can_undo"] is False

    client.put(f"{API}/courses/{course}/syllabus", headers=headers, json=UPDATED)
    changes = client.get(f"{API}/roadmaps/{roadmap_id}/syllabus-changes", headers=headers).json()
    add = next(c for c in changes["changes"] if c["action"] == "add")
    applied = client.post(f"{API}/roadmaps/{roadmap_id}/syllabus-changes:apply", headers=headers,
                          json={"accept": [add["key"]]})
    titles = {node["title"] for node in applied.json()["nodes"]}
    assert {"Dynamic programming", "Recursion", "Graph search"} <= titles

    left = client.get(f"{API}/roadmaps/{roadmap_id}/syllabus-changes", headers=headers).json()
    assert len(left["changes"]) == len(changes["changes"]) - 1 and left["can_undo"] is True


def test_another_learner_cannot_see_or_change_the_roadmap(client, headers, headers_b):
    _, roadmap = scheduled_course(client, headers)
    base = f"{API}/roadmaps/{roadmap['id']}/syllabus-changes"
    assert client.get(base, headers=headers_b).status_code == 404
    assert client.post(f"{base}:apply", headers=headers_b, json={"accept": []}).status_code == 404
    assert client.post(f"{base}:undo", headers=headers_b).status_code == 404


def test_a_learners_own_topic_survives_syllabus_updates_and_their_undo(app, client, headers):
    course, roadmap = scheduled_course(client, headers)
    base = f"{API}/roadmaps/{roadmap['id']}/syllabus-changes"
    client.put(f"{API}/courses/{course}/syllabus", headers=headers, json=UPDATED)
    keys = [c["key"] for c in client.get(base, headers=headers).json()["changes"]]
    assert client.post(f"{base}:apply", headers=headers, json={"accept": keys}).is_success

    custom = client.post(f"{API}/roadmaps/{roadmap['id']}/custom-topics", headers=headers,
                         json={"title": "My own practice set", "week": 2})
    assert custom.status_code == 201, custom.text
    custom_id = custom.json()["node_id"]
    with app.state.database.sessions() as db:  # its sessions have started, the task is open
        owner = db.scalar(select(Task.owner_id).limit(1))
        db.add(Task(id=str(uuid4()), owner_id=owner, assignee_id=owner, title="My own practice set",
                    duration_minutes=30, due_at=datetime(2031, 1, 1, tzinfo=UTC), roadmap_node_id=custom_id))
        db.commit()
    # Not in the syllabus, yet never offered for removal: only syllabus nodes are reconciled.
    changes = client.get(base, headers=headers).json()["changes"]
    assert all(c["node_id"] != custom_id for c in changes)

    # Undoing the earlier update keeps the topic the learner added after it.
    assert client.post(f"{base}:undo", headers=headers).status_code == 200
    graph = client.get(f"{API}/roadmaps/{roadmap['id']}/graph", headers=headers).json()
    assert custom_id in {n["id"] for n in graph["nodes"]}
    assert any(e["child"] == custom_id or e["parent"] == custom_id for e in graph["edges"])
    with app.state.database.sessions() as db:  # and its task stays open
        assert db.scalar(select(Task.status).where(Task.roadmap_node_id == custom_id)) == "pending"
