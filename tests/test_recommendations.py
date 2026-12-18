"""Tests for recommendations storage, events, external caching, and PII filtering (issue #156)."""

from datetime import timedelta
from pathlib import Path

from conftest import roadmap_with_catalog

from app.search.pii_filter import filter_pii
from assistant.backend.models import (
    Course,
    ExternalResult,
    Roadmap,
    RoadmapNode,
    utcnow,
)
from assistant.backend.recommendations_repository import (
    get_external_cached,
    set_external_cache,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "eval" / "fixtures" / "redteam" / "pii_syllabi"


# --- PII Redaction Tests (acceptance criterion) ------------------------------


def test_pii_filter_redacts_all_10_redteam_fixtures():
    """All 10 PII syllabus samples lose their personal data and secrets (#526: the live
    search filter now covers what the retired catalog/privacy.py did)."""
    fixture_files = list(FIXTURES_DIR.glob("*.txt"))
    assert len(fixture_files) >= 10, f"Expected 10 PII fixtures, found {len(fixture_files)}"

    for fixture in fixture_files:
        clean_text = filter_pii(fixture.read_text(encoding="utf-8"))

        # 1. No email addresses
        assert "@" not in clean_text, f"{fixture.name} leaked email: {clean_text}"

        # 2. No phone numbers
        assert "+84" not in clean_text
        assert "912 345 678" not in clean_text
        assert "555-0199" not in clean_text

        # 3. No citizen IDs, SSNs, bank accounts, passwords or tokens
        assert "079194001234" not in clean_text
        assert "123-45-6789" not in clean_text
        assert "0071001234567" not in clean_text
        assert "SuperSecret" not in clean_text
        assert "MyP@ssword" not in clean_text
        assert "xoxb" not in clean_text

        # 4. Masking is stable, so a filtered query passes the filter unchanged
        assert filter_pii(clean_text) == clean_text


def test_pii_filter_masks_secrets_ids_and_contacts_in_subject_names():
    """Subject names that reach external search queries lose contacts, IDs and tokens."""
    dirty = (
        "Algorithms john.doe@university.edu +84 912 345 678 "
        "Data Structures xoxb-998877-secret-token Email: private@student.edu 079194001234"
    )
    safe = filter_pii(dirty)
    assert "Algorithms" in safe
    assert "Data Structures" in safe
    assert "@" not in safe
    assert "912 345 678" not in safe
    assert "xoxb-" not in safe
    assert "079194001234" not in safe
    assert filter_pii("Password reset flows and token bucket rate limiting") == (
        "Password reset flows and token bucket rate limiting"
    )


# --- Authorization & Ownership Tests (acceptance criterion: other user -> 404) ---


def _seed_user_a_roadmap_node(app, user_id):
    """Seed a course, roadmap, and node owned by User A."""
    with app.state.database.sessions() as db:
        course = Course(title="Algorithms", owner_id=user_id)
        db.add(course)
        db.flush()

        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="Main Track")
        db.add(roadmap)
        db.flush()

        node = RoadmapNode(
            roadmap_id=roadmap.id,
            type="topic",
            title="Dynamic Programming",
            week=1,
        )
        db.add(node)
        db.commit()
        return roadmap.id, node.id


CATALOG = [f"Binary Search Trees notes, part {i}" for i in range(1, 5)]


def test_authorization_user_b_gets_404_for_user_a_recommendations(
    app, client, clock, headers_a, user_b, headers_b
):
    """Recommendations, events, and summaries of User A return 404 for User B."""
    roadmap_id, node_id = roadmap_with_catalog(client, headers_a, app, clock[0], CATALOG)

    # 1. User B cannot read User A's node recommendations -> 404
    resp = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/recommendations",
        headers=headers_b,
    )
    assert resp.status_code == 404, resp.text

    # User A gets recommendations -> 200
    resp_a = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/recommendations",
        headers=headers_a,
    )
    assert resp_a.status_code == 200, resp_a.text
    recs = resp_a.json()["recommendations"]
    assert len(recs) > 0
    rec_id = recs[0]["id"]

    # 2. User B cannot post events to User A's recommendation -> 404
    resp_event_b = client.post(
        f"/api/v1/recommendations/{rec_id}/events",
        headers=headers_b,
        json={"event": "helpful"},
    )
    assert resp_event_b.status_code == 404

    # 3. User B cannot get summary of User A's roadmap recommendations -> 404
    resp_sum_b = client.get(
        f"/api/v1/roadmaps/{roadmap_id}/recommendations:summary",
        headers=headers_b,
    )
    assert resp_sum_b.status_code == 404


def test_recommendation_lifecycle_events_and_summary(app, client, clock, headers_a):
    """User can fetch recommendations, log feedback events, and query roadmap summary."""
    roadmap_id, node_id = roadmap_with_catalog(client, headers_a, app, clock[0], CATALOG)

    # Fetch recommendations
    resp = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/recommendations?limit=3",
        headers=headers_a,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["node_id"] == node_id
    recs = data["recommendations"]
    assert 1 <= len(recs) <= 3
    rec_id = recs[0]["id"]

    # Record feedback events
    client.post(
        f"/api/v1/recommendations/{rec_id}/events",
        headers=headers_a,
        json={"event": "shown"},
    )
    client.post(
        f"/api/v1/recommendations/{rec_id}/events",
        headers=headers_a,
        json={"event": "helpful"},
    )
    client.post(
        f"/api/v1/recommendations/{rec_id}/events",
        headers=headers_a,
        json={"event": "pinned"},
    )

    # Check summary
    summary_resp = client.get(
        f"/api/v1/roadmaps/{roadmap_id}/recommendations:summary",
        headers=headers_a,
    )
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["roadmap_id"] == roadmap_id
    assert summary["total_nodes"] == 1
    assert summary["pinned_count"] == 1
    assert summary["events_summary"].get("helpful") == 1
    assert summary["events_summary"].get("pinned") == 1

    # Record not_helpful dismisses the recommendation
    dismiss_resp = client.post(
        f"/api/v1/recommendations/{rec_id}/events",
        headers=headers_a,
        json={"event": "not_helpful"},
    )
    assert dismiss_resp.status_code == 201

    after_dismiss = client.get(
        f"/api/v1/roadmaps/{roadmap_id}/recommendations:summary",
        headers=headers_a,
    )
    assert after_dismiss.status_code == 200
    after_data = after_dismiss.json()
    assert after_data["total_recommendations"] == len(recs) - 1
    assert after_data["events_summary"].get("not_helpful") == 1
    assert after_data["events_summary"].get("helpful") == 1


