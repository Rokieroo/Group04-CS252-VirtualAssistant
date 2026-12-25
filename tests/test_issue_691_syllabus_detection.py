"""Valid syllabi the strict checks refused, and the documents they must still refuse (#691)."""

import json

import pytest

from app.ingest.pdf import is_garbled
from app.llm import FakeLLM
from app.syllabus import NotASyllabus, preview_syllabus
from app.syllabus.anchors import dated_rows, distinct_units, point_rows

TOPICS = ("Mảng và danh sách", "Ngăn xếp", "Cây nhị phân")


def reply(weeks=(), outcomes=(), assessments=()):
    return json.dumps({
        "document_kind": "syllabus", "course": {}, "textbooks": [],
        "outcomes": [{"code": None, "text": text, "source_page": 1} for text in outcomes],
        "weeks": [{"week": number, "topics": [topic], "source_page": 1, "estimated": estimated}
                  for number, topic, estimated in weeks],
        "assessments": [{"title": title, "kind": "other", "weight": weight, "source_page": 1}
                        for title, weight in assessments],
    })


def read(page, answer):
    return preview_syllabus([page], FakeLLM({"<document_text>": answer}))


@pytest.mark.parametrize("unit", ["Buổi", "Phần", "Chuyên đề", "Module", "Class", "Chương", "Session"])
def test_every_unit_word_makes_a_plan_with_and_without_the_model(unit):
    page = "Cấu trúc dữ liệu\n" + "\n".join(f"{unit} {n}: {t}" for n, t in enumerate(TOPICS, 1))
    assert distinct_units([page]) == 3
    weeks = [(n, topic, True) for n, topic in enumerate(TOPICS, 1)]
    for draft in (preview_syllabus([page]), read(page, reply(weeks=weeks))):
        assert [w["topics"] for w in draft.parsed["weeks"]] == [[t] for t in TOPICS]
        assert draft.can_confirm


def test_a_week_table_without_marks_is_a_weekly_schedule():
    draft = preview_syllabus(["Course plan\nWeek 1 Arrays\nWeek 2 Stacks\nTuần 3 Ứng dụng"])
    assert [w["topics"] for w in draft.parsed["weeks"]] == [["Arrays"], ["Stacks"], ["Ứng dụng"]]
    assert draft.input_type == "detailed_weekly"
    prose = preview_syllabus(["Course plan\nWeek 1 is an introduction.\nWeek 2 covers more."])
    assert prose.parsed["weeks"] == []


@pytest.mark.parametrize("rows, points", [
    (("Homework: 30 points", "Midterm exam (30 pts)", "Final exam | 40 points"), (30, 30, 40)),
    (("Bài tập: 3 điểm", "Giữa kỳ: 3 điểm", "Cuối kỳ: 4 điểm"), (3, 3, 4)),
    (("Quiz 1: 30 points", "Quiz 2 (30 pts)", "Final exam 40 points"), (30, 30, 40)),
    (("Lab 1: 3 điểm", "Lab 2: 3 điểm", "Cuối kỳ: 4 điểm"), (3, 3, 4)),
])
def test_grading_in_points_becomes_weights(rows, points):
    page = "\n".join(("Cấu trúc dữ liệu", "Đánh giá", *rows))
    titles = [title for _, title, _ in point_rows([page])]
    as_written = read(page, reply(assessments=zip(titles, points)))
    as_percent = read(page, reply(assessments=zip(titles, (30, 30, 40))))
    for draft in (preview_syllabus([page]), as_written, as_percent):
        assert [a["weight"] for a in draft.parsed["assessments"]] == [30, 30, 40]
        assert draft.can_confirm


def test_one_row_in_points_is_no_grading_scheme():
    page = "Course syllabus\nBài tập: 10 điểm\nBài tập: 10%\nCuối kỳ: 90%"
    answer = reply(assessments=[("Bài tập", 10), ("Cuối kỳ", 90)])
    assert [a["weight"] for a in read(page, answer).parsed["assessments"]] == [10, 90]


def test_a_real_percentage_beside_points_is_kept():
    page = "Course syllabus\nBài tập: 2 điểm\nGiữa kỳ: 3 điểm\nCuối kỳ: 5 điểm\nQuiz: 2%"
    answer = reply(assessments=[("Bài tập", 2), ("Giữa kỳ", 3), ("Cuối kỳ", 5), ("Quiz", 2)])
    draft = preview_syllabus([page], FakeLLM({"<document_text>": answer}))
    assert [a["weight"] for a in draft.parsed["assessments"]] == [20, 30, 50, 2]


