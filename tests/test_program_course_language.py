"""Imported curriculum courses get their real language, not a forced "vi" (issue #530)."""

import unicodedata
from pathlib import Path

import pytest
from conftest import register

from app.language import program_language, teaching_language
from assistant.backend.models import Course

APCS = Path(__file__).resolve().parents[1] / "eval" / "syllabus" / "28_hcmus_apcs_2025_curriculum.txt"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.8. Ngôn ngữ giảng dạy: Tiếng Anh", "en"),
        ("Ngôn ngữ giảng dạy: Tiếng  Anh", "en"),
        ("Ngôn ngữ giảng dạy:\nTiếng\nAnh", "en"),
        ("Ngôn ngữ giảng dạy — Tiếng Anh", "en"),
        (unicodedata.normalize("NFD", "Ngôn ngữ giảng dạy: Tiếng Anh"), "en"),
        ("Ngôn ngữ đào tạo: Tiếng Việt", "vi"),
        ("Language of instruction: English", "en"),
        ("Instruction language - Vietnamese", "vi"),
        ("Chương trình đào tạo ngành Khoa học máy tính", None),
    ],
)
def test_teaching_language_reads_the_stated_language(text, expected):
    assert teaching_language(text) == expected


def test_program_language_falls_back_to_most_titles():
    titles = ["Data Structures and Algorithms", "Computer Networks", "Giải tích 1A"]
    assert program_language("", titles) == "en"
    assert program_language("", ["Giải tích 1A", "Đại số tuyến tính", "Operating Systems"]) == "vi"
    assert program_language("", ["123"]) is None
    assert program_language("Ngôn ngữ giảng dạy: Tiếng Việt", titles) == "vi"


def _import_languages(app, client, email, payload):
    token = register(client, email=email)["access_token"]
    res = client.post(
        "/api/v1/program-map:import",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
    )
    assert res.status_code == 201, res.text
    languages = {}
    with app.state.database.sessions() as db:
        for item in res.json()["courses"]:
            course = db.get(Course, item["id"])
            languages[course.code or course.title] = course.language
    return languages


def test_curriculum_taught_in_english_imports_english_courses(app, client):
    languages = _import_languages(
        app,
        client,
        "apcs-lang@example.com",
        {"raw_text": APCS.read_text(encoding="utf-8"), "auto_link_prereqs": False},
    )
    assert languages
    assert set(languages.values()) == {"en"}


def test_without_a_stated_language_each_title_decides(app, client):
    courses = [
        {"code": "CS163", "title": "Data Structures and Algorithms"},
        {"code": "MTH251", "title": "Giải tích 1A"},
        {"code": "CS999", "title": "123"},
    ]
    languages = _import_languages(
        app, client, "mixed-lang@example.com", {"courses": courses, "auto_link_prereqs": False}
    )
    assert languages["CS163"] == "en"
    assert languages["MTH251"] == "vi"
    # A title with no letters follows the other titles (one each: Vietnamese wins the tie).
    assert languages["CS999"] == "vi"


def test_a_language_the_client_sends_still_wins(app, client):
    courses = [{"code": "CS163", "title": "Data Structures and Algorithms"}]
    languages = _import_languages(
        app,
        client,
        "vi-lang@example.com",
        {"courses": courses, "language": "vi", "auto_link_prereqs": False},
    )
    assert languages == {"CS163": "vi"}


def test_per_course_language_overrides_curriculum_and_client(app, client):
    from_curriculum = _import_languages(
        app,
        client,
        "course-override-curr@example.com",
        {
            "raw_text": "1.8. Ngôn ngữ giảng dạy: Tiếng Anh",
            "courses": [
                {"code": "BAA00001", "title": "Triết học Mác - Lênin", "language": "vi"},
                {"code": "CS163", "title": "Data Structures and Algorithms"},
            ],
            "auto_link_prereqs": False,
        },
    )
    assert from_curriculum == {"BAA00001": "vi", "CS163": "en"}

    from_client = _import_languages(
        app,
        client,
        "course-override-client@example.com",
        {
            "language": "vi",
            "courses": [
                {"code": "CS163", "title": "Data Structures and Algorithms", "language": "en"},
                {"code": "MTH251", "title": "Calculus 1A"},
            ],
            "auto_link_prereqs": False,
        },
    )
    assert from_client == {"CS163": "en", "MTH251": "vi"}
