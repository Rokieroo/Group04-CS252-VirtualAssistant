"""Source grounding of an AI-read syllabus keeps what the document says (14/12 test report).

The fixtures are real Gemini answers for two eval syllabi, replayed offline: the model
read them right, and the grounding check used to drop the CLOs, grades and topics of
the HUST PDF table, curly-quoted text and every credit count.
"""

from pathlib import Path

import pytest

from app.ingest import detect_media_type, extract_pages
from app.llm import FakeLLM
from app.syllabus import preview_syllabus
from app.syllabus.preview_models import _contains
from app.syllabus.rows import is_exam_title, is_review_title, repeats_by_design

ROOT = Path(__file__).resolve().parents[1]


def _preview(name: str, suffix: str):
    path = ROOT / "eval/syllabus" / f"{name}{suffix}"
    data = path.read_bytes()
    pages = extract_pages(data, detect_media_type(path.name, data))
    answer = (ROOT / "tests/fixtures/syllabus_llm" / f"{name}.json").read_text(encoding="utf-8")
    return preview_syllabus(pages, FakeLLM(responses={"": answer})).to_dict()


def _blocking(preview, code):
    return [w["path"] for w in preview["warnings"] if w["blocking"] and w["code"] == code]


def test_hust_pdf_table_keeps_wrapped_outcomes_grades_and_exam_weeks():
    preview = _preview("14_hust_mi1122_giai_tich_2", ".pdf")
    parsed = preview["parsed"]
    assert [o["code"] for o in parsed["outcomes"]] == ["CLO1", "CLO2", "CLO3"]
    assert parsed["outcomes"][0]["text"].endswith("công cụ của Giải tích II.")
    grades = {a["title"]: (a.get("weight"), a.get("due")) for a in parsed["assessments"]}
    assert grades["Thi giữa kỳ (Midterm Examination)"] == (30.0, "week 9")
    assert grades["Thi cuối kỳ (Final Examination)"] == (50.0, "week 17")
    assert sum(weight for weight, _ in grades.values()) == 100
    assert parsed["course"]["credits"]["value"] == 3
    assert "1.3. Cực trị của hàm số nhiều biến số" in parsed["weeks"][0]["topics"]
    assert not _blocking(preview, "weights_sum")
    # Four chapters in study order: a final in week 17 is not outside the schedule.
    assert not _blocking(preview, "due_outside_weeks")
    assert "course.credits" not in _blocking(preview, "ungrounded_field")


def test_outcomes_and_topics_syllabus_keeps_quoted_outcomes_books_and_review_rows():
    preview = _preview("21_apcs_cs201_computer_systems_programming", ".txt")
    parsed = preview["parsed"]
    assert len(parsed["outcomes"]) == 4  # "two's" is "two’s" on the page
    assert parsed["outcomes"][0]["text"].startswith("Explain common bit-level")
    assert {o["code"] for o in parsed["outcomes"]} == {""}  # LO1..LO4 are not on the page
    assert parsed["textbooks"][0]["title"] == "Computer Systems: A programmer's Perspective"
    assert parsed["course"]["credits"]["value"] == 4
    assert not _blocking(preview, "duplicate_topic")  # "Review" in two weeks


@pytest.mark.parametrize(
    "value, page, found",
    [
        ("Giải quyết vấn đề bằng tư duy, logic chặt chẽ.",
         "Giải quyết vấn đề bằng tư duy, logic\nCLO2 | chặt chẽ. | PLO6 | R", True),
        ("two's complement", "unsigned, two’s complement", True),
        # Words of the page in another order, or too far apart, are not the value.
        ("logic chặt chẽ tư duy", "tư duy, logic chặt chẽ", False),
        ("binary search trees", "binary " + "x " * 11 + "search trees", False),
        ("heap sort", "heap | x | sort", False),  # two words must be written together
        # A jump inside one line is not layout: "(14 tiết)" was left out on purpose.
        ("Dòng điện, mạch điện: Cường độ dòng điện",
         "Dòng điện, mạch điện (14 tiết): Cường độ dòng điện", False),
        ("Thi giữa kỳ (Midterm Examination)", "Thi giữa kỳ | 30 | Tuần 9 (Week 9)\n(Midterm Examination)", True),
    ],
)
def test_grounding_allows_interleaved_table_cells_only(value, page, found):
    assert _contains(value, page) is found


@pytest.mark.parametrize(
    "title, exam, review",
    [
        ("Midterm Exam", True, False),
        ("Review", False, True),
        ("Ôn tập giữa kỳ", False, True),
        ("Final review", False, True),
        ("Review of pointers", False, False),
        ("Recurrence Relations and Midterm Exam", False, False),
    ],
)
def test_rows_that_repeat_by_design(title, exam, review):
    assert (is_exam_title(title), is_review_title(title)) == (exam, review)
    assert repeats_by_design(title) is (exam or review)