@pytest.mark.parametrize("heading", ["Learning Objectives", "Mục tiêu môn học"])
def test_objectives_without_codes_are_enough(heading):
    outcomes = ("Explain arrays and lists", "Implement binary trees")
    page = "\n".join(("Data Structures", heading, *(f"- {o}" for o in outcomes)))
    draft = read(page, reply(outcomes=outcomes))
    assert [o["text"] for o in draft.parsed["outcomes"]] == list(outcomes)


@pytest.mark.parametrize("days", [
    ("Sep 7", "Wed Sep 9", "Sep 14th", "Sep 21"),
    ("7 September", "9 September", "14 September", "21 September"),
    ("07/09/2026", "09/09/2026", "14/09/2026", "21/09/2026"),
    ("9/7", "9/9", "9/14", "9/21"),  # month first, as 14 and 21 are no months
    ("2026-09-07:", "2026-09-09:", "2026-09-14:", "2026-09-21:"),
])
def test_a_schedule_by_date_is_grouped_into_weeks(days):
    schedule = "\n".join(f"{day} {t}" for day, t in zip(days, ("Arrays", "Lists", "Stacks", "Trees")))
    offline = preview_syllabus(["Course syllabus\n" + schedule])
    assert [(w["week"], w["topics"], w["estimated"]) for w in offline.parsed["weeks"]] == [
        (1, ["Arrays", "Lists"], True), (2, ["Stacks"], True), (3, ["Trees"], True)]
    weeks = [(1, "Arrays", True), (2, "Stacks", True), (3, "Trees", True)]
    draft = read("Data Structures\n" + schedule, reply(weeks=weeks))  # no heading at all
    assert len(draft.parsed["weeks"]) == 3


def test_a_schedule_by_date_runs_over_new_year():
    rows = dated_rows(["Dec 21 Trees\nDec 28 Graphs\nJan 4 Review"])
    assert [(day - rows[0][0]).days for day, _, _ in rows] == [0, 7, 14]


@pytest.mark.parametrize("grading, answer", [
    ("Week 1: Arrays\nHomework: 40%\nFinal exam: 60%",
     reply(weeks=[(1, "Arrays", False)], assessments=[("Homework", 40), ("Final exam", 60)])),
    ("Final exam: 100%", reply(assessments=[("Final exam", 100)])),
])
def test_a_titled_syllabus_may_have_one_week_or_one_exam(grading, answer):
    assert read("Course syllabus\n" + grading, answer).parsed["assessments"]
    with pytest.raises(NotASyllabus):  # the same rows on a deck are its rubric
        read("Trees\n" + grading, answer)


NO_SYLLABUS = {
    "one lecture": "Lecture 3: Trees\n07/09/2026\nBinary tree\nTraversal",
    "its objectives": "Lecture 3: Trees\nLearning objectives\n- Explain trees\n- Walk a tree",
    "its week": "Week 03\nLearning objectives\n- Explain trees\n- Walk a tree",
    "exam paper": "Final exam\nQuestion 1 (3 points) Arrays\nQuestion 2 (7 points) Trees",
    "problem sheet": "Cây nhị phân\nBài tập 1 (3 điểm)\nBài tập 2 (7 điểm)",
    "invoice": "Invoice 2026-09-07\nDue 2026-10-07\nPaid 2026-10-01\nTotal 300 USD",
    "report": "Report\n1.1 Intro\n1.2 Scope\n1.3 Method\nMarketing 3 plans",
}


@pytest.mark.parametrize("name", NO_SYLLABUS)
def test_what_is_plainly_no_syllabus_never_reaches_the_model(name):
    llm = FakeLLM({"<document_text>": reply(outcomes=("Explain trees", "Walk a tree"))})
    for client in (None, llm):
        with pytest.raises(NotASyllabus):
            preview_syllabus([NO_SYLLABUS[name]], client)
    assert llm.calls == 0


def test_the_model_still_turns_away_a_dated_page_that_is_no_syllabus():
    minutes = json.loads(reply(weeks=[(1, "Kickoff", True), (2, "Review", True)]))
    with pytest.raises(NotASyllabus, match="other"):
        read("Minutes\nSep 7 Kickoff\nSep 14 Review\nSep 21 Demo",
             json.dumps({**minutes, "document_kind": "other"}))


def test_a_few_broken_characters_do_not_spoil_a_long_document():
    page = "Tuần 1: Mảng\nTuần 2: Cây\n" + "Nội dung bài học. " * 60
    long = [page + "\ufffd"] * 10
    assert "garbled_text" not in {w.code for w in preview_syllabus(long).warnings}
    # One page a broken font spoiled is still reported, however long the rest is.
    spoiled = "H\x12c ph\x12n Tr\x12 tu\x12 nh\x12n t\x12o"
    assert "garbled_text" in {w.code for w in preview_syllabus([spoiled, *long]).warnings}
    assert is_garbled(spoiled) and not is_garbled(page + "\ufffd" * 9)
