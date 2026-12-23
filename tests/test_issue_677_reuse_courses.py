"""The Goal Wizard reuses the courses a learner already has (#677)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.onboarding import load_domain_framework
from app.onboarding.diagnostic import _DIAGNOSTIC_BANK_EN, COURSE_CODE_MAP
from assistant.backend.config import Settings
from assistant.backend.main import create_app
from assistant.backend.models import (
    Course,
    CourseInfo,
    CoursePrereq,
    Roadmap,
    RoadmapNode,
)

GOAL = "Learn algorithms, data structures, and backend"  # CS101 -> CS102 -> CS163
WEB_GOAL = "Learn databases and web development"  # the same three courses, then four more
_ANSWERS = {q.id: q.correct_index for qs in _DIAGNOSTIC_BANK_EN.values() for q in qs}


def _auth(client, email="goal677@example.com"):
    return {"Authorization": f"Bearer {register(client, email=email)['access_token']}"}


def _start(client, headers, goal=GOAL):
    resp = client.post(
        "/api/v1/onboarding/diagnostic:start",
        headers=headers,
        json={"track": "it_cs", "goal_text": goal, "self_level": "basic"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _submit(client, headers, started, *, right=False):
    answers = [
        {"question_id": q["id"], "selected_index": _ANSWERS[q["id"]], "unsure": False}
        for q in started["questions"]
        if right
    ]
    resp = client.post(
        f"/api/v1/onboarding/diagnostic/{started['diagnostic_id']}:submit",
        headers=headers,
        json={"answers": answers},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["program_map"]


def _wizard(client, headers, *, goal=GOAL, right=False):
    return _submit(client, headers, _start(client, headers, goal), right=right)


def _create(client, headers, title, code=None):
    resp = client.post("/api/v1/courses", headers=headers, json={"title": title, "code": code})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _courses(client, headers):
    return client.get("/api/v1/courses", headers=headers).json()


def _add_roadmap(app, course_id, statuses):
    """A roadmap of the learner's own, one stage per status."""
    with app.state.database.sessions() as db:
        course = db.get(Course, course_id)
        roadmap = Roadmap(course_id=course_id, user_id=course.owner_id, title="Mine")
        db.add(roadmap)
        db.flush()
        nodes = [
            RoadmapNode(
                roadmap_id=roadmap.id, type="topic", title=f"Own topic {w}", week=w, status=status
            )
            for w, status in enumerate(statuses, start=1)
        ]
        db.add_all(nodes)
        db.commit()
        return roadmap.id, [n.id for n in nodes]


def _entry(program_map, course_id):
    return next(c for c in program_map["courses"] if c["id"] == course_id)



def test_course_with_the_same_code_keeps_its_roadmap_and_progress(app, client):
    headers = _auth(client)
    mine = _create(client, headers, "My first programming class", "cs101")
    roadmap_id, nodes = _add_roadmap(app, mine, ["verified_passed", "available", "available"])

    # Every answer right: the entry test must not rewrite the learner's own stages either.
    program_map = _wizard(client, headers, right=True)

    assert [c["id"] for c in _courses(client, headers) if (c["code"] or "").upper() == "CS101"] == [mine]
    entry = _entry(program_map, mine)
    assert entry["roadmap_id"] == roadmap_id
    assert (entry["title"], entry["code"]) == ("My first programming class", "cs101")
    assert entry["origin"] == "syllabus_import"
    assert (entry["status"], entry["progress_pct"]) == ("in_progress", 33)
    # The wizard's plan for this course was not applied, so it promises no dates or hours.
    assert entry["estimated_hours"] is None
    assert entry["scheduled_start_date"] is None and entry["scheduled_end_date"] is None
    assert program_map["term_progress_pct"] == round(
        sum(c["progress_pct"] for c in program_map["courses"]) / len(program_map["courses"])
    )
    with app.state.database.sessions() as db:
        course = db.get(Course, mine)
        assert (course.title, course.code, course.origin) == (
            "My first programming class", "cs101", "syllabus_import",
        )
        assert db.scalars(select(Roadmap.id).where(Roadmap.course_id == mine)).all() == [roadmap_id]
        stored = db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap_id)).all()
        assert {n.id: (n.status, n.known) for n in stored} == {
            nodes[0]: ("verified_passed", None),
            nodes[1]: ("available", None),
            nodes[2]: ("available", None),
        }


