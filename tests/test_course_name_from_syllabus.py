"""A course is named after its subject, not after the uploaded file."""

import pytest

from app.syllabus import preview_syllabus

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
        # Nothing under the heading names a subject: no guess.
        ("ĐỀ CƯƠNG HỌC PHẦN\nTRƯỜNG ĐẠI HỌC SAO ĐỎ", None, None),
        ("Syllabus\nFall 2024", None, None),
    ],
)
def test_the_offline_parser_reads_the_subject_from_common_headers(header, title, code):
    course = preview_syllabus([header + WEEKS], None).parsed["course"]
    assert course.get("title", {}).get("value") == title
    assert course.get("code", {}).get("value") == code


@pytest.mark.parametrize(
    ("name", "expected"),
    [("De cuong CTDL v2", "Data Structures"), ("My favourite class", "My favourite class")],
)
def test_saving_a_syllabus_replaces_only_a_file_name(client, headers, name, expected):
    course = client.post("/api/v1/courses", headers=headers, json={"title": name}).json()["id"]
    parsed = {
        "course": {"title": {"value": "Data Structures", "source_page": 1}},
        "weeks": [{"week": 1, "topics": ["Arrays"], "source_page": 1}],
        "file_name": "De_cuong-CTDL.v2.pdf",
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
