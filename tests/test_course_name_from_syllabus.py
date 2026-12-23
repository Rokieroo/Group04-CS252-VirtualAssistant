"""A course is named after its subject, not after the uploaded file."""

import json
import unicodedata
from pathlib import Path

import pytest

from app.syllabus import preview_syllabus
from assistant.backend.models import Course, CourseInfo
from assistant.backend.routes_syllabus import _named_after_file

WEEKS = "\nTuần 1: Mảng động.\nTuần 2: Danh sách liên kết.\n"


@pytest.mark.parametrize(
    ("header", "title", "code"),
    [
        ("ĐỀ CƯƠNG CHI TIẾT HỌC PHẦN\n1. Tên học phần: Tin 1\n2. Mã học phần: 8203307 3. Khối lượng: 2",
         "Tin 1", "8203307"),
        ("ĐỀ CƯƠNG MÔN HỌC\nCTT101: CẤU TRÚC DỮ LIỆU VÀ GIẢI THUẬT", "CẤU TRÚC DỮ LIỆU VÀ GIẢI THUẬT", "CTT101"),
        ("ĐỀ CƯƠNG HỌC PHẦN\nĐẠI SỐ TUYẾN TÍNH\n1. Mã học phần: MAT2400", "ĐẠI SỐ TUYẾN TÍNH", "MAT2400"),
        ("CS163 – Data Structures\nCourse ID: CS163 | Knowledge block: Compulsory | Credits: 4",
         "Data Structures", "CS163"),
        ("ĐỀ CƯƠNG HỌC PHẦN\nKHOA HỌC DỮ LIỆU", "KHOA HỌC DỮ LIỆU", None),
        ("1.1. Tên học phần: Tin 1 1.2. Mã học phần: CS101", "Tin 1", "CS101"),
        # Accents stored apart from their letters, as some PDFs do.
        (unicodedata.normalize("NFD", "1. Tên học phần: Đại số"), "Đại số", None),
        ("Syllabus\nCS163: 3D Graphics", "3D Graphics", "CS163"),
        # A number inside a title is not the next label.
        ("Tên học phần: Tin học 1 Tên gọi khác: Tin", "Tin học 1 Tên gọi khác: Tin", None),
        ("Tên học phần: Tin học 11. Phần 2: Lập trình", "Tin học 11. Phần 2: Lập trình", None),
        # Nothing under the heading names a subject: no guess.
        ("ĐỀ CƯƠNG HỌC PHẦN\nKHOA CÔNG NGHỆ THÔNG TIN", None, None),
        ("ĐỀ CƯƠNG HỌC PHẦN\nCỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", None, None),
        ("Syllabus\nCourse Description", None, None),
        ("Syllabus\nJohn Smith, PhD", None, None),
        ("ĐỀ CƯƠNG HỌC PHẦN\nTRƯỜNG ĐẠI HỌC SAO ĐỎ", None, None),
        ("Syllabus\nFall 2024", None, None),
        ("Syllabus\nWelcome to Fall 2024", None, None),
        ("Syllabus\nI. GENERAL INFORMATION", None, None),
        ("Syllabus\nCS Department", None, None),
        ("Syllabus\nBy Dr. John Smith", None, None),
        ("Syllabus\nAbout This Course", None, None),
        ("ĐỀ CƯƠNG HỌC PHẦN\nI. THÔNG TIN CHUNG", None, None),
        ("ĐỀ CƯƠNG HỌC PHẦN\nA. MÔ TẢ MÔN HỌC", None, None),
        (unicodedata.normalize("NFD", "ĐỀ CƯƠNG HỌC PHẦN\nCỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM"), None, None),
    ],
)
def test_the_offline_parser_reads_the_subject_from_common_headers(header, title, code):
    course = preview_syllabus([header + WEEKS], None).parsed["course"]
    assert course.get("title", {}).get("value") == title
    assert course.get("code", {}).get("value") == code


def test_a_pdf_that_splits_off_every_accent_is_still_a_syllabus():
    page = "ĐỀ CƯƠNG HỌC PHẦN\nĐẠI SỐ TUYẾN TÍNH" + WEEKS
    parsed = preview_syllabus([unicodedata.normalize("NFD", page)], None).parsed
    assert parsed == preview_syllabus([page], None).parsed
    assert parsed["course"]["title"]["value"] == "ĐẠI SỐ TUYẾN TÍNH"


