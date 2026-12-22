"""Source grounding of an AI-read syllabus keeps what the document says (14/12 test report).

The fixtures are real Gemini answers for two eval syllabi, replayed offline: the model
read them right, and the grounding check used to drop the CLOs, grades and topics of
the HUST PDF table, curly-quoted text and every credit count.
"""

from pathlib import Path

import pytest

from app.ingest import detect_media_type, extract_pages
from app.llm import FakeLLM
from app.syllabus import NotASyllabus, preview_syllabus, validate_syllabus
from app.syllabus.grounding import (
    PageIndex,
    _contains,
    _wrapped_in,
    grounded_pieces,
    written,
)
from app.syllabus.line_extract import _plain_schedule_weeks, _schedule_table_weeks
from app.syllabus.rows import (
    calendar_week_bound,
    is_exam_only_week,
    is_exam_title,
    is_review_title,
    repeats_by_design,
)

ROOT = Path(__file__).resolve().parents[1]


def _preview(name: str, suffix: str, answer_name: str = ""):
    path = ROOT / "eval/syllabus" / f"{name}{suffix}"
    data = path.read_bytes()
    pages = extract_pages(data, detect_media_type(path.name, data))
    fixture = ROOT / "tests/fixtures/syllabus_llm" / f"{answer_name or name}.json"
    answer = fixture.read_text(encoding="utf-8")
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


def test_hust_continuous_components_without_a_due_week_do_not_block_confirmation():
    # Attendance runs "Throughout the course"; the model read the quiz's "10 Weeks" as week 10.
    preview = _preview("14_hust_mi1122_giai_tich_2", ".pdf")
    assert [a["weight"] for a in preview["parsed"]["assessments"]] == [10, 10, 30, 50]
    assert [a.get("due") for a in preview["parsed"]["assessments"]] == [None, None, "week 9", "week 17"]
    notices = {(w["code"], w["path"]) for w in preview["warnings"] if not w["blocking"]}
    assert {
        ("missing_due", "assessments.0.due"),
        ("missing_due", "assessments.1.due"),
        ("ungrounded_field", "assessments.1.due"),
    } <= notices
    assert [w for w in preview["warnings"] if w["blocking"]] == []
    assert preview["can_confirm"]


def test_hust_week_cut_by_a_page_break_keeps_its_topics_and_repeated_chapter_headings():
    # Another Gemini answer for the same PDF: every week repeats its chapter heading, and
    # week 4 cites page 3 though its section "2.1 …" is the first line of page 4.
    preview = _preview("14_hust_mi1122_giai_tich_2", ".pdf", "14_hust_mi1122_giai_tich_2.chapters")
    weeks = {w["week"]: w["topics"] for w in preview["parsed"]["weeks"]}
    assert weeks[4] == [
        "Chương 2. Ứng dụng của phép tính vi phân trong hình học",
        "2.1. Ứng dụng trong hình học phẳng",
    ]
    # The heading stays in its chapter's first week only: one roadmap concept, not three.
    assert weeks[5] == ["2.2. Ứng dụng trong hình học không gian"]
    assert weeks[10][0] == "Chương 4. Tích phân đường"
    assert weeks[11] == ["4.2. Tích phân đường loại hai (TP đường của trường vectơ)"]
    assert not any(p.startswith("weeks.") for p in _blocking(preview, "ungrounded_field"))
    assert not _blocking(preview, "duplicate_topic")


