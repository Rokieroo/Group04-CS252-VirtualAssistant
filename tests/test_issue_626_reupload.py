"""#626: uploading a file again keeps the learner's work on what it still prints."""

from io import BytesIO

import docx
import pytest
from conftest import make_pdf, register
from sqlalchemy import event, func, select
from sqlalchemy.dialects import postgresql

from app.catalog import exercises
from app.catalog.requote import match_pages, match_quotes
from assistant.backend import source_repository
from assistant.backend.catalog_models import (
    Concept,
    Exercise,
    ExerciseAttempt,
    Item,
    NodeMaterial,
)
from assistant.backend.jobs import run_once
from assistant.backend.models import Job, PersonalSource, ReviewCard, Source

API = "/api/v1"


def question(n, right="B"):
    options = "\n".join(f"{letter}. {n * i}" for i, letter in enumerate("ABCD", start=1))
    return f"Câu {n}. Tính {n} + {n}?\n{options}\nĐáp án: {right}"


def document(*pages) -> bytes:
    """A Word file with one page per text."""
    word = docx.Document()
    for index, page in enumerate(pages):
        if index:
            word.add_page_break()
        for line in page.splitlines():
            word.add_paragraph(line)
    buffer = BytesIO()
    word.save(buffer)
    return buffer.getvalue()


EXAM = ["ĐỀ KIỂM TRA\n" + question(1), question(2), question(3)]


@pytest.fixture
def stage(client, headers, milestone_roadmap):
    """(course ID, ID of the roadmap's first topic)."""
    return milestone_roadmap["course_id"], milestone_roadmap["nodes"][0]["id"]


def upload(client, headers, course, data, name="exam.docx", **form):
    return client.post(
        f"{API}/courses/{course}/sources",
        headers=headers,
        files={"file": (name, data, "application/octet-stream")},
        data=form,
    )


def attach(client, headers, course, node, name="exam.docx"):
    sources = client.get(f"{API}/courses/{course}/sources", headers=headers).json()
    for page in sources:
        if page["file_name"] == name:
            response = client.post(
                f"{API}/roadmap-nodes/{node}/materials", headers=headers,
                json={"source_id": page["id"]},
            )
            assert response.status_code == 201, response.text


