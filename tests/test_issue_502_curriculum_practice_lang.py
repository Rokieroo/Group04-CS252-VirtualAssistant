"""Offline deterministic regression tests for issue #502 (BUG-04, 13, 18, 20, 22, 24)."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import register

from app.formative.generator import (
    SourcePassage,
    _build_true_false_item,
    generate_formative_questions,
)
from app.language import detect_language
from app.llm import LLMClient, LLMResult
from app.onboarding.diagnostic import _DIAGNOSTIC_BANK_EN, start_diagnostic_session
from app.roadmap.program import extract_program_curriculum
from assistant.backend.catalog_models import NodeSubject
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.models import Course, Roadmap, RoadmapNode, Source
from assistant.backend.recommendations_repository import (
    get_or_generate_node_recommendations,
)

ROOT = Path(__file__).resolve().parents[1]
SYLLABI = ROOT / "eval" / "syllabus"


def _auth(client, email: str) -> dict[str, str]:
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_bug13_whole_curriculum_extracts_hcmus_apcs_2025_courses(client):
    """BUG-13: importing 28_hcmus_apcs_2025_curriculum.txt adds all 71 courses beyond pre-existing ones."""
    raw_text = (SYLLABI / "28_hcmus_apcs_2025_curriculum.txt").read_text(encoding="utf-8")
    extracted_courses, _ = extract_program_curriculum(raw_text)
    assert len(extracted_courses) == 71
    by_code = {c["code"]: c for c in extracted_courses}
    assert by_code["CS160"]["title"] == "Nhập môn Tin học"
    assert by_code["CS160"]["credits"] == 4.0
    assert by_code["CS160"]["semester"] == 1
    assert by_code["CS414"]["title"] == "Máy học"
    assert by_code["STAT451"]["credits"] == 4.0

    headers = _auth(client, "bug13@example.com")
    # Pre-seed 2 courses like the reported failure scenario.
    for title in ("Pre-existing Course A", "Pre-existing Course B"):
        res = client.post("/api/v1/courses", headers=headers, json={"title": title, "language": "vi"})
        assert res.status_code == 201

    imported = client.post(
        "/api/v1/program-map:import",
        headers=headers,
        json={"raw_text": raw_text, "language": "vi", "auto_link_prereqs": True},
    )
    assert imported.status_code == 201, imported.text
    pm = imported.json()
    assert len(pm["courses"]) == 73
    codes = {c["code"] for c in pm["courses"]}
    assert {"CS160", "CS163", "MTH251", "MTH261", "STAT451", "CS414", "CS420"}.issubset(codes)
    assert pm["edges"]
    assert any(c["tier"] >= 2 for c in pm["courses"])


def test_bug18_toan11_practice_skips_toc_headings_and_never_stitches_unrelated_terms():
    """BUG-18: Toán 11 pacing table never yields TOC cloze or cross-chapter 'Hamilton' stitching."""
    toan11_text = (SYLLABI / "33_k12_toan_11_teacher_plan.txt").read_text(encoding="utf-8")
    pacing_only = [
        SourcePassage(
            source_ref="33_k12_toan_11_teacher_plan.txt · p.1",
            source_page=1,
            text=toan11_text,
            origin="ai_formative",
            is_paginated=True,
            source_id="src-toan11",
        )
    ]
    for mode in ("mcq", "mixed"):
        res = generate_formative_questions(
            "Phương trình lượng giác cơ bản", pacing_only, llm=None, language="vi", mode=mode
        )
        for q in res.questions:
            assert "Hamilton" not in q.prompt
            assert "Bài tập cuối" not in q.prompt
            assert "Tuần 4:" not in q.prompt

    # With real Toán 11 prose alongside the pacing plan, questions come only from real prose.
    real_notes = (
        "Hàm số y = sin x là hàm số lẻ có tập xác định là R và tập giá trị là đoạn [-1; 1]. "
        "Phương trình lượng giác cơ bản sin x = m có nghiệm khi và chỉ khi giá trị tuyệt đối của m nhỏ hơn hoặc bằng 1. "
        "Chu kì tuần hoàn cơ sở của hai hàm số lượng giác sin x và cos x đều bằng 2pi."
    )
    mixed_passages = [
        SourcePassage(
            source_ref="toan11_notes.txt · p.1",
            source_page=1,
            text=real_notes,
            origin="ai_formative",
            is_paginated=True,
            source_id="src-notes",
        ),
        *pacing_only,
    ]
    res = generate_formative_questions(
        "Phương trình lượng giác cơ bản", mixed_passages, llm=None, language="vi", mode="mixed"
    )
    assert len(res.questions) >= 3
    for q in res.questions:
        assert "Hamilton" not in q.prompt
        assert "Bài tập cuối" not in q.prompt
        assert "duyệt tuần tự" not in q.prompt


def test_bug22_and_bug20_ml_goal_and_english_entry_test_consistency(app, client):
    """BUG-22 & BUG-20: English 'Machine Learning' goal maps Math+Prob+ML with pure English tests & topics."""
    session = start_diagnostic_session(
        track="it_cs",
        goal_text="Machine Learning",
        self_level="basic",
        llm=None,
    )
    assert session.language == "en"
    assert {"calculus", "linear_algebra", "prob_stats", "dsa", "ml"}.issubset(
        set(session.mapped_course_ids)
    )
    assert 5 <= len(session.questions) <= 8
    for q in session.questions:
        assert q.id.startswith("dq_en_")
        assert detect_language(q.prompt) != "vi", q.prompt
        for choice in q.choices:
            assert detect_language(choice) != "vi", choice

    # Verify all English bank items never leak answers in public_dict.
    for q in _DIAGNOSTIC_BANK_EN["it_cs"]:
        pub = q.public_dict()
        assert q.choices[q.correct_index].casefold() not in pub["quote"].casefold()

    # End-to-end API flow: English goal yields English courses & English subtopics (no Vietnamese mix).
    headers = _auth(client, "bug22_en@example.com")
    start = client.post(
        "/api/v1/onboarding/diagnostic:start",
        headers=headers,
        json={"track": "it_cs", "goal_text": "Machine Learning", "self_level": "basic"},
    )
    assert start.status_code == 200, start.text
    start_body = start.json()
    assert all(q["id"].startswith("dq_en_") for q in start_body["questions"])

    submit = client.post(
        f"/api/v1/onboarding/diagnostic/{start_body['diagnostic_id']}:submit",
        headers=headers,
        json={"answers": []},
    )
    assert submit.status_code == 200, submit.text
    pm = submit.json()["program_map"]
    codes = {c["code"] for c in pm["courses"]}
    assert {"MTH251", "MTH261", "STAT451", "CS163", "CS414"}.issubset(codes)
    assert pm["up_next"] is not None
    assert detect_language(pm["up_next"]["title"]) != "vi"

    ml_course = next(c for c in pm["courses"] if c["code"] == "CS414")
    ws = client.get(f"/api/v1/courses/{ml_course['id']}/workspace", headers=headers).json()
    assert ws["course_info"]["language"] == "en"
    for stage in ws["stages"]:
        assert detect_language(stage["title"]) != "vi", stage["title"]

    # Vietnamese university goal still produces Vietnamese titles, questions, and subtopics.
    vi_session = start_diagnostic_session(
        track="it_cs",
        goal_text="Học máy học và xác suất thống kê",
        self_level="basic",
        llm=None,
    )
    assert vi_session.language == "vi"
    assert not any(q.id.startswith("dq_en_") for q in vi_session.questions)


def test_bug04_english_syllabus_practice_never_mixes_vietnamese(app, client):
    """BUG-04: 01_csc10014_problem_framing.txt produces pure English Practice offline and in LLM prompts."""
    csc_text = (SYLLABI / "01_csc10014_problem_framing.txt").read_text(encoding="utf-8")
    passages = [
        SourcePassage(
            source_ref="01_csc10014_problem_framing.txt · p.1",
            source_page=1,
            text=csc_text,
            origin="ai_formative",
            is_paginated=True,
            source_id="src-csc",
        )
    ]
    # Even if a caller passes default language="vi", English passages produce English items.
    for mode in ("mcq", "mixed"):
        res = generate_formative_questions(
            "Problem Framing and Solution Architecture",
            passages,
            llm=None,
            language="vi",
            mode=mode,
        )
        assert len(res.questions) >= 3
        if mode == "mixed":
            tf_items = [q for q in res.questions if q.kind == "true_false"]
            assert tf_items
            assert any(q.correct_index == 1 for q in tf_items), tf_items
        for q in res.questions:
            assert detect_language(q.prompt) != "vi", q.prompt
            assert detect_language(q.explanation) != "vi", q.explanation
            for choice in q.choices:
                assert detect_language(choice) != "vi", choice

    # Verify LLM prompt also requests English when passages are English.
    seen_prompts: list[str] = []

    class _SpyLLM(LLMClient):
        def complete(self, prompt, **kwargs):
            seen_prompts.append(prompt)
            return LLMResult(
                text=json.dumps({"questions": []}),
                input_tokens=1,
                output_tokens=1,
                cost_usd=0.0,
            )

    generate_formative_questions("Problem Framing", passages, llm=_SpyLLM(), language="vi")
    assert seen_prompts
    assert "Language: English (en)" in seen_prompts[0]

    # Saving an English syllabus via API updates course.language to "en".
    headers = _auth(client, "bug04_lang@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Problem Framing and Solution Architecture", "code": "CSC10014"},
    ).json()
    with app.state.database.sessions() as db:
        assert db.get(Course, course["id"]).language == "vi"
    saved = client.put(
        f"/api/v1/courses/{course['id']}/syllabus",
        headers=headers,
        json={
            "raw_text": csc_text,
            "course_info": {
                "code": "CSC10014",
                "title": "Problem Framing and Solution Architecture",
                "language": "en",
                "source_page": 1,
            },
        },
    )
    assert saved.status_code == 200, saved.text
    ws = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    assert ws["course_info"]["language"] == "en"
    with app.state.database.sessions() as db:
        assert db.get(Course, course["id"]).language == "en"


def test_bug24_stage_sources_and_recommendations_cover_untagged_and_syllabus_courses(
    app, client, clock
):
    """BUG-24: English syllabus upload & untagged/material-heavy stages surface verified catalog sources."""
    now = clock[0]
    with app.state.database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), now, restamp_by="test:502")
        db.commit()

    headers = _auth(client, "bug24@example.com")
    # 1. Create course without explicit language (UI upload pattern), save English syllabus & generate roadmap.
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Problem Framing and Solution Architecture", "code": "CSC10014"},
    ).json()
    csc_text = (SYLLABI / "01_csc10014_problem_framing.txt").read_text(encoding="utf-8")
    save_res = client.put(
        f"/api/v1/courses/{course['id']}/syllabus",
        headers=headers,
        json={
            "raw_text": csc_text,
            "course_info": {
                "code": "CSC10014",
                "title": "Problem Framing and Solution Architecture",
                "language": "en",
                "source_page": 1,
            },
        },
    )
    assert save_res.status_code == 200
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Orientation, Problem Framing, Solution Ladder, Functional vs Non-Functional Requirements.", "week": 1, "type": "topic"}
            ]
        },
    ).json()
    node_id = rm["nodes"][0]["id"]

    src_res = client.get(f"/api/v1/concepts/{node_id}/sources", headers=headers)
    assert src_res.status_code == 200
    assert src_res.json()["source_count"] >= 3
    assert src_res.json()["status"] == "ready"

    rec_res = client.get(f"/api/v1/roadmap-nodes/{node_id}/recommendations", headers=headers)
    assert rec_res.status_code == 200
    assert len(rec_res.json()["recommendations"]) >= 3

    # 2. Even if a node has zero NodeSubject rows and 5 attached user_material sources,
    #    nodes_sources fallback + catalog_limit=limit still returns catalog recommendations.
    with app.state.database.sessions() as db:
        db.query(NodeSubject).filter(NodeSubject.node_id == node_id).delete()
        course_row = db.get(Course, course["id"])
        rm_row = db.get(Roadmap, rm["id"])
        node_row = db.get(RoadmapNode, node_id)
        assert course_row and rm_row and node_row
        db.add(Source(course_id=course["id"], file_name="notes1.txt", page=1, text="Problem framing", kind="material"))
        db.commit()
        recs = get_or_generate_node_recommendations(
            db, node_row, rm_row.user_id, now, limit=5
        )
        assert any(r.kind == "catalog" for r in recs)


def test_single_passage_true_false_without_cues_returns_none_when_make_false():
    passage = SourcePassage(
        source_ref="Hashing · p.1",
        source_page=1,
        text="Hash Tables use a compression map to index buckets evenly.",
        origin="ai_formative",
        is_paginated=True,
        source_id="src-hash",
    )
    assert (
        _build_true_false_item(
            passage,
            passage.text,
            ["compression"],
            make_false=True,
            language="en",
        )
        is None
    )


def test_goal_short_acronyms_use_word_boundaries():
    html_session = start_diagnostic_session(
        track="it_cs",
        goal_text="Learn HTML and CSS",
        self_level="basic",
        llm=None,
    )
    assert "ml" not in html_session.mapped_course_ids
    assert "ai" not in html_session.mapped_course_ids

    algo_session = start_diagnostic_session(
        track="it_cs",
        goal_text="Explain algorithms",
        self_level="basic",
        llm=None,
    )
    assert "dsa" in algo_session.mapped_course_ids
    assert "ai" not in algo_session.mapped_course_ids
    assert "ml" not in algo_session.mapped_course_ids


def test_curriculum_resets_active_semester_on_trailing_section_heading():
    curriculum = """
HỌC KỲ 1:
1. CS101 | Nhập môn Lập trình | 4 TC
HỌC KỲ 2:
1. CS163 | Cấu trúc dữ liệu | 4 TC
9. PHỤ LỤC: CÁC HỌC PHẦN TỰ CHỌN TỰ DO
1. CS499 | Chuyên đề Tự chọn | 4 TC
Appendix: Additional Electives
2. CS498 | Seminar Tự chọn | 3 TC
"""
    extracted, _ = extract_program_curriculum(curriculum)
    by_code = {c["code"]: c for c in extracted}
    assert by_code["CS101"]["semester"] == 1
    assert by_code["CS163"]["semester"] == 2
    assert by_code["CS499"]["semester"] is None
    assert by_code["CS498"]["semester"] is None

