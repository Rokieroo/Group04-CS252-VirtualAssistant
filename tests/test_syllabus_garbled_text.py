"""A PDF whose font has no Vietnamese letters is flagged, not read as if it were fine (#494)."""

import json
from pathlib import Path

import pytest

from app.ingest import detect_media_type, extract_pages
from app.llm import FakeLLM
from app.syllabus import GarbledSyllabus, NotASyllabus, preview_syllabus

EVAL = Path(__file__).parents[1] / "eval" / "syllabus"

# What pypdf returns for a LibreOffice PDF whose Vietnamese letters fell back to another
# font: control characters where letters were, and accents split off their syllables.
GARBLED = (
    "Đ\x03 CƯƠNG H\x12C PH\x12N\n"
    "Tên h\x12c ph\x12n: Nh\x12p môn Trí tu\x12 nhân t\x12o\n"
    "Tuần 1: Gi\x12i thi\x12u trí tu\x12 nhân t\x12o\n"
    "CLO1: Mô t đ c ki ê n trúc tác t\x12\n"
    "Bài t p v ê \x12 nhà: 20%"
)


def _codes(pages):
    return {w.code: w for w in preview_syllabus(pages, None).warnings}


def test_control_characters_from_a_broken_font_raise_a_warning():
    warning = _codes([GARBLED])["garbled_text"]
    assert not warning.blocking  # the learner can still fix the fields by hand
    assert "DOCX" in warning.message


def test_replacement_characters_from_a_broken_cmap_raise_a_warning():
    pages = ["Week 1: Intro\ufffd\ufffd\nWeek 2: Search\ufffd\ufffd\ufffd"]
    warning = _codes(pages)["garbled_text"]
    assert not warning.blocking
    assert "DOCX" in warning.message


def test_garbled_threshold_boundary_and_cross_page_sum():
    below = ["Week 1: Intro\x03\x12\nWeek 2: Search\x03\x12"]
    at_threshold = ["Week 1: Intro\x03\x12\nWeek 2: Search\x03\x12\x03"]
    across_pages = ["Week 1: Intro\x03\x12\x03", "Week 2: Search\x12\x03"]

    assert "garbled_text" not in _codes(below)
    assert "garbled_text" in _codes(at_threshold)
    assert "garbled_text" in _codes(across_pages)


def test_severely_garbled_document_without_signature_hints_at_fonts():
    unrecognized = ["Đ\x03 CƯƠNG H\x12C PH\x12N\nNh\x12p môn Trí tu\x12 nhân t\x12o"]
    with pytest.raises(GarbledSyllabus, match="DOCX.*embedded fonts"):
        preview_syllabus(unrecognized, None)
    assert issubclass(GarbledSyllabus, NotASyllabus)


def test_garbled_body_with_syllabus_header_and_empty_llm_raises_garbled_syllabus():
    pages = ["Syllabus\nĐ\x03 CƯƠNG H\x12C PH\x12N\nNh\x12p môn Trí tu\x12 nhân t\x12o"]
    empty_reply = json.dumps(
        {
            "document_kind": "syllabus",
            "course": {},
            "outcomes": [],
            "weeks": [],
            "assessments": [],
            "textbooks": [],
        }
    )
    llm = FakeLLM({"<document_text>": empty_reply})
    with pytest.raises(GarbledSyllabus, match="DOCX.*embedded fonts"):
        preview_syllabus(pages, llm)


def test_api_parse_returns_422_garbled_syllabus_for_severely_garbled_document(
    client, headers, app
):
    from assistant.backend.models import Source

    course = client.post("/api/v1/courses", headers=headers, json={"title": "AI"}).json()["id"]
    unrecognized = "Đ\x03 CƯƠNG H\x12C PH\x12N\nNh\x12p môn Trí tu\x12 nhân t\x12o"
    with app.state.database.sessions() as db:
        db.add(
            Source(
                course_id=course,
                file_name="broken_font.pdf",
                page=1,
                text=unrecognized,
                kind="syllabus",
            )
        )
        db.commit()
    response = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        headers=headers,
        json={"file_name": "broken_font.pdf"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "garbled_syllabus"


def test_readable_syllabi_are_not_flagged():
    for name in (
        "01_csc10014_problem_framing.pdf",
        "14_hust_mi1122_giai_tich_2.pdf",
        "02_cs102_database_systems.txt",
    ):
        data = (EVAL / name).read_bytes()
        pages = extract_pages(data, detect_media_type(name, data))
        assert "garbled_text" not in _codes(pages), name
    # A stray control character or two (a form feed, a tab) is not a broken font.
    assert "garbled_text" not in _codes(["Week 1: Intro\x0c\nWeek 2: Search\x0b"])
