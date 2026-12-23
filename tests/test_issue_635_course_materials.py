"""#635: one request tells "My materials" everything about a course's files."""

from datetime import timedelta

from conftest import make_pdf, register
from sqlalchemy import event, select
from test_issue_626_reupload import API, EXAM, document, get, quotes, remove, upload
from test_user_materials import run_jobs

from assistant.backend.models import Roadmap, RoadmapNode, Source


def link(client, headers, node, page_id):
    response = client.post(
        f"{API}/roadmap-nodes/{node}/materials", headers=headers, json={"source_id": page_id}
    )
    assert response.status_code == 201, response.text


def test_each_file_comes_with_its_stages_and_exercises(app, client, headers, milestone_roadmap):
    course = milestone_roadmap["course_id"]
    ladder, use_case = (node["id"] for node in milestone_roadmap["nodes"][:2])
    upload(client, headers, course, document("Week 1: Intro"), name="outline.docx", kind="syllabus")
    upload(client, headers, course, document(*EXAM), material_kind="past_exam")
    upload(client, headers, course, make_pdf("", "Use case diagrams"), name="notes.pdf")
    run_jobs(app)
    with app.state.database.sessions() as db:
        ids = {(s.file_name, s.page): s.id for s in db.scalars(select(Source))}
    for node, page in ((use_case, 3), (ladder, 2), (ladder, 1)):
        link(client, headers, node, ids["exam.docx", page])
    remove(client, headers, ladder, quotes(client, headers, ladder)["Câu 2."])

    found = get(client, headers, f"/courses/{course}/materials")

    assert (found["course_id"], found["reserved_names"]) == (course, ["outline.docx"])
    exam, notes = found["files"]
    assert exam == {
        "source_id": ids["exam.docx", 1],
        "file_name": "exam.docx",
        "material_kind": "past_exam",
        "created_at": "2030-01-07T00:00:00Z",
        "pages": 3,
        "unreadable_pages": [],
        "exercise_count": 2,  # without the removed quote
        "stages": [
            {"node_id": ladder, "title": "Solution ladder", "week": 1, "status": "attached",
             "pages": [1, 2]},
            {"node_id": use_case, "title": "Use case", "week": 2, "status": "attached",
             "pages": [3]},
        ],
    }
    assert (notes["file_name"], notes["pages"], notes["unreadable_pages"]) == ("notes.pdf", 2, [1])
    # Same links as each stage lists on its own.
    for node in (ladder, use_case):
        asked = {
            (group["file_name"], group["status"], page["page"])
            for group in get(client, headers, f"/roadmap-nodes/{node}/materials")["files"]
            for page in group["pages"]
        }
        listed = {
            (file["file_name"], stage["status"], page)
            for file in found["files"]
            for stage in file["stages"]
            if stage["node_id"] == node
            for page in stage["pages"]
        }
        assert listed == asked


def test_more_topics_do_not_mean_more_queries(app, client, headers, milestone_roadmap):
    course = milestone_roadmap["course_id"]
    upload(client, headers, course, document(*EXAM))
    with app.state.database.sessions() as db:
        engine = db.get_bind()
        first = db.scalar(select(Source.id).order_by(Source.page))
    statements = []

    def ask():
        statements.clear()
        event.listen(engine, "before_cursor_execute", track)
        try:
            return get(client, headers, f"/courses/{course}/materials")
        finally:
            event.remove(engine, "before_cursor_execute", track)

    def track(conn, cursor, statement, *_):
        statements.append(statement)

    ask()
    few = len(statements)
    with app.state.database.sessions() as db:
        nodes = [
            RoadmapNode(roadmap_id=milestone_roadmap["id"], title=f"Topic {n:02}", type="topic", week=4)
            for n in range(40)
        ]
        db.add_all(nodes)
        db.commit()
        added = [node.id for node in nodes]
    for node in added:
        link(client, headers, node, first)

    [exam] = ask()["files"]

    assert len(statements) == few
    assert sum(stage["title"].startswith("Topic") for stage in exam["stages"]) == 40


def test_only_the_newest_roadmaps_stages_are_listed(app, client, headers, milestone_roadmap):
    course = milestone_roadmap["course_id"]
    upload(client, headers, course, document(*EXAM))
    again = client.post(
        f"{API}/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Rebuilt", "week": 1}]},
    )
    assert again.status_code == 201, again.text
    with app.state.database.sessions() as db:
        page = db.scalar(select(Source.id).order_by(Source.page))
        db.get(Roadmap, again.json()["id"]).created_at += timedelta(days=1)
        db.commit()
    for roadmap in (milestone_roadmap, again.json()):
        link(client, headers, roadmap["nodes"][0]["id"], page)

    [exam] = get(client, headers, f"/courses/{course}/materials")["files"]

    assert [stage["title"] for stage in exam["stages"]] == ["Rebuilt"]


def test_files_are_listed_before_the_course_has_a_roadmap(client, headers):
    course = client.post(f"{API}/courses", headers=headers, json={"title": "New"}).json()["id"]
    path = f"/courses/{course}/materials"
    assert get(client, headers, path) == {"course_id": course, "files": [], "reserved_names": []}
    upload(client, headers, course, document(*EXAM))
    [exam] = get(client, headers, path)["files"]
    assert (exam["exercise_count"], exam["stages"]) == (3, [])


def test_another_learners_course_is_not_found(client, headers, milestone_roadmap):
    path = f"{API}/courses/{milestone_roadmap['course_id']}/materials"
    other = register(client, "Han", "han@example.com")["access_token"]
    assert client.get(path, headers={"Authorization": f"Bearer {other}"}).status_code == 404
    assert client.get(f"{API}/courses/unknown/materials", headers=headers).status_code == 404
    assert client.get(path).status_code == 401