def get(client, headers, path, **params):
    response = client.get(API + path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def quotes(client, headers, node):
    """Location -> the exercise as the learner reviews it."""
    found = get(client, headers, f"/roadmap-nodes/{node}/exercises:review")["exercises"]
    assert len({e["location"] for e in found}) == len(found), "a question is listed twice"
    return {e["location"]: e for e in found}


def practised(client, headers, node):
    found = get(client, headers, f"/roadmap-nodes/{node}/exercises", limit=50)
    assert found["total"] == found["count"] == len(found["exercises"])
    return {e["location"] for e in found["exercises"]}


def answer(client, headers, node, exercise, response="B"):
    marked = client.post(
        f"{API}/roadmap-nodes/{node}/exercises/{exercise['id']}/attempts",
        headers=headers, json={"response": response},
    )
    assert marked.status_code == 201, marked.text
    return marked.json()


def remove(client, headers, node, exercise):
    response = client.put(
        f"{API}/roadmap-nodes/{node}/exercises/{exercise['id']}/review",
        headers=headers, json={"removed": True},
    )
    assert response.status_code == 200, response.text


def everything(app, client, headers, course, node):
    """What the learner has done with the course's files, as the app shows it."""
    with app.state.database.sessions() as db:
        rows = [
            (s.id, s.file_name, s.page, s.text, s.created_at)
            for s in db.scalars(select(Source).where(Source.course_id == course).order_by(Source.id))
        ]
    return {
        "rows": rows,
        "stage": get(client, headers, f"/roadmap-nodes/{node}/materials"),
        "quotes": quotes(client, headers, node),
        "attempts": get(client, headers, f"/roadmap-nodes/{node}/exercises/attempts"),
    }


@pytest.fixture
def worked(client, headers, stage):
    """The exam attached to a stage, question 1 answered and question 3 removed."""
    course, node = stage
    first = upload(client, headers, course, document(*EXAM))
    assert first.status_code == 201, first.text
    assert (first.json()["exercise_count"], first.json()["unchanged"]) == (3, False)
    attach(client, headers, course, node)
    found = quotes(client, headers, node)
    assert answer(client, headers, node, found["Câu 1."])["correct"] is True
    remove(client, headers, node, found["Câu 3."])
    return found


def test_an_identical_file_changes_nothing(app, client, headers, stage, worked):
    course, node = stage
    before = everything(app, client, headers, course, node)
    with app.state.database.sessions() as db:
        jobs = db.scalar(select(func.count()).select_from(Job))

    again = upload(client, headers, course, document(*EXAM))

    assert again.status_code == 201, again.text
    assert again.json()["unchanged"] is True and again.json()["mapping_job_id"] is None
    assert everything(app, client, headers, course, node) == before
    assert before["quotes"]["Câu 3."]["removed"] and len(before["attempts"]["attempts"]) == 1
    assert practised(client, headers, node) == {"Câu 1.", "Câu 2."}
    with app.state.database.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == jobs


def test_a_new_version_keeps_the_work_on_pages_it_still_has(client, headers, stage, worked):
    course, node = stage
    # A cover page in front and a rewritten page 2, which nobody has answered yet.
    new = document("Trường ABC", EXAM[0], question(20), EXAM[2])

    response = upload(client, headers, course, new)

    assert response.status_code == 201, response.text
    assert response.json()["unchanged"] is False
    found = quotes(client, headers, node)
    assert set(found) == {"Câu 1.", "Câu 20.", "Câu 3."}
    assert found["Câu 1."]["id"] == worked["Câu 1."]["id"]
    assert found["Câu 1."]["citation"]["page"] == 2  # cited where it is printed now
    assert found["Câu 3."]["removed"] is True
    attempts = get(client, headers, f"/roadmap-nodes/{node}/exercises/attempts")["attempts"]
    assert [a["exercise_id"] for a in attempts] == [worked["Câu 1."]["id"]]
    # The rewritten page took the place of the old one on the stage; the cover is only suggested.
    files = get(client, headers, f"/roadmap-nodes/{node}/materials")["files"]
    attached = [p["page"] for f in files if f["status"] == "attached" for p in f["pages"]]
    assert attached == [2, 3, 4]


def test_lost_work_is_named_and_waits_for_a_yes(app, client, headers, stage, worked):
    course, node = stage
    answer(client, headers, node, worked["Câu 1."], "A")
    before = everything(app, client, headers, course, node)
    # Questions 1 (two answers) and 3 (removed) are gone, and so is the last page.
    shorter = document("ĐỀ KIỂM TRA\n" + question(7), EXAM[1])

    refused = upload(client, headers, course, shorter)

    assert refused.status_code == 409
    assert refused.json()["detail"] == {
        "code": "upload_loses_work", "answers": 2, "removed_quotes": 1, "review_cards": 0,
        "notes": 0, "stages": [],  # the stage keeps the file's other pages
    }
    assert everything(app, client, headers, course, node) == before

    agreed = upload(client, headers, course, shorter, confirm_loss="true")
    assert agreed.status_code == 201, agreed.text
    assert set(quotes(client, headers, node)) == {"Câu 7.", "Câu 2."}
    assert get(client, headers, f"/roadmap-nodes/{node}/exercises/attempts")["attempts"] == []


def test_what_is_asked_about_is_what_goes(client, headers, stage):
    """The same question on two pages; the new version prints it twice, but on one page."""
    course, node = stage
    upload(client, headers, course, document(question(1), question(1) + "\n" + question(2)))
    attach(client, headers, course, node)
    sources = {s["page"]: s["id"] for s in get(client, headers, f"/courses/{course}/sources")}
    client.put(f"{API}/roadmap-nodes/{node}/materials/{sources[1]}", headers=headers,
               json={"attached": False})
    answer(client, headers, node, quotes(client, headers, node)["Câu 1."])  # the copy on page 2

    twice = upload(client, headers, course, document(question(1) + "\n" + question(1), question(2)))

    kept = get(client, headers, f"/roadmap-nodes/{node}/exercises/attempts")["attempts"]
    assert (twice.status_code, twice.json()["detail"]["answers"], len(kept)) == (409, 1, 1)


def test_a_course_deleted_while_its_file_is_read_is_not_found(app, client, headers, stage, monkeypatch):
    course = stage[0]

    def slow(*_args):
        assert client.delete(f"{API}/courses/{course}?confirm=true", headers=headers).status_code == 204
        return [""], "offline", "not_configured"

    monkeypatch.setattr("assistant.backend.routes_courses.can_invoke_llm", lambda _llm: True)
    monkeypatch.setattr("assistant.backend.routes_courses.read_visuals_with_status", slow)
    assert upload(client, headers, course, make_pdf("Notes"), name="a.pdf").status_code == 404


def test_an_upload_locks_its_course_against_another_upload(app, client, headers, stage):
    locks = []

    def track(state):
        if state.is_select:
            sql = " ".join(str(state.statement.compile(dialect=postgresql.dialect())).split())
            if sql.startswith("SELECT courses.id FROM courses") and " FOR " in sql:
                locks.append(sql.partition(" FOR ")[2])

    event.listen(app.state.database.sessions, "do_orm_execute", track)
    assert upload(client, headers, stage[0], document(*EXAM)).status_code == 201

    # A shared lock lets two uploads in; FOR UPDATE also stops rows that refer to the course.
    assert locks == ["NO KEY UPDATE"]


def map_pages(app):
    """Run the queued mapping jobs, offline: without a model they only suggest."""
    while run_once(app.state.database.sessions, app.state.now()):
        pass


def test_pages_that_stay_keep_the_stage_the_model_gave_them(app, client, headers, stage):
    course, node = stage
    exam = question(1).replace("Câu", "Question")
    old = make_pdf(exam, "")  # the second page is a picture, never "unchanged"
    upload(client, headers, course, old, name="deck.pdf")
    map_pages(app)
    with app.state.database.sessions() as db:
        first = db.scalar(select(Source).where(Source.page == 1))
        db.merge(NodeMaterial(node_id=node, source_id=first.id, confidence=0.85, method="auto"))
        db.commit()
    before = practised(client, headers, node)
    assert before

    for new in (old, make_pdf(exam, "", "Summary slide")):
        assert upload(client, headers, course, new, name="deck.pdf").status_code == 201
        map_pages(app)
        assert practised(client, headers, node) == before


def test_a_question_that_moves_to_a_new_page_stays_on_its_stage(client, headers, stage):
    course, node = stage
    upload(client, headers, course, document(question(1) + "\n" + question(2)))
    attach(client, headers, course, node)
    answer(client, headers, node, quotes(client, headers, node)["Câu 2."])

    assert upload(client, headers, course, document(question(1), question(2))).status_code == 201

    assert practised(client, headers, node) == {"Câu 1.", "Câu 2."}


def test_a_stage_follows_its_question_off_a_page_that_goes(client, headers, stage, milestone_roadmap):
    course, node = stage
    other = milestone_roadmap["nodes"][1]["id"]
    upload(client, headers, course, document("Intro\n" + question(1), question(2)))
    pages = {s["page"]: s["id"] for s in get(client, headers, f"/courses/{course}/sources")}
    for target, page in ((node, 1), (other, 2)):
        client.post(f"{API}/roadmap-nodes/{target}/materials", headers=headers,
                    json={"source_id": pages[page]})

    joined = upload(client, headers, course, document("Intro\n" + question(1) + "\n" + question(2)))

    assert joined.status_code == 201, joined.text  # no stage loses the file, so nothing is asked
    assert "Câu 2." in practised(client, headers, other)


@pytest.mark.parametrize("new", [("Cover", "Merge sort", "Quick sort"), ("Quick sort", "Merge sort")])
def test_a_pin_stays_when_another_page_comes_first(client, headers, stage, new):
    course, node = stage
    upload(client, headers, course, document("Merge sort", "Quick sort"))
    attach(client, headers, course, node)

    def shown():
        [source] = [s for s in get(client, headers, f"/concepts/{node}/sources")["sources"]
                    if s["kind"] == "user_material"]
        return source

    pinned = client.patch(f"{API}/concepts/{node}/library", headers=headers,
                          json={"source_key": shown()["id"], "state": "pinned"})
    assert pinned.status_code == 204

    assert upload(client, headers, course, document(*new)).status_code == 201
    attach(client, headers, course, node)

    assert (shown()["personal_state"], len(shown()["pages"])) == ("pinned", len(new))


def test_the_answered_copy_of_a_repeated_question_is_the_one_kept(client, headers, stage):
    course, node = stage
    upload(client, headers, course,
           document("Phần một\n" + question(1), question(5), "Phần ba\n" + question(1)))
    pages = {s["page"]: s["id"] for s in get(client, headers, f"/courses/{course}/sources")}
    client.post(f"{API}/roadmap-nodes/{node}/materials", headers=headers,
                json={"source_id": pages[1]})
    answer(client, headers, node, quotes(client, headers, node)["Câu 1."])
    attach(client, headers, course, node)

    # Page 2 is now first, so the rows are renumbered before the questions are matched.
    new = document(question(5), question(6), "Phần mới\n" + question(1))
    assert upload(client, headers, course, new).status_code == 201

    kept = get(client, headers, f"/roadmap-nodes/{node}/exercises/attempts")["attempts"]
    assert len(kept) == 1


def test_a_removed_quote_that_is_printed_again_stays_removed(client, headers, stage, worked):
    course, node = stage
    assert upload(client, headers, course, document(*EXAM, "Ôn lại\n" + question(3))).status_code == 201
    attach(client, headers, course, node)
    assert practised(client, headers, node) == {"Câu 1.", "Câu 2."}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Câu 1. Tính 7 + 3?\nĐáp án: 10", "Câu 1. Tính 7 - 3?\nĐáp án: 4"),
        ("Câu 1. What is the output?\nĐáp án: 5",
         "Câu 1. What is the output of print(2 * 4)?\nĐáp án: 8"),
        ("Câu 1. Giới hạn là?\nA. +1\nB. -1\nĐáp án: A", "Câu 1. Giới hạn là?\nA. -1\nB. +1\nĐáp án: B"),
    ],
)
def test_an_answer_never_moves_to_a_question_that_says_something_else(
    client, headers, stage, old, new
):
    course, node = stage
    upload(client, headers, course, document(old))
    attach(client, headers, course, node)
    answer(client, headers, node, quotes(client, headers, node)["Câu 1."], "A")

    refused = upload(client, headers, course, document(new))

    assert (refused.status_code, refused.json()["detail"]["answers"]) == (409, 1)


