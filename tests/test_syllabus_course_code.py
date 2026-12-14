"""Previewing another subject's syllabus warns before it renames the course."""

from pathlib import Path

from app.syllabus import course_code_warning

CS102 = (Path(__file__).parents[1] / "eval" / "syllabus" / "02_cs102_database_systems.txt").read_text(
    encoding="utf-8"
)


def _parsed(code):
    return {"course": {"code": {"value": code, "source_page": 1}}}


def test_warning_only_when_both_codes_are_known_and_differ():
    warning = course_code_warning(_parsed("CS102"), "CS201")
    assert warning is not None and warning.code == "course_code_mismatch"
    assert not warning.blocking and warning.path == "course.code"
    assert "CS102" in warning.message and "CS201" in warning.message
    assert course_code_warning(_parsed("CS 201"), "cs201") is None
    assert course_code_warning(_parsed("CS-201"), "CS201") is None
    assert course_code_warning(_parsed("CS–201"), "CS201") is None
    assert course_code_warning(_parsed("CS102"), None) is None
    assert course_code_warning(_parsed("CS102"), "  ") is None
    assert course_code_warning({"course": {}}, "CS201") is None
    assert course_code_warning({"course": {"code": "CS102"}}, "CS201") is not None


def test_preview_of_another_course_syllabus_warns(client, headers):
    def preview(code):
        body = {"title": "Data Structures", **({"code": code} if code else {})}
        course = client.post("/api/v1/courses", headers=headers, json=body).json()["id"]
        response = client.post(
            f"/api/v1/courses/{course}/syllabus:parse", headers=headers, json={"text": CS102}
        )
        assert response.status_code == 200, response.text
        return response.json()

    other = preview("CS201")
    [warning] = [w for w in other["warnings"] if w["code"] == "course_code_mismatch"]
    assert warning["blocking"] is False and "CS102" in warning["message"]
    for same in (preview("CS102"), preview(None)):
        assert not [w for w in same["warnings"] if w["code"] == "course_code_mismatch"]
