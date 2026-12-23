"""Ingest (#13, #49): one source row per page of a PDF, DOCX or text file, strict input
checks, owner-only."""

import zipfile
from io import BytesIO

import docx
import pytest
from conftest import make_pdf, register

from app.ingest import MAX_UPLOAD_BYTES, PAGE_CHARS
from app.ingest.pdf import _layers, _sample_indices
from assistant.backend.models import Source


@pytest.fixture
def course(client, headers):
    response = client.post(
        "/api/v1/courses", headers=headers, json={"title": "CSC10014", "level": "university"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def upload(client, headers, course, content, name="week01.pdf", **form):
    # The client's content type is ignored: the server checks the name and leading bytes.
    return client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={"file": (name, content, "application/pdf")},
        data=form,
    )


def make_docx(*pages):
    """A real DOCX with a hard page break between the given page texts."""
    document = docx.Document()
    for number, text in enumerate(pages):
        if number:
            document.add_page_break()
        document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def rows(app, course):
    with app.state.database.sessions() as db:
        return (
            db.query(Source)
            .filter_by(course_id=course["id"])
            .order_by(Source.file_name, Source.page)
            .all()
        )


def test_health_is_public(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"


def test_three_page_pdf_stores_three_numbered_pages(client, app, headers, course, sample_pdf):
    response = upload(client, headers, course, sample_pdf)
    assert response.status_code == 201, response.text
    assert response.json() == {
        "file_name": "week01.pdf",
        "pages": 3,
        "kind": "material",
        "material_kind": None,
        "created_at": "2030-01-07T00:00:00Z",
        "status": "processed",
        "warning": None,
        "unreadable_pages": [],
        "exercise_count": 0,
        "unchanged": False,
        "mapping_job_id": None,  # no roadmap yet: nothing to map onto
        "provider": "offline",
        "fallback_reason": "not_configured",
    }
    stored = rows(app, course)
    assert [(row.page, row.text) for row in stored] == [
        (1, "alpha lecture"),  # whitespace normalized
        (2, "beta lecture"),
        (3, "gamma lecture"),
    ]
    listed = client.get(f"/api/v1/courses/{course['id']}/sources", headers=headers)
    assert [row["page"] for row in listed.json()] == [1, 2, 3]


def test_reupload_replaces_pages_of_the_same_file(client, app, headers, course, sample_pdf):
    assert upload(client, headers, course, sample_pdf).status_code == 201
    assert upload(client, headers, course, make_pdf("only")).status_code == 201
    assert upload(client, headers, course, sample_pdf, "week02.pdf").status_code == 201
    assert upload(client, headers, course, sample_pdf).status_code == 201
    assert len(rows(app, course)) == 6
    assert sum(row.file_name == "week01.pdf" for row in rows(app, course)) == 3


@pytest.mark.parametrize(
    ("name", "content", "status", "detail"),
    [
        ("notes.pdf", b"plain text renamed to pdf", 415, "unsupported_type"),
        ("slides.txt", make_pdf("alpha"), 415, "unsupported_type"),
        ("sheet.xlsx", b"PK\x03\x04", 415, "unsupported_type"),
        ("slides.pptx", b"PK\x03\x04 truncated", 400, "invalid_file"),
        ("broken.docx", b"PK\x03\x04 truncated", 400, "invalid_file"),
        ("blank.txt", b" \n\n ", 400, "invalid_file"),
        ("empty.pdf", b"", 400, "invalid_pdf"),
        ("broken.pdf", b"%PDF-1.7\nthis is not a real document", 400, "invalid_pdf"),
    ],
)
def test_rejects_bad_files_without_storing(
    client, app, headers, course, name, content, status, detail
):
    response = upload(client, headers, course, content, name)
    assert (response.status_code, response.json()["detail"]) == (status, detail)
    assert rows(app, course) == []


def test_rejects_files_over_20_mb(client, app, headers, course):
    content = b"%PDF-1.7\n" + b"0" * MAX_UPLOAD_BYTES
    response = upload(client, headers, course, content)
    assert (response.status_code, response.json()["detail"]) == (413, "file_too_large")
    assert rows(app, course) == []


def test_mostly_empty_pdf_is_stored_with_scanned_warning(client, app, headers, course):
    # Exactly 80% empty warns about unreadable pages without triggering scanned_pdf.
    border = upload(client, headers, course, make_pdf("", "", "", "", "title"))
    assert border.json()["warning"] == "unreadable_pages"
    assert border.json()["unreadable_pages"] == [1, 2, 3, 4]
    response = upload(client, headers, course, make_pdf("", "", "", "", "", "title"))
    assert response.status_code == 201
    assert response.json()["pages"] == 6
    assert response.json()["warning"] == "scanned_pdf"
    assert response.json()["unreadable_pages"] == [1, 2, 3, 4, 5]
    assert len(rows(app, course)) == 6  # empty pages kept so numbers match the file


def test_windows_path_in_file_name_keeps_only_base_name(client, app, headers, course, sample_pdf):
    response = upload(client, headers, course, sample_pdf, r"C:\Users\me\week01.pdf")
    assert response.json()["file_name"] == "week01.pdf"


def test_courses_are_private_to_their_owner(client, headers, course, sample_pdf):
    other = register(client, "Thang", "thang@example.com")
    other_headers = {"Authorization": "Bearer " + other["access_token"]}
    assert upload(client, other_headers, course, sample_pdf).status_code == 404
    assert (
        client.get(f"/api/v1/courses/{course['id']}/sources", headers=other_headers).status_code
        == 404
    )
    assert client.get("/api/v1/courses", headers=other_headers).json() == []
    assert upload(client, {}, course, sample_pdf).status_code == 401
    assert client.post("/api/v1/courses", json={"title": "x"}).status_code == 401


def test_two_page_docx_syllabus_stores_two_pages_without_vision(client, app, headers, course):
    content = make_docx("Tuần 1: Problem framing", "Giữa kỳ 30%")
    response = upload(client, headers, course, content, "syllabus.docx", kind="syllabus")
    assert response.status_code == 201, response.text
    assert (response.json()["pages"], response.json()["kind"]) == (2, "syllabus")
    assert response.json()["warning"] is None
    stored = rows(app, course)
    assert [(row.page, row.text, row.kind) for row in stored] == [
        (1, "Tuần 1: Problem framing", "syllabus"),
        (2, "Giữa kỳ 30%", "syllabus"),
    ]
    assert all(row.visual_notes is None for row in stored)  # only PDFs go to the vision model
    listed = client.get(f"/api/v1/courses/{course['id']}/sources", headers=headers).json()
    assert {row["kind"] for row in listed} == {"syllabus"}


def test_pasted_text_is_cut_into_pages_of_at_most_3000_characters(
    client, app, headers, course
):
    words = ("Tuần 1 ôn tập chuẩn đầu ra CLO1. " * 200).encode("utf-8")  # about 6,600 chars
    response = upload(client, headers, course, words, "course-page.txt")
    assert response.status_code == 201, response.text
    stored = rows(app, course)
    assert response.json()["pages"] == len(stored) == 3
    assert all(0 < len(row.text) <= PAGE_CHARS for row in stored)
    assert {row.kind for row in stored} == {"material"}  # the default


def test_zip_that_is_not_a_word_document_is_unsupported(client, app, headers, course):
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("notes.txt", "not a Word document")
    response = upload(client, headers, course, archive.getvalue(), "fake.docx")
    assert (response.status_code, response.json()["detail"]) == (415, "unsupported_type")
    assert rows(app, course) == []


def test_rejects_docx_over_20_mb(client, app, headers, course):
    content = make_docx("x") + b"0" * (21 * 1024 * 1024)
    response = upload(client, headers, course, content, "big.docx")
    assert (response.status_code, response.json()["detail"]) == (413, "file_too_large")
    assert rows(app, course) == []


def test_unknown_source_kind_is_rejected(client, app, headers, course, sample_pdf):
    response = upload(client, headers, course, sample_pdf, kind="homework")
    assert response.status_code == 422
    assert rows(app, course) == []

def test_pdf_syllabus_preserves_lines_for_offline_preview(client, headers, course):
    """#56: upload normalization must not collapse the lines the #59 parser reads."""
    from pathlib import Path

    fixture = Path(__file__).resolve().parents[1] / "eval/syllabus/01_csc10014_problem_framing.pdf"
    response = upload(client, headers, course, fixture.read_bytes(), "CSC10014.pdf", kind="syllabus")
    assert response.status_code == 201
    parsed = client.post(
        f"/api/v1/courses/{course['id']}/syllabus:parse",
        headers=headers,
        json={"file_name": "CSC10014.pdf"},
    )
    assert parsed.status_code == 200, parsed.text
    draft = parsed.json()
    assert len(draft["parsed"]["outcomes"]) == 4
    assert len(draft["parsed"]["weeks"]) == 10
    assert len(draft["parsed"]["assessments"]) == 3
    assert draft["can_confirm"] is True

def test_pasted_syllabus_preview_returns_exact_page_evidence(client, headers, course):
    text = "CLO1: Frame a problem.\n" + "Notes about the course.\n" * 150 + "Week 1: Framing\nFinal: 100% (week 1)"
    response = client.post(
        f"/api/v1/courses/{course['id']}/syllabus:parse", headers=headers, json={"text": text}
    )
    assert response.status_code == 200, response.text
    draft = response.json()
    assert draft["pages"] > 1
    assert len(draft["source_pages"]) == draft["pages"]
    for row in draft["parsed"]["weeks"]:
        assert row["topics"][0] in draft["source_pages"][str(row["source_page"])]


def test_ocr_passes_timeout_and_falls_back_on_timeout(monkeypatch, caplog):
    """#277: OCR must bound Tesseract execution with a timeout and fall back safely."""
    import logging

    from PIL import Image

    from app.ingest import ocr as ocr_module

    assert 15 <= ocr_module.OCR_TIMEOUT_SECONDS <= 30
    image = Image.new("RGB", (32, 32), "white")
    seen_timeouts: list[float | None] = []

    def fake_ok(img, *, lang=None, timeout=0):
        seen_timeouts.append(timeout)
        return "  Line   one  \n\n  Line two "

    monkeypatch.setattr(ocr_module.pytesseract, "image_to_string", fake_ok)
    assert ocr_module.ocr(image) == "Line one\nLine two"
    assert seen_timeouts == [ocr_module.OCR_TIMEOUT_SECONDS]

    for exc in (RuntimeError("Tesseract process timeout"), TimeoutError("timed out")):
        def fake_timeout(img, *, lang=None, timeout=0, _exc=exc):
            seen_timeouts.append(timeout)
            raise _exc

        monkeypatch.setattr(ocr_module.pytesseract, "image_to_string", fake_timeout)
        with caplog.at_level(logging.WARNING, logger=ocr_module.__name__):
            caplog.clear()
            assert ocr_module.ocr(image, timeout=15) == ""
        assert seen_timeouts[-1] == 15
        assert any("timed out" in rec.message.lower() for rec in caplog.records)


def test_photo_upload_recovers_cleanly_when_ocr_times_out(
    client, app, headers, course, monkeypatch
):
    """#277: an OCR timeout during image upload stores an empty page instead of crashing."""
    from PIL import Image

    from app.ingest import ocr as ocr_module

    def fake_timeout(img, *, lang=None, timeout=0):
        raise RuntimeError("Tesseract process timeout")

    monkeypatch.setattr(ocr_module.pytesseract, "image_to_string", fake_timeout)
    photo = BytesIO()
    Image.new("RGB", (40, 30), "white").save(photo, "PNG")
    response = upload(client, headers, course, photo.getvalue(), "worksheet.png")
    assert response.status_code == 201, response.text
    assert response.json()["pages"] == 1
    assert response.json()["warning"] == "scanned_pdf"
    assert [row.text for row in rows(app, course)] == [""]


@pytest.mark.parametrize(
    "bad_name",
    [
        "../../evil.pdf",
        r"..\..\evil.pdf",
        "subdir/../evil.pdf",
        "evil\x00.pdf",
        "bad\nname.pdf",
        "bad\rname.pdf",
        "bad\x85name.pdf",
        "..",
        ".",
        "   ",
        "a" * 252 + ".pdf",
    ],
)
def test_rejects_path_traversal_null_byte_and_oversized_file_names(
    client, app, headers, course, sample_pdf, bad_name
):
    """#277: path traversal, null bytes, control chars, and >255-char names fail with 422."""
    from fastapi import HTTPException

    from app.ingest import InvalidFileName, sanitize_file_name
    from assistant.backend.routes_courses import _sanitize_file_name

    with pytest.raises(InvalidFileName):
        sanitize_file_name(bad_name)
    with pytest.raises(HTTPException) as exc_info:
        _sanitize_file_name(bad_name)
    assert (exc_info.value.status_code, exc_info.value.detail) == (422, "invalid_file_name")

    # Multipart headers cannot always carry raw CR/LF/NUL verbatim; test HTTP for valid header strings.
    if not any(ch in bad_name for ch in ("\x00", "\r", "\n")):
        response = upload(client, headers, course, sample_pdf, bad_name)
        assert (response.status_code, response.json()["detail"]) == (422, "invalid_file_name")
        assert rows(app, course) == []


def test_accepts_255_char_windows_basename_and_double_dot_in_file_name(
    client, headers, course, sample_pdf
):
    """#277: 255-char boundary, Windows client paths, and non-traversal double dots remain valid."""
    max_name = "a" * 251 + ".pdf"
    assert len(max_name) == 255
    for sent_name, expected_name in (
        (max_name, max_name),
        ("notes..v2.pdf", "notes..v2.pdf"),
        (r"C:\Users\me\week01.pdf", "week01.pdf"),
    ):
        response = upload(client, headers, course, sample_pdf, sent_name)
        assert response.status_code == 201, response.text
        assert response.json()["file_name"] == expected_name


def test_upload_material_kind_and_created_at_roundtrip(
    client, headers, course, sample_pdf, clock
):
    from datetime import timedelta

    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Topic 1", "week": 1, "type": "topic"}]},
    )
    assert rm.status_code == 201, rm.text

    for idx, kind_val in enumerate(("slides", "textbook", "past_exam", "other"), start=1):
        fname = f"mat_{idx}_{kind_val}.pdf"
        res = client.post(
            f"/api/v1/courses/{course['id']}/sources",
            headers=headers,
            data={"kind": "material", "material_kind": kind_val},
            files={"file": (fname, sample_pdf, "application/pdf")},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["material_kind"] == kind_val
        assert body["created_at"] == "2030-01-07T00:00:00Z"
        assert body["mapping_job_id"] is not None

    # Omitting material_kind keeps working as before and returns None.
    plain = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        data={"kind": "material"},
        files={"file": ("plain_notes.pdf", sample_pdf, "application/pdf")},
    )
    assert plain.status_code == 201, plain.text
    assert plain.json()["material_kind"] is None
    assert plain.json()["created_at"] == "2030-01-07T00:00:00Z"
    assert plain.json()["mapping_job_id"] is not None

    # Syllabi also carry created_at so clients can identify the newest upload.
    syl1 = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        data={"kind": "syllabus"},
        files={"file": ("syllabus_v1.pdf", sample_pdf, "application/pdf")},
    )
    assert syl1.status_code == 201, syl1.text
    assert syl1.json()["created_at"] == "2030-01-07T00:00:00Z"
    clock[0] = clock[0] + timedelta(hours=2)
    syl2 = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        data={"kind": "syllabus"},
        files={"file": ("syllabus_v2.pdf", sample_pdf, "application/pdf")},
    )
    assert syl2.status_code == 201, syl2.text
    assert syl2.json()["created_at"] == "2030-01-07T02:00:00Z"

    invalid = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        data={"kind": "material", "material_kind": "unknown_kind"},
        files={"file": ("bad.pdf", sample_pdf, "application/pdf")},
    )
    assert invalid.status_code == 422

    sources = client.get(f"/api/v1/courses/{course['id']}/sources", headers=headers)
    assert sources.status_code == 200
    by_name = {row["file_name"]: row for row in sources.json()}
    assert by_name["mat_1_slides.pdf"]["material_kind"] == "slides"
    assert by_name["mat_1_slides.pdf"]["created_at"] == "2030-01-07T00:00:00Z"
    assert by_name["mat_3_past_exam.pdf"]["material_kind"] == "past_exam"
    assert by_name["plain_notes.pdf"]["material_kind"] is None
    assert by_name["syllabus_v2.pdf"]["created_at"] > by_name["syllabus_v1.pdf"]["created_at"]

    lib = client.get(f"/api/v1/library?course_id={course['id']}&kind=user_material", headers=headers)
    assert lib.status_code == 200, lib.text
    lib_by_title = {item["title"]: item for item in lib.json()["items"]}
    assert lib_by_title["mat_1_slides.pdf"]["material_kind"] == "slides"
    assert lib_by_title["mat_1_slides.pdf"]["created_at"] == "2030-01-07T00:00:00Z"
    assert lib_by_title["mat_2_textbook.pdf"]["material_kind"] == "textbook"
    assert lib_by_title["plain_notes.pdf"]["material_kind"] is None


