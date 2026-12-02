"""#226: numbered exercises of a learner's own files, quoted, reviewed and private."""

import json
from io import BytesIO
from pathlib import Path

import pytest
from conftest import register
from PIL import Image
from test_user_materials import run_jobs, upload

from app.catalog.exercises import (
    answer_key,
    document_text,
    extract_document,
    without_answers,
)
from app.ingest import extract_pages
from app.ingest import ocr as ocr_module
from app.llm import FakeLLM
from assistant.backend import material_repository
from assistant.backend.models import Course

FIXTURES = Path(__file__).resolve().parents[1] / "eval" / "fixtures" / "exercises"
EXAM_GOLD = json.loads((FIXTURES / "gold.json").read_text(encoding="utf-8"))[0]
# The mapping model puts every page of the exam on the first topic.
WHOLE_EXAM = {"segments": [{"page_from": 1, "page_to": 3, "node": "N1", "confidence": 0.9}]}


def test_vietnamese_numbering_keeps_parts_and_runs_across_a_page_break():
    pages = [
        "ĐỀ KIỂM TRA\nCâu 1. Cho danh sách xs.\na) Sắp xếp xs.\nb) Tìm phần tử lớn nhất\nTrang 1/2",
        "2\nkhi xs có phần tử trùng nhau.\nCâu 1.2: Vì sao cần sắp xếp?\n1a) Viết hàm tính tổng.",
    ]
    found = {item["location"]: item for item in extract_document(pages)}

    assert list(found) == ["Câu 1.", "Câu 1.2:", "1a)"]
    first = found["Câu 1."]
    # Lettered parts stay in their question; the footer and page number do not.
    assert first["prompt"] == (
        "Cho danh sách xs.\na) Sắp xếp xs.\nb) Tìm phần tử lớn nhất\nkhi xs có phần tử trùng nhau."
    )
    assert [first["page"], found["Câu 1.2:"]["page"], found["1a)"]["page"]] == [1, 2, 2]
    document, _ = document_text(pages)
    quoted = document[first["quote_start"] : first["quote_end"]]
    assert quoted.startswith("Câu 1.") and quoted.endswith("trùng nhau.")


def test_an_answer_key_answers_by_number_without_overriding_an_inline_answer():
    assert answer_key("Câu | 1 | 2 | 3.2\nĐáp án | B | - | 12\nCâu 4: O(n)\n5a) True 6. C") == {
        "1": "B", "3.2": "12", "4": "O(n)", "5a": "True", "6": "C",
    }
    pages = [
        "Câu 1. Chọn đáp án đúng?\nA. Một\nB. Hai\nĐáp án: A\nCâu 2. Tính 2 + 2?",
        "ĐÁP ÁN\nCâu 1: B\nCâu 2: 4",
    ]
    answers = {item["location"]: item["answer"] for item in extract_document(pages)}
    assert answers == {"Câu 1.": "A", "Câu 2.": "4"}


def test_without_answers_drops_answers_and_the_key_across_page_breaks():
    pages = ["Câu 1: Tính 2+2.\nĐáp án:", "4\nLời giải: 2+2=4\nCâu 2: Chọn B?\nĐÁP ÁN", "Câu 2: B"]
    assert without_answers(pages) == ["Câu 1: Tính 2+2.\n", "Câu 2: Chọn B?\n", ""]


def test_a_heading_with_no_entries_after_it_is_not_an_answer_key():
    items = extract_document(["Answers\nExercise 1 Explain recursion.\nExercise 2 Define a base case."])
    assert [item["location"] for item in items] == ["Exercise 1", "Exercise 2"]


def test_a_photo_is_read_by_ocr_and_without_tesseract_has_no_text(monkeypatch):
    photo = BytesIO()
    Image.new("RGB", (40, 20), "white").save(photo, "PNG")
    calls = []

    def read(image, lang, timeout=0):
        calls.append((lang, timeout))
        return "Bài 1.   Tính  tổng?\n\n"

    monkeypatch.setattr(ocr_module.pytesseract, "image_to_string", read)
    assert extract_pages(photo.getvalue(), "image/png") == ["Bài 1. Tính tổng?"]
    assert calls == [("vie", ocr_module.OCR_TIMEOUT_SECONDS)]

    def missing(image, lang, timeout=0):
        raise ocr_module.pytesseract.TesseractNotFoundError()

    monkeypatch.setattr(ocr_module.pytesseract, "image_to_string", missing)
    assert extract_pages(photo.getvalue(), "image/png") == [""]