def test_k12_topics_the_model_joined_with_their_chapter_are_split_back_into_page_text():
    # Gemini wrote "Chủ đề 11A - 1. Hệ điều hành" for "Chủ đề 11A (8 tiết): 1. Hệ điều hành
    # (1t); …": no week used to survive, so the whole schedule was empty.
    preview = _preview("12_k12_tin_hoc_11_gdtx", ".txt")
    weeks = preview["parsed"]["weeks"]
    assert len(weeks) == 18 and all(w["topics"] for w in weeks)
    assert weeks[0]["topics"] == ["Chủ đề 11A", "1. Hệ điều hành", "2. Thực hành sử dụng hệ điều hành"]
    assert not [p for p in _blocking(preview, "ungrounded_field") if p.startswith("weeks.")]
    assert weeks[1]["topics"][0] == "3. Phần mềm nguồn mở và phần mềm chạy trên Internet"
    # "Chủ đề 11A" stays in week 1 only; only lessons the model split in "(phần 1)", "(phần 2)"
    # are still in two weeks (spec 9.2), for the learner to fix.
    assert _blocking(preview, "duplicate_topic") == ["weeks.10", "weeks.12", "weeks.14"]


def test_k12_lesson_joined_with_its_chapter_keeps_the_lesson_line_whole():
    preview = _preview("31_k12_tieng_anh_10_hk1", ".txt")
    week4 = preview["parsed"]["weeks"][3]["topics"]
    assert week4 == [
        "Chương 1: Family Life",
        "Bài 4: Speaking & Listening - Sharing Home Duties (2 tiết)",
        "Bài 5: Writing & Looking Back - A Paragraph about Family Routines (2 tiết)",
    ]
    assert not _blocking(preview, "ungrounded_field")


def test_lectures_grouped_into_weeks_are_kept_as_estimates_to_check():
    # MIT 6.7220 numbers lectures, never weeks: all 12 weeks used to be dropped.
    preview = _preview("20_mit_6_7220_nonlinear_optimization", ".txt")
    weeks = preview["parsed"]["weeks"]
    assert [w["week"] for w in weeks] == list(range(1, 13))
    assert all(w["estimated"] and w["topics"] for w in weeks)
    assert {f"weeks.{i}" for i in range(12)} <= set(_blocking(preview, "ungrounded_field"))


def test_dated_exam_row_among_chapters_does_not_bound_the_final_week():
    # HUST MI2010: chapters are estimated weeks, the midterm row is "Tuần 9"; the final in
    # week 17 is not outside a schedule. Section "4.3 …" is on page 6, its week cites 5.
    preview = _preview("15_hust_mi2010_phuong_phap_tinh", ".pdf")
    assert not _blocking(preview, "due_outside_weeks")
    week6 = preview["parsed"]["weeks"][5]["topics"]
    assert "4.3 Định lý về sự tồn tại duy nhất của đa thức nội suy" in week6
    assert not [p for p in _blocking(preview, "ungrounded_field") if p.startswith("weeks.")]


@pytest.mark.parametrize(
    "value, page, pieces",
    [
        ("Chủ đề 11A - 1. Hệ điều hành", "Chủ đề 11A (8 tiết): 1. Hệ điều hành (1t);",
         ["Chủ đề 11A", "1. Hệ điều hành"]),
        ("Chủ đề 1. Dao động (Dao động điều hòa; Sóng dừng)",
         "Chủ đề 1: Dao động (14 tiết)\nDao động điều hòa; Sóng dừng",
         ["Chủ đề 1. Dao động", "Dao động điều hòa; Sóng dừng"]),
        # A count or a lone word is not a topic; words not on the page are never kept.
        ("Chương 2: Unit 2 - 2 tiết", "Chương 2: Unit 2 (8 tiết). Bài 1 (2 tiết)", ["Chương 2: Unit 2"]),
        ("Invented chapter - Made up lesson", "Something else entirely", []),
    ],
)
def test_grounded_pieces_keep_only_page_text(value, page, pieces):
    assert grounded_pieces(value, [page]) == pieces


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


@pytest.mark.parametrize(
    "title, heading",
    [
        ("Chương 2. Ứng dụng của phép tính vi phân trong hình học", True),
        ("Chapter 3: Trees", True),
        ("Part II - Concurrency", True),
        ("Chủ đề 11E-ICT", True),
        ("Chuyên đề 11.1. Trường hấp dẫn", True),
        ("2.1. Ứng dụng trong hình học phẳng", False),
        ("Part Introduction", False),
        ("Chapters of history", False),
    ],
)
def test_a_chapter_heading_repeats_over_its_weeks(title, heading):
    assert repeats_by_design(title) is heading