def test_an_identical_file_loses_nothing_to_a_parser_that_skips_a_question(
    client, headers, stage, monkeypatch
):
    course, node = stage
    file = document(question(1), question(2))
    upload(client, headers, course, file)
    attach(client, headers, course, node)
    answer(client, headers, node, quotes(client, headers, node)["Câu 2."])
    read = exercises.extract_document
    for module in (exercises, source_repository):
        monkeypatch.setattr(module, "extract_document", lambda pages: read(pages)[:1])

    again = upload(client, headers, course, file)

    assert (again.status_code, again.json()["unchanged"]) == (201, True)
    kept = get(client, headers, f"/roadmap-nodes/{node}/exercises/attempts")["attempts"]
    assert len(kept) == 1


def test_a_stage_that_loses_the_file_is_named(app, client, headers, stage, milestone_roadmap):
    course, node = stage
    other = milestone_roadmap["nodes"][1]
    assert upload(client, headers, course, document("Intro", "Use cases")).status_code == 201
    pages = {s["page"]: s["id"] for s in get(client, headers, f"/courses/{course}/sources")}
    for target, page in ((node, 1), (other["id"], 2)):
        client.post(f"{API}/roadmap-nodes/{target}/materials", headers=headers,
                    json={"source_id": pages[page]})
    with app.state.database.sessions() as db:
        db.add(PersonalSource(node_id=other["id"], source_key=pages[2], title="exam.docx",
                              state="none", note="Read before the lab"))
        db.commit()

    refused = upload(client, headers, course, document("Intro"))

    detail = refused.json()["detail"]
    assert (refused.status_code, detail["stages"], detail["notes"]) == (409, [other["title"]], 1)
    assert upload(client, headers, course, document("Intro"), confirm_loss="true").status_code == 201
    with app.state.database.sessions() as db:
        assert db.scalars(select(PersonalSource)).all() == []
        assert [m.node_id for m in db.scalars(select(NodeMaterial))] == [node]


