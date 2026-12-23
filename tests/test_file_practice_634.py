"""Focused tests for Issue #634: reliable practice from learners' own files."""

from __future__ import annotations

import zipfile
from io import BytesIO
from types import SimpleNamespace

import docx
from conftest import register
from PIL import Image
from test_user_materials import run_jobs, upload

from app.catalog.exercises import exact, extract_numbered
from app.catalog.grading import grade
from app.formative import SourcePassage
from app.formative.prompts import build_llm_prompt, select_topic_excerpt
from app.ingest import extract_pages, unreadable_page_numbers
from app.ingest import pdf as pdf_module


def _make_pptx(slides: list[tuple[str | None, bool]]) -> bytes:
    """Create a minimal valid PPTX; each slide has optional text and optional empty image tag."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        rels_items = []
        sld_ids = []
        for idx, (text, has_image) in enumerate(slides, start=1):
            rels_items.append(
                f'<Relationship Id="rId{idx}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                f'Target="slides/slide{idx}.xml"/>'
            )
            sld_ids.append(f'<p:sldId id="{255 + idx}" r:id="rId{idx}"/>')
            para = (
                f"<p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>"
                if text
                else ""
            )
            pic = "<p:pic/>" if has_image else ""
            zf.writestr(
                f"ppt/slides/slide{idx}.xml",
                (
                    '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    f"<p:cSld><p:spTree>{para}{pic}</p:spTree></p:cSld></p:sld>"
                ),
            )
        zf.writestr(
            "ppt/presentation.xml",
            (
                '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f"<p:sldIdLst>{''.join(sld_ids)}</p:sldIdLst></p:presentation>"
            ),
        )
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            (
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f"{''.join(rels_items)}</Relationships>"
            ),
        )
    return buf.getvalue()


def _make_docx_with_image_page() -> bytes:
    """Page 1 has text, page 2 has only an embedded image, page 3 has text."""
    doc = docx.Document()
    doc.add_paragraph("Page one introduction to graphs.")
    doc.add_page_break()
    img_buf = BytesIO()
    Image.new("RGB", (120, 80), "white").save(img_buf, "PNG")
    img_buf.seek(0)
    doc.add_picture(img_buf)
    doc.add_page_break()
    doc.add_paragraph("Page three covers shortest paths.")
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def test_inline_mcq_choices_split_and_grade_correctly():
    text = (
        "Câu 1. What is the complexity of binary search?\n"
        "A. x  B. y  C. z  D. w\n"
        "Đáp án: B"
    )
    items = extract_numbered(text)
    assert len(items) == 1
    item = items[0]
    assert item["type"] == "mcq"
    assert item["choices"] == ["x", "y", "z", "w"]
    assert item["answer"] == "B"
    assert exact(item, text)
    assert grade("mcq", item["choices"], item["answer"], "y") is True
    assert grade("mcq", item["choices"], item["answer"], "x") is False


def test_new_numbering_formats_and_nfd_vietnamese():
    raw_text = (
        "Ca\u0302u 1:Ti\u0301nh 2 + 3?\n"
        "Đa\u0301p a\u0301n: 5\n"
        "1/ What is a stack?\n"
        "Q1. Define queue operations?\n"
        "A. FIFO  B. LIFO  C. Random  D. Tree\n"
        "Price is 1.5 dollars and ratio is 2/3 on 1/12/2026.\n"
        "Q1 revenue increased."
    )
    items = extract_numbered(raw_text)
    assert [it["location"] for it in items] == ["Câu 1:", "1/", "Q1."]
    assert items[0]["prompt"] == "Tính 2 + 3?"
    assert items[0]["answer"] == "5"
    assert exact(items[0], raw_text)
    assert items[2]["choices"] == ["FIFO", "LIFO", "Random", "Tree"]


def test_agenda_under_questions_heading_yields_zero_exercises():
    agenda = (
        "Questions\n"
        "1. Announcements and schedule\n"
        "2. Project milestones\n"
        "3. Team Q&A"
    )
    assert extract_numbered(agenda) == []

    real_questions = (
        "Questions\n"
        "1. Compute the derivative of x^2.\n"
        "2. What is binary search?\n"
        "3. Explain how recursion terminates."
    )
    found = extract_numbered(real_questions)
    assert len(found) == 3


def test_low_text_pdf_page_with_large_image_triggers_ocr(monkeypatch):
    large_img = Image.new("RGB", (400, 300), "white")
    fake_page = SimpleNamespace(images=[SimpleNamespace(image=large_img)])
    seen = []

    def fake_ocr(img, timeout=0):
        seen.append((img.width, img.height))
        return "Câu 1. Tính tổng từ 1 đến 10?"

    monkeypatch.setattr(pdf_module, "ocr", fake_ocr)
    text = pdf_module._page_text(fake_page, "2")
    assert seen == [(400, 300)]
    assert text == "Câu 1. Tính tổng từ 1 đến 10?"

    # When OCR is unavailable, a page with only a page number + large scan becomes "" (unreadable).
    monkeypatch.setattr(pdf_module, "ocr", lambda img, timeout=0: "")
    assert pdf_module._page_text(fake_page, "Trang 2/3") == ""


def test_pptx_and_docx_report_exact_unreadable_pages(client):
    token = register(client, email="unreadable634@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Graphs", "code": "CS200"}
    ).json()["id"]

    pptx_bytes = _make_pptx(
        [("Slide 1 title", False), (None, True), ("Slide 3 summary", False), (None, True)]
    )
    r_pptx = upload(client, headers, course, "slides.pptx", pptx_bytes)
    assert r_pptx.status_code == 201, r_pptx.text
    assert r_pptx.json()["warning"] == "unreadable_pages"
    assert r_pptx.json()["unreadable_pages"] == [2, 4]

    docx_bytes = _make_docx_with_image_page()
    pages = extract_pages(
        docx_bytes,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert unreadable_page_numbers(pages) == [2]
    r_docx = upload(client, headers, course, "notes.docx", docx_bytes)
    assert r_docx.status_code == 201, r_docx.text
    assert r_docx.json()["warning"] == "unreadable_pages"
    assert r_docx.json()["unreadable_pages"] == [2]


def test_select_topic_excerpt_picks_late_matching_section_verbatim():
    filler = "Introductory administration notes about office hours and formatting. " * 22
    topic_block = (
        "\nBinary search repeatedly halves a sorted array in O(log n) worst-case comparisons.\n"
        "It requires sorted order before discarding half the search space.\n"
    )
    page_text = filler + topic_block + ("Further appendix references. " * 10)
    excerpt = select_topic_excerpt(page_text, "Binary search", max_chars=900)
    assert len(excerpt) <= 900
    assert "Binary search repeatedly halves a sorted array" in excerpt
    assert excerpt in page_text

    passage = SourcePassage(source_ref="Slides · p.1", source_page=1, text=page_text)
    _, _, user_prompt = build_llm_prompt(
        "Binary search", [passage], count=3, language="en", mode="mcq"
    )
    assert "Binary search repeatedly halves a sorted array" in user_prompt


def test_25_question_exam_suggested_count_pagination_and_review(client, app):
    token = register(client, email="exam25_634@example.com")["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()["id"]
    node = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Binary search midterm", "week": 1, "type": "topic"}]},
    ).json()["nodes"][0]

    lines = ["Midterm Exam — Binary search"]
    for i in range(1, 26):
        lines.append(f"Question {i}. Binary search step {i}: what is the worst-case bound?")
        lines.append("A. O(1)  B. O(log n)  C. O(n)  D. O(n^2)")
        lines.append("Answer: B")
    exam_text = "\n".join(lines).encode()
    up = upload(client, headers, course, "exam25.txt", exam_text)
    assert up.status_code == 201, up.text
    run_jobs(app)

    # Even while only suggested (via keyword fallback or before manual attach), exercise_count == 25.
    mats = client.get(f"/api/v1/roadmap-nodes/{node['id']}/materials", headers=headers).json()["files"]
    assert mats and mats[0]["exercise_count"] == 25

    # Attach all pages of exam25.txt.
    for page in mats[0]["pages"]:
        res = client.put(
            f"/api/v1/roadmap-nodes/{node['id']}/materials/{page['source_id']}",
            headers=headers,
            json={"attached": True},
        )
        assert res.status_code == 200

    # Reach all 25 exercises with limit=50 AND verify limit+offset pagination.
    all_ex = client.get(f"/api/v1/roadmap-nodes/{node['id']}/exercises?limit=50", headers=headers).json()
    assert all_ex["total"] == 25
    assert all_ex["count"] == 25
    assert len(all_ex["exercises"]) == 25

    p1 = client.get(f"/api/v1/roadmap-nodes/{node['id']}/exercises?limit=10&offset=0", headers=headers).json()
    p2 = client.get(f"/api/v1/roadmap-nodes/{node['id']}/exercises?limit=10&offset=10", headers=headers).json()
    p3 = client.get(f"/api/v1/roadmap-nodes/{node['id']}/exercises?limit=10&offset=20", headers=headers).json()
    assert (p1["total"], p1["count"], p2["count"], p3["count"]) == (25, 10, 10, 5)
    ids = {e["id"] for page in (p1, p2, p3) for e in page["exercises"]}
    assert len(ids) == 25

    # Remove and restore one quote via review endpoint.
    target_id = all_ex["exercises"][0]["id"]
    rem = client.put(
        f"/api/v1/roadmap-nodes/{node['id']}/exercises/{target_id}/review",
        headers=headers,
        json={"removed": True},
    )
    assert rem.status_code == 200 and rem.json()["removed"] is True
    after_rem = client.get(f"/api/v1/roadmap-nodes/{node['id']}/exercises?limit=50", headers=headers).json()
    assert after_rem["total"] == 24

    rest = client.put(
        f"/api/v1/roadmap-nodes/{node['id']}/exercises/{target_id}/review",
        headers=headers,
        json={"removed": False},
    )
    assert rest.status_code == 200 and rest.json()["removed"] is False
    after_rest = client.get(f"/api/v1/roadmap-nodes/{node['id']}/exercises?limit=50", headers=headers).json()
    assert after_rest["total"] == 25
