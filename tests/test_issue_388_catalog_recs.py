"""Regression tests for catalog eligibility matching and recommendation cache refresh (#388)."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from sqlalchemy import select
from test_library_api_hardening import _course_with_stage, _learner

from app.catalog.matching import CatalogIndex
from app.catalog.taxonomy import tag_records
from app.catalog.verification import CHECKS, PASS
from assistant.backend import recommendations_repository as rec_repo
from assistant.backend.catalog_repository import VerifiedCatalog, _match_eligible
from assistant.backend.models import (
    Job,
    Recommendation,
    Resource,
    ResourceVerification,
    Roadmap,
    RoadmapNode,
)


class _FakeIndex:
    def __init__(self, ids: list[str]):
        self.ids = ids
        self.calls = 0

    def match(self, context, *, limit: int, exclude=()):
        del context
        self.calls += 1
        return [{"id": i} for i in self.ids if i not in exclude][:limit]


class _FakeCatalog:
    def __init__(self, ids: list[str]):
        self.index = _FakeIndex(ids)


def _curation_payload(url: str, title: str) -> dict:
    return {
        "status": "ready",
        "resources": [
            {
                "url": url,
                "title": title,
                "provider": "tavily",
                "format": "reading",
                "lang": "en",
                "domain": url.split("/")[2],
                "is_free": True,
                "minutes": 20,
                "score": 0.95,
                "breakdown": {"relevance": 0.95},
                "reason": "Verified lecture notes",
                "evidence_quote": "Binary search tree operations",
                "content_hash": hashlib.sha256(url.encode()).hexdigest(),
                "excerpt": f"Overview of {title}",
                "pinned": False,
            }
        ],
        "reserve": [],
    }


def _verified_resource(db, now, url: str, title: str, *, is_free: bool = True) -> Resource:
    res = Resource(
        url=url,
        canonical_url=url,
        title=title,
        provider="curated",
        kind="article",
        format="article",
        lang="en",
        license="CC-BY-4.0",
        is_free=is_free,
        verification_status="verified",
        proficiency_level="basic",
        content_hash=hashlib.sha256(url.encode()).hexdigest(),
        domain=url.split("/")[2],
        http_status=200,
    )
    db.add(res)
    db.flush()
    for chk in CHECKS:
        db.add(
            ResourceVerification(
                resource_id=res.id,
                check_name=chk,
                result=PASS,
                checked_at=now,
                checked_by="test",
            )
        )
    return res


# --- Item 1: catalog_repository._match_eligible ------------------------------


def test_match_eligible_does_not_stop_after_80_rejected_candidates():
    """Over 80 rejected matches ahead of eligible ones must not hide eligible sources."""
    rejected = [f"paywalled-{i}" for i in range(105)]
    eligible = [f"free-{i}" for i in range(7)]
    catalog = _FakeCatalog(rejected + eligible)

    picked = _match_eligible(
        catalog,
        {},
        5,
        set(),
        lambda ids: {i for i in ids if i.startswith("free-")},
    )

    assert [r["id"] for r in picked] == ["free-0", "free-1", "free-2", "free-3", "free-4"]


def test_match_eligible_exhausts_pool_when_fewer_than_room_eligible():
    """When fewer than ``room`` eligible items exist past 80 rejected ones, return all found."""
    rejected = [f"paywalled-{i}" for i in range(100)]
    catalog = _FakeCatalog(rejected + ["free-a", "free-b"])

    picked = _match_eligible(
        catalog,
        {},
        5,
        set(),
        lambda ids: {i for i in ids if i.startswith("free-")},
    )
    assert [r["id"] for r in picked] == ["free-a", "free-b"]

    empty_catalog = _FakeCatalog([f"paywalled-{i}" for i in range(100)])
    assert _match_eligible(empty_catalog, {}, 5, set(), lambda ids: set()) == []


def test_match_eligible_real_catalog_index_pre_excludes_ineligible_before_window():
    """Eligibility applies before CatalogIndex's candidate window and domain cap."""
    rows = []
    # 95 higher-scoring paywalled/ineligible resources (all on a single domain to also
    # stress domain-cap crowding).
    for i in range(95):
        rows.append(
            {
                "id": f"paid-{i}",
                "title": "Binary Search Trees",
                "url": f"https://www.oreilly.com/bst-{i}",
                "lang": "en",
                "level": "undergrad",
                "subjects": {"cs.ds"},
                "tier": 1,
                "is_free": True,
                "format": "article",
                "domain": "oreilly.com",
                "verification_status": "verified",
            }
        )
    # 6 free OER resources across 3 domains so MMR domain cap (2/domain) can select 5.
    free_domains = [
        "visualgo.net",
        "visualgo.net",
        "ocw.mit.edu",
        "ocw.mit.edu",
        "en.wikipedia.org",
        "en.wikipedia.org",
    ]
    for i, domain in enumerate(free_domains):
        rows.append(
            {
                "id": f"free-{i}",
                "title": f"Binary Search Trees guide {i}",
                "url": f"https://{domain}/bst-{i}",
                "lang": "en",
                "level": "undergrad",
                "subjects": {"cs.ds"},
                "tier": 2,
                "is_free": True,
                "format": "article",
                "domain": domain,
                "verification_status": "verified",
            }
        )

    catalog = VerifiedCatalog(rows, CatalogIndex(rows))
    context = {
        "title": "Binary Search Trees",
        "language": "en",
        "level": "undergrad",
        "subjects": {"cs.ds"},
        "textbooks": [],
    }
    picked = _match_eligible(
        catalog,
        context,
        5,
        set(),
        lambda ids: {i for i in ids if i.startswith("free-")},
    )

    assert len(picked) == 5
    assert all(r["id"].startswith("free-") for r in picked)