def test_a_corrected_answer_key_updates_the_question_instead_of_doubling_it(
    client, headers, stage
):
    course, node = stage
    bare = [question(n).rsplit("\n", 1)[0] for n in (1, 2)]
    upload(client, headers, course, document(*bare, "ĐÁP ÁN\nCâu 1: A\nCâu 2: B"))
    attach(client, headers, course, node)
    old = quotes(client, headers, node)
    assert answer(client, headers, node, old["Câu 1."], "B")["correct"] is False

    fixed = upload(client, headers, course, document(*bare, "ĐÁP ÁN\nCâu 1: B\nCâu 2: B"))

    assert fixed.status_code == 201, fixed.text  # nothing is lost, so nothing is asked
    found = quotes(client, headers, node)
    assert {k: v["id"] for k, v in found.items()} == {k: v["id"] for k, v in old.items()}
    assert found["Câu 1."]["answer"] == "B"
    assert answer(client, headers, node, found["Câu 1."], "B")["correct"] is True


def test_the_same_exam_under_two_names_is_practised_once(client, headers, stage):
    course, node = stage
    pages = ["\n".join(question(n) for n in range(start, start + 5)) for start in range(1, 26, 5)]
    for name in ("exam.docx", "exam (1).docx"):
        response = upload(client, headers, course, document(*pages), name=name)
        assert response.json()["exercise_count"] == 25
        attach(client, headers, course, node, name)
    assert len(practised(client, headers, node)) == 25
    found = quotes(client, headers, node)
    assert len(found) == 25 and {e["citation"]["title"] for e in found.values()} == {"exam (1).docx"}

    # Removing a wrong quote removes it from both copies.
    remove(client, headers, node, found["Câu 9."])
    assert practised(client, headers, node) == {f"Câu {n}." for n in range(1, 26) if n != 9}
    # Also from a copy that is uploaded later.
    upload(client, headers, course, document(*pages), name="third.docx")
    attach(client, headers, course, node, "third.docx")
    assert "Câu 9." not in practised(client, headers, node)