def test_calendar_schedule_ending_with_exam_week_allows_due_on_that_week():
    page = (
        "Week 1: Foundations\nWeek 2: Retrieval\nWeek 3: Graphs\nWeek 4: Midterm\n"
        "Midterm 100% Week 4"
    )
    data = {
        "course": {},
        "outcomes": [],
        "weeks": [
            {"week": 1, "topics": ["Foundations"], "readings": [], "source_page": 1, "estimated": False},
            {"week": 2, "topics": ["Retrieval"], "readings": [], "source_page": 1, "estimated": False},
            {"week": 3, "topics": ["Graphs"], "readings": [], "source_page": 1, "estimated": False},
            {"week": 4, "topics": ["Midterm"], "readings": [], "source_page": 1, "estimated": False},
        ],
        "assessments": [
            {"title": "Midterm", "weight": 100, "due": "week 4", "kind": "midterm", "source_page": 1}
        ],
        "textbooks": [],
    }
    preview = validate_syllabus(data, [page]).to_dict()
    assert not _blocking(preview, "due_outside_weeks")
    assert not is_exam_only_week([])
    assert calendar_week_bound(data["weeks"]) == 4


def test_wrapped_grounding_handles_long_paragraphs_without_recursion_error():
    words = [f"word{i}" for i in range(1200)]
    # Interleave a cell marker every 20 words so substring match fails and _wrapped_in runs.
    cells = [" ".join(words[i : i + 20]) + " | col" for i in range(0, len(words), 20)]
    page = "\n".join(cells)
    assert _wrapped_in(words, PageIndex.from_text(page)) is True


def test_deduplicated_grounded_pieces_in_same_week_do_not_warn_ungrounded():
    page = "Week 1: Chủ đề 11A (8 tiết): 1. Hệ điều hành (1t)"
    data = {
        "course": {},
        "outcomes": [],
        "weeks": [
            {
                "week": 1,
                "topics": ["Chủ đề 11A - 1. Hệ điều hành", "Chủ đề 11A - 2 tiết"],
                "readings": [],
                "source_page": 1,
                "estimated": False,
            }
        ],
        "assessments": [],
        "textbooks": [],
    }
    preview = validate_syllabus(data, [page]).to_dict()
    assert preview["parsed"]["weeks"][0]["topics"] == ["Chủ đề 11A", "1. Hệ điều hành"]
    assert not _blocking(preview, "ungrounded_field")


def test_grounded_pieces_bounds_long_comma_separated_lookahead_and_matches_valid_pieces(
    monkeypatch,
):
    from app.syllabus import grounding as grounding_mod

    max_checked_spans = 0
    checks = 0
    original = grounding_mod._contains_any

    def spy(candidate, pages):
        nonlocal max_checked_spans, checks
        checks += 1
        max_checked_spans = max(max_checked_spans, len(candidate.split(",")))
        return original(candidate, pages)

    monkeypatch.setattr(grounding_mod, "_contains_any", spy)

    items = [f"missing topic {i}" for i in range(25)]
    items[2] = "valid early topic"
    items[20] = "valid late topic"
    value = ", ".join(items)
    pages = ["Syllabus covers valid early topic and later valid late topic."]

    assert grounded_pieces(value, pages) == ["valid early topic", "valid late topic"]
    assert max_checked_spans <= grounding_mod._MAX_PIECE_SPANS
    assert checks < len(items) * (len(items) + 1) // 2


def test_grounded_pieces_wrapped_table_fallback_matches_when_substring_fails():
    pages = [
        "Introduction and overview without matching terms.",
        "Course covers binary search\nCLO1 | trees in practice. | PLO2",
    ]
    piece = "binary search trees in practice"
    needle = " ".join(piece.split()).casefold()
    assert all(needle not in PageIndex.from_text(p).folded for p in pages)
    assert grounded_pieces(f"Invented prefix - {piece}", pages) == [piece]