FILE_NAMES = json.loads(
    (Path(__file__).parent / "fixtures" / "course_naming.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", FILE_NAMES, ids=lambda case: case["file"][:20])
def test_the_server_knows_the_name_the_ui_makes_from_a_file(case):
    assert _named_after_file(Course(title=case["title"]), case["file"])
    assert not _named_after_file(Course(title=case["title"] + " 2"), case["file"])


@pytest.mark.parametrize(
    ("name", "file_name", "expected"),
    [
        ("De cuong CTDL v2", "De_cuong-CTDL.v2.pdf", "Data Structures"),
        ("de cuong ctdl v2", "De_cuong-CTDL.v2.pdf", "de cuong ctdl v2"),  # retyped by the learner
        ("My favourite class", "De_cuong-CTDL.v2.pdf", "My favourite class"),
        # Names that differ only in non-Latin letters or symbols are different names.
        ("微积分", "大纲.pdf", "微积分"),
        ("C++", "C.pdf", "C++"),
    ],
)
def test_saving_a_syllabus_replaces_only_a_file_name(client, headers, name, file_name, expected):
    course = client.post("/api/v1/courses", headers=headers, json={"title": name}).json()["id"]
    parsed = {
        "course": {"title": {"value": "Data Structures", "source_page": 1}},
        "weeks": [{"week": 1, "topics": ["Arrays"], "source_page": 1}],
        "file_name": file_name,
    }
    url = f"/api/v1/courses/{course}/syllabus"
    saved = client.post(url, headers=headers, json={"parsed": parsed})
    assert saved.status_code == 201, saved.text
    [stored] = client.get("/api/v1/courses", headers=headers).json()
    assert stored["title"] == expected

    # A later rename by the learner survives the next save.
    client.patch(f"/api/v1/courses/{course}", headers=headers, json={"title": "Renamed"})
    assert client.put(f"{url}/{saved.json()['id']}", headers=headers, json={"parsed": parsed}).status_code == 200
    assert client.get("/api/v1/courses", headers=headers).json()[0]["title"] == "Renamed"


def _save(client, headers, course: str, title: str | None) -> None:
    parsed = {
        "course": {"title": {"value": title, "source_page": 1}} if title else {},
        "weeks": [{"week": 1, "topics": ["Arrays"], "source_page": 1}],
        "file_name": "syllabus.pdf",
    }
    saved = client.post(
        f"/api/v1/courses/{course}/syllabus", headers=headers, json={"parsed": parsed}
    )
    assert saved.status_code == 201, saved.text


def test_a_later_import_names_a_course_whose_first_syllabus_had_no_title(client, headers):
    course = client.post("/api/v1/courses", headers=headers, json={"title": "syllabus"}).json()["id"]
    for title, expected in [
        (None, "syllabus"),
        ("X" * 201, "syllabus"),  # longer than a course name may be: a misread line
        ("Data Structures", "Data Structures"),  # which must not block a later clean import
    ]:
        _save(client, headers, course, title)
        assert client.get("/api/v1/courses", headers=headers).json()[0]["title"] == expected

    second = client.post("/api/v1/courses", headers=headers, json={"title": "syllabus"}).json()["id"]
    _save(client, headers, second, None)
    _save(client, headers, second, "Data Structures")
    titles = {c["id"]: c["title"] for c in client.get("/api/v1/courses", headers=headers).json()}
    assert titles[second] == "Data Structures"


def test_a_misread_title_never_reaches_the_info_of_a_renamed_course(app, client, headers):
    """A title over the limit is ignored whether it arrives or is already stored (#638)."""
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Renamed"}).json()["id"]
    url = f"/api/v1/courses/{course}/syllabus"

    def info_title() -> str:
        return client.get(url, headers=headers).json()["course_info"]["title"]

    _save(client, headers, course, "X" * 201)
    assert info_title() == "Renamed"
    # Stored by an earlier version: the next save that brings course details drops it.
    for title, expected in [("Y" * 201, "Renamed"), ("Algorithms", "Algorithms")]:
        with app.state.database.sessions() as db:
            db.get(CourseInfo, course).title = "X" * 201
            db.commit()
        _save(client, headers, course, title)
        assert info_title() == expected
    # A good stored title is not lost to a later misread.
    _save(client, headers, course, "Z" * 201)
    assert info_title() == "Algorithms"