def test_the_copy_the_learner_answered_is_the_one_that_stays(client, headers, stage):
    course, node = stage
    upload(client, headers, course, document(*EXAM), name="b.docx")
    attach(client, headers, course, node, "b.docx")
    mine = quotes(client, headers, node)["Câu 2."]
    answer(client, headers, node, mine)
    upload(client, headers, course, document(*EXAM), name="a.docx")
    attach(client, headers, course, node, "a.docx")

    found = quotes(client, headers, node)

    assert found["Câu 2."]["id"] == mine["id"]
    assert found["Câu 1."]["citation"]["title"] == "a.docx"


def test_a_scan_without_text_keeps_its_stage(client, headers, stage):
    course, node = stage
    scan = make_pdf("", "")
    upload(client, headers, course, scan, name="scan.pdf")
    attach(client, headers, course, node, "scan.pdf")
    before = get(client, headers, f"/roadmap-nodes/{node}/materials")

    again = upload(client, headers, course, scan, name="scan.pdf")

    # Two pictures cannot be told apart here, so it is not called unchanged.
    assert again.status_code == 201 and again.json()["unchanged"] is False
    assert get(client, headers, f"/roadmap-nodes/{node}/materials") == before


def test_review_cards_follow_their_question_or_are_counted(app, client, headers, stage, worked):
    course = stage[0]
    with app.state.database.sessions() as db:
        concept = Concept(course_id=course, slug="sums", title="Sums")
        db.add(concept)
        db.flush()
        quoted = db.get(Exercise, worked["Câu 2."]["id"])
        item = Item(concept_id=concept.id, exercise_id=quoted.id, source_id=quoted.source_id,
                    type=quoted.type, prompt=quoted.prompt, choices=quoted.choices,
                    answer=quoted.answer)
        db.add(item)
        db.flush()
        user = db.scalar(select(ExerciseAttempt.user_id))
        db.add(ReviewCard(user_id=user, item_id=item.id, due_at=app.state.now()))
        db.commit()
        item_id = item.id

    # Question 2 moves to the first page and its key changes: the card goes with it.
    moved = document(EXAM[0] + "\n" + question(2, right="C"), EXAM[2])
    assert upload(client, headers, course, moved).status_code == 201
    with app.state.database.sessions() as db:
        item, page = db.get(Item, item_id), db.scalar(select(Source).where(Source.page == 1))
        assert (item.source_id, item.answer) == (page.id, "C")
        assert db.scalar(select(func.count()).select_from(ReviewCard)) == 1

    lost = upload(client, headers, course, document(EXAM[0], EXAM[2]))
    assert (lost.status_code, lost.json()["detail"]["review_cards"]) == (409, 1)


