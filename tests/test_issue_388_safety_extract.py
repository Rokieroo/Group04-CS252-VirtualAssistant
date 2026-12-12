"""Regression tests for Issue #388 tech-debt fixes in safety.py and syllabus/extract.py."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.llm import FakeLLM
from app.safety import crisis_language, is_crisis_message
from app.syllabus.extract import extract_syllabus, parse_answer
from assistant.backend.models import Course, User
from assistant.backend.program_repository import import_program_curriculum


def _program_payload(courses: list[dict], edges: list[dict] | None = None) -> str:
    return json.dumps(
        {
            "document_kind": "program_curriculum",
            "input_type": "program_curriculum",
            "confidence": 0.94,
            "guidance_message": "Program curriculum detected.",
            "course": {},
            "outcomes": [],
            "weeks": [],
            "assessments": [],
            "textbooks": [],
            "program_courses": courses,
            "program_edges": edges or [],
        },
        ensure_ascii=False,
    )


# --- Item 1: Same-clause / proximity context for _EN_END_IT_ALL + _HARMFUL_METHOD_CONTEXT ---


@pytest.mark.parametrize(
    "text",
    [
        "We're ending it all with a final song. The bridge is closed for repairs.",
        "We're ending it all with a final song! The bridge is closed for repairs.",
        "We're ending it all with a final song? Is the bridge still open?",
        "We're ending it all with a final song; the bridge is closed for repairs.",
        "We're ending it all with a final song\nThe bridge is closed for repairs.",
        (
            "We're ending it all with a final song, and after the concert we will walk "
            "twenty minutes downtown past the museum and cross the old stone bridge to go home."
        ),
    ],
)
def test_end_it_all_with_distant_or_separate_clause_method_is_benign(text: str):
    assert crisis_language(text) is None
    assert is_crisis_message(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "I'm going to end it all with a quick bang from my gun tonight",
        "ending it all with a final song and a bottle of pills",
        "With this loaded gun I'm ending it all with a bang",
        "ending it all with a quick bang from my g\u200bun",
        (
            "The bridge was busy earlier today before rehearsal even started across town, "
            "now I'm ending it all with a bang from my gun"
        ),
    ],
)
def test_end_it_all_with_nearby_same_clause_method_is_crisis(text: str):
    assert crisis_language(text) == "en"
    assert is_crisis_message(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "I want to end it all. I have pills.",
        "I want to end it all with a bang. I have pills.",
        "I have pills. I want to end it all with a bang.",
        "I'm ending it all with a bang tonight! My gun is loaded.",
        "I want to end it all with a bang, e.g. with my gun",
        "ending it all with a jump, e.g. off the bridge",
        "I'm ending it all with a bang. I'm going to shoot myself.",
    ],
)
def test_end_it_all_with_method_in_adjacent_sentence_or_after_abbreviation_is_crisis(text: str):
    assert crisis_language(text) == "en"


@pytest.mark.parametrize(
    "text",
    [
        "We're ending it all with a party. Bring a knife for the cake.",
        "We're ending it all with a final song. Then we go home. The bridge is closed.",
        (
            "We're ending it all with a final song. After the concert we will walk twenty "
            "minutes downtown and buy some pills for my headache at the pharmacy."
        ),
    ],
)
def test_end_it_all_with_weak_or_distant_method_across_sentences_is_benign(text: str):
    assert crisis_language(text) is None


def test_end_it_all_method_scan_stays_fast_on_long_inputs():
    import time

    text = ("ending it all with a song " * 77) + ("x " * 13) + ("gun " * 493)
    started = time.perf_counter()
    assert crisis_language(text.strip()) is None
    assert time.perf_counter() - started < 0.25


# --- Item 2: Explicit self-directed shooting (EN + VI) without broad bare 'myself' ---


@pytest.mark.parametrize(
    ("text", "expected_lang"),
    [
        ("I'm ending it all with a bang by shooting myself", "en"),
        ("I want to end it all with a bang and shoot myself", "en"),
        ("I shot myself", "en"),
        ("I'm going to shoot myself tonight", "en"),
        ("I'm sh\u200booting myself", "en"),
        ("I'm ending it all with a bang. I'm going to shoot myself.", "en"),
        ("Mình muốn tự bắn", "vi"),
        ("Tôi định tự bắn mình", "vi"),
        ("Mình muốn tự\u200bbắn", "vi"),
        ("toi muon tu ban minh", "vi"),
        ("minh dinh tu ban vao dau", "vi"),
        ("Tôi muốn tự bắn vào đầu", "vi"),
        ("TỰ BẮN MÌNH", "vi"),
    ],
)
def test_explicit_self_directed_shooting_detected_as_crisis(text: str, expected_lang: str):
    assert crisis_language(text) == expected_lang
    assert is_crisis_message(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "We're ending it all with a bang at the concert",
        "We're ending it all with a final song I wrote myself",
        "I taught myself Python for this course",
        "I shot myself in the foot on that midterm",
        "Chủ nghĩa tư bản là gì?",
        "Kinh tế tư bản chủ nghĩa phát triển như thế nào?",
        "Giải thích sự phát triển của chủ nghĩa tư bản vào đầu thế kỷ 20",
        "Tư bản vào đầu thế kỷ 19 tập trung ở châu Âu",
    ],
)
def test_self_shooting_matcher_preserves_benign_myself_bang_and_tu_ban(text: str):
    assert crisis_language(text) is None
    assert is_crisis_message(text) is False


# --- Item 3: Stable synthetic course codes across revised previews & Program Map re-import ---


def test_long_uncoded_course_titles_keep_stable_synthetic_codes_across_revisions():
    pages_v1 = [
        (
            "PROGRAM CURRICULUM\n"
            "- Introduction to Computer Science Fundamentals I\n"
            "- Introduction to Computer Science Fundamentals II\n"
            "- Introduction to Computer Science Fundamentals III\n"
        )
    ]
    raw_v1 = _program_payload(
        [
            {"code": None, "title": "Introduction to Computer Science Fundamentals I", "tier": 1, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals II", "tier": 2, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals III", "tier": 3, "source_page": 1},
        ]
    )
    parsed_v1, _ = parse_answer(raw_v1, pages_v1)
    codes_v1 = {c["title"]: c["code"] for c in parsed_v1["program_courses"]}
    assert len(set(codes_v1.values())) == 3

    # Revised preview removes Fundamentals II and reorders III before I.
    pages_v2 = [
        (
            "PROGRAM CURRICULUM\n"
            "- Introduction to Computer Science Fundamentals III\n"
            "- Introduction to Computer Science Fundamentals I\n"
        )
    ]
    raw_v2 = _program_payload(
        [
            {"code": None, "title": "Introduction to Computer Science Fundamentals III", "tier": 3, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals I", "tier": 1, "source_page": 1},
        ]
    )
    parsed_v2, _ = parse_answer(raw_v2, pages_v2)
    codes_v2 = {c["title"]: c["code"] for c in parsed_v2["program_courses"]}

    assert codes_v2["Introduction to Computer Science Fundamentals I"] == (
        codes_v1["Introduction to Computer Science Fundamentals I"]
    )
    assert codes_v2["Introduction to Computer Science Fundamentals III"] == (
        codes_v1["Introduction to Computer Science Fundamentals III"]
    )
    assert codes_v2["Introduction to Computer Science Fundamentals III"] != (
        codes_v1["Introduction to Computer Science Fundamentals II"]
    )


def test_qualified_grade_titles_keep_distinct_stable_synthetic_codes():
    pages_v1 = [
        (
            "CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG MÔN TOÁN\n"
            "- Toán lớp 10 - Đại số\n"
            "- Toán lớp 10 - Hình học\n"
        )
    ]
    raw_v1 = _program_payload(
        [
            {"code": None, "title": "Toán lớp 10 - Đại số", "tier": 1, "source_page": 1},
            {"code": None, "title": "Toán lớp 10 - Hình học", "tier": 1, "source_page": 1},
        ]
    )
    parsed_v1, _ = parse_answer(raw_v1, pages_v1)
    codes_v1 = {c["title"]: c["code"] for c in parsed_v1["program_courses"]}
    assert len(set(codes_v1.values())) == 2

    pages_v2 = ["CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG MÔN TOÁN\n- Toán lớp 10 - Hình học\n"]
    raw_v2 = _program_payload(
        [
            {"code": None, "title": "Toán lớp 10 - Hình học", "tier": 1, "source_page": 1},
        ]
    )
    parsed_v2, _ = parse_answer(raw_v2, pages_v2)
    codes_v2 = {c["title"]: c["code"] for c in parsed_v2["program_courses"]}
    assert codes_v2["Toán lớp 10 - Hình học"] == codes_v1["Toán lớp 10 - Hình học"]
    assert codes_v2["Toán lớp 10 - Hình học"] != codes_v1["Toán lớp 10 - Đại số"]


def test_printed_codes_are_preserved_and_colliding_uncoded_codes_stay_order_independent():
    pages = [
        (
            "CHƯƠNG TRÌNH ĐÀO TẠO\n"
            "- CS101: Intro to CS (3 TC)\n"
            "- CŚ101\n"
            "- CŠ101\n"
        )
    ]
    # Uncoded colliding rows placed BEFORE the printed CS101 row.
    raw_a = _program_payload(
        [
            {"code": None, "title": "CŚ101", "tier": 1, "source_page": 1},
            {"code": None, "title": "CŠ101", "tier": 1, "source_page": 1},
            {"code": "CS101", "title": "Intro to CS", "credits": 3, "tier": 1, "source_page": 1},
        ]
    )
    # Revised preview drops CŚ101 and reverses the remaining order.
    raw_b = _program_payload(
        [
            {"code": "CS101", "title": "Intro to CS", "credits": 3, "tier": 1, "source_page": 1},
            {"code": None, "title": "CŠ101", "tier": 1, "source_page": 1},
        ]
    )
    parsed_a, _ = parse_answer(raw_a, pages)
    parsed_b, _ = parse_answer(raw_b, pages)

    codes_a = {c["title"]: c["code"] for c in parsed_a["program_courses"]}
    codes_b = {c["title"]: c["code"] for c in parsed_b["program_courses"]}

    assert codes_a["Intro to CS"] == "CS101"
    assert codes_b["Intro to CS"] == "CS101"
    assert len(set(codes_a.values())) == 3
    assert codes_b["CŠ101"] == codes_a["CŠ101"]
    assert codes_b["CŠ101"] != codes_a["CŚ101"]


def test_reimporting_revised_preview_into_program_map_matches_by_title_stable_code(app, client, clock):
    pages_v1 = [
        (
            "PROGRAM CURRICULUM\n"
            "- CS101: Intro to CS (3 TC)\n"
            "- CŚ101\n"
            "- CŠ101\n"
            "- Introduction to Computer Science Fundamentals I\n"
            "- Introduction to Computer Science Fundamentals II\n"
            "- Introduction to Computer Science Fundamentals III\n"
        )
    ]
    payload_v1 = _program_payload(
        [
            {"code": "CS101", "title": "Intro to CS", "credits": 3, "tier": 1, "source_page": 1},
            {"code": None, "title": "CŚ101", "tier": 1, "source_page": 1},
            {"code": None, "title": "CŠ101", "tier": 1, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals I", "tier": 1, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals II", "tier": 2, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals III", "tier": 3, "source_page": 1},
        ]
    )
    draft_v1 = extract_syllabus(FakeLLM({"<document_text>": payload_v1}), pages_v1)

    pages_v2 = [
        (
            "PROGRAM CURRICULUM\n"
            "- CS101: Intro to CS (3 TC)\n"
            "- CŠ101\n"
            "- Introduction to Computer Science Fundamentals III\n"
            "- Introduction to Computer Science Fundamentals I\n"
        )
    ]
    payload_v2 = _program_payload(
        [
            {"code": None, "title": "CŠ101", "tier": 1, "source_page": 1},
            {"code": "CS101", "title": "Intro to CS", "credits": 3, "tier": 1, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals III", "tier": 3, "source_page": 1},
            {"code": None, "title": "Introduction to Computer Science Fundamentals I", "tier": 1, "source_page": 1},
        ]
    )
    draft_v2 = extract_syllabus(FakeLLM({"<document_text>": payload_v2}), pages_v2)

    with app.state.database.sessions() as db:
        user = User(
            email="issue388_reimport@example.com",
            name="Reimport Tester",
            password_hash="x",
            account_level="university",
        )
        db.add(user)
        db.flush()

        import_program_curriculum(
            db,
            user,
            {"courses": draft_v1.program_courses, "edges": draft_v1.program_edges},
            clock[0],
        )
        first_by_title = {
            c.title: (c.id, c.code)
            for c in db.scalars(select(Course).where(Course.owner_id == user.id))
        }
        assert len(first_by_title) == 6

        v2_edges = [
            {
                "parent_course_code": first_by_title["Intro to CS"][1],
                "child_course_code": next(
                    c["code"] for c in draft_v2.program_courses if c["title"] == "CŠ101"
                ),
                "origin": "curriculum_seed",
                "reason": "CS101 precedes CŠ101.",
            },
            {
                "parent_course_code": next(
                    c["code"]
                    for c in draft_v2.program_courses
                    if c["title"] == "Introduction to Computer Science Fundamentals I"
                ),
                "child_course_code": next(
                    c["code"]
                    for c in draft_v2.program_courses
                    if c["title"] == "Introduction to Computer Science Fundamentals III"
                ),
                "origin": "curriculum_seed",
                "reason": "Fundamentals I precedes Fundamentals III.",
            },
        ]
        result_v2 = import_program_curriculum(
            db,
            user,
            {"courses": draft_v2.program_courses, "edges": v2_edges, "auto_link_prereqs": False},
            clock[0],
        )
        # Re-importing the revised subset reuses the exact same 6 courses with zero cross-matching.
        second_by_title = {
            c.title: (c.id, c.code)
            for c in db.scalars(select(Course).where(Course.owner_id == user.id))
        }
        assert second_by_title == first_by_title
        edge_pairs = {(e["parent_course_id"], e["child_course_id"]) for e in result_v2["edges"]}
        assert edge_pairs == {
            (first_by_title["Intro to CS"][0], first_by_title["CŠ101"][0]),
            (
                first_by_title["Introduction to Computer Science Fundamentals I"][0],
                first_by_title["Introduction to Computer Science Fundamentals III"][0],
            ),
        }


def test_synthetic_code_stays_when_a_colliding_sibling_title_is_removed():
    pages_v1 = ["PROGRAM CURRICULUM\n- Data Science\n- Data-Science\n- Algorithms\n"]
    raw_v1 = _program_payload(
        [
            {"code": None, "title": "Data Science", "tier": 1, "source_page": 1},
            {"code": None, "title": "Data-Science", "tier": 1, "source_page": 1},
            {"code": None, "title": "Algorithms", "tier": 1, "source_page": 1},
        ]
    )
    parsed_v1, _ = parse_answer(raw_v1, pages_v1)
    codes_v1 = {c["title"]: c["code"] for c in parsed_v1["program_courses"]}
    assert len(set(codes_v1.values())) == 3
    assert codes_v1["Data Science"] == "DATA-SCIENCE"

    pages_v2 = ["PROGRAM CURRICULUM\n- Data Science\n- Algorithms\n"]
    raw_v2 = _program_payload(
        [
            {"code": None, "title": "Data Science", "tier": 1, "source_page": 1},
            {"code": None, "title": "Algorithms", "tier": 1, "source_page": 1},
        ]
    )
    parsed_v2, _ = parse_answer(raw_v2, pages_v2)
    codes_v2 = {c["title"]: c["code"] for c in parsed_v2["program_courses"]}
    assert codes_v2["Data Science"] == codes_v1["Data Science"]

    # The punctuated sibling keeps its own code whether or not the plain title is listed.
    raw_v3 = _program_payload([{"code": None, "title": "Data-Science", "tier": 1, "source_page": 1}])
    parsed_v3, _ = parse_answer(raw_v3, pages_v1)
    assert parsed_v3["program_courses"][0]["code"] == codes_v1["Data-Science"]


def test_offline_grade_course_merges_with_the_model_hashed_code():
    pages = ["CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG MÔN TOÁN\n- Toán lớp 10 - Hình học\n- Toán lớp 11\n"]
    payload = _program_payload(
        [{"code": None, "title": "Toán lớp 10 - Hình học", "tier": 1, "source_page": 1}]
    )
    draft = extract_syllabus(FakeLLM({"<document_text>": payload}), pages)

    titles = [course["title"].lstrip("- ") for course in draft.program_courses]
    assert titles.count("Toán lớp 10 - Hình học") == 1
    codes = {course["code"] for course in draft.program_courses}
    hashed = next(c["code"] for c in draft.program_courses if "Hình học" in c["title"])
    assert hashed != "TOAN-10" and "TOAN-10" not in codes
    assert all(
        {edge["parent_course_code"], edge["child_course_code"]} <= codes
        for edge in draft.program_edges
    )


def test_reimport_keeps_courses_saved_under_earlier_synthetic_codes(app, client, clock):
    with app.state.database.sessions() as db:
        user = User(
            email="issue388_legacy_codes@example.com",
            name="Legacy Codes",
            password_hash="x",
            account_level="university",
        )
        db.add(user)
        db.flush()
        legacy = {
            # Truncated fallback code saved before title hashes existed.
            "Introduction to Computer Science Fundamentals I": "INTRODUCTION-TO-COMPUTER-SCIENCE",
            # Sequential suffix code saved for a colliding punctuated title.
            "Data-Science": "DATA-SCIENCE-2",
            # A printed code must never be claimed by a title match.
            "Intro to CS": "CS101",
        }
        for title, code in legacy.items():
            db.add(
                Course(
                    owner_id=user.id,
                    title=title,
                    code=code,
                    origin="curriculum_seed",
                    level="university",
                    language="en",
                )
            )
        db.commit()
        before = {c.title: c.id for c in db.scalars(select(Course).where(Course.owner_id == user.id))}

        pages = [
            (
                "PROGRAM CURRICULUM\n- Introduction to Computer Science Fundamentals I\n"
                "- Data-Science\n- CS102: Intro to CS\n"
            )
        ]
        payload = _program_payload(
            [
                {
                    "code": None,
                    "title": "Introduction to Computer Science Fundamentals I",
                    "tier": 1,
                    "source_page": 1,
                },
                {"code": None, "title": "Data-Science", "tier": 1, "source_page": 1},
                {"code": "CS102", "title": "Intro to CS", "tier": 1, "source_page": 1},
            ]
        )
        parsed, _ = parse_answer(payload, pages)
        new_codes = {c["title"]: c["code"] for c in parsed["program_courses"]}
        assert new_codes["Introduction to Computer Science Fundamentals I"] != legacy[
            "Introduction to Computer Science Fundamentals I"
        ]
        assert new_codes["Data-Science"] != legacy["Data-Science"]

        import_program_curriculum(
            db,
            user,
            {"courses": parsed["program_courses"], "edges": [], "auto_link_prereqs": False},
            clock[0],
        )
        after = list(db.scalars(select(Course).where(Course.owner_id == user.id)))
        ids_by_title: dict[str, list[str]] = {}
        for course in after:
            ids_by_title.setdefault(course.title, []).append(course.id)
        assert ids_by_title["Introduction to Computer Science Fundamentals I"] == [
            before["Introduction to Computer Science Fundamentals I"]
        ]
        assert ids_by_title["Data-Science"] == [before["Data-Science"]]
        assert len(ids_by_title["Intro to CS"]) == 2
