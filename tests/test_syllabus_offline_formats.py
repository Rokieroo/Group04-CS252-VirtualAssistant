"""Common syllabus layouts the offline parser used to miss (found by feeding varied
syllabi through the app): dated week rows, due weeks in an assessment's name, weights
without a colon, "LO1" outcomes, wrapped CLO lines and week numbers past the limit."""

from app.syllabus import preview_syllabus

HEADER = "ĐỀ CƯƠNG HỌC PHẦN\nTên học phần: Cấu trúc dữ liệu\nMã học phần: CS163\n"


def _weeks(preview):
    return [(w["week"], w["topics"]) for w in preview.parsed["weeks"]]


def test_week_rows_with_dates_in_parentheses_are_read():
    text = HEADER + (
        "Tuần 1 (07/09/2026 – 13/09/2026): Mảng động và độ phức tạp.\n"
        "Tuần 2 (14/09/2026 – 20/09/2026): Danh sách liên kết.\n"
        "Week 3 (Sep 21 - Sep 27): Stacks and queues.\n"
        "Tuần 4 (28/09/2026 – 04/10/2026)\n"
        "Cây nhị phân tìm kiếm.\n"
    )
    preview = preview_syllabus([text], None)
    assert _weeks(preview) == [
        (1, ["Mảng động và độ phức tạp."]),
        (2, ["Danh sách liên kết."]),
        (3, ["Stacks and queues."]),
        (4, ["Cây nhị phân tìm kiếm."]),
    ]
    assert preview.input_type == "detailed_weekly"
    assert "offline_unreadable" not in {w.code for w in preview.warnings}


def test_due_week_written_in_the_assessment_name_is_kept():
    text = HEADER + (
        "Tuần 1: Mảng động.\nTuần 2: Danh sách liên kết.\nTuần 6: Cây.\n"
        "- Kiểm tra giữa kỳ (tuần 6): 30%\n"
        "- Final exam (week 2): 30%\n"
        "- Bài tập về nhà: 40%\n"
    )
    preview = preview_syllabus([text], None)
    due = {a["title"]: a.get("due") for a in preview.parsed["assessments"]}
    assert due == {
        "Kiểm tra giữa kỳ (tuần 6)": "week 6",
        "Final exam (week 2)": "week 2",
        "Bài tập về nhà": None,
    }
    missing = [w.path for w in preview.warnings if w.code == "missing_due"]
    assert missing == ["assessments.2.due"]  # only the one that names no week


def test_weights_without_a_colon_are_assessments_and_prose_is_not():
    text = (
        "COURSE SYLLABUS: SE210 Software Testing\nCourse code: SE210\n"
        "Week 1: Unit testing.\nWeek 2: Coverage.\n"
        "Labs 30%\nMidterm exam 20%\nFinal project 50%\n"
        "About 90% of students pass this course\n"
        "Week 3 20%\n"
    )
    preview = preview_syllabus([text], None)
    assert [(a["title"], a["weight"]) for a in preview.parsed["assessments"]] == [
        ("Labs", 30.0),
        ("Midterm exam", 20.0),
        ("Final project", 50.0),
    ]
    assert "weights_sum" not in {w.code for w in preview.warnings}


def test_lo_codes_are_outcomes_but_the_vietnamese_word_lo_is_not():
    text = (
        "COURSE SYLLABUS: SE210 Software Testing\nCourse code: SE210\n"
        "LO1: Write unit tests with pytest.\n"
        "LO2 - Design test cases with boundary value analysis.\n"
        "Lo 3: lo lắng trước kỳ thi là bình thường.\n"
        "Week 1: Unit testing.\nWeek 2: Coverage.\n"
    )
    preview = preview_syllabus([text], None)
    assert [(o["code"], o["text"]) for o in preview.parsed["outcomes"]] == [
        ("LO1", "Write unit tests with pytest."),
        ("LO2", "Design test cases with boundary value analysis."),
    ]


def test_a_clo_wrapped_onto_the_next_line_is_joined():
    text = HEADER + (
        "- CLO1: Mô tả được kiến trúc tác tử thông minh và môi trường hoạt động của\n"
        "tác tử.\n"
        "CLO2:\n"
        "Cài đặt được thuật toán tìm kiếm theo chiều rộng và\n"
        "chiều sâu.\n"
        "Tuần 1: Giới thiệu.\nTuần 2: Tác tử.\n"
    )
    preview = preview_syllabus([text], None)
    assert [o["text"] for o in preview.parsed["outcomes"]] == [
        "Mô tả được kiến trúc tác tử thông minh và môi trường hoạt động của tác tử.",
        "Cài đặt được thuật toán tìm kiếm theo chiều rộng và chiều sâu.",
    ]


def test_tail_due_date_takes_precedence_over_week_in_title():
    text = HEADER + (
        "Tuần 1: Mảng động.\nTuần 6: Cây.\n"
        "- Kiểm tra giữa kỳ (tuần 6): 40% (15/10/2026)\n"
        "- Thi cuối kỳ: 60% (tuần 6)\n"
    )
    preview = preview_syllabus([text], None)
    due = {a["title"]: a.get("due") for a in preview.parsed["assessments"]}
    assert due["Kiểm tra giữa kỳ (tuần 6)"] == "15/10/2026"