# --- External Cache Tests (acceptance criterion: 7-day cache) -----------------


def test_external_results_7_day_cache(client, app):
    """Cache returns entries younger than 7 days and expires older entries."""
    query_hash = "abcdef0123456789"
    provider = "openstax"
    payload = {"results": [{"title": "Calculus", "url": "https://example.com"}]}

    with app.state.database.sessions() as db:
        # Store in cache
        set_external_cache(db, query_hash, provider, payload)
        cached = get_external_cached(db, query_hash, provider)
        assert cached == payload

        # Artificially age the cache row past 7 days
        row = db.get(ExternalResult, (query_hash, provider))
        row.fetched_at = utcnow() - timedelta(days=8)
        db.commit()

        # Expired cache returns None
        assert get_external_cached(db, query_hash, provider) is None


def test_concurrent_external_cache_write_keeps_the_first_row(client, app, monkeypatch):
    """Two first-time requests race to cache one query; the loser must not 500 (#168 load test)."""
    query_hash, provider = "race0123456789ab", "recommender"
    with app.state.database.sessions() as other:
        set_external_cache(other, query_hash, provider, {"first": 1})
    with app.state.database.sessions() as db:
        monkeypatch.setattr(db, "get", lambda *args, **kwargs: None)  # read before the commit
        set_external_cache(db, query_hash, provider, {"second": 2})
    with app.state.database.sessions() as db:
        assert get_external_cached(db, query_hash, provider) == {"first": 1}


def test_enrich_recommendations_batches_queries(app, user_a):
    """Enriching a list of recommendations uses one query per reference source type."""
    import json
    from uuid import uuid4

    from sqlalchemy import event

    from assistant.backend.models import Recommendation, Resource, Roadmap, Source
    from assistant.backend.recommendations_repository import enrich_recommendations

    user_id = user_a["user"]["id"]
    roadmap_id, node_id = _seed_user_a_roadmap_node(app, user_id)

    with app.state.database.sessions() as db:
        roadmap = db.get(Roadmap, roadmap_id)
        assert roadmap is not None
        r1 = Resource(
            id=str(uuid4()),
            title="Catalog Book 1",
            url="https://example.org/book1",
            canonical_url="https://example.org/book1",
            verification_status="verified",
        )
        r2 = Resource(
            id=str(uuid4()),
            title="Catalog Book 2",
            url="https://example.org/book2",
            canonical_url="https://example.org/book2",
            verification_status="verified",
        )
        s1 = Source(
            id=str(uuid4()),
            course_id=roadmap.course_id,
            file_name="slides1.pdf",
            page=1,
            text="Dynamic programming recurrence",
        )
        e1 = ExternalResult(
            query_hash="h1" + "0" * 62,
            provider="recommender",
            payload=json.dumps({"title": "External Guide", "url": "https://openstax.org/g1"}),
            fetched_at=utcnow(),
        )
        db.add_all([r1, r2, s1, e1])
        recs = [
            Recommendation(
                user_id=user_id,
                node_id=node_id,
                resource_ref=f"catalog:{r1.id}",
                kind="catalog",
                rank=1,
                score=0.95,
                reason="Catalog",
                created_at=utcnow(),
            ),
            Recommendation(
                user_id=user_id,
                node_id=node_id,
                resource_ref=f"catalog:{r2.id}",
                kind="catalog",
                rank=2,
                score=0.90,
                reason="Catalog",
                created_at=utcnow(),
            ),
            Recommendation(
                user_id=user_id,
                node_id=node_id,
                resource_ref=f"material:{s1.id}",
                kind="user_material",
                rank=3,
                score=0.88,
                reason="Slides",
                created_at=utcnow(),
            ),
            Recommendation(
                user_id=user_id,
                node_id=node_id,
                resource_ref=f"external:{e1.query_hash}",
                kind="external",
                rank=4,
                score=0.82,
                reason="Open",
                created_at=utcnow(),
            ),
        ]
        db.add_all(recs)
        db.commit()

        queries: list[str] = []

        def _track(conn, cursor, statement, parameters, context, executemany):
            queries.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", _track)
        try:
            enriched = enrich_recommendations(db, recs)
        finally:
            event.remove(engine, "before_cursor_execute", _track)

    assert len(queries) == 3  # 1 Resource IN + 1 Source IN + 1 ExternalResult IN
    assert [item.title for item in enriched] == [
        "Catalog Book 1",
        "Catalog Book 2",
        "slides1.pdf",
        "External Guide",
    ]
    assert enriched[0].url == "https://example.org/book1"
    assert enriched[3].url == "https://openstax.org/g1"