def test_course_with_the_same_title_and_no_code_is_reused_and_gets_a_roadmap(app, client):
    headers = _auth(client)
    mine = _create(client, headers, "introduction to programming (nmlt)")

    program_map = _wizard(client, headers)

    assert not [c for c in _courses(client, headers) if c["code"] == "CS101"]
    entry = _entry(program_map, mine)
    assert (entry["title"], entry["code"]) == ("introduction to programming (nmlt)", "")
    assert program_map["up_next"]["course_id"] == mine
    assert program_map["up_next"]["course_title"] == "introduction to programming (nmlt)"
    with app.state.database.sessions() as db:
        assert db.get(Course, mine).code is None
        roadmap = db.scalar(select(Roadmap).where(Roadmap.course_id == mine))
        assert entry["roadmap_id"] == roadmap.id
        node_ids = db.scalars(
            select(RoadmapNode.id).where(RoadmapNode.roadmap_id == roadmap.id)
        ).all()
        assert program_map["up_next"]["node_id"] in node_ids


def test_imported_curriculum_keeps_its_course_info(app, client):
    headers = _auth(client)
    imported = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={"courses": [{"code": "CS163", "title": "Cấu trúc dữ liệu", "credits": 4, "semester": 3}]},
    )
    assert imported.status_code == 201, imported.text
    mine = imported.json()["courses"][0]["id"]

    entry = _entry(_wizard(client, headers), mine)

    assert entry["roadmap_id"] and entry["title"] == "Cấu trúc dữ liệu"
    with app.state.database.sessions() as db:
        info = db.get(CourseInfo, mine)
        assert (info.title, info.credits, info.semester) == ("Cấu trúc dữ liệu", 4, 3)


def test_same_title_with_another_code_stays_a_different_course(client):
    headers = _auth(client)
    other = _create(client, headers, "Introduction to Programming (NMLT)", "PHY900")

    program_map = _wizard(client, headers)

    assert other not in {c["id"] for c in program_map["courses"]}
    assert "CS101" in {c["code"] for c in _courses(client, headers)}


def test_another_learners_course_is_never_reused(client):
    theirs = _create(client, _auth(client, "other677@example.com"), "Intro", "CS101")
    program_map = _wizard(client, _auth(client))
    assert theirs not in {c["id"] for c in program_map["courses"]}


def test_a_visible_course_wins_over_a_hidden_copy_and_hidden_stays_hidden(app, client):
    headers = _auth(client)
    hidden = _create(client, headers, "Old copy", "CS101")
    visible = _create(client, headers, "Current copy", "CS101")
    only_hidden = _create(client, headers, "Put away", "CS163")
    for course_id in (hidden, only_hidden):
        resp = client.patch(f"/api/v1/courses/{course_id}", headers=headers, json={"hidden": True})
        assert resp.status_code == 200, resp.text

    ids = {c["id"] for c in _wizard(client, headers)["courses"]}

    assert visible in ids and only_hidden in ids and hidden not in ids
    with app.state.database.sessions() as db:
        assert db.get(Course, only_hidden).hidden is True


def test_up_next_continues_in_the_reused_roadmap(app, client):
    headers = _auth(client)
    done = _create(client, headers, "Intro", "CS101")
    _add_roadmap(app, done, ["verified_passed", "verified_passed"])
    started = _create(client, headers, "Techniques", "CS102")
    roadmap_id, nodes = _add_roadmap(app, started, ["verified_passed", "available"])

    # No answer: the entry test alone would send the learner back to CS101.
    program_map = _wizard(client, headers)

    entry = _entry(program_map, done)
    assert (entry["status"], entry["progress_pct"]) == ("verified_passed", 100)
    up_next = program_map["up_next"]
    assert (up_next["course_id"], up_next["roadmap_id"], up_next["node_id"]) == (
        started, roadmap_id, nodes[1],
    )
    assert (up_next["course_title"], up_next["title"], up_next["week"]) == (
        "Techniques", "Own topic 2", 2,
    )
    dsa = next(c for c in program_map["courses"] if c["code"] == "CS163")
    assert dsa["status"] == "locked"


def test_a_finished_reused_course_opens_the_new_course_after_it(app, client):
    headers = _auth(client)
    for title, code in (("Intro", "CS101"), ("Techniques", "CS102")):
        _add_roadmap(app, _create(client, headers, title, code), ["verified_passed"])

    program_map = _wizard(client, headers)

    dsa = next(c for c in program_map["courses"] if c["code"] == "CS163")
    assert dsa["status"] == "available"
    assert program_map["up_next"]["course_id"] == dsa["id"]


