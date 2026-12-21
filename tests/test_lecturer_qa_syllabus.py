"""Offline regression tests for confirmed lecturer QA syllabus & program-map bugs (1-8)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import register

from app.ingest import TextFormat, detect_media_type, extract_pages
from app.language import detect_language
from app.llm import FakeLLM
from app.syllabus import (
    check_syllabus,
    classify_syllabus_pages,
    default_guidance_message,
    extract_program_courses,
    extract_syllabus,
    preview_syllabus,
    validate_syllabus,
)
from app.syllabus.classifier import extract_program_curriculum_fallback
from assistant.backend import routes_core
from assistant.backend.models import Source, User
from assistant.backend.program_repository import (
    import_program_curriculum,
    will_invoke_program_import_llm,
)

ROOT = Path(__file__).resolve().parents[1]
QA_FILES = ROOT / "tests" / "fixtures" / "lecturer_qa"
EVAL_SYLLABI = ROOT / "eval" / "syllabus"


def _auth(client, email: str) -> dict[str, str]:
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Bug 1, 2, 3: Program curriculum raw_text formats, title/credits, prereq edges
# ---------------------------------------------------------------------------


def test_bug1_2_3_a04_and_a05_program_map_import_courses_credits_and_exact_edges(client):
    expected_courses = {
        "CSC10001": ("Nhập môn lập trình", 4.0),
        "MTH00010": ("Giải tích 1", 4.0),
        "CSC10002": ("Kỹ thuật lập trình", 4.0),
        "MTH00030": ("Đại số tuyến tính", 3.0),
        "CSC10004": ("Cấu trúc dữ liệu và giải thuật", 4.0),
        "CSC10006": ("Cơ sở dữ liệu", 4.0),
        "CSC14003": ("Cơ sở trí tuệ nhân tạo", 3.0),
        "CSC14005": ("Nhập môn học máy", 3.0),
    }
    expected_edges = {
        ("CSC10001", "CSC10002"),
        ("CSC10002", "CSC10004"),
        ("CSC10002", "CSC10006"),
        ("CSC10004", "CSC14003"),
        ("CSC14003", "CSC14005"),
        ("MTH00030", "CSC14005"),
    }

    for idx, rel in enumerate(
        (
            "1-de-cuong-hop-le/A04_khung_chuong_trinh_KHMT.txt",
            "1-de-cuong-hop-le/A05_doi_chung_A04_co_dau_hai_cham.txt",
        )
    ):
        raw_text = (QA_FILES / rel).read_text(encoding="utf-8")
        headers = _auth(client, f"qa-a0{4 + idx}@example.com")
        resp = client.post(
            "/api/v1/program-map:import",
            headers=headers,
            json={"raw_text": raw_text, "auto_link_prereqs": True},
        )
        assert resp.status_code == 201, f"{rel}: {resp.text}"
        pm = resp.json()
        by_code = {c["code"]: c for c in pm["courses"]}
        assert set(by_code) == set(expected_courses), rel
        for code, (title, credits) in expected_courses.items():
            assert by_code[code]["title"] == title, (rel, code, by_code[code]["title"])
            assert by_code[code]["credits"] == credits, (rel, code, by_code[code]["credits"])
        assert pm["program"]["total_credits"] == 29.0

        id_to_code = {c["id"]: c["code"] for c in pm["courses"]}
        actual_edges = {
            (id_to_code[e["parent_course_id"]], id_to_code[e["child_course_id"]])
            for e in pm["edges"]
        }
        assert actual_edges == expected_edges, (rel, actual_edges)
        assert all(e["origin"] == "curriculum_seed" for e in pm["edges"]), (rel, pm["edges"])

        # GET /program-map returns the same credits and edges.
        fetched = client.get("/api/v1/program-map", headers=headers)
        assert fetched.status_code == 200
        fetched_by_code = {c["code"]: c for c in fetched.json()["courses"]}
        assert fetched_by_code["CSC10006"]["title"] == "Cơ sở dữ liệu"
        assert fetched_by_code["CSC10006"]["credits"] == 4.0
        assert fetched.json()["program"]["total_credits"] == 29.0


@pytest.mark.parametrize(
    "raw_text, expected",
    [
        (
            "CSC10001  Nhập môn lập trình  4\nCSC10002  Kỹ thuật lập trình  3\n",
            {"CSC10001": ("Nhập môn lập trình", 4.0), "CSC10002": ("Kỹ thuật lập trình", 3.0)},
        ),
        (
            "CSC10001\tNhập môn lập trình\t4\nCSC10002\tKỹ thuật lập trình\t3\n",
            {"CSC10001": ("Nhập môn lập trình", 4.0), "CSC10002": ("Kỹ thuật lập trình", 3.0)},
        ),
        (
            "| 1 | CSC10001 | Nhập môn lập trình | 4 |\n| 2 | CSC10002 | Kỹ thuật lập trình | 3 |\n",
            {"CSC10001": ("Nhập môn lập trình", 4.0), "CSC10002": ("Kỹ thuật lập trình", 3.0)},
        ),
        (
            "1. CSC10001 Nhập môn lập trình 4\n2. CSC10002 Kỹ thuật lập trình 3\n",
            {"CSC10001": ("Nhập môn lập trình", 4.0), "CSC10002": ("Kỹ thuật lập trình", 3.0)},
        ),
        (
            "CSC10001 Nhập môn lập trình\nCSC10002 Kỹ thuật lập trình\nCSC10004 Cấu trúc dữ liệu\n",
            {
                "CSC10001": ("Nhập môn lập trình", None),
                "CSC10002": ("Kỹ thuật lập trình", None),
                "CSC10004": ("Cấu trúc dữ liệu", None),
            },
        ),
    ],
)
def test_bug1_additional_program_table_and_whitespace_layouts(
    client, headers, raw_text, expected
):
    courses, _ = extract_program_courses([raw_text])
    assert {c["code"]: (c["title"], c["credits"]) for c in courses} == expected

    resp = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={"raw_text": raw_text, "auto_link_prereqs": False},
    )
    assert resp.status_code == 201, resp.text
    got = {c["code"]: (c["title"], c["credits"]) for c in resp.json()["courses"]}
    assert got == expected


def test_bug1_rejects_prose_prereq_lines_clo_plo_and_too_few_plain_rows(client):
    prose = (
        "CS163 students must complete 4 credits of labs before the final exam.\n"
        "CS201 is a core requirement for all second-year students.\n"
        "Tiên quyết: CS161, MTH101\n"
        "CLO1 Understand fundamental algorithms - 4 credits\n"
        "PLO2 Apply mathematical foundations (3 TC)\n"
        "CS161 Intro to Programming\n"
        "CS162 Programming II\n"
    )
    courses, _ = extract_program_courses([prose])
    assert courses == []

    headers = _auth(client, "prose-reject@example.com")
    resp = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={"raw_text": prose, "auto_link_prereqs": False},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "no_courses"


def test_page_markers_number_pasted_text_but_never_real_pages():
    text = "--- page 3 ---\nCSC10001: Nhập môn lập trình (4 TC)\nCSC10002: Kỹ thuật lập trình (4 TC)\n"
    # A page list cites its own page index: a printed "page 3" on page 1 of 2 is not a page.
    courses, _ = extract_program_courses([text, "Phụ lục"])
    assert [c["source_page"] for c in courses] == [1, 1]
    # One pasted text has no pages of its own, so its markers number them.
    courses, _ = extract_program_curriculum_fallback(text)
    assert [c["source_page"] for c in courses] == [3, 3]


def test_titles_opening_with_mixed_case_or_numbered_words_are_courses_not_prose():
    text = (
        "CSC10002 iOS Development - 3 tín chỉ\n"
        "CSC10003 3D Graphics - 4 tín chỉ\n"
        "CSC10005 and the course covers sorting - 4 tín chỉ\n"
    )
    courses, _ = extract_program_curriculum_fallback(text)
    assert [c["title"] for c in courses] == ["iOS Development", "3D Graphics"]


def test_bug2_credit_and_prereq_tail_variants_stripped_and_credits_stored(client):
    raw_text = (
        "CSC10001: Cơ sở lập trình (4 TC)\n"
        "CSC10002: Phương pháp lập trình (4 TC, BB) - Tiên quyết: CSC10001\n"
        "CSC10004: Data Structures 4 credits - Prerequisites: CSC10002\n"
        "| CSC10006 | Cơ sở dữ liệu | 4 | Tiên quyết: CSC10002 |\n"
        "CSC10008: Hệ điều hành - 3 tín chỉ - Tiên quyết: CSC10004\n"
    )
    headers = _auth(client, "bug2-variants@example.com")
    resp = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={"raw_text": raw_text, "auto_link_prereqs": False},
    )
    assert resp.status_code == 201, resp.text
    by_code = {c["code"]: c for c in resp.json()["courses"]}
    assert by_code["CSC10001"]["title"] == "Cơ sở lập trình"
    assert by_code["CSC10001"]["credits"] == 4.0
    assert by_code["CSC10002"]["title"] == "Phương pháp lập trình"
    assert by_code["CSC10002"]["credits"] == 4.0
    assert by_code["CSC10004"]["title"] == "Data Structures"
    assert by_code["CSC10004"]["credits"] == 4.0
    assert by_code["CSC10006"]["title"] == "Cơ sở dữ liệu"
    assert by_code["CSC10006"]["credits"] == 4.0
    assert by_code["CSC10008"]["title"] == "Hệ điều hành"
    assert by_code["CSC10008"]["credits"] == 3.0


def test_bug3_explicit_prereqs_suppress_llm_linking_but_unlinked_curriculum_still_links(
    app, client
):
    a04 = (QA_FILES / "1-de-cuong-hop-le/A04_khung_chuong_trinh_KHMT.txt").read_text(
        encoding="utf-8"
    )
    # Even when a live-shaped LLM would invent extra edges, explicit prereqs win with 0 LLM calls.
    inventing_llm = FakeLLM(
        {
            "": json.dumps(
                {
                    "edges": [
                        {
                            "parent_code": "CSC10001",
                            "child_code": "CSC14005",
                            "reason": "Invented transitive link",
                            "confidence": 0.9,
                        }
                    ]
                }
            )
        }
    )
    _auth(client, "bug3-llm@example.com")
    with app.state.database.sessions() as db:
        user = db.query(User).filter(User.email == "bug3-llm@example.com").one()
        payload = {"raw_text": a04, "auto_link_prereqs": True}
        assert will_invoke_program_import_llm(db, user, payload, inventing_llm) is False
        pm = import_program_curriculum(db, user, payload, app.state.now(), llm=inventing_llm)
        assert inventing_llm.calls == 0
        assert len(pm["edges"]) == 6
        assert all(e["origin"] == "curriculum_seed" for e in pm["edges"])

    # Curriculum with NO stated prerequisites at all still uses auto-linking.
    headers_none = _auth(client, "bug3-no-prereqs@example.com")
    no_prereq_text = (
        "CS161: Introduction to Programming - 4 credits\n"
        "CS163: Data Structures and Algorithms - 4 credits\n"
    )
    resp = client.post(
        "/api/v1/program-map:import",
        headers=headers_none,
        json={"raw_text": no_prereq_text, "auto_link_prereqs": True},
    )
    assert resp.status_code == 201, resp.text
    edges = resp.json()["edges"]
    assert len(edges) == 1
    assert edges[0]["origin"] == "llm_inferred"

    # Also verify syllabus:parse preview on A04 with an LLM inventing extra edges keeps the 6 document edges.
    llm_answer = json.dumps(
        {
            "document_kind": "program_curriculum",
            "input_type": "program_curriculum",
            "confidence": 0.95,
            "guidance_message": "Đã nhận diện khung chương trình đào tạo nhiều môn học.",
            "course": {},
            "outcomes": [],
            "weeks": [],
            "assessments": [],
            "textbooks": [],
            "program_courses": [
                {"code": "CSC10001", "title": "Nhập môn lập trình", "credits": 4, "tier": 1, "source_page": 1},
                {"code": "MTH00010", "title": "Giải tích 1", "credits": 4, "tier": 1, "source_page": 1},
                {"code": "CSC10002", "title": "Kỹ thuật lập trình", "credits": 4, "tier": 2, "source_page": 1},
                {"code": "MTH00030", "title": "Đại số tuyến tính", "credits": 3, "tier": 1, "source_page": 1},
                {"code": "CSC10004", "title": "Cấu trúc dữ liệu và giải thuật", "credits": 4, "tier": 2, "source_page": 1},
                {"code": "CSC10006", "title": "Cơ sở dữ liệu", "credits": 4, "tier": 2, "source_page": 1},
                {"code": "CSC14003", "title": "Cơ sở trí tuệ nhân tạo", "credits": 3, "tier": 3, "source_page": 1},
                {"code": "CSC14005", "title": "Nhập môn học máy", "credits": 3, "tier": 3, "source_page": 1},
            ],
            "program_edges": [
                {"parent_course_code": "CSC10001", "child_course_code": "CSC10002", "origin": "llm_inferred", "reason": "a"},
                {"parent_course_code": "CSC10002", "child_course_code": "CSC10004", "origin": "llm_inferred", "reason": "b"},
                {"parent_course_code": "CSC10002", "child_course_code": "CSC10006", "origin": "llm_inferred", "reason": "c"},
                {"parent_course_code": "CSC10004", "child_course_code": "CSC14003", "origin": "llm_inferred", "reason": "d"},
                {"parent_course_code": "CSC14003", "child_course_code": "CSC14005", "origin": "llm_inferred", "reason": "e"},
                {"parent_course_code": "MTH00030", "child_course_code": "CSC14005", "origin": "llm_inferred", "reason": "f"},
                {"parent_course_code": "CSC10001", "child_course_code": "CSC10004", "origin": "llm_inferred", "reason": "invented1"},
                {"parent_course_code": "CSC10004", "child_course_code": "CSC10006", "origin": "llm_inferred", "reason": "invented2"},
                {"parent_course_code": "MTH00010", "child_course_code": "CSC14005", "origin": "llm_inferred", "reason": "invented3"},
            ],
        },
        ensure_ascii=False,
    )
    draft = preview_syllabus([a04], FakeLLM({"<document_text>": llm_answer}))
    assert len(draft.program_edges) == 6
    assert all(e["origin"] == "curriculum_seed" for e in draft.program_edges)


# ---------------------------------------------------------------------------
# Bug 4: course.language never blocks; uses detected language when unprinted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model_lang, expected_lang", [("vi", "vi"), ("Vietnamese", "vi"), ("en", "vi")])
def test_bug4_a01_course_language_never_blocks_and_matches_detected_language(
    model_lang, expected_lang
):
    pdf_path = QA_FILES / "1-de-cuong-hop-le/A01_CSC14003_tri_tue_nhan_tao.pdf"
    data = pdf_path.read_bytes()
    pages = extract_pages(data, detect_media_type(pdf_path.name, data))

    llm_answer = json.dumps(
        {
            "document_kind": "syllabus",
            "input_type": "detailed_weekly",
            "confidence": 0.95,
            "guidance_message": "Đã nhận diện đề cương có lịch học chi tiết theo từng tuần.",
            "course": {
                "code": "CSC14003",
                "title": "Nhập môn Trí tuệ nhân tạo",
                "credits": 4,
                "term_start": "2027-01-05",
                "term_end": "2027-04-25",
                "language": model_lang,
                "source_page": 1,
            },
            "outcomes": [
                {
                    "code": "CLO1",
                    "text": "Giải thích các khái niệm nền tảng của trí tuệ nhân tạo và tác tử thông minh.",
                    "bloom_level": "understand",
                    "source_page": 1,
                }
            ],
            "weeks": [
                {
                    "week": 1,
                    "topics": ["Giới thiệu trí tuệ nhân tạo và tác tử thông minh"],
                    "readings": [],
                    "estimated": False,
                    "source_page": 1,
                },
                {
                    "week": 2,
                    "topics": ["Tìm kiếm mù: BFS, DFS, UCS"],
                    "readings": [],
                    "estimated": False,
                    "source_page": 1,
                },
            ],
            "assessments": [],
            "textbooks": [],
            "program_courses": [],
            "program_edges": [],
        },
        ensure_ascii=False,
    )
    preview = preview_syllabus(pages, FakeLLM({"<document_text>": llm_answer}))
    assert not any(w.path == "course.language" for w in preview.warnings), preview.warnings
    assert preview.parsed["course"]["language"]["value"] == expected_lang
    assert preview.can_confirm is True


def test_bug4_english_doc_with_wrong_model_language_uses_en_without_warning():
    text = (QA_FILES / "1-de-cuong-hop-le/A03_CS333_operating_systems.txt").read_text(
        encoding="utf-8"
    )
    pages = TextFormat().read(text.encode("utf-8"))
    draft = preview_syllabus(pages, None)
    edited = json.loads(json.dumps(draft.parsed))
    edited["course"]["language"] = {"value": "vi", "source_page": 1}
    revalidated = validate_syllabus(edited, pages)
    assert not any(w.path == "course.language" for w in revalidated.warnings)
    assert revalidated.parsed["course"]["language"]["value"] == "en"


# ---------------------------------------------------------------------------
# Bug 5: Unweighted assessments do not block with weights_sum
# ---------------------------------------------------------------------------


def test_bug5_unweighted_assessments_non_blocking_across_preview_checks_and_save(client):
    pages = TextFormat().read((EVAL_SYLLABI / "13_k12_vat_ly_11_gdtx.txt").read_bytes())
    payload = json.dumps(
        {
            "document_kind": "syllabus",
            "input_type": "outcomes_or_topics",
            "confidence": 0.9,
            "guidance_message": "Đã nhận diện tài liệu theo chủ đề.",
            "course": {"title": "VẬT LÍ", "language": "vi", "source_page": 1},
            "outcomes": [
                {"code": None, "text": "CHỦ ĐỀ 3. ĐIỆN TRƯỜNG", "bloom_level": "understand", "source_page": 1},
            ],
            "weeks": [
                {"week": 1, "topics": ["Dao động"], "readings": [], "estimated": True, "source_page": 3},
                {"week": 2, "topics": ["Sóng"], "readings": [], "estimated": True, "source_page": 3},
            ],
            "assessments": [
                {"title": "kiểm tra giữa kì", "kind": "midterm", "weight": None, "due_week": 1, "due_date": None, "source_page": 3},
                {"title": "cuối kì", "kind": "final", "weight": None, "due_week": 2, "due_date": None, "source_page": 3},
            ],
            "textbooks": [],
            "program_courses": [],
            "program_edges": [],
        },
        ensure_ascii=False,
    )

    # 1. extract_syllabus / check_syllabus
    draft = extract_syllabus(FakeLLM({"<document_text>": payload}), pages)
    assert not any(w.code == "weights_sum" for w in draft.warnings)
    assert any(w.code == "missing_weights" and not w.blocking for w in draft.warnings)
    assert not draft.blocking

    # 2. preview_syllabus / preview_validate
    preview = preview_syllabus(pages, FakeLLM({"<document_text>": payload}))
    assert not any(w.code == "weights_sum" for w in preview.warnings)
    assert any(w.code == "missing_weights" and not w.blocking for w in preview.warnings)
    assert not any(w.blocking and w.path == "assessments" for w in preview.warnings)

    # 3. Partial weights still block in both checks.py and preview_validate.py
    partial = {
        "course": {"term_start": None, "term_end": None},
        "weeks": [],
        "assessments": [
            {"title": "Midterm", "kind": "midterm", "weight": 40, "due_week": 1, "due_date": None, "source_page": 1},
            {"title": "Final", "kind": "final", "weight": None, "due_week": 2, "due_date": None, "source_page": 1},
        ],
    }
    chk_warnings = check_syllabus(partial)
    assert any(w.code == "weights_sum" and w.blocking for w in chk_warnings)

    page = "Week 1: Intro\nWeek 2: Next\nMidterm: 40% (week 1)\nFinal (week 2)"
    val_partial = validate_syllabus(
        {
            "course": {},
            "outcomes": [],
            "weeks": [
                {"week": 1, "topics": ["Intro"], "readings": [], "estimated": False, "source_page": 1},
                {"week": 2, "topics": ["Next"], "readings": [], "estimated": False, "source_page": 1},
            ],
            "assessments": [
                {"title": "Midterm", "kind": "midterm", "weight": 40, "due": "week 1", "source_page": 1},
                {"title": "Final", "kind": "final", "due": "week 2", "source_page": 1},
            ],
            "textbooks": [],
        },
        [page],
    )
    assert any(w.code == "weights_sum" and w.blocking for w in val_partial.warnings)

    # 4. Save endpoint persists unweighted assessments cleanly
    headers = _auth(client, "bug5-save@example.com")
    course_id = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Vật lí 11"}
    ).json()["id"]
    saved = client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "raw_text": "Chủ đề 1: Dao động",
            "assessments": [
                {"name": "kiểm tra giữa kì", "kind": "midterm", "weight": None, "due_week": 1},
                {"name": "cuối kì", "kind": "final", "weight": None, "due_week": 2},
            ],
        },
    )
    assert saved.status_code == 201, saved.text
    assert len(saved.json()["assessments"]) == 2


# ---------------------------------------------------------------------------
# Bug 6: Text > 120,000 chars returns distinct 422 "syllabus_too_long"
# ---------------------------------------------------------------------------


def test_bug6_over_120k_chars_returns_syllabus_too_long(app, client):
    headers = _auth(client, "bug6-long@example.com")
    course_id = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Long Syllabus"}
    ).json()["id"]

    b08_text = (QA_FILES / "2-de-cuong-kho/B08_qua_dai_130k.txt").read_text(encoding="utf-8")
    assert len(b08_text) > 120_000
    pages = TextFormat().read(b08_text.encode("utf-8"))
    with app.state.database.sessions() as db:
        for idx, page_text in enumerate(pages, start=1):
            db.add(
                Source(
                    course_id=course_id,
                    file_name="B08_qua_dai_130k.txt",
                    kind="syllabus",
                    page=idx,
                    text=page_text,
                )
            )
        db.commit()

    resp = client.post(
        f"/api/v1/courses/{course_id}/syllabus:parse",
        headers=headers,
        json={"file_name": "B08_qua_dai_130k.txt", "use_llm": False},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == "syllabus_too_long"


# ---------------------------------------------------------------------------
# Bug 7: Silent drops on B02_mau_thuan_CS444.txt emit non-blocking warnings
# ---------------------------------------------------------------------------


def test_bug7_b02_silent_drops_emit_non_blocking_warnings(client):
    b02 = (QA_FILES / "2-de-cuong-kho/B02_mau_thuan_CS444.txt").read_text(encoding="utf-8")
    pages = TextFormat().read(b02.encode("utf-8"))

    preview = preview_syllabus(pages, None)
    by_code = {w.code: w for w in preview.warnings}

    # 1. Out-of-range weeks (Week 60, Week 0)
    assert "invalid_week_dropped" in by_code, preview.warnings
    assert by_code["invalid_week_dropped"].blocking is False
    assert "Week 60, Week 0" in by_code["invalid_week_dropped"].message

    # 2. Negative weight (-10%)
    assert "invalid_weight_ignored" in by_code, preview.warnings
    assert by_code["invalid_weight_ignored"].blocking is False
    assert "-10" in by_code["invalid_weight_ignored"].message

    # 3. Conflicting credits (3 and 5)
    assert "conflicting_credits" in by_code, preview.warnings
    assert by_code["conflicting_credits"].blocking is False
    assert "(3, 5)" in by_code["conflicting_credits"].message

    # Also verify >100% weight does not crash offline parsing and emits non-blocking warning
    over_weight_doc = (
        "COURSE SYLLABUS\nCourse: Test\nWeek 1: Intro\nWeek 2: Next\n"
        "Midterm: 40% (week 1)\nFinal: 120% (week 2)\n"
    )
    over_preview = preview_syllabus([over_weight_doc], None)
    over_by_code = {w.code: w for w in over_preview.warnings}
    assert "invalid_weight_ignored" in over_by_code
    assert over_by_code["invalid_weight_ignored"].blocking is False
    assert "120" in over_by_code["invalid_weight_ignored"].message


# ---------------------------------------------------------------------------
# Bug 8: guidance_message follows document language (vi/en)
# ---------------------------------------------------------------------------


def test_bug8_guidance_message_follows_document_language(client, monkeypatch):
    en_text = (QA_FILES / "1-de-cuong-hop-le/A03_CS333_operating_systems.txt").read_text(
        encoding="utf-8"
    )
    en_pages = TextFormat().read(en_text.encode("utf-8"))

    # Offline classification & preview on English syllabus -> English guidance
    en_cls = classify_syllabus_pages(en_pages)
    assert detect_language(en_cls.guidance_message) == "en", en_cls.guidance_message
    en_preview = preview_syllabus(en_pages, None)
    assert detect_language(en_preview.guidance_message) == "en", en_preview.guidance_message

    # All three input types have English defaults
    for input_type in ("detailed_weekly", "outcomes_or_topics", "program_curriculum"):
        assert detect_language(default_guidance_message(input_type, language="en")) == "en"
        assert detect_language(default_guidance_message(input_type, language="vi")) == "vi"

    # Vietnamese syllabus -> Vietnamese guidance
    vi_path = QA_FILES / "1-de-cuong-hop-le/A01_CSC14003_tri_tue_nhan_tao.pdf"
    vi_pages = extract_pages(vi_path.read_bytes(), detect_media_type(vi_path.name, vi_path.read_bytes()))
    vi_preview = preview_syllabus(vi_pages, None)
    assert detect_language(vi_preview.guidance_message) == "vi", vi_preview.guidance_message

    # Even if an LLM mistakenly writes Vietnamese guidance for an English syllabus, replace with English.
    wrong_lang_llm = json.dumps(
        {
            "document_kind": "syllabus",
            "input_type": "detailed_weekly",
            "confidence": 0.95,
            "guidance_message": "Đã nhận diện đề cương có lịch học chi tiết theo từng tuần.",
            "course": {"code": "CS333", "title": "Operating Systems", "credits": 3, "language": "en", "source_page": 1},
            "outcomes": [],
            "weeks": [
                {"week": 1, "topics": ["Introduction and operating system structures"], "readings": [], "estimated": False, "source_page": 1},
                {"week": 2, "topics": ["Processes and interprocess communication"], "readings": [], "estimated": False, "source_page": 1},
            ],
            "assessments": [],
            "textbooks": [],
            "program_courses": [],
            "program_edges": [],
        },
        ensure_ascii=False,
    )
    headers = _auth(client, "bug8-en@example.com")
    course_id = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Operating Systems", "language": "en"}
    ).json()["id"]
    monkeypatch.setattr(routes_core, "get_client", lambda: FakeLLM({"<document_text>": wrong_lang_llm}))
    resp = client.post(
        f"/api/v1/courses/{course_id}/syllabus:parse",
        headers=headers,
        json={"text": en_text, "use_llm": True},
    )
    assert resp.status_code == 200, resp.text
    assert detect_language(resp.json()["guidance_message"]) == "en", resp.json()["guidance_message"]


def test_deferred_plain_rows_attach_prereqs_to_own_row_not_earlier_course():
    text_three_plain = (
        "CSC10001: Intro (4 TC)\n"
        "CSC10002 Data Structures\n"
        "CSC10003 Algorithms\n"
        "CSC10004 Databases\n"
        "Prerequisite: CSC10002\n"
    )
    courses, edges = extract_program_courses([text_three_plain])
    assert {c["code"] for c in courses} == {"CSC10001", "CSC10002", "CSC10003", "CSC10004"}
    assert {(e["parent_course_code"], e["child_course_code"]) for e in edges} == {
        ("CSC10002", "CSC10004")
    }

    text_two_plain = (
        "CSC10001: Intro (4 TC)\n"
        "CSC10002 Data Structures\n"
        "CSC10003 Algorithms\n"
        "Prerequisite: CSC10002\n"
    )
    courses_two, edges_two = extract_program_courses([text_two_plain])
    assert {c["code"] for c in courses_two} == {"CSC10001"}
    assert edges_two == []


def test_prereq_before_credits_and_page_zero_marker():
    courses, edges = extract_program_curriculum_fallback(
        "--- page 0 ---\nCSC14005: ML - Tiên quyết: CSC14003 - 3 TC\n"
        "CSC14003: AI - 3 TC\n"
    )
    by_code = {c["code"]: c for c in courses}
    assert by_code["CSC14005"]["credits"] == 3.0
    assert by_code["CSC14005"]["source_page"] == 1
    assert {(e["parent_course_code"], e["child_course_code"]) for e in edges} == {
        ("CSC14003", "CSC14005")
    }


def test_non_assessment_percentage_and_following_table_do_not_warn_invalid_weight():
    doc = (
        "COURSE SYLLABUS\n"
        "Course: Systems\n"
        "Week 1: Scheduling\n"
        "Week 2: Performance\n"
        "CPU utilization: 150%\n"
        "No. | Assessment | Weight (%)\n"
        "1 | Midterm | 40\n"
        "2 | Final | 60\n"
        "Week | Topic | Duration\n"
        "1 | Intro | 120\n"
        "2 | Threads | 150\n"
    )
    preview = preview_syllabus([doc], None)
    assert not any(w.code == "invalid_weight_ignored" for w in preview.warnings), preview.warnings


def test_markdown_table_divider_keeps_grading_column_and_resets_at_duration_table():
    doc = (
        "COURSE SYLLABUS\n"
        "Course: Systems\n"
        "Week 1: Scheduling\n"
        "Week 2: Performance\n"
        "| No. | Assessment | Weight (%) |\n"
        "| --- | --- | --- |\n"
        "| 1 | Midterm | 150% |\n"
        "| 2 | Optional Lab | - |\n"
        "| 3 | Final | 60% |\n"
        "| Week | Topic | Duration |\n"
        "| --- | --- | --- |\n"
        "| 1 | Intro | 120 |\n"
        "| 2 | Threads | 180 |\n"
    )
    preview = preview_syllabus([doc], None)
    weight_warnings = [w for w in preview.warnings if w.code == "invalid_weight_ignored"]
    assert len(weight_warnings) == 1, preview.warnings
    assert "150%" in weight_warnings[0].message
    assert "120" not in weight_warnings[0].message
    assert "180" not in weight_warnings[0].message