class _FakePage:
    def __init__(self, plain: str, layout: str):
        self._plain = plain
        self._layout = layout
        self.layout_calls = 0

    def extract_text(self, extraction_mode: str | None = None) -> str:
        if extraction_mode == "layout":
            self.layout_calls += 1
            return self._layout
        return self._plain


def test_pdf_sample_indices_picks_up_to_three_representative_pages():
    assert _sample_indices(0) == []
    assert _sample_indices(1) == [0]
    assert _sample_indices(2) == [0, 1]
    assert _sample_indices(3) == [0, 1, 2]
    assert _sample_indices(4) == [1, 2, 3]
    assert _sample_indices(5) == [1, 2, 3]
    assert _sample_indices(6) == [1, 3, 4]
    assert _sample_indices(10) == [2, 5, 7]


def test_pdf_layers_skips_full_layout_extraction_when_sample_is_clean():
    pages = [_FakePage(f"line 1\nline 2 p{i}", f"line 1\nline 2 p{i}") for i in range(6)]
    result = _layers(pages)
    assert result == [f"line 1\nline 2 p{i}" for i in range(6)]
    assert [p.layout_calls for p in pages] == [0, 1, 0, 1, 1, 0]


def test_pdf_layers_uses_layout_mode_for_fragmented_pages_without_resampling():
    plain = "W1\nIntro\nCLO1\nLecture"
    layout = "W1   Intro   CLO1   Lecture"
    pages = [_FakePage(plain, layout) for _ in range(6)]
    result = _layers(pages)
    assert result == ["W1 | Intro | CLO1 | Lecture"] * 6
    assert [p.layout_calls for p in pages] == [1, 1, 1, 1, 1, 1]