def test_library_api_returns_eligible_sources_hidden_behind_90_ineligible_matches(
    app, client, clock
):
    """Library endpoint still surfaces free OER sources behind >80 paid/paywalled matches."""
    headers = _learner(client, "lib-deep-pool@example.com")
    course_id, _ = _course_with_stage(client, headers, title="Binary Search Trees")

    with app.state.database.sessions() as db:
        now = clock[0]
        to_tag: list[dict] = []
        for i in range(90):
            paid = _verified_resource(
                db,
                now,
                f"https://paid{i}.mit.edu/bst-{i}",
                f"Binary Search Trees Paid Course {i}",
                is_free=False,
            )
            to_tag.append({"id": paid.id, "title": paid.title})
        free_1 = _verified_resource(
            db,
            now,
            "https://visualgo.net/en/bst-deep-1",
            "Binary Search Trees Open Guide 1",
            is_free=True,
        )
        free_2 = _verified_resource(
            db,
            now,
            "https://ocw.mit.edu/bst-deep-2",
            "Binary Search Trees Open Guide 2",
            is_free=True,
        )
        to_tag.extend(
            [
                {"id": free_1.id, "title": free_1.title},
                {"id": free_2.id, "title": free_2.title},
            ]
        )
        tag_records(db, "resource", to_tag)
        db.commit()

    resp = client.get(
        f"/api/v1/library?course_id={course_id}&kind=external",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    titles = {item["title"] for item in resp.json()["items"]}
    assert "Binary Search Trees Open Guide 1" in titles
    assert "Binary Search Trees Open Guide 2" in titles
    assert not any("Paid Course" in title for title in titles)


# --- Item 2: recommendations_repository refreshed search cache ---------------


def test_recommendations_rebuild_on_cache_commit_clears_obsolete_search_request(
    app, client, clock, monkeypatch
):
    """A search committed before the lock rebuilds candidates and skips redundant search jobs."""
    headers = _learner(client, "rec-388-commit@example.com")
    _, node_id = _course_with_stage(client, headers)
    now = clock[0]
    calls = 0

    def fake_cached(db, sigs, at, *, populate_existing=False):
        del db
        nonlocal calls
        calls += 1
        if calls == 1:
            assert not populate_existing
            return {}
        assert populate_existing
        return {
            sig: (
                _curation_payload("https://ocw.mit.edu/courses/bst-fresh", "MIT OCW Fresh BST"),
                at - timedelta(minutes=1),
            )
            for sig in sigs
        }

    monkeypatch.setattr(rec_repo, "cached_search_entries", fake_cached)

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        recs = rec_repo.get_or_generate_nodes_recommendations(db, [node], user_id, now)

        assert any(
            r.kind == "external" and r.title == "MIT OCW Fresh BST" for r in recs[node.id]
        )
        persisted = db.scalars(
            select(Recommendation).where(
                Recommendation.node_id == node.id,
                Recommendation.user_id == user_id,
                Recommendation.dismissed_at.is_(None),
            )
        ).all()
        assert any(r.kind == "external" for r in persisted)
        # Obsolete nodes_needing_search entry from the pre-lock build must be cleared.
        queued_jobs = db.scalars(
            select(Job).where(Job.kind == "search_resources", Job.user_id == user_id)
        ).all()
        assert queued_jobs == []


def test_recommendations_rebuild_when_refreshed_cache_payload_changes_at_same_timestamp(
    app, client, clock, monkeypatch
):
    """Cache payload updates must trigger a rebuild even when timestamp, target, and feedback stay equal."""
    headers = _learner(client, "rec-388-same-ts@example.com")
    _, node_id = _course_with_stage(client, headers)
    now = clock[0]
    same_ts = now - timedelta(minutes=2)
    calls = 0

    def fake_cached(db, sigs, at, *, populate_existing=False):
        del db, at, populate_existing
        nonlocal calls
        calls += 1
        if calls == 1:
            payload = _curation_payload("https://ocw.mit.edu/bst-old", "Old Cached BST")
        else:
            payload = _curation_payload("https://ocw.mit.edu/bst-new", "New Cached BST")
        return {sig: (payload, same_ts) for sig in sigs}

    monkeypatch.setattr(rec_repo, "cached_search_entries", fake_cached)

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        recs = rec_repo.get_or_generate_nodes_recommendations(db, [node], user_id, now)

        titles = {r.title for r in recs[node.id] if r.kind == "external"}
        assert "New Cached BST" in titles
        assert "Old Cached BST" not in titles


def test_recommendations_rebuild_when_cache_disappears_before_lock(
    app, client, clock, monkeypatch
):
    """If a cached entry disappears/expires before the lock, drop it, rebuild, and queue search."""
    headers = _learner(client, "rec-388-vanish@example.com")
    _, node_id = _course_with_stage(client, headers)
    now = clock[0]
    calls = 0

    def fake_cached(db, sigs, at, *, populate_existing=False):
        del db
        nonlocal calls
        calls += 1
        if calls == 1:
            return {
                sig: (
                    _curation_payload("https://ocw.mit.edu/bst-stale", "Stale Cached BST"),
                    at - timedelta(minutes=5),
                )
                for sig in sigs
            }
        return {}

    monkeypatch.setattr(rec_repo, "cached_search_entries", fake_cached)

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        recs = rec_repo.get_or_generate_nodes_recommendations(db, [node], user_id, now)

        assert all(r.kind != "external" for r in recs[node.id])
        queued_jobs = db.scalars(
            select(Job).where(Job.kind == "search_resources", Job.user_id == user_id)
        ).all()
        assert len(queued_jobs) == 1


def test_recommendations_fast_path_skips_rebuild_when_cache_is_unchanged(
    app, client, clock, monkeypatch
):
    """When cache, target, and feedback do not change under lock, avoid rebuilding candidates."""
    headers = _learner(client, "rec-388-fastpath@example.com")
    _, node_id = _course_with_stage(client, headers)
    now = clock[0]
    stable_ts = now - timedelta(minutes=3)
    stable_payload = _curation_payload("https://ocw.mit.edu/bst-stable", "Stable Cached BST")

    monkeypatch.setattr(
        rec_repo,
        "cached_search_entries",
        lambda db, sigs, at, *, populate_existing=False: {
            sig: (stable_payload, stable_ts) for sig in sigs
        },
    )

    real_nodes_sources = rec_repo.nodes_sources
    build_calls = 0

    def counted_nodes_sources(*args, **kwargs):
        nonlocal build_calls
        build_calls += 1
        return real_nodes_sources(*args, **kwargs)

    monkeypatch.setattr(rec_repo, "nodes_sources", counted_nodes_sources)

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        recs = rec_repo.get_or_generate_nodes_recommendations(db, [node], user_id, now)

        assert build_calls == 1
        assert any(
            r.kind == "external" and r.title == "Stable Cached BST" for r in recs[node.id]
        )