@pytest.mark.parametrize(
    "value, page, found",
    [
        # A glyph the font cannot map, a word split in two, an old-font "ƣ": still written.
        ("Có kỹ năng đánh giá và phân tích vấn đề.", "Có kỹ năng đánh giá và phân t ch vấn đề.", True),
        ("Design and analysis of algorithms", "Design and analysis of algori thms", True),
        ("Trường Đại học Công nghệ", "TRƢỜNG ĐẠI HỌC CÔNG NGHỆ", True),
        # A number is content, never a lost glyph; order and invented words still count.
        ("Chủ đề 11A - 1. Hệ điều hành", "Chủ đề 11A: Hệ điều hành và phần mềm", False),
        ("phân tích và đánh giá vấn đề kỹ năng", "Có kỹ năng đánh giá và phân tích vấn đề.", False),
        ("Quantum entanglement in distributed ledgers", "Data structures: stacks, queues, trees", False),
    ],
)
def test_written_tolerates_a_broken_text_layer_only(value, page, found):
    assert written(value, page) is found


def _outcome_answer(text: str, code: str = "") -> dict:
    return {
        "course": {},
        "outcomes": [{"code": code, "text": text, "bloom_level": "apply", "source_page": 1}],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
    }


def test_a_close_value_is_kept_for_review_and_an_invented_one_is_dropped():
    page = "8.1. Nắm được nguyên lý cơ bản của các hướng tiếp cận trong lập trình"
    close = validate_syllabus(
        _outcome_answer("Nắm vững nguyên lý cơ bản của lập trình hướng đối tượng", "8.1"), [page]
    ).to_dict()
    assert len(close["parsed"]["outcomes"]) == 1
    assert _blocking(close, "unverified_field") == ["outcomes.0"]
    assert "nguyên lý cơ bản" in close["warnings"][0]["message"]

    with pytest.raises(NotASyllabus):  # nothing grounded is left
        validate_syllabus(_outcome_answer("Thiết kế mạng nơ-ron học sâu cho thị giác máy"), [page])


def test_outcome_codes_count_as_the_page_writes_them():
    page = "8.1. Nắm được nguyên lý cơ bản của lập trình\nCĐR1.1 Trình bày được các kiến thức"
    for code, text in (("8.1", "Nắm được nguyên lý cơ bản của lập trình"),
                       ("CĐR1.1", "Trình bày được các kiến thức")):
        parsed = validate_syllabus(_outcome_answer(text, code), [page]).parsed
        assert parsed["outcomes"][0]["code"] == code
    with pytest.raises(NotASyllabus):  # "8.10" and "18.1" are other codes
        validate_syllabus(_outcome_answer("Nắm được nguyên lý cơ bản của lập trình", "8.10"), [page])


def test_week_numbers_of_a_schedule_table_without_cell_marks_are_grounded():
    # VNU INT2203: plain text puts each row's week number on its own line.
    page = "8.2 Lịch trình dạy cụ thể\nTuần Nội dung giảng dạy lý thuyết/thực hành\n1\n Đệ quy\n2\n Mảng\n"
    weeks = [
        {"week": n, "topics": [t], "readings": [], "source_page": 1, "estimated": False}
        for n, t in ((1, "Đệ quy"), (2, "Mảng"))
    ]
    data = {"course": {}, "outcomes": [], "weeks": weeks, "assessments": [], "textbooks": []}
    assert [w["week"] for w in validate_syllabus(data, [page]).parsed["weeks"]] == [1, 2]
    assert _plain_schedule_weeks([page + "3 Cây\n"]) == {1: {1, 2, 3}}
    assert _plain_schedule_weeks(["1 Lê Sỹ Vinh TS\n2 Phạm Bảo Sơn"]) == {}  # no schedule header