@pytest.fixture
def exam_nodes(app, client, headers, milestone_roadmap, monkeypatch):
    """The exam fixture uploaded to the milestone roadmap and mapped onto its first topic."""
    monkeypatch.setattr(
        material_repository,
        "get_client",
        lambda: FakeLLM({"material_outline": json.dumps(WHOLE_EXAM)}),
    )
    data = (FIXTURES / "exam_midterm.pdf").read_bytes()
    response = upload(client, headers, milestone_roadmap["course_id"], "exam_midterm.pdf", data)
    assert response.status_code == 201, response.text
    run_jobs(app)
    return {node["title"]: node["id"] for node in milestone_roadmap["nodes"]}


def review(client, headers, node):
    response = client.get(f"/api/v1/roadmap-nodes/{node}/exercises:review", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["exercises"]


def test_exercises_are_quoted_once_mapped_and_cite_their_own_page(client, headers, exam_nodes):
    quoted = review(client, headers, exam_nodes["Solution ladder"])

    expected = [(e["location"], e["page"]) for e in EXAM_GOLD["exercises"]]
    assert [(e["location"], e["citation"]["page"]) for e in quoted] == expected
    assert {e["citation"]["title"] for e in quoted} == {"exam_midterm.pdf"}
    assert all(e["citation"]["source_id"] and not e["removed"] for e in quoted)
    by_number = {e["location"]: e for e in quoted}
    assert by_number["Câu 7."]["answer"] == "55"  # from the key printed on page 3
    assert by_number["Câu 1."]["answer"] == "B"  # from the key table
    assert by_number["Câu 5."]["prompt"].endswith("cho mỗi loại.")  # runs onto page 2


def test_each_milestone_gets_ten_cited_checkpoint_questions_from_an_uploaded_exam(
    client, headers, exam_nodes
):
    """#92 done-when 3: every milestone has >= 10 cited checkpoint questions."""
    for milestone in ("Midterm", "Final"):
        response = client.get(
            f"/api/v1/roadmap-nodes/{exam_nodes[milestone]}/exercises",
            headers=headers,
            params={"role": "checkpoint"},
        )
        body = response.json()
        assert body["status"] == "ready" and body["count"] >= 10, body
        assert all(
            e["origin"] == "user_material" and e["citation"]["source_id"] for e in body["exercises"]
        )


def test_a_removed_quote_leaves_practice_and_stays_removed_after_remapping(
    app, client, headers, exam_nodes, milestone_roadmap
):
    node = exam_nodes["Solution ladder"]
    first = review(client, headers, node)[0]
    url = f"/api/v1/roadmap-nodes/{node}/exercises/{first['id']}/review"

    removed = client.put(url, headers=headers, json={"removed": True})
    assert removed.status_code == 200 and removed.json()["removed"] is True

    def practised():
        response = client.get(
            f"/api/v1/roadmap-nodes/{node}/exercises", headers=headers, params={"limit": 50}
        )
        return {e["id"] for e in response.json()["exercises"]}

    assert first["id"] not in practised()
    # Mapping runs again (a new roadmap, a retried job): extraction must keep the removal.
    with app.state.database.sessions() as db:
        course = db.get(Course, milestone_roadmap["course_id"])
        material_repository.enqueue_mapping(db, course, app.state.now())
        db.commit()
    run_jobs(app)
    assert review(client, headers, node)[0] == {**first, "removed": True}
    assert first["id"] not in practised()

    assert client.put(url, headers=headers, json={"removed": False}).json()["removed"] is False
    assert first["id"] in practised()


def test_another_learner_cannot_read_review_or_practise_my_quotes(client, headers, exam_nodes):
    node = exam_nodes["Solution ladder"]
    mine = review(client, headers, node)[0]["id"]
    other = {"Authorization": "Bearer " + register(client, "Han", "han@example.com")["access_token"]}

    assert client.get(f"/api/v1/roadmap-nodes/{node}/exercises:review", headers=other).status_code == 404
    assert client.get(f"/api/v1/roadmap-nodes/{node}/exercises", headers=other).status_code == 404
    assert client.put(
        f"/api/v1/roadmap-nodes/{node}/exercises/{mine}/review", headers=other, json={"removed": True}
    ).status_code == 404
    # Through a node of their own, my exercise is still not theirs to review.
    course = client.post(
        "/api/v1/courses", headers=other, json={"title": "CSC10014", "language": "en"}
    ).json()["id"]
    theirs = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=other,
        json={"nodes": [{"title": "Solution ladder", "week": 1}]},
    ).json()["nodes"][0]["id"]
    assert client.put(
        f"/api/v1/roadmap-nodes/{theirs}/exercises/{mine}/review", headers=other, json={"removed": True}
    ).status_code == 404
    assert review(client, headers, node)[0]["removed"] is False