def test_a_syllabus_uploaded_as_material_is_a_new_file(client, headers, stage):
    course, node = stage
    assert upload(client, headers, course, document(*EXAM), kind="syllabus").status_code == 201
    assert upload(client, headers, course, document(*EXAM)).status_code == 201
    attach(client, headers, course, node)
    answer(client, headers, node, quotes(client, headers, node)["Câu 1."])

    back = upload(client, headers, course, document(*EXAM), kind="syllabus")

    assert back.status_code == 409 and back.json()["detail"]["answers"] == 1
    assert back.json()["detail"]["stages"] == ["Solution ladder"]


def test_another_learners_file_of_the_same_name_is_untouched(client, headers, stage, worked):
    other = {"Authorization": "Bearer " + register(client, "Han", "han@example.com")["access_token"]}
    course = client.post(f"{API}/courses", headers=other, json={"title": "Mine"}).json()["id"]
    assert upload(client, other, course, document("Another text")).status_code == 201
    assert upload(client, other, stage[0], document(*EXAM)).status_code == 404
    assert set(quotes(client, headers, stage[1])) == {"Câu 1.", "Câu 2.", "Câu 3."}


# --- matching, without HTTP or a database ---------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("ABC", "ABC", {0: 0, 1: 1, 2: 2}),
        ("ABC", "xAbC", {1: 0, 2: 1, 3: 2}),  # x is new; b is what became of B
        ("ABC", "CAB", {0: 2, 1: 0, 2: 1}),
        ("ABC", "x", {0: 0}),
        ("ABCD", "AxD", {0: 0, 1: 1, 2: 3}),
        (["", "A", ""], ["", "A", ""], {0: 0, 1: 1, 2: 2}),
        ("", "AB", {}),
    ],
)
def test_pages_continue_the_page_with_their_words_or_their_place(old, new, expected):
    assert match_pages(old, new) == expected


def test_line_breaks_and_split_accents_do_not_make_a_page_new():
    assert match_pages(["B", "Bài  tập\n1"], ["Ba\u0300i tập 1", "B"]) == {0: 1, 1: 0}


def quote(prompt, *choices, page="p1", location="Câu 1.", answer="", at=None):
    """``at``: where the question starts in an unchanged text; None in a new one."""
    return {"source_id": page, "location": location, "prompt": prompt, "choices": list(choices),
            "quote_hash": "|".join([prompt, *choices, answer]),
            "source_hash": "text" if at is not None else prompt, "quote_start": at or 0}


def test_questions_are_followed_by_their_words():
    long = "Which sort is stable?"
    stored = [
        quote(long, "Quick B. Merge C. Heap"),  # options read as one before
        quote("Tính 2 + 2?", page="p1", location="Câu 2."),
        quote("Tính 3 + 3?", page="p2", location="Câu 3.", answer="5"),
        quote("Bỏ câu này.", page="p2", location="Câu 4."),
    ]
    items = [
        quote(long, "Quick", "Merge", "Heap"),
        quote("Tính 3 + 3?", page="p2", location="Câu 3.", answer="6"),
        quote("Tính 2 + 2?", page="p3", location="Câu 2."),  # moved
        quote("Câu mới?", page="p2", location="Câu 4."),
    ]
    matched = match_quotes(stored, items)
    assert (matched.same, sorted(matched.reread)) == ([(1, 2)], [(0, 0), (2, 1)])
    assert (matched.new, matched.gone) == ([3], [3])


def test_the_same_place_in_the_same_text_is_the_same_question():
    """However badly it was read before: a file sent again loses no work to a better parser."""
    misread = quote("ác định", location="Bài tập\n5", at=40)
    [pair] = match_quotes([misread], [quote("Xác định miền giá trị.", location="5.", at=40)]).reread
    assert pair == (0, 0)