def test_a_weight_written_per_item_counts_in_total():
    page = "Bài tập cá nhân làm trên lớp 10-20 phút 2%/bài x 5 bài\nThi cuối kỳ 90%"
    data = {
        "course": {}, "outcomes": [], "weeks": [], "textbooks": [],
        "assessments": [
            {"title": "Bài tập cá nhân làm trên lớp 10-20 phút", "weight": 10, "kind": "quiz",
             "source_page": 1},
        ],
    }
    assert validate_syllabus(data, [page]).parsed["assessments"][0]["weight"] == 10


@pytest.mark.parametrize("cited", [1, 2])
def test_a_grading_row_a_page_break_cuts_keeps_its_title_weight_and_week(cited):
    # HUST MI2010 PDF: "Thi cuối kỳ | 50 | Tuần 17" ends page 2, "(Final Examination)"
    # starts page 3; the model may cite either page.
    pages = [
        "Hình thức đánh giá | Trọng số (%) | Thời điểm\nThi giữa kỳ | 50 | Tuần 9\nThi cuối kỳ | 50 | Tuần 17",
        "(Final Examination)\n6. Kế hoạch giảng dạy",
    ]
    data = {
        "course": {}, "outcomes": [], "weeks": [], "textbooks": [],
        "assessments": [
            {"title": "Thi cuối kỳ (Final Examination)", "weight": 50, "kind": "final",
             "due": "Week 17", "source_page": cited},
        ],
    }
    preview = validate_syllabus(data, pages).to_dict()
    final = preview["parsed"]["assessments"][0]
    assert (final["weight"], final["due"]) == (50, "Week 17")
    assert not _blocking(preview, "unverified_field")
    assert not _blocking(preview, "ungrounded_field")


def test_a_per_item_weight_a_page_break_cuts_counts_in_total():
    # Outside a parsed grading table, "2%/bài x" ends one page and "5 bài" starts the next.
    pages = ["Bài tập cá nhân làm trên lớp 10-20 phút 2%/bài x", "5 bài\nThi cuối kỳ 90%"]
    data = {
        "course": {}, "outcomes": [], "weeks": [], "textbooks": [],
        "assessments": [
            {"title": "Bài tập cá nhân làm trên lớp 10-20 phút", "weight": 10, "kind": "quiz",
             "source_page": 1},
        ],
    }
    assert validate_syllabus(data, pages).parsed["assessments"][0]["weight"] == 10


def test_a_recurring_case_study_row_is_not_a_duplicate_topic():
    # FIT@HCMUS CSC10014 teaching plan: "Case study" in weeks 4, 7 and 9 (#556).
    assert repeats_by_design("Case study")
    assert repeats_by_design("Nghiên cứu tình huống")
    assert not repeats_by_design("Case study: library management system")


def test_an_id_column_numbers_the_teaching_plan_weeks():
    # FIT@HCMUS CSC10014 "5. TEACHING PLAN" heads its week column "ID" (#556).
    page = "5. TEACHING PLAN\nID | Topic\n1 | Introduction to computational thinking\n2 | Decomposition"
    weeks = _schedule_table_weeks([page])
    assert [(w["week"], w["topics"]) for w in weeks] == [
        (1, ["Introduction to computational thinking"]),
        (2, ["Decomposition"]),
    ]


def test_split_first_word_and_trailing_digit_protection_in_written():
    assert written("algorithms for sorting data structures", "algori thms for sorting data structures")
    # A trailing digit must never be silently swallowed by the early return allowance.
    assert not written("algorithms for sorting data structures 9", "algorithms for sorting data structures 7")
    assert not written("algorithms for sorting data structures 9", "algorithms for sorting data structures")


def test_closest_passage_sliding_window_handles_repeats_and_late_match():
    from app.syllabus.grounding import closest_passage

    filler = " ".join(f"noise{i}" for i in range(40))
    page = f"{filler} alpha alpha alpha {filler} alpha beta gamma delta"
    share, passage = closest_passage("alpha beta gamma delta", page)
    assert share == 1.0
    assert passage == "alpha beta gamma delta"


