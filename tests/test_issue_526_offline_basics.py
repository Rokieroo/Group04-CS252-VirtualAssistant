"""Issue #526, R5: basic stages QA found empty offline get real catalog content.

QA's re-test (docs/qa/reports/lifecycle-round-2-2026-12-15.md, 5.2) saw no source
and no exercise on three first stages of a local SQLite run:

- "Orientation" (CSC10014): the bundled sample snapshot already covers it once
  seeded (``dev.py db seed-catalog --sample``); this test keeps it that way.
- "Limits and continuity" (a calculus course) and "Bài 1" of Toán 11 (lượng
  giác): no fine subject, no hand-listed source and no exercise pointer existed.
  They now tag ``math.limits`` and ``k12.trigonometry``, each with at least
  three hand-listed sources in the course's language and level and one OpenStax
  exercise pointer.
"""

import pytest
from conftest import register

from app.catalog.connectors import MANUAL_FILES
from app.catalog.connectors.base import check_record
from app.catalog.connectors.manual_yaml import ManualYamlConnector
from app.catalog.pointers import load_pointers
from app.catalog.sources import load_sources
from app.catalog.taxonomy import tag_node
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.pointer_repository import save_pointer

# (stage title as QA saw it, course title, subject, catalog language, catalog level)
STAGES = [
    ("Limits and continuity", "Calculus", "math.limits", "en", "undergrad"),
    (
        "Bài 1. Giá trị lượng giác của góc lượng giác",
        "Toán 11",
        "k12.trigonometry",
        "vi",
        "k12",
    ),
]


def _auth(client, email):
    return {"Authorization": "Bearer " + register(client, email=email)["access_token"]}


def _course(client, headers, title, level, language, nodes):
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": title, "level": level, "language": language},
    ).json()["id"]
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": nodes},
    )
    assert response.status_code == 201, response.text
    return response.json()["nodes"]


@pytest.mark.parametrize(("title", "course", "subject", "lang", "level"), STAGES)
def test_the_basic_stage_tags_to_its_own_topic(title, course, subject, lang, level):
    tags = {
        t.subject_id
        for t in tag_node({"title": title}, course=course)
        if not t.needs_review
    }
    assert subject in tags


def test_the_other_toan_11_lessons_of_chapter_1_tag_to_trigonometry():
    for title in (
        "Bài 2. Công thức lượng giác",
        "Bài 3. Hàm số lượng giác",
        "Bài 4. Phương trình lượng giác cơ bản",
    ):
        tags = {t.subject_id for t in tag_node({"title": title}, course="Toán 11")}
        assert "k12.trigonometry" in tags, title
    # The finer topics do not swallow unrelated titles.
    assert "math.limits" not in {
        t.subject_id
        for t in tag_node({"title": "Rate limiting and quotas"}, course="Web APIs")
    }


@pytest.mark.parametrize(("title", "course", "subject", "lang", "level"), STAGES)
def test_the_stage_has_three_lawful_sources_in_its_language(
    title, course, subject, lang, level
):
    sources = load_sources()
    records = [
        r
        for r in ManualYamlConnector(MANUAL_FILES, sources).records()
        if subject in r.subjects
    ]
    assert [
        (r.url, check_record(r, sources)) for r in records if check_record(r, sources)
    ] == []
    matching = [r for r in records if (r.language, r.level) == (lang, level)]
    assert len(matching) >= 3  # ENOUGH_CATALOG: the Sources tab reads "ready"
    assert len({r.url for r in matching}) == len(matching)


@pytest.mark.parametrize(("title", "course", "subject", "lang", "level"), STAGES)
def test_the_stage_has_a_link_only_exercise_pointer(
    title, course, subject, lang, level
):
    found = [p for p in load_pointers() if subject in p.subjects]
    assert found
    assert all(p.no_ai_ingest and p.license == "CC-BY-NC-SA-4.0" for p in found)


def test_the_practice_tab_shows_the_pointers_on_both_stages(app, client):
    with app.state.database.sessions() as db:
        for pointer in load_pointers():
            save_pointer(db, pointer)
        db.commit()
    headers = _auth(client, "r5@example.com")
    shown = {}
    for title, course, subject, lang, level in STAGES:
        account_level = "k12" if level == "k12" else "university"
        (node,) = _course(
            client,
            headers,
            course,
            account_level,
            lang,
            [{"title": title, "week": 1, "type": "topic"}],
        )
        response = client.get(
            f"/api/v1/roadmap-nodes/{node['id']}/exercise-pointers", headers=headers
        )
        assert response.status_code == 200, response.text
        shown[subject] = {p["title"] for p in response.json()["pointers"]}
    assert shown == {
        "math.limits": {"Calculus Volume 1"},
        "k12.trigonometry": {"Algebra and Trigonometry 2e"},
    }


def test_orientation_is_ready_once_the_sample_catalog_is_seeded(app, client, clock):
    with app.state.database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), clock[0], restamp_by="test:526")
        db.commit()
    headers = _auth(client, "orientation@example.com")
    (node,) = _course(
        client,
        headers,
        "Problem Framing and Solution Architecture",
        "university",
        "en",
        [{"title": "Orientation", "week": 1, "type": "topic"}],
    )
    response = client.get(f"/api/v1/concepts/{node['id']}/sources", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"
    assert response.json()["source_count"] >= 3
