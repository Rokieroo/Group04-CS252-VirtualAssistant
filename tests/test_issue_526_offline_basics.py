"""Issue #526, R5: basic stages QA found empty offline get real catalog content.

QA's re-test (docs/qa/reports/lifecycle-round-2-2026-12-15.md, 5.2) saw no source
and no exercise on three first stages of a local SQLite run:

- "Orientation" (CSC10014) tags to Problem framing, whose alias it is, but no
  source title says "orientation", so the matcher found none. It now falls back to
  the subject's name, and shows the sample's Problem framing sources whose titles
  share words with it. It stays a gap until the catalog has three of them.
- "Limits and continuity" (a calculus course) and "Bài 1" of Toán 11 (lượng
  giác): no fine subject, no hand-listed source and no exercise pointer existed.
  They now tag ``math.limits`` and ``k12.trigonometry``, each with hand-listed
  sources in the course's language and level and one OpenStax exercise pointer.
"""

import pytest
from conftest import register
from sqlalchemy import select

from app.catalog.connectors import MANUAL_FILES
from app.catalog.connectors.base import check_record
from app.catalog.connectors.manual_yaml import ManualYamlConnector
from app.catalog.pointers import load_pointers
from app.catalog.sources import load_sources
from app.catalog.taxonomy import named_by_alias, tag_node
from assistant.backend.catalog_ingest import upsert_records
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.models import Resource, ResourceVerification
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
    assert len(matching) >= 3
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


def _verify_hand_listed(app, subjects, now):
    """Store the hand-listed sources of ``subjects`` and pass them as verify_catalog would."""
    sources = load_sources()
    records = [
        r
        for r in ManualYamlConnector(MANUAL_FILES, sources).records()
        if set(r.subjects) & subjects
    ]
    with app.state.database.sessions() as db:
        upsert_records(db, records, connector="manual_yaml", now=now, sources=sources)
        db.flush()
        stored = db.scalars(
            select(Resource).where(
                Resource.canonical_url.in_({r.external_id for r in records})
            )
        ).all()
        assert len(stored) == len(records)
        for row in stored:
            row.verification_status, row.http_status = "verified", 200
            row.content_hash = "sha256:test"
            for check in ("fetch", "domain", "license", "metadata"):
                db.add(
                    ResourceVerification(
                        resource_id=row.id,
                        check_name=check,
                        result="pass",
                        checked_by="auto",
                        checked_at=now,
                    )
                )
        db.commit()


def test_once_verified_the_sources_tab_fills_both_stages(app, client, clock):
    _verify_hand_listed(app, {stage[2] for stage in STAGES}, clock[0])
    headers = _auth(client, "sources@example.com")
    found = {}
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
        response = client.get(f"/api/v1/concepts/{node['id']}/sources", headers=headers)
        assert response.status_code == 200, response.text
        found[subject] = response.json()
    # Calculus: Wikipedia, MIT OCW and OpenStax, at most two per site.
    assert found["math.limits"]["status"] == "ready"
    assert found["math.limits"]["source_count"] >= 3
    # Toán 11: Vietnamese Wikipedia and Khan Academy in Vietnamese, two per site.
    trig = found["k12.trigonometry"]
    assert trig["status"] == "ready"
    assert trig["source_count"] >= 3
    sites = {s["url"].split("/")[2] for s in trig["sources"]}
    assert sites == {"vi.wikipedia.org", "vi.khanacademy.org"}


def test_a_title_that_is_only_an_alias_falls_back_to_the_subject_name():
    assert named_by_alias("Orientation", {"ct.framing"}) == "Problem framing"
    assert named_by_alias("Orientation", {"ct.framing"}, "vi") == "Xác định vấn đề"
    assert named_by_alias("Problem framing", {"ct.framing"}) is None
    assert named_by_alias("Orientation", {"math.limits"}) is None


def test_orientation_shows_problem_framing_sources_from_the_sample(app, client, clock):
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
    body = response.json()
    assert body["source_count"] >= 1
    assert all("Problem" in s["title"] for s in body["sources"])