def test_week_numbers_past_the_limit_are_skipped_not_a_server_error():
    text = HEADER + "".join(f"Tuần {n}: Chủ đề số {n}.\n" for n in range(1, 100))
    preview = preview_syllabus([text], None)  # used to raise InvalidSyllabusResponse (502)
    assert [w for w, _ in _weeks(preview)] == list(range(1, 53))


def test_hcmus_dotted_g_and_co_outcomes_are_extracted_offline_and_via_llm():
    import json

    from app.llm import FakeLLM

    pages = [
        (
            "COURSE SYLLABUS\nMTH251 - CALCULUS I\n"
            "Course ID: MTH251\nNumber of credits: 4\n"
            "Week 1: Functions and Models.\nWeek 2: Limits and Derivatives.\n"
        ),
        (
            "4. COURSE OUTCOMES\n"
            "CO | Description | I/T/U\n"
            "G1.1 | Understand four ways to represent a Function | I\n"
            "G1.2 | One-to-one functions and the Inverse of a Function. | I, T\n"
            "G3.1 | Understand the concept of Limits and Continuity. | I, T\n"
        ),
    ]
    offline = preview_syllabus(pages, None)
    assert [(o["code"], o["text"]) for o in offline.parsed["outcomes"]] == [
        ("G1.1", "Understand four ways to represent a Function"),
        ("G1.2", "One-to-one functions and the Inverse of a Function."),
        ("G3.1", "Understand the concept of Limits and Continuity."),
    ]

    llm_response = json.dumps(
        {
            "document_kind": "syllabus",
            "input_type": "detailed_weekly",
            "confidence": 0.95,
            "classification_reason": "Weekly schedule with course outcomes.",
            "guidance_message": "Da nhan dien de cuong theo tuan.",
            "course": {
                "code": "MTH251",
                "title": "CALCULUS I",
                "credits": 4,
                "term_start": None,
                "term_end": None,
                "language": "en",
                "source_page": 1,
            },
            "outcomes": [
                {
                    "code": "G1.1",
                    "text": "Understand four ways to represent a Function",
                    "bloom_level": "understand",
                    "source_page": 2,
                },
                {
                    "code": "G1.2",
                    "text": "One-to-one functions and the Inverse of a Function.",
                    "bloom_level": "understand",
                    "source_page": 2,
                },
                {
                    "code": "CLO1",
                    "text": "Invented outcome code not printed on page 2.",
                    "bloom_level": "understand",
                    "source_page": 2,
                },
            ],
            "weeks": [
                {
                    "week": 1,
                    "topics": ["Functions and Models"],
                    "readings": [],
                    "estimated": False,
                    "source_page": 1,
                },
                {
                    "week": 2,
                    "topics": ["Limits and Derivatives"],
                    "readings": [],
                    "estimated": False,
                    "source_page": 1,
                },
            ],
            "assessments": [],
            "textbooks": [],
            "program_courses": [],
            "program_edges": [],
        }
    )
    llm_preview = preview_syllabus(pages, FakeLLM({"": llm_response}))
    assert [(o["code"], o["text"]) for o in llm_preview.parsed["outcomes"]] == [
        ("G1.1", "Understand four ways to represent a Function"),
        ("G1.2", "One-to-one functions and the Inverse of a Function."),
    ]
    from app.syllabus.preview_validate import validate_syllabus

    checked = validate_syllabus(
        {
            "course": {"code": {"value": "MTH251", "source_page": 1}},
            "outcomes": [
                {
                    "code": "CLO1",
                    "text": "Understand four ways to represent a Function",
                    "bloom_level": "understand",
                    "source_page": 2,
                },
                {
                    "code": "G1",
                    "text": "Understand four ways to represent a Function",
                    "bloom_level": "understand",
                    "source_page": 2,
                },
            ],
            "weeks": [
                {"week": 1, "topics": ["Functions and Models"], "readings": [], "source_page": 1}
            ],
            "assessments": [],
            "textbooks": [],
        },
        pages,
    )
    assert checked.parsed["outcomes"] == []
    clo_warnings = [w for w in checked.warnings if w.code == "ungrounded_field" and "CLO code" in w.message]
    assert len(clo_warnings) == 2


def test_clo_noise_slash_levels_and_llm_anchors_for_co_and_dotted_codes():
    from app.syllabus.anchors import find_anchors as find_extract_anchors

    pages = [
        (
            "COURSE SYLLABUS\nMTH251 - CALCULUS I\n"
            "Course ID: MTH251\n"
            "Week 1: Functions.\nWeek 2: Limits.\n"
        ),
        (
            "4. COURSE OUTCOMES\n"
            "CO | Description | PLO | I/T/U\n"
            "CO1 | Apply derivative rules to model change. | LO1, LO10 | I/T/U\n"
            "G1.1.1 | Evaluate one-sided limits accurately. | PLO1.1, PLO2.1 | I/T\n"
        ),
    ]
    offline = preview_syllabus(pages, None)
    assert [(o["code"], o["text"]) for o in offline.parsed["outcomes"]] == [
        ("CO1", "Apply derivative rules to model change."),
        ("G1.1.1", "Evaluate one-sided limits accurately."),
    ]
    page_anchors = {a.page: a.clos for a in find_extract_anchors(pages)}
    assert {"CO1", "G1.1.1"} <= set(page_anchors.get(2, ()))