def test_punctuation_only_code_does_not_match_empty_string():
    from app.syllabus.preview_validate import _code_on_page

    idx = PageIndex.from_text("CLO1: Understand data structures")
    assert not _code_on_page(":", idx)
    assert not _code_on_page("-", idx)
    assert _code_on_page("CLO1", idx)


def test_ground_sections_omits_orphaned_warning_and_uses_post_filter_indices():
    page = "Understand the fundamental principles of algorithms and complexity analysis."
    data = {
        "course": {},
        "outcomes": [
            {
                "code": "CLO99",  # ungrounded code -> dropped
                "text": "Understand the fundamental principles of data structures and complexity",
                "bloom_level": "understand",
                "source_page": 1,
            },
            {
                "code": "",
                "text": "Understand the fundamental principles of data structures and complexity",
                "bloom_level": "understand",
                "source_page": 1,
            },
        ],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
    }
    preview = validate_syllabus(data, [page]).to_dict()
    assert len(preview["parsed"]["outcomes"]) == 1
    assert _blocking(preview, "unverified_field") == ["outcomes.0"]
    assert _blocking(preview, "ungrounded_field") == ["outcomes.0"]


def test_deduplicate_chapter_headings_remaps_topic_warning_paths():
    from app.syllabus.preview_validate import Warning, _deduplicate_chapter_headings

    weeks = [
        {"week": 1, "topics": ["Chương 1. Đại số", "1.1 Ma trận"]},
        {"week": 2, "topics": ["Chương 1. Đại số", "1.2 Định thức"]},
    ]
    warnings = [
        Warning("unverified_field", "head", True, "weeks.1.topics.0"),
        Warning("unverified_field", "det", True, "weeks.1.topics.1"),
    ]
    _deduplicate_chapter_headings(weeks, warnings)
    assert weeks[1]["topics"] == ["1.2 Định thức"]
    assert [(w.message, w.path) for w in warnings] == [("det", "weeks.1.topics.0")]


def test_percent_each_ignores_footnote_star_on_next_line():
    page = "Midterm 50%\n* 2 hours allowed\nFinal 50%"
    data = {
        "course": {},
        "outcomes": [],
        "weeks": [],
        "textbooks": [],
        "assessments": [{"title": "Midterm", "weight": 100, "kind": "midterm", "source_page": 1}],
    }
    preview = validate_syllabus(data, [page]).to_dict()
    assert "weight" not in preview["parsed"]["assessments"][0]
    assert "assessments.0.weight" in _blocking(preview, "ungrounded_field")

    # Multiplier on same line with count on next line still matches.
    pages = ["Bài tập 2%/bài x\n5 bài\nThi cuối kỳ 90%"]
    data_ok = {
        "course": {},
        "outcomes": [],
        "weeks": [],
        "textbooks": [],
        "assessments": [{"title": "Bài tập", "weight": 10, "kind": "homework", "source_page": 1}],
    }
    assert validate_syllabus(data_ok, pages).parsed["assessments"][0]["weight"] == 10


def test_plain_schedule_weeks_survives_repeated_header_and_stops_at_section_boundary():
    pages = [
        "Tuần Nội dung giảng dạy\n1\n Đệ quy\n2\n Mảng",
        "Tuần Nội dung giảng dạy\n3\n Danh sách\nGrading\n1 Midterm\nTuần Nội dung giảng dạy\n1 Ôn tập",
    ]
    assert _plain_schedule_weeks(pages) == {1: {1, 2}, 2: {1, 3}}

    with_mark = [
        "Tuần Nội dung giảng dạy\n1\n Đệ quy\n◆ Tài liệu tham khảo\n2 Sách giáo khoa",
    ]
    assert _plain_schedule_weeks(with_mark) == {1: {1}}
