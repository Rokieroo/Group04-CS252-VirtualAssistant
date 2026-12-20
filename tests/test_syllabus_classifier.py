"""Unit & integration tests for Issue #328 (PTH-06): 3-type classifier, GDPT THPT, and PDF fix."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.ingest import PdfFormat, detect_media_type, extract_pages
from app.llm import FakeLLM
from app.syllabus import (
    INPUT_TYPES,
    NotASyllabus,
    classify_syllabus_pages,
    extract_program_courses,
    extract_syllabus,
    preview_syllabus,
)

ROOT = Path(__file__).resolve().parents[1]
SYLLABI = ROOT / "eval" / "syllabus"

GDPT_2018_PACING = """BẢNG PHÂN PHỐI CHƯƠNG TRÌNH MÔN HỌC (GDPT 2018)
Môn: Tiếng Anh — Lớp: 10 — Học kỳ 1 (Tuần 1 - Tuần 10)
Chương 1: Family Life
- Bài 1: Getting Started & Household Chores (2 tiết)
- Bài 2: Language - Pronunciation /br/ and /kr/ (2 tiết)
Chương 2: Humans and the Environment
- Bài 1: Getting Started - Go Green Club (2 tiết)
Chương 3: Music and Culture
- Bài 1: Getting Started - Traditional and Modern Music (2 tiết)
"""

PROGRAM_CURRICULUM_TEXT = """CHƯƠNG TRÌNH ĐÀO TẠO NGÀNH CÔNG NGHỆ THÔNG TIN - KHÓA TUYỂN 2024
Trường Đại học Khoa học Tự nhiên, ĐHQG-HCM (Mã ngành: 7480201, 4 năm)
Kiến thức cơ sở ngành:
- CSC10012: Cơ sở lập trình (4 TC, BB)
- CSC10003: Phương pháp lập trình hướng đối tượng (4 TC, BB)
Prior-course: CSC10012
- CSC10004: Cấu trúc dữ liệu và giải thuật (4 TC, BB)
Prior-course: CSC10003
- CSC10006: Cơ sở dữ liệu (4 TC, BB)
- CSC10007: Hệ điều hành (4 TC, BB)
"""

GDPT_CURRICULUM_PAGES = [
    (
        "CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG MÔN TOÁN\n"
        "(Ban hành kèm theo Thông tư số 32/2018/TT-BGDĐT)\n"
        "Chương trình thực hiện từ lớp 1 đến lớp 12 theo ba cấp học."
    ),
    (
        "Cấp THPT gồm:\nToán lớp 10: Mệnh đề, Tập hợp, Hàm số.\n"
        "Toán lớp 11: Lượng giác, Dãy số, Đạo hàm.\n"
        "Toán lớp 12: Ứng dụng đạo hàm, Nguyên hàm - Tích phân."
    ),
]


def test_01_csc10014_pdf_strict_valid_and_readable(caplog):
    pdf_path = SYLLABI / "01_csc10014_problem_framing.pdf"
    raw = pdf_path.read_bytes()
    with caplog.at_level(logging.WARNING):
        reader = PdfReader(BytesIO(raw), strict=True)
    assert len(reader.pages) == 1
    assert not any("startxref" in r.message.lower() for r in caplog.records)

    pages = PdfFormat().read(raw)
    assert len(pages) == 1
    assert "CSC10014" in pages[0]
    assert "Week 1" in pages[0]


def test_all_16_real_syllabi_pass_gate_and_parse_offline():
    real_files = sorted(
        p
        for p in SYLLABI.glob("*.gold.json")
        if p.name[:2].isdigit() and 11 <= int(p.name[:2]) <= 26
    )
    assert len(real_files) == 16
    for gold_path in real_files:
        stem = gold_path.name.removesuffix(".gold.json")
        doc = next(
            gold_path.with_name(stem + ext)
            for ext in (".pdf", ".docx", ".txt")
            if gold_path.with_name(stem + ext).is_file()
        )
        data = doc.read_bytes()
        pages = extract_pages(data, detect_media_type(doc.name, data))

        # 1. With an LLM client, every real syllabus passes the gate into the model.
        llm = FakeLLM()
        with pytest.raises(NotASyllabus, match="the model found"):
            extract_syllabus(llm, pages)
        assert llm.calls == 1, f"{doc.name} blocked before LLM"

        # 2. Offline fallback also parses weeks or assessments without offline_unreadable.
        preview = preview_syllabus(pages, None)
        assert preview.input_type == "outcomes_or_topics", doc.name
        assert preview.guidance_message
        assert "offline_unreadable" not in {w.code for w in preview.warnings}, doc.name
        assert preview.parsed["weeks"] or preview.parsed["assessments"], doc.name


def test_lecture_slides_still_rejected():
    llm = FakeLLM()
    for slides in (
        ["Lecture 3: Binary search trees", "Insert and delete take O(log n)."],
        ["Week 1: Framing Systems\nAgenda: group formation and tools"],
        ["Binary trees are connected acyclic graphs."],
    ):
        with pytest.raises(NotASyllabus):
            preview_syllabus(slides, llm)
    assert llm.calls == 0


def test_three_type_classifier_accuracy_and_guidance():
    samples: list[tuple[list[str], str]] = []
    for gold_path in sorted(SYLLABI.glob("*.gold.json")):
        stem = gold_path.name.removesuffix(".gold.json")
        if not stem[:2].isdigit():
            continue
        doc = next(
            gold_path.with_name(stem + ext)
            for ext in (".pdf", ".docx", ".txt")
            if gold_path.with_name(stem + ext).is_file()
        )
        data = doc.read_bytes()
        pages = extract_pages(data, detect_media_type(doc.name, data))
        expected = json.loads(gold_path.read_text(encoding="utf-8"))["input_type"]
        samples.append((pages, expected))

    samples.append(([GDPT_2018_PACING], "outcomes_or_topics"))
    samples.append(([PROGRAM_CURRICULUM_TEXT], "program_curriculum"))
    samples.append((GDPT_CURRICULUM_PAGES, "program_curriculum"))

    correct = 0
    for pages, expected in samples:
        res = classify_syllabus_pages(pages)
        assert res.input_type in INPUT_TYPES
        assert 0.0 < res.confidence <= 1.0
        assert res.guidance_message.strip()
        if res.input_type == expected:
            correct += 1
    assert correct / len(samples) >= 0.9


def test_program_curriculum_extracts_cited_courses_and_edges():
    courses, edges = extract_program_courses([PROGRAM_CURRICULUM_TEXT])
    assert [c["code"] for c in courses] == [
        "CSC10012",
        "CSC10003",
        "CSC10004",
        "CSC10006",
        "CSC10007",
    ]
    assert all(c["source_page"] == 1 for c in courses)
    assert any(
        e["parent_course_code"] == "CSC10012" and e["child_course_code"] == "CSC10003"
        for e in edges
    )

    preview = preview_syllabus([PROGRAM_CURRICULUM_TEXT], None)
    assert preview.input_type == "program_curriculum"
    assert len(preview.program_courses) == 5
    assert "offline_unreadable" not in {w.code for w in preview.warnings}
    # Confirming would drop the courses and links, so it is refused until #329 saves them.
    assert "program_not_saved" in {w.code for w in preview.warnings}
    assert not preview.can_confirm

    # Scripted LLM extraction for program_curriculum preserves cited courses & edges.
    llm_payload = json.dumps(
        {
            "document_kind": "program_curriculum",
            "input_type": "program_curriculum",
            "confidence": 0.96,
            "classification_reason": "Multi-course degree curriculum.",
            "guidance_message": "Đã nhận diện khung chương trình đào tạo nhiều môn học.",
            "course": {"title": "CNTT 2024", "source_page": 1},
            "outcomes": [],
            "weeks": [],
            "assessments": [],
            "textbooks": [],
            "program_courses": [
                {"code": "CSC10012", "title": "Cơ sở lập trình", "credits": 4, "tier": 1, "source_page": 1},
                {"code": "CSC10004", "title": "Cấu trúc dữ liệu", "credits": 4, "tier": 2, "source_page": 1},
            ],
            "program_edges": [
                {
                    "parent_course_code": "CSC10012",
                    "child_course_code": "CSC10004",
                    "origin": "llm_inferred",
                    "reason": "Programming fundamentals precede data structures.",
                }
            ],
        },
        ensure_ascii=False,
    )
    draft = extract_syllabus(FakeLLM({"<document_text>": llm_payload}), [PROGRAM_CURRICULUM_TEXT])
    assert draft.input_type == "program_curriculum"
    assert len(draft.program_courses) == 2
    assert len(draft.program_edges) == 1
    assert not draft.blocking


def test_a_repeated_course_entry_is_the_course_its_prerequisite_line_is_about():
    pages = [("CHƯƠNG TRÌNH ĐÀO TẠO\n- CSC10003: Lập trình hướng đối tượng (4 TC)\n"
             "- CSC10012: Cơ sở lập trình (4 TC)\n- CSC10003: Lập trình hướng đối tượng (4 TC)\n"
             "Prior-course: CSC10012\n")]
    _, edges = extract_program_courses(pages)
    assert [(e["parent_course_code"], e["child_course_code"]) for e in edges] == [("CSC10012", "CSC10003")]


def test_chapter_headings_do_not_veto_a_curriculum_listing_five_courses():
    courses = "".join(f"- CSC1000{n}: Course number {n} (4 TC)\n" for n in range(1, 6))
    chapters = "".join(f"Chapter {n}: Part {n}\n" for n in range(1, 5))
    result = classify_syllabus_pages([f"CHƯƠNG TRÌNH ĐÀO TẠO\n{courses}{chapters}"])
    assert result.input_type == "program_curriculum"


def test_a_lecture_title_repeated_on_every_slide_is_one_unit():
    from app.syllabus.anchors import distinct_units, find_anchors, looks_like_syllabus
    slides = ["Lecture 3: Binary search trees\nInsert", "Lecture 3: Binary search trees\nDelete"]
    assert distinct_units(slides) == 1
    assert not looks_like_syllabus(find_anchors(slides), slides)
    assert distinct_units(["Chapter 1: Vectors", "Chapter 2: Matrices"]) == 2


def test_a_chapter_outline_with_estimated_weeks_passes_the_evidence_check():
    pages = ["Chapter 1: Vectors\nChapter 2: Matrices"]
    answer = json.dumps({"document_kind": "syllabus", "input_type": "outcomes_or_topics", "confidence": 0.8,
                         "guidance_message": "x", "course": {}, "outcomes": [], "assessments": [],
                         "textbooks": [], "program_courses": [], "program_edges": [],
                         "weeks": [{"week": 1, "topics": ["Vectors"], "estimated": True, "source_page": 1},
                                   {"week": 2, "topics": ["Matrices"], "estimated": True, "source_page": 1}]})
    draft = extract_syllabus(FakeLLM({"<document_text>": answer}), pages)
    assert [w["topics"] for w in draft.parsed["weeks"]] == [["Vectors"], ["Matrices"]]


def test_model_courses_must_be_written_on_their_page_and_edges_join_kept_courses():
    pages = [("CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG MÔN TOÁN\nToán lớp 10\nToán lớp 11\n"
             "- CSC10012: Cơ sở lập trình")]
    answer = json.dumps({
        "document_kind": "program_curriculum", "input_type": "program_curriculum", "confidence": 0.9,
        "guidance_message": "x", "course": {}, "outcomes": [], "weeks": [], "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": None, "title": "Toán lớp 10", "tier": 1, "source_page": 1},
            {"code": None, "title": "Toán lớp 11", "tier": 2, "source_page": 1},
            {"code": "CSC10012", "title": "Cơ sở lập trình", "tier": 1, "source_page": 1},
            {"code": "XYZ9999", "title": "Invented course", "tier": 2, "source_page": 1},
        ],
        "program_edges": [
            {"parent_course_code": "TOAN-10", "child_course_code": "TOAN-11", "origin": "curriculum_seed"},
            {"parent_course_code": "CSC10012", "child_course_code": "XYZ9999", "origin": "llm_inferred"},
        ]}, ensure_ascii=False)
    draft = extract_syllabus(FakeLLM({"<document_text>": answer}), pages)
    assert [c["code"] for c in draft.program_courses] == ["TOAN-10", "TOAN-11", "CSC10012"]
    assert draft.program_edges == [{"parent_course_code": "TOAN-10", "child_course_code": "TOAN-11",
                                    "origin": "llm_inferred", "reason": "TOAN-10 precedes TOAN-11."}]


def test_offline_fallback_edges_only_join_the_courses_shown():
    answer = json.dumps({
        "document_kind": "program_curriculum", "input_type": "program_curriculum", "confidence": 0.9,
        "guidance_message": "x", "course": {}, "outcomes": [], "weeks": [], "assessments": [],
        "textbooks": [], "program_edges": [],
        "program_courses": [
            {"code": "CSC10012", "title": "Cơ sở lập trình", "tier": 1, "source_page": 1},
            {"code": "CSC10004", "title": "Cấu trúc dữ liệu và giải thuật", "tier": 2, "source_page": 1},
        ]}, ensure_ascii=False)
    preview = preview_syllabus([PROGRAM_CURRICULUM_TEXT], FakeLLM({"<document_text>": answer}))
    codes = {c["code"] for c in preview.program_courses}
    assert codes == {"CSC10012", "CSC10004"}
    assert all({e["parent_course_code"], e["child_course_code"]} <= codes for e in preview.program_edges)


def test_a_chapter_table_ends_at_the_next_section():
    from app.syllabus.preview import _chapter_table_topics
    page = "CHAPTERS\n2\n|\nReview of Probability\n3\n|\nCollecting Data\nResources\n1\nIntroductory Statistics"
    assert [title for title, _ in _chapter_table_topics([page])] == ["Review of Probability", "Collecting Data"]


def test_gdpt_2018_thpt_lesson_pacing_offline():
    preview = preview_syllabus([GDPT_2018_PACING], None)
    assert preview.input_type == "outcomes_or_topics"
    assert preview.parsed["course"]["title"]["value"].startswith("Tiếng Anh")
    # Chapters 2 and 3 restart at "Bài 1"; their lessons still get weeks of their own.
    assert [w["topics"][0][:20] for w in preview.parsed["weeks"]] == [
        "Getting Started & Ho", "Language - Pronuncia", "Getting Started - Go", "Getting Started - Tr"]
    assert all(w["estimated"] is True for w in preview.parsed["weeks"])
    assert not any(w.code == "unverified_estimate" and w.blocking for w in preview.warnings)
    assert preview.can_confirm


def test_api_syllabus_parse_returns_classifier_fields(client, headers):
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Tiếng Anh 10"}).json()["id"]
    resp = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        headers=headers,
        json={"text": GDPT_2018_PACING},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["input_type"] == "outcomes_or_topics"
    assert 0.0 < body["confidence"] <= 1.0
    assert body["guidance_message"]
    assert body["can_confirm"] is True
    assert body["program_courses"] == []

    cur_resp = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        headers=headers,
        json={"text": PROGRAM_CURRICULUM_TEXT},
    )
    assert cur_resp.status_code == 200, cur_resp.text
    cur_body = cur_resp.json()
    assert cur_body["input_type"] == "program_curriculum"
    assert len(cur_body["program_courses"]) == 5
    assert cur_body["can_confirm"] is False


def test_eval_run_syllabus_classification_summary():
    spec = importlib.util.spec_from_file_location("run_syllabus_mod", ROOT / "eval" / "run_syllabus.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    summary = mod.classification_summary(
        [
            ("detailed_weekly", "detailed_weekly"),
            ("outcomes_or_topics", "outcomes_or_topics"),
            ("program_curriculum", "program_curriculum"),
            ("outcomes_or_topics", "detailed_weekly"),
        ]
    )
    assert summary["correct"] == 3
    assert summary["total"] == 4
    assert summary["accuracy"] == 0.75
    assert summary["per_type"]["program_curriculum"]["accuracy"] == 1.0


def test_offline_eval_fails_when_only_unreadable_drafts_are_returned(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("run_syllabus_mod", ROOT / "eval" / "run_syllabus.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    (tmp_path / "sample.txt").write_text("Syllabus\nOverview of this seminar\n", encoding="utf-8")
    (tmp_path / "sample.gold.json").write_text(
        json.dumps({"id": "SYL-99", "input_type": "outcomes_or_topics", "weeks": [], "assessments": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["run_syllabus.py", "--offline", "--dir", str(tmp_path)])
    assert mod.main() == 1


def test_grade_course_codes_use_each_units_own_subject():
    from app.syllabus.classifier import grade_course_code

    pages = [
        (
            "CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG\n"
            "Toán lớp 10: Đại số và hình học\n"
            "Toán lớp 11: Lượng giác và đạo hàm\n"
            "Vật lý lớp 10: Cơ học\n"
            "Vật lý lớp 11: Dao động và sóng\n"
        )
    ]
    assert grade_course_code("Toán lớp 10", pages) == "TOAN-10"
    assert grade_course_code("Vật lý lớp 10", pages) == "LY-10"

    courses, edges = extract_program_courses(pages)
    assert [c["code"] for c in courses] == ["LY-10", "LY-11", "TOAN-10", "TOAN-11"]
    assert [(e["parent_course_code"], e["child_course_code"]) for e in edges] == [
        ("LY-10", "LY-11"),
        ("TOAN-10", "TOAN-11"),
    ]


def test_uncoded_non_grade_model_courses_get_stable_ids():
    pages = ["PROGRAM CURRICULUM\n- Introduction to Programming\n- Data Structures"]
    answer = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.9,
        "guidance_message": "x",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": None, "title": "Introduction to Programming", "tier": 1, "source_page": 1},
            {"code": None, "title": "Data Structures", "tier": 2, "source_page": 1},
        ],
        "program_edges": [],
    })
    draft = extract_syllabus(FakeLLM({"<document_text>": answer}), pages)
    assert [c["code"] for c in draft.program_courses] == [
        "INTRODUCTION-TO-PROGRAMMING",
        "DATA-STRUCTURES",
    ]


def test_repeated_lesson_titles_across_chapters_do_not_block_confirmation():
    from app.syllabus.preview import validate_syllabus

    text = (
        "Môn: Tiếng Anh 10\n"
        "Chương 1: Unit 1\n"
        "- Bài 1: Getting Started (2 tiết)\n"
        "- Bài 2: Language (2 tiết)\n"
        "Chương 2: Unit 2\n"
        "- Bài 1: Getting Started (2 tiết)\n"
        "- Bài 2: Language (2 tiết)\n"
    )
    preview = preview_syllabus([text], None)
    assert len(preview.parsed["weeks"]) == 4
    assert not any(w.code == "duplicate_topic" for w in preview.warnings)
    assert preview.can_confirm

    # Adding another duplicate still raises duplicate_topic.
    edited = json.loads(json.dumps(preview.parsed))
    edited["weeks"].append(
        {
            "week": 5,
            "topics": list(preview.parsed["weeks"][0]["topics"]),
            "source_page": 1,
            "estimated": True,
        }
    )
    revalidated = validate_syllabus(edited, [text])
    assert any(w.code == "duplicate_topic" for w in revalidated.warnings)
    assert not revalidated.can_confirm

    # Repeating the same topic within a single chapter still blocks confirmation.
    same_chapter = (
        "Môn: Tiếng Anh 10\n"
        "Chương 1: Unit 1\n"
        "- Bài 1: Getting Started (2 tiết)\n"
        "- Bài 2: Getting Started (2 tiết)\n"
    )
    bad_preview = preview_syllabus([same_chapter], None)
    assert any(w.code == "duplicate_topic" for w in bad_preview.warnings)
    assert not bad_preview.can_confirm


def test_bullet_prefixed_weekly_lines_parse_offline():
    text = (
        "# Kế hoạch môn Toán 11\n"
        "- Tuần 1: Bài 1. Giá trị lượng giác của góc lượng giác.\n"
        "- Tuần 2: Bài 2. Công thức lượng giác.\n"
    )
    preview = preview_syllabus([text], None)
    assert preview.input_type == "detailed_weekly"
    assert [w["week"] for w in preview.parsed["weeks"]] == [1, 2]
    assert all(not w["estimated"] for w in preview.parsed["weeks"])
    assert not any(w.code == "offline_unreadable" for w in preview.warnings)


def test_hyphenated_unit_suffixes_count_as_distinct_units():
    from app.syllabus.anchors import distinct_units, find_anchors, looks_like_syllabus

    pages = ["Chapter 1-a: Vectors\nChapter 1-b: Matrices"]
    assert distinct_units(pages) == 2
    assert looks_like_syllabus(find_anchors(pages), pages)


def test_unsupported_program_course_credits_are_cleared():
    pages = ["CHƯƠNG TRÌNH ĐÀO TẠO\n- CSC10012: Cơ sở lập trình (4 TC)\n- CSC10004: Cấu trúc dữ liệu (4 TC)"]
    answer = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.9,
        "guidance_message": "x",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": "CSC10012", "title": "Cơ sở lập trình", "credits": 4, "tier": 1, "source_page": 1},
            {"code": "CSC10004", "title": "Cấu trúc dữ liệu", "credits": 12, "tier": 2, "source_page": 1},
        ],
        "program_edges": [],
    }, ensure_ascii=False)
    draft = extract_syllabus(FakeLLM({"<document_text>": answer}), pages)
    by_code = {c["code"]: c["credits"] for c in draft.program_courses}
    assert by_code == {"CSC10012": 4, "CSC10004": None}


def test_bullet_prefixed_weekly_rows_preserve_assessments():
    text = (
        "# Course Schedule\n"
        "- Week 1: Midterm | 30% | Week 1\n"
        "- Week 2: Final | 70% | Week 2\n"
    )
    preview = preview_syllabus([text], None)
    assert [w["week"] for w in preview.parsed["weeks"]] == [1, 2]
    assert [a["weight"] for a in preview.parsed["assessments"]] == [30.0, 70.0]
    assert preview.can_confirm


def test_weekly_topic_percentage_is_not_treated_as_assessment():
    text = (
        "# Course Schedule\n"
        "Week 1: 95% confidence intervals\n"
        "Week 2: Hypothesis tests\n"
    )
    preview = preview_syllabus([text], None)
    assert [w["week"] for w in preview.parsed["weeks"]] == [1, 2]
    assert preview.parsed["assessments"] == []
    assert preview.can_confirm


def test_extract_syllabus_uses_32k_max_tokens_budget():
    from app.syllabus.extract import SYLLABUS_MAX_TOKENS

    captured: dict[str, int] = {}

    class RecordingLLM(FakeLLM):
        def complete(self, prompt: str, **kwargs):
            captured["max_tokens"] = kwargs.get("max_tokens", 0)
            return super().complete(prompt, **kwargs)

    pages = [
        "ĐỀ CƯƠNG HỌC PHẦN CSC10014\nCLO1: Identify stakeholders\nWeek 1: Intro\nWeek 2: Framing"
    ]
    payload = json.dumps({
        "document_kind": "syllabus",
        "input_type": "detailed_weekly",
        "confidence": 0.95,
        "guidance_message": "x",
        "course": {"code": "CSC10014", "title": "CSC10014", "source_page": 1},
        "outcomes": [{"code": "CLO1", "text": "Identify stakeholders", "bloom_level": "apply", "source_page": 1}],
        "weeks": [
            {"week": 1, "topics": ["Intro"], "readings": [], "estimated": False, "source_page": 1},
            {"week": 2, "topics": ["Framing"], "readings": [], "estimated": False, "source_page": 1},
        ],
        "assessments": [],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    })
    extract_syllabus(RecordingLLM({"<document_text>": payload}), pages)
    assert SYLLABUS_MAX_TOKENS == 32768
    assert captured["max_tokens"] == 32768


def test_gdpt_multi_grade_curriculum_accepts_synthesized_grade_titles_and_codes():
    from app.ingest import TextFormat
    from app.syllabus.classifier import is_grade_title_grounded

    pages = TextFormat().read((SYLLABI / "30_k12_toan_gdpt2018_curriculum.txt").read_bytes())
    page9_idx = next(i for i, p in enumerate(pages, 1) if "LỚP 11" in p and "Lớp 12" not in p and "LỚP 12" not in p)

    assert is_grade_title_grounded("Toán lớp 10", pages[0], pages)
    assert not is_grade_title_grounded("Vật lí lớp 10", pages[0], pages)
    assert not is_grade_title_grounded("Toán lớp 12", pages[page9_idx - 1], pages)
    assert not is_grade_title_grounded("Toán lớp 10 lượng tử nâng cao", pages[0], pages)

    synthesized = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.94,
        "classification_reason": "Multi-grade GDPT 2018 Math curriculum.",
        "guidance_message": "Đã nhận diện khung chương trình GDPT 2018.",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": "TOAN10", "title": "Toán lớp 10", "credits": None, "tier": 1, "source_page": 1},
            {"code": "TOAN11", "title": "Toán lớp 11", "credits": None, "tier": 2, "source_page": 1},
            {"code": "TOAN12", "title": "Toán lớp 12", "credits": None, "tier": 3, "source_page": 1},
        ],
        "program_edges": [
            {"parent_course_code": "TOAN10", "child_course_code": "TOAN11", "origin": "llm_inferred", "reason": "Sequential grades"},
        ],
    }, ensure_ascii=False)
    draft = extract_syllabus(FakeLLM({"<document_text>": synthesized}), pages)
    assert draft.input_type == "program_curriculum"
    assert [c["code"] for c in draft.program_courses] == ["TOAN-10", "TOAN-11", "TOAN-12"]
    assert draft.program_edges == [
        {
            "parent_course_code": "TOAN-10",
            "child_course_code": "TOAN-11",
            "origin": "llm_inferred",
            "reason": "Sequential grades",
        }
    ]

    empty_courses = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.9,
        "guidance_message": "Đã nhận diện khung chương trình GDPT 2018.",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    })
    fallback_draft = extract_syllabus(FakeLLM({"<document_text>": empty_courses}), pages)
    assert [c["code"] for c in fallback_draft.program_courses] == ["TOAN-10", "TOAN-11", "TOAN-12"]
    assert [(e["parent_course_code"], e["child_course_code"]) for e in fallback_draft.program_edges] == [
        ("TOAN-10", "TOAN-11"),
        ("TOAN-11", "TOAN-12"),
    ]


def test_gdtx_single_grade_guide_without_clo_or_weights_is_accepted():
    from app.ingest import TextFormat
    from app.syllabus import InvalidSyllabusResponse

    pages = TextFormat().read((SYLLABI / "13_k12_vat_ly_11_gdtx.txt").read_bytes())
    payload = json.dumps({
        "document_kind": "syllabus",
        "input_type": "outcomes_or_topics",
        "confidence": 0.89,
        "classification_reason": "Single-grade GDTX physics teaching guide.",
        "guidance_message": "Đã nhận diện tài liệu theo chủ đề.",
        "course": {"code": None, "title": "VẬT LÍ", "credits": None, "term_start": None, "term_end": None, "language": "vi", "source_page": 1},
        "outcomes": [
            {"code": None, "text": "CHỦ ĐỀ 3. ĐIỆN TRƯỜNG", "bloom_level": "understand", "source_page": 1},
            {"code": None, "text": "SÓNG", "bloom_level": "apply", "source_page": 1},
        ],
        "weeks": [],
        "assessments": [
            {"title": "kiểm tra giữa kì", "kind": "midterm", "weight": None, "due_week": None, "due_date": None, "source_page": 3},
            {"title": "cuối kì", "kind": "final", "weight": None, "due_week": None, "due_date": None, "source_page": 3},
        ],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    }, ensure_ascii=False)
    draft = extract_syllabus(FakeLLM({"<document_text>": payload}), pages)
    assert draft.input_type == "outcomes_or_topics"
    assert len(draft.parsed["outcomes"]) == 2
    assert len(draft.parsed["assessments"]) == 2

    # Uncoded invented outcomes on a bare "GDPT 2018" page must NOT count as evidence.
    bare_gdpt = ["GDPT 2018\nThông tin chung"]
    invented_payload = json.dumps({
        "document_kind": "syllabus",
        "input_type": "outcomes_or_topics",
        "confidence": 0.8,
        "guidance_message": "x",
        "course": {},
        "outcomes": [
            {"code": None, "text": "Invented outcome A", "bloom_level": "understand", "source_page": 1},
            {"code": None, "text": "Invented outcome B", "bloom_level": "apply", "source_page": 1},
        ],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    })
    with pytest.raises(NotASyllabus):
        extract_syllabus(FakeLLM({"<document_text>": invented_payload}), bare_gdpt)
    with pytest.raises((NotASyllabus, InvalidSyllabusResponse)):
        preview_syllabus(bare_gdpt, FakeLLM({"<document_text>": invented_payload}))

    # A single-week lecture slide deck without GDPT heading or >= 2 units must still be rejected.
    slides = [
        "Week 1: Problem framing\nObjectives: Understand actors and frame goals\nDeliverable: Write a brief"
    ]
    slide_payload = json.dumps({
        "document_kind": "syllabus",
        "input_type": "outcomes_or_topics",
        "confidence": 0.7,
        "guidance_message": "x",
        "course": {},
        "outcomes": [
            {"code": None, "text": "Understand actors", "bloom_level": "understand", "source_page": 1},
            {"code": None, "text": "frame goals", "bloom_level": "apply", "source_page": 1},
        ],
        "weeks": [{"week": 1, "topics": ["Problem framing"], "readings": [], "estimated": False, "source_page": 1}],
        "assessments": [],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    })
    with pytest.raises(NotASyllabus):
        extract_syllabus(FakeLLM({"<document_text>": slide_payload}), slides)


def test_preview_and_api_gdtx_uncoded_outcomes_only_parity(client, headers, monkeypatch):
    from app.ingest import TextFormat
    from assistant.backend import routes_core

    pages = TextFormat().read((SYLLABI / "13_k12_vat_ly_11_gdtx.txt").read_bytes())
    payload = json.dumps({
        "document_kind": "syllabus",
        "input_type": "outcomes_or_topics",
        "confidence": 0.9,
        "classification_reason": "Single-grade GDTX physics guide with grounded uncoded outcomes.",
        "guidance_message": "Đã nhận diện tài liệu theo chủ đề.",
        "course": {"code": None, "title": "VẬT LÍ", "credits": None, "term_start": None, "term_end": None, "language": "vi", "source_page": 1},
        "outcomes": [
            {"code": None, "text": "DAO ĐỘNG", "bloom_level": "understand", "source_page": 1},
            {"code": None, "text": "CHỦ ĐỀ 3. ĐIỆN TRƯỜNG", "bloom_level": "apply", "source_page": 1},
        ],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    }, ensure_ascii=False)

    preview = preview_syllabus(pages, FakeLLM({"<document_text>": payload}))
    assert preview.input_type == "outcomes_or_topics"
    assert [(o["code"], o["text"]) for o in preview.parsed["outcomes"]] == [
        ("", "DAO ĐỘNG"),
        ("", "CHỦ ĐỀ 3. ĐIỆN TRƯỜNG"),
    ]

    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Vật lí 11"}).json()["id"]
    monkeypatch.setattr(routes_core, "get_client", lambda: FakeLLM({"<document_text>": payload}))
    resp = client.post(
        f"/api/v1/courses/{course_id}/syllabus:parse",
        headers=headers,
        json={"text": "\n".join(pages), "use_llm": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["parsed"]["outcomes"]) == 2
    assert all(isinstance(o["code"], str) for o in body["parsed"]["outcomes"])

    # Saving explicit empty code="" preserves "" on the persisted outcome; omitted code keeps CLO1 default.
    saved = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": "\n".join(pages),
            "learning_outcomes": [
                {"code": "", "description": "DAO ĐỘNG"},
                {"description": "CHỦ ĐỀ 3. ĐIỆN TRƯỜNG"},
            ],
        },
    )
    assert saved.status_code == 201, saved.text
    assert [(o["code"], o["description"]) for o in saved.json()["learning_outcomes"]] == [
        ("", "DAO ĐỘNG"),
        ("CLO2", "CHỦ ĐỀ 3. ĐIỆN TRƯỜNG"),
    ]
    fetched = client.get(f"/api/v1/courses/{course_id}/syllabus", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert [(o["code"], o["description"]) for o in fetched.json()["learning_outcomes"]] == [
        ("", "DAO ĐỘNG"),
        ("CLO2", "CHỦ ĐỀ 3. ĐIỆN TRƯỜNG"),
    ]


def test_preview_and_api_sparse_program_curriculum_fallback_parity(client, headers, monkeypatch):
    from app.ingest import TextFormat
    from app.syllabus import InvalidSyllabusResponse
    from assistant.backend import routes_core

    pages = TextFormat().read((SYLLABI / "30_k12_toan_gdpt2018_curriculum.txt").read_bytes())
    sparse_program = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.9,
        "guidance_message": "Đã nhận diện khung chương trình GDPT 2018.",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [],
        "program_edges": [],
    }, ensure_ascii=False)

    preview = preview_syllabus(pages, FakeLLM({"<document_text>": sparse_program}))
    assert preview.input_type == "program_curriculum"
    assert [c["code"] for c in preview.program_courses] == ["TOAN-10", "TOAN-11", "TOAN-12"]
    assert [(e["parent_course_code"], e["child_course_code"]) for e in preview.program_edges] == [
        ("TOAN-10", "TOAN-11"),
        ("TOAN-11", "TOAN-12"),
    ]

    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Toán THPT"}).json()["id"]
    monkeypatch.setattr(routes_core, "get_client", lambda: FakeLLM({"<document_text>": sparse_program}))
    resp = client.post(
        f"/api/v1/courses/{course_id}/syllabus:parse",
        headers=headers,
        json={"text": "\n".join(pages), "use_llm": True},
    )
    assert resp.status_code == 200, resp.text
    assert [c["code"] for c in resp.json()["program_courses"]] == ["TOAN-10", "TOAN-11", "TOAN-12"]

    # Unrecoverable pages with sparse program_curriculum still fail closed.
    unrecoverable = ["CHƯƠNG TRÌNH ĐÀO TẠO\nGiới thiệu chung"]
    with pytest.raises(InvalidSyllabusResponse):
        preview_syllabus(unrecoverable, FakeLLM({"<document_text>": sparse_program}))


def test_chemistry_both_accent_spellings_in_grade_grounding():
    from app.syllabus.classifier import is_grade_title_grounded

    assert is_grade_title_grounded("Hóa học lớp 12", "Hóa học\nLớp 12", ["Hóa học\nLớp 12"])
    assert is_grade_title_grounded("Hoá học lớp 12", "Hoá học\nLớp 12", ["Hoá học\nLớp 12"])


def test_program_recovery_merges_validated_model_courses_without_overwriting():
    pages = [
        (
            "CHƯƠNG TRÌNH ĐÀO TẠO\n"
            "- CSC10012: Cơ sở lập trình (4 TC)\n"
            "- CSC10004: Cấu trúc dữ liệu (4 TC)\n"
            "- CS100001: Algorithms (3 TC)\n"
        )
    ]
    partial_model = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.92,
        "guidance_message": "x",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": "CS100001", "title": "Algorithms", "credits": 3, "tier": 3, "source_page": 1},
        ],
        "program_edges": [],
    })
    draft = extract_syllabus(FakeLLM({"<document_text>": partial_model}), pages)
    by_code = {c["code"]: c for c in draft.program_courses}
    assert set(by_code) == {"CS100001", "CSC10012", "CSC10004"}
    assert by_code["CS100001"]["tier"] == 3


def test_code_aliases_do_not_override_retained_printed_course_code():
    pages = [
        (
            "CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG MÔN TOÁN\n"
            "- TOAN10: Toán đại cương (3 TC)\n"
            "- CSC10012: Cơ sở lập trình (4 TC)\n"
        ),
        "Lớp 10: Đại số và Giải tích\n",
    ]
    payload = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.93,
        "guidance_message": "x",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": "TOAN10", "title": "Toán đại cương", "credits": 3, "tier": 1, "source_page": 1},
            {"code": "CSC10012", "title": "Cơ sở lập trình", "credits": 4, "tier": 1, "source_page": 1},
            {"code": "TOAN10", "title": "Toán lớp 10", "credits": None, "tier": 1, "source_page": 2},
        ],
        "program_edges": [
            {"parent_course_code": "TOAN10", "child_course_code": "CSC10012", "origin": "llm_inferred", "reason": "Keep printed code"},
        ],
    }, ensure_ascii=False)
    draft = extract_syllabus(FakeLLM({"<document_text>": payload}), pages)
    assert [c["code"] for c in draft.program_courses] == ["TOAN10", "CSC10012", "TOAN-10"]
    assert draft.program_edges == [
        {
            "parent_course_code": "TOAN10",
            "child_course_code": "CSC10012",
            "origin": "llm_inferred",
            "reason": "Keep printed code",
        }
    ]


def test_program_recovery_guards_edges_on_fallback_code_collision():
    pages = [
        (
            "CHƯƠNG TRÌNH ĐÀO TẠO\n"
            "- CS101: Intro to CS (3 TC)\n"
            "- CS102: Data Structures (4 TC)\n"
            "Prior-course: CS101\n"
        ),
        "CŚ101\n",
    ]
    partial_model = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.91,
        "guidance_message": "x",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": None, "title": "CŚ101", "credits": None, "tier": 1, "source_page": 2},
        ],
        "program_edges": [],
    }, ensure_ascii=False)
    draft = extract_syllabus(FakeLLM({"<document_text>": partial_model}), pages)
    assert [(c["code"], c["title"]) for c in draft.program_courses] == [
        ("CS101-2", "CŚ101"),
        ("CS101", "Intro to CS"),
        ("CS102", "Data Structures"),
    ]
    assert draft.program_edges == [
        {
            "parent_course_code": "CS101",
            "child_course_code": "CS102",
            "origin": "curriculum_seed",
            "reason": "Curriculum specifies CS101 before CS102.",
        }
    ]


def test_program_recovery_deduplicates_printed_course_code_without_suffixing():
    pages = [
        (
            "CHƯƠNG TRÌNH ĐÀO TẠO\n"
            "- CS101: Introduction to CS (3 TC)\n"
            "- CS102: Data Structures (4 TC)\n"
            "Prior-course: CS101\n"
        ),
    ]
    partial_model = json.dumps({
        "document_kind": "program_curriculum",
        "input_type": "program_curriculum",
        "confidence": 0.91,
        "guidance_message": "x",
        "course": {},
        "outcomes": [],
        "weeks": [],
        "assessments": [],
        "textbooks": [],
        "program_courses": [
            {"code": "CS101", "title": "CS101: Introduction to CS", "credits": 3, "tier": 1, "source_page": 1},
        ],
        "program_edges": [],
    }, ensure_ascii=False)
    draft = extract_syllabus(FakeLLM({"<document_text>": partial_model}), pages)
    codes = [c["code"] for c in draft.program_courses]
    assert codes == ["CS101", "CS102"]
    assert draft.program_edges == [
        {
            "parent_course_code": "CS101",
            "child_course_code": "CS102",
            "origin": "curriculum_seed",
            "reason": "Curriculum specifies CS101 before CS102.",
        }
    ]


def test_goals_topics_reads_nested_bullets_without_stopping_or_splitting():
    from app.syllabus.preview import _goals_topics

    # A goal bullet that names a section word is still a topic; only a peer heading ends the list.
    assert _goals_topics(["Course Goals\n+ Matrices\n+ Assessment methods\n+ Eigenvalues\nGrading\nx"]) == [
        ("Matrices", 1),
        ("Assessment methods", 1),
        ("Eigenvalues", 1),
    ]
    # Introductory text is dropped and a wrapped bullet stays one topic.
    nested = (
        "- Course Goals:\nYou will learn\n+ Explain representations of data\nand their properties\n"
        "+ Analyze algorithms\n- Format:\nOrganized in units"
    )
    assert _goals_topics([nested]) == [("Explain representations of data and their properties", 1), ("Analyze algorithms", 1)]
    # Plain one-topic-per-line lists keep working.
    assert _goals_topics(["Course Goals\nSystems of equations\nRow reduction\nFormat\nx"]) == [
        ("Systems of equations", 1),
        ("Row reduction", 1),
    ]


def test_punctuation_tolerant_grounding_preserves_decimals():
    from app.syllabus.extract import _written
    from app.syllabus.preview import _contains

    page = "- CHỦ ĐỀ 3. ĐIỆN TRƯỜNG (Trang 53)\nCourse Code: 18.06SC\nWeight: 155"
    for checker in (_written, _contains):
        assert checker("CHỦ ĐỀ 3: ĐIỆN TRƯỜNG", page)
        assert checker("CHỦ ĐỀ 3 - ĐIỆN TRƯỜNG", page)
        assert checker("18.06SC", page)
        assert not checker("15.5", page)
        assert not checker("Invented Topic", page)


def test_numeric_and_hyphenated_code_grounding_preserves_digit_hyphens():
    from app.syllabus.extract import _written
    from app.syllabus.preview import _contains

    for checker in (_written, _contains):
        assert not checker("1012", "Weeks 10-12: Graph Algorithms")
        assert not checker("10-12", "Code 1012")
        assert not checker("-5", "Offset: 5")
        assert not checker("CS101", "Course: CS-101")
        assert checker("10-12", "Weeks 10-12: Graph Algorithms")
        assert checker("CS-101", "Course: CS-101")
        assert checker("-5", "Offset: -5")


def test_grading_rows_handles_weight_column_at_index_zero():
    from app.syllabus.line_extract import _grading_rows

    rows = _grading_rows([
        "Weight (%) | Assessment | Due\n30 | Midterm | Week 8\n70 | Final | Week 15"
    ])
    assert rows == [
        (1, "Midterm", "30", "Week 8"),
        (1, "Final", "70", "Week 15"),
    ]


def test_program_curriculum_without_extracted_courses_still_blocks_single_course_confirm():
    pages = [
        (
            "CHƯƠNG TRÌNH GIÁO DỤC PHỔ THÔNG MÔN TOÁN\n"
            "Chương trình thực hiện từ lớp 1 đến lớp 12 theo ba cấp học."
        )
    ]
    preview = preview_syllabus(pages, None)
    assert preview.input_type == "program_curriculum"
    assert "program_not_saved" in {w.code for w in preview.warnings}
    assert not preview.can_confirm


def test_validate_syllabus_keeps_program_not_saved_on_program_curriculum():
    from app.syllabus.preview import validate_syllabus

    revalidated = validate_syllabus(
        {
            "input_type": "program_curriculum",
            "course": {},
            "outcomes": [],
            "weeks": [{"week": 1, "topics": ["Algebra"], "source_page": 1}],
            "assessments": [],
            "textbooks": [],
            "program_courses": [],
        },
        ["Week 1: Algebra"],
    )
    assert revalidated.input_type == "program_curriculum"
    assert "program_not_saved" in {w.code for w in revalidated.warnings}
    assert not revalidated.can_confirm


def test_single_course_syllabus_with_program_los_not_overridden_to_curriculum():
    pages = [
        (
            "COURSE SYLLABUS\nCS201 - Computer Systems Programming\n"
            "Course ID: CS201\nNumber of credits: 4\n"
            "3. COURSE GOALS\nID | Description | Program LOs\n"
            "G1 | Understanding bits and bytes | 1, 2\n"
            "4. COURSE OUTCOMES\nCO | Description | I/T/U\n"
            "G1.1 | Understanding bits and bytes, integer and float, operators | I\n"
        ),
        (
            "5. TEACHING PLAN\nID | Topic | Course outcomes\n"
            "1 | Introduction Bits and Bytes | Understanding and applying\n"
            "6. ASSESSMENTS\nA11 | Weekly labwork | 25%\nA31 | Midterm exam | 25%\nA33 | Final exam | 50%\n"
        ),
    ]
    llm_payload = json.dumps(
        {
            "document_kind": "program_curriculum",
            "input_type": "program_curriculum",
            "confidence": 0.9,
            "classification_reason": "Mentions Program LOs.",
            "guidance_message": "Program curriculum.",
            "course": {
                "code": "CS201",
                "title": "Computer Systems Programming",
                "credits": 4,
                "term_start": None,
                "term_end": None,
                "language": "en",
                "source_page": 1,
            },
            "outcomes": [
                {
                    "code": "G1.1",
                    "text": "Understanding bits and bytes, integer and float, operators",
                    "bloom_level": "understand",
                    "source_page": 1,
                }
            ],
            "weeks": [],
            "assessments": [],
            "textbooks": [],
            "program_courses": [],
            "program_edges": [],
        }
    )
    fallback = classify_syllabus_pages(pages)
    preview = preview_syllabus(pages, FakeLLM({"": llm_payload}))
    assert preview.input_type == "outcomes_or_topics"
    assert preview.confidence == fallback.confidence
    assert preview.guidance_message == fallback.guidance_message
    assert preview.guidance_message != "Program curriculum."
    assert preview.classification_reason == fallback.reason
    assert preview.classification_reason != "Mentions Program LOs."
    assert preview.program_courses == []
    assert preview.program_edges == []
    assert "program_not_saved" not in {w.code for w in preview.warnings}
    assert [(o["code"], o["text"]) for o in preview.parsed["outcomes"]] == [
        ("G1.1", "Understanding bits and bytes, integer and float, operators")
    ]


def test_curriculum_override_clears_single_program_course_and_handles_page_2_heading():
    pages = [
        "VIETNAM NATIONAL UNIVERSITY - HO CHI MINH CITY\nFaculty of Information Technology\n",
        (
            "COURSE SYLLABUS\nCS201 - Computer Systems Programming\n"
            "Course ID: CS201\nNumber of credits: 4\n"
            "CLO1: Understanding bits and bytes\n"
            "Week 1: Bits and Bytes\nWeek 2: Machine Programming\n"
            "Midterm 30% (Week 1), Final 70% (Week 2)\n"
        ),
    ]
    llm_payload = json.dumps(
        {
            "document_kind": "program_curriculum",
            "input_type": "program_curriculum",
            "confidence": 0.99,
            "classification_reason": "Mentions Program LOs.",
            "guidance_message": "Program curriculum.",
            "course": {
                "code": "CS201",
                "title": "Computer Systems Programming",
                "credits": 4,
                "term_start": None,
                "term_end": None,
                "language": None,
                "source_page": 2,
            },
            "outcomes": [
                {
                    "code": "CLO1",
                    "text": "Understanding bits and bytes",
                    "bloom_level": "understand",
                    "source_page": 2,
                }
            ],
            "weeks": [
                {"week": 1, "topics": ["Bits and Bytes"], "readings": [], "estimated": False, "source_page": 2},
                {"week": 2, "topics": ["Machine Programming"], "readings": [], "estimated": False, "source_page": 2},
            ],
            "assessments": [
                {"title": "Midterm", "kind": "midterm", "weight": 30, "due_week": 1, "due_date": None, "source_page": 2},
                {"title": "Final", "kind": "final", "weight": 70, "due_week": 2, "due_date": None, "source_page": 2},
            ],
            "textbooks": [],
            "program_courses": [
                {
                    "code": "CS201",
                    "title": "Computer Systems Programming",
                    "credits": 4,
                    "tier": 2,
                    "source_page": 2,
                }
            ],
            "program_edges": [],
        }
    )
    fallback = classify_syllabus_pages(pages)
    draft = extract_syllabus(FakeLLM({"": llm_payload}), pages)
    assert draft.input_type == fallback.input_type == "detailed_weekly"
    assert draft.confidence == fallback.confidence
    assert draft.guidance_message == fallback.guidance_message
    assert draft.classification_reason == fallback.reason
    assert draft.program_courses == []
    assert draft.program_edges == []

    preview = preview_syllabus(pages, FakeLLM({"": llm_payload}))
    assert preview.input_type == fallback.input_type == "detailed_weekly"
    assert preview.confidence == fallback.confidence
    assert preview.guidance_message == fallback.guidance_message
    assert preview.classification_reason == fallback.reason
    assert preview.program_courses == []
    assert preview.program_edges == []
    assert "program_not_saved" not in {w.code for w in preview.warnings}
    assert preview.can_confirm