def test_prerequisite_links_point_to_the_reused_courses_without_copies_or_cycles(app, client):
    headers = _auth(client)
    intro = _create(client, headers, "Intro", "CS101")
    techniques = _create(client, headers, "Techniques", "CS102")
    dsa = _create(client, headers, "DSA", "CS163")
    bridge = _create(client, headers, "Bridge outside the goal", "BR1")
    pairs = {
        (e["from"], e["to"]) for e in load_domain_framework("it_cs")["edges"]
    }
    assert ("nmlt", "ktlt") in pairs and ("ktlt", "dsa") in pairs
    with app.state.database.sessions() as db:
        db.add_all(
            [
                CoursePrereq(
                    parent_course_id=intro, child_course_id=techniques, origin="user", reason="mine"
                ),
                # dsa -> bridge -> techniques: the wizard's techniques -> dsa would close a loop.
                CoursePrereq(parent_course_id=dsa, child_course_id=bridge, origin="user"),
                CoursePrereq(parent_course_id=bridge, child_course_id=techniques, origin="user"),
            ]
        )
        db.commit()

    program_map = _wizard(client, headers, goal=WEB_GOAL)

    returned = [(e["parent_course_id"], e["child_course_id"]) for e in program_map["edges"]]
    assert returned.count((intro, techniques)) == 1
    assert (techniques, dsa) not in returned
    course_ids = {c["id"] for c in program_map["courses"]}
    assert {intro, techniques, dsa} <= course_ids
    with app.state.database.sessions() as db:
        rows = db.scalars(select(CoursePrereq)).all()
        stored = {(r.parent_course_id, r.child_course_id): r for r in rows}
        assert (stored[intro, techniques].origin, stored[intro, techniques].reason) == ("user", "mine")
        assert (techniques, dsa) not in stored
        assert set(returned) == {p for p in stored if set(p) <= course_ids}
        database = next(c["id"] for c in program_map["courses"] if c["code"] == "CS201")
        assert (dsa, database) in stored  # from a reused course to a new one


def test_finishing_the_wizard_twice_adds_nothing(app, client):
    headers = _auth(client)
    first = _wizard(client, headers, right=True)

    def rows():
        with app.state.database.sessions() as db:
            return [
                sorted(db.scalars(select(model.id)).all())
                for model in (Course, Roadmap, RoadmapNode, CoursePrereq)
            ]

    before = rows()
    started = _start(client, headers)
    second = _submit(client, headers, started)

    assert rows() == before
    assert {c["id"]: c["roadmap_id"] for c in second["courses"]} == {
        c["id"]: c["roadmap_id"] for c in first["courses"]
    }
    # The first test's verified topics stay, although the second test proved nothing.
    assert [c["progress_pct"] for c in second["courses"]] == [
        c["progress_pct"] for c in first["courses"]
    ]
    assert _submit(client, headers, started) == second  # the same diagnostic again
    assert rows() == before


def test_two_diagnostics_submitted_together_share_one_set_of_courses(tmp_path):
    app = create_app(Settings(database_url=f"sqlite:///{(tmp_path / 'race.db').as_posix()}"))
    with TestClient(app) as client:
        headers = _auth(client)
        sessions = [_start(client, headers), _start(client, headers)]
        with ThreadPoolExecutor(2) as pool:
            maps = list(pool.map(lambda s: _submit(client, headers, s), sessions))
        assert {c["id"] for c in maps[0]["courses"]} == {c["id"] for c in maps[1]["courses"]}
        assert len(_courses(client, headers)) == len(maps[0]["courses"])
    app.state.database.engine.dispose()


def test_submit_locks_the_learner_before_reading_their_courses(app, client):
    """PostgreSQL has no database-wide write lock: only this order stops two submits."""
    headers = _auth(client)
    started = _start(client, headers)
    statements = []

    def record(_conn, _cursor, statement, *_):
        statements.append(" ".join(statement.split()))

    engine = app.state.database.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        _submit(client, headers, started)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    lock = next(i for i, s in enumerate(statements) if s.startswith("UPDATE users SET id="))
    read = next(i for i, s in enumerate(statements) if "FROM courses" in s)
    assert lock < read


@pytest.mark.parametrize("track", ["it_cs", "k12_vn"])
def test_framework_courses_never_share_a_code_or_title(track):
    """Two entries of one framework can then never match the same course."""
    nodes = load_domain_framework(track)["nodes"]
    codes = [str(n.get("code") or COURSE_CODE_MAP.get(n["id"], n["id"])).casefold() for n in nodes]
    assert len(set(codes)) == len(nodes)
    for key in ("name", "name_en"):
        titles = [str(n[key]).casefold() for n in nodes if n.get(key)]
        assert len(set(titles)) == len(titles)
