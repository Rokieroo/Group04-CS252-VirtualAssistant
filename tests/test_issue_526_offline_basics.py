"""Issue #526, R5: basic stages QA found empty offline get real catalog content.

QA's re-test (docs/qa/reports/lifecycle-round-2-2026-12-15.md, 5.2) saw no source
and no exercise on three first stages of a local SQLite run:

- "Orientation" (CSC10014) tags to Problem framing, whose alias it is, but no
  source title says "orientation", so the matcher found none. It now falls back to
  the subject's name, and with OpenStax and MIT OCW Problem-solving sources in
  the sample snapshot alongside Wikipedia it reaches "ready" (>= 3 sources,
  at most two per host).
- "Limits and continuity" (a calculus course) and "Bài 1" of Toán 11 (lượng
  giác): no fine subject, no hand-listed source and no exercise pointer existed.
  They now tag ``math.limits`` and ``k12.trigonometry``, each with hand-listed
  sources in the course's language and level and one OpenStax exercise pointer.
  The sample snapshot holds all 10 automated sources verified via SafeFetcher
  (math.limits reaches "ready"; k12.trigonometry shows 2 vi.wikipedia.org sources
  while its 2 automated=false Khan Academy videos stay pending review per ADR 004 §7).
"""

from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlparse

import pytest
from sqlalchemy import select

from app.catalog.connectors import MANUAL_FILES
from app.catalog.connectors.base import check_record
from app.catalog.connectors.manual_yaml import ManualYamlConnector
from app.catalog.matching import CatalogIndex
from app.catalog.pointers import load_pointers
from app.catalog.sources import load_sources
from app.catalog.taxonomy import alias_subject_names, encode, tag_node
from assistant.backend.catalog_ingest import upsert_records
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.models import Resource, ResourceVerification
from assistant.backend.pointer_repository import save_pointer


@dataclass(frozen=True)
class StageCase:
    title: str
    course: str
    subject: str
    language: str
    catalog_level: str

    @property
    def account_level(self) -> str:
        return "k12" if self.catalog_level == "k12" else "university"


STAGES = (
    StageCase("Limits and continuity", "Calculus", "math.limits", "en", "undergrad"),
    StageCase(
        "Bài 1. Giá trị lượng giác của góc lượng giác",
        "Toán 11",
        "k12.trigonometry",
        "vi",
        "k12",
    ),
)


def _create_stage_node(client, headers, stage: StageCase):
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={
            "title": stage.course,
            "level": stage.account_level,
            "language": stage.language,
        },
    ).json()["id"]
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": stage.title, "week": 1, "type": "topic"}]},
    )
    assert response.status_code == 201, response.text
    (node,) = response.json()["nodes"]
    return node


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


@pytest.mark.parametrize("stage", STAGES, ids=lambda s: s.subject)
def test_the_basic_stage_tags_to_its_own_topic(stage: StageCase):
    tags = {
        t.subject_id
        for t in tag_node({"title": stage.title}, course=stage.course)
        if not t.needs_review
    }
    assert stage.subject in tags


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


@pytest.mark.parametrize("stage", STAGES, ids=lambda s: s.subject)
def test_the_stage_has_three_lawful_sources_in_its_language(stage: StageCase):
    sources = load_sources()
    records = [
        r
        for r in ManualYamlConnector(MANUAL_FILES, sources).records()
        if stage.subject in r.subjects
    ]
    assert [
        (r.url, check_record(r, sources)) for r in records if check_record(r, sources)
    ] == []
    matching = [
        r for r in records if (r.language, r.level) == (stage.language, stage.catalog_level)
    ]
    assert len(matching) >= 3
    assert len({r.url for r in matching}) == len(matching)


@pytest.mark.parametrize("stage", STAGES, ids=lambda s: s.subject)
def test_the_stage_has_a_link_only_exercise_pointer(stage: StageCase):
    found = [p for p in load_pointers() if stage.subject in p.subjects]
    assert found
    assert all(p.no_ai_ingest and p.license == "CC-BY-NC-SA-4.0" for p in found)


def test_the_practice_tab_shows_the_pointers_on_both_stages(app, client, headers):
    with app.state.database.sessions() as db:
        for pointer in load_pointers():
            save_pointer(db, pointer)
        db.commit()
    shown = {}
    for stage in STAGES:
        node = _create_stage_node(client, headers, stage)
        response = client.get(
            f"/api/v1/roadmap-nodes/{node['id']}/exercise-pointers", headers=headers
        )
        assert response.status_code == 200, response.text
        shown[stage.subject] = {p["title"] for p in response.json()["pointers"]}
    assert shown == {
        "math.limits": {"Calculus Volume 1"},
        "k12.trigonometry": {"Algebra and Trigonometry 2e"},
    }


def test_once_verified_the_sources_tab_fills_both_stages(app, client, headers, clock):
    _verify_hand_listed(app, {stage.subject for stage in STAGES}, clock[0])
    found = {}
    for stage in STAGES:
        node = _create_stage_node(client, headers, stage)
        response = client.get(f"/api/v1/concepts/{node['id']}/sources", headers=headers)
        assert response.status_code == 200, response.text
        found[stage.subject] = response.json()
    # Calculus: Wikipedia, MIT OCW and OpenStax, at most two per site.
    assert found["math.limits"]["status"] == "ready"
    assert found["math.limits"]["source_count"] >= 3
    # Toán 11: Vietnamese Wikipedia and Khan Academy in Vietnamese, two per site.
    trig = found["k12.trigonometry"]
    assert trig["status"] == "ready"
    assert trig["source_count"] >= 3
    sites = {urlparse(s["url"]).netloc for s in trig["sources"]}
    assert sites == {"vi.wikipedia.org", "vi.khanacademy.org"}