def test_pdf_layers_all_empty_pages_make_zero_layout_calls():
    pages = [_FakePage("", "") for _ in range(5)]
    assert _layers(pages) == [""] * 5
    assert [p.layout_calls for p in pages] == [0] * 5


def test_pdf_layers_clean_cover_and_last_page_still_select_layout_for_fragmented_body():
    clean_cover = "Course Syllabus\nDepartment of CS"
    clean_last = "End of Document\nReferences"
    frag_plain = "W1\nIntro\nCLO1\nLecture"
    frag_layout = "W1   Intro   CLO1   Lecture"
    pages = [
        _FakePage(clean_cover, clean_cover),
        *(_FakePage(frag_plain, frag_layout) for _ in range(4)),
        _FakePage(clean_last, clean_last),
    ]
    result = _layers(pages)
    assert result == [
        clean_cover,
        *["W1 | Intro | CLO1 | Lecture"] * 4,
        clean_last,
    ]
    assert [p.layout_calls for p in pages] == [1, 1, 1, 1, 1, 1]


def test_pdf_layers_falls_back_to_plain_when_layout_sampling_raises():
    class _FailingLayoutPage(_FakePage):
        def extract_text(self, extraction_mode: str | None = None) -> str:
            if extraction_mode == "layout":
                self.layout_calls += 1
                raise RuntimeError("font error in layout mode")
            return self._plain

    plain = "W1\nIntro\nCLO1\nLecture"
    pages = [_FailingLayoutPage(plain, "") for _ in range(5)]
    assert _layers(pages) == [plain] * 5
    assert sum(p.layout_calls for p in pages) == 1
