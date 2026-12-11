"""Quota locking, pre-cap OER filtering and recommendation locking (#410)."""

from __future__ import annotations

import threading
from datetime import timedelta

from test_library_api_hardening import _course_with_stage, _learner

from assistant.backend import personalize_repository
from assistant.backend.catalog_repository import _match_eligible


class _FakeIndex:
    def __init__(self, ids):
        self.ids = ids
        self.calls = 0

    def match(self, context, *, limit, exclude=()):
        self.calls += 1
        return [{"id": i} for i in self.ids if i not in exclude][:limit]


class _FakeCatalog:
    def __init__(self, ids):
        self.index = _FakeIndex(ids)


def test_ineligible_matches_cannot_crowd_out_an_eligible_one():
    catalog = _FakeCatalog([f"paywalled-{i}" for i in range(25)] + ["free-oer"])
    picked = _match_eligible(catalog, {}, 5, set(), lambda ids: {i for i in ids if i == "free-oer"})
    assert [r["id"] for r in picked] == ["free-oer"]


def test_eligible_matching_keeps_rank_order_and_cap():
    catalog = _FakeCatalog(["a", "b", "c", "d", "e", "f", "g"])
    picked = _match_eligible(catalog, {}, 3, {"a"}, lambda ids: {i for i in ids if i != "c"})
    assert [r["id"] for r in picked] == ["b", "d", "e"]
    # Without a filter the old single call is kept.
    assert [r["id"] for r in _match_eligible(catalog, {}, 2, set(), None)] == ["a", "b"]


def test_sqlite_proposal_lock_is_held_until_the_transaction_ends(app):
    with app.state.database.sessions() as db:
        personalize_repository._hold_local_propose_lock(db, "user-lock-1")
        # Re-entry in the same transaction does not deadlock.
        personalize_repository._hold_local_propose_lock(db, "user-lock-1")
        lock = personalize_repository._LOCAL_PROPOSE_LOCKS["user-lock-1"]
        assert lock.locked()
        with db.begin_nested():
            pass  # a savepoint ending must not release it
        assert lock.locked()
        acquired_elsewhere = threading.Event()

        def other():
            if lock.acquire(timeout=0.2):
                acquired_elsewhere.set()
                lock.release()

        t = threading.Thread(target=other)
        t.start()
        t.join()
        assert not acquired_elsewhere.is_set()
        db.rollback()
    assert not lock.locked()


def test_not_helpful_keeps_the_first_dismissal_time(app, client, clock):
    from assistant.backend.models import Recommendation
    from assistant.backend.recommendations_repository import record_recommendation_event

    headers = _learner(client, "rec-lock@example.com")
    _, node_id = _course_with_stage(client, headers)
    with app.state.database.sessions() as db:
        now = clock[0]
        from assistant.backend.models import Roadmap, RoadmapNode

        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        rec = Recommendation(
            user_id=user_id, node_id=node_id, kind="catalog", resource_ref="catalog:x",
            rank=0, score=1.0, reason="test", created_at=now,
        )
        db.add(rec)
        db.commit()
        rec_id = rec.id
    with app.state.database.sessions() as db:
        assert record_recommendation_event(db, rec_id, user_id, "not_helpful", now)
    with app.state.database.sessions() as db:
        assert record_recommendation_event(
            db, rec_id, user_id, "not_helpful", now + timedelta(hours=1)
        )
        assert db.get(Recommendation, rec_id).dismissed_at.replace(tzinfo=None) == now.replace(
            tzinfo=None
        )


def test_recommendations_rebuild_when_search_cache_updates_before_lock(app, client, clock, monkeypatch):
    from assistant.backend import recommendations_repository as rec_repo
    from assistant.backend.models import Roadmap, RoadmapNode

    headers = _learner(client, "rec-cache-race@example.com")
    _, node_id = _course_with_stage(client, headers)
    now = clock[0]

    calls = 0
    real_cached = rec_repo.cached_search_entries

    def fake_cached(db, sigs, at, *, populate_existing=False):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {}
        return {
            sig: (
                {
                    "status": "ready",
                    "resources": [
                        {
                            "url": "https://ocw.mit.edu/courses/sorting",
                            "title": "MIT OCW Sorting",
                            "provider": "tavily",
                            "format": "reading",
                            "lang": "en",
                            "domain": "ocw.mit.edu",
                            "is_free": True,
                            "minutes": 20,
                            "score": 0.95,
                            "breakdown": {"relevance": 0.95},
                            "reason": "Verified lecture notes",
                            "evidence_quote": "Sorting algorithms",
                            "content_hash": "hash-sorting",
                            "excerpt": "Sorting algorithms overview",
                            "pinned": False,
                        }
                    ],
                    "reserve": [],
                },
                at - timedelta(minutes=1),
            )
            for sig in sigs
        }

    monkeypatch.setattr(rec_repo, "cached_search_entries", fake_cached)
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        recs = rec_repo.get_or_generate_nodes_recommendations(db, [node], user_id, now)
        db.commit()
        assert any(r.kind == "external" for r in recs[node.id])
    assert real_cached is not None