def test_a_title_that_is_only_an_alias_falls_back_to_the_subject_name():
    assert alias_subject_names("Orientation", {"ct.framing"}) == ("Problem framing",)
    assert alias_subject_names("Orientation", {"ct.framing"}, "vi") == ("Xác định vấn đề",)
    assert alias_subject_names("Problem framing", {"ct.framing"}) == ()
    assert alias_subject_names("Orientation", {"math.limits"}) == ()
    assert alias_subject_names("   ", {"ct.framing"}) == ()
    # Shared aliases return every matching subject name so alphabetical order cannot hide a match.
    assert alias_subject_names("Limit", {"math.calculus", "math.limits"}) == (
        "Calculus",
        "Limits and continuity",
    )


def test_alias_fallback_only_runs_when_primary_title_matches_nothing():
    resources = [
        {
            "id": "direct",
            "title": "Orientation guide",
            "url": "https://mit.edu/orientation",
            "domain": "mit.edu",
            "tier": 1,
            "lang": "en",
            "level": "undergrad",
            "is_free": True,
            "verification_status": "verified",
            "subjects": ["ct.framing"],
        },
        {
            "id": "fallback",
            "title": "Problem framing essentials",
            "url": "https://openstax.org/problem-framing",
            "domain": "openstax.org",
            "tier": 1,
            "lang": "en",
            "level": "undergrad",
            "is_free": True,
            "verification_status": "verified",
            "subjects": ["ct.framing"],
        },
    ]
    index = CatalogIndex(resources)
    node = {
        "title": "Orientation",
        "language": "en",
        "level": "undergrad",
        "subjects": ["ct.framing"],
    }
    assert [r["id"] for r in index.match(node)] == ["direct"]
    # When no source shares terms with the alias, fallback surfaces the canonical subject match.
    assert [r["id"] for r in index.match(node, exclude=("direct",))] == ["fallback"]

    # Shared alias: if the first subject name ("Calculus") matches nothing, the next ("Limits and continuity") still matches.
    shared_index = CatalogIndex(
        [
            {
                "id": "continuity",
                "title": "Continuity and discontinuities",
                "url": "https://openstax.org/continuity",
                "domain": "openstax.org",
                "tier": 1,
                "lang": "en",
                "level": "undergrad",
                "is_free": True,
                "verification_status": "verified",
                "subjects": ["math.limits"],
            }
        ]
    )
    shared_node = {
        "title": "Limit",
        "language": "en",
        "level": "undergrad",
        "subjects": ["math.calculus", "math.limits"],
    }
    assert [r["id"] for r in shared_index.match(shared_node)] == ["continuity"]


def test_alias_fallback_ignores_stale_alias_vector():
    """Fallback must drop node['vector'] so alias embeddings do not zero out fallback hits."""
    model = "sha256-word-bigram-256-v1"
    resources = [
        {
            "id": rid,
            "title": title,
            "url": f"https://{domain}/{rid}",
            "domain": domain,
            "tier": 1,
            "lang": "en",
            "level": "undergrad",
            "is_free": True,
            "verification_status": "verified",
            "subjects": ["ct.framing"],
            "vector": encode(title),
            "vector_model": model,
        }
        for rid, title, domain in (
            ("solving", "Problem solving", "en.wikipedia.org"),
            ("statement", "Problem statement", "en.wikipedia.org"),
            ("process", "Problem Solving Process", "ocw.mit.edu"),
            ("book", "7.5 Problem-Solving", "openstax.org"),
            ("other", "6.1 Problem Solving to Find Entrepreneurial Solutions", "openstax.org"),
        )
    ]
    index = CatalogIndex(resources)
    node = {
        "title": "Orientation",
        "language": "en",
        "level": "undergrad",
        "subjects": ["ct.framing"],
        "vector": encode("Orientation"),
        "vector_model": model,
    }
    matched = {r["id"] for r in index.match(node)}
    assert {"solving", "statement", "process", "book"} <= matched
    assert "other" not in matched


def test_orientation_shows_problem_framing_sources_from_the_sample(
    app, client, headers, clock
):
    with app.state.database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), clock[0], restamp_by="test:526")
        db.commit()
    node = _create_stage_node(
        client,
        headers,
        StageCase(
            "Orientation",
            "Problem Framing and Solution Architecture",
            "ct.framing",
            "en",
            "undergrad",
        ),
    )
    response = client.get(f"/api/v1/concepts/{node['id']}/sources", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert body["source_count"] >= 3
    assert all("Problem" in s["title"] for s in body["sources"])
    per_host = Counter(urlparse(s["url"]).netloc for s in body["sources"])
    assert max(per_host.values()) <= 2


def test_limits_and_trigonometry_load_from_the_sample_snapshot(
    app, client, headers, clock
):
    with app.state.database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), clock[0], restamp_by="test:526")
        db.commit()
    found = {}
    for stage in STAGES:
        node = _create_stage_node(client, headers, stage)
        response = client.get(f"/api/v1/concepts/{node['id']}/sources", headers=headers)
        assert response.status_code == 200, response.text
        found[stage.subject] = response.json()

    limits = found["math.limits"]
    assert limits["status"] == "ready"
    assert limits["source_count"] >= 3
    assert max(Counter(urlparse(s["url"]).netloc for s in limits["sources"]).values()) <= 2

    # The 2 vi.khanacademy.org videos stay pending (automated: false, ADR 004 §7),
    # so offline the sample snapshot serves the 2 verified vi.wikipedia.org articles.
    trig = found["k12.trigonometry"]
    assert trig["source_count"] == 2
    assert {urlparse(s["url"]).netloc for s in trig["sources"]} == {"vi.wikipedia.org"}
    assert trig["status"] == "insufficient"
