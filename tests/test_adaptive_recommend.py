"""Adaptive proficiency tagging & learner-level resource ranking tests (#333)."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from conftest import register

from app.catalog import (
    classify_proficiency,
    classify_proficiency_heuristic,
    proficiency_fit,
    target_proficiency_from_learner,
)
from app.catalog.matching import CatalogIndex
from app.catalog.taxonomy import tag_records
from app.catalog.verification import CHECKS, PASS
from app.llm import FakeLLM
from app.recommend import recommend
from app.vetting import Learner, Node, ScoredResource
from app.vetting.filters import content_failure
from assistant.backend.models import Resource, ResourceVerification


def _auth(client, email="adapt@example.com"):
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_proficiency_classification_heuristic_and_scripted_llm():
    assert classify_proficiency_heuristic("Hash Tables Visualized (Beginner Guide)") == "basic"
    assert classify_proficiency_heuristic("Nhập môn thuật toán cơ bản") == "basic"
    assert classify_proficiency_heuristic("Algorithms and Data Structures Notes") == "intermediate"
    assert classify_proficiency_heuristic("Advanced Amortized Proofs & ArXiv Paper") == "advanced"
    assert classify_proficiency_heuristic("Giải thuật tối ưu vận dụng cao") == "advanced"

    # Scripted LLM overrides heuristic; invalid JSON falls back safely.
    assert (
        classify_proficiency(
            "Algorithms Notes",
            llm=FakeLLM({"Algorithms": json.dumps({"proficiency_level": "advanced"})}),
        )
        == "advanced"
    )
    assert (
        classify_proficiency(
            "Introduction to Arrays",
            llm=FakeLLM({"Arrays": "not valid json"}),
        )
        == "basic"
    )

    assert target_proficiency_from_learner(test_score=55.0) == "basic"
    assert target_proficiency_from_learner(test_score=75.0) == "intermediate"
    assert target_proficiency_from_learner(test_score=90.0) == "advanced"
    assert proficiency_fit("basic", "basic") == 1.0
    assert proficiency_fit("basic", "advanced") < proficiency_fit("intermediate", "advanced")


def test_catalog_index_adapts_level_fit_and_oer_priority():
    subject = "cs.algorithms.hashing"
    rows = [
        {
            "id": "res-adv",
            "title": "Hash Tables",
            "url": "https://mit.edu/hash-adv",
            "domain": "mit.edu",
            "lang": "en",
            "level": "undergrad",
            "tier": 1,
            "is_free": True,
            "proficiency_level": "advanced",
            "verification_status": "verified",
            "subjects": {subject},
            "vector": None,
            "vector_model": None,
            "format": "article",
        },
        {
            "id": "res-paid",
            "title": "Hash Tables",
            "url": "https://paid.edu/hash-mid",
            "domain": "paid.edu",
            "lang": "en",
            "level": "undergrad",
            "tier": 1,
            "is_free": False,
            "proficiency_level": "basic",
            "verification_status": "verified",
            "subjects": {subject},
            "vector": None,
            "vector_model": None,
            "format": "video",
        },
        {
            "id": "res-basic",
            "title": "Hash Tables",
            "url": "https://visualgo.net/en/hashtable",
            "domain": "visualgo.net",
            "lang": "en",
            "level": "undergrad",
            "tier": 1,
            "is_free": True,
            "proficiency_level": "basic",
            "verification_status": "verified",
            "subjects": {subject},
            "vector": None,
            "vector_model": None,
            "format": "exercise",
        },
    ]
    index = CatalogIndex(rows)
    base_node = {"title": "Hash Tables", "language": "en", "level": "undergrad", "subjects": [subject]}

    # Baseline without target keeps level_fit == 1.0
    baseline = index.match(base_node, limit=3)
    assert all(item["breakdown"]["level_fit"] == 1.0 for item in baseline)

    # Low test score (<70 -> basic): free basic OER ranks before paid basic and advanced
    struggling = index.match({**base_node, "best_test_score": 55.0}, limit=3)
    assert struggling[0]["id"] == "res-basic"
    assert struggling[0]["breakdown"]["level_fit"] == 1.0
    adv_entry = next(item for item in struggling if item["id"] == "res-adv")
    assert adv_entry["breakdown"]["level_fit"] == 0.25

    # High score (>=85 -> advanced): advanced research source ranks #1
    mastered = index.match({**base_node, "best_test_score": 92.0}, limit=3)
    assert mastered[0]["id"] == "res-adv"
    assert mastered[0]["breakdown"]["level_fit"] == 1.0


def test_recommend_prioritizes_user_material_oer_and_preserves_k12_filter():
    user_row = {
        "kind": "user_material",
        "id": "src-own",
        "title": "My Lecture 6 Slides",
        "url": None,
        "format": "document",
        "score": 1.0,
        "pages": [1, 2],
    }
    ext_basic = ScoredResource(
        url="https://oer.edu/hash-intro",
        title="Introduction to Hash Tables",
        provider="web",
        format="reading",
        lang="en",
        domain="oer.edu",
        is_free=True,
        minutes=20,
        score=0.82,
        breakdown={},
        reason="Intro OER",
        evidence_quote="Hash tables map keys to buckets.",
        content_hash="h1",
        excerpt="",
    )
    ext_adv = ScoredResource(
        url="https://arxiv.org/abs/hash-proof",
        title="Advanced Theorem Proofs for Hashing",
        provider="web",
        format="reading",
        lang="en",
        domain="arxiv.org",
        is_free=True,
        minutes=40,
        score=0.85,
        breakdown={},
        reason="Research paper",
        evidence_quote="Formal theorem proof for universal hashing.",
        content_hash="h2",
        excerpt="",
    )

    recs_basic = recommend(
        Node("Hash Tables"),
        Learner(langs=("en",), level="university", proficiency_level="basic"),
        database=[user_row],
        external=lambda: [ext_adv, ext_basic],
        limit=3,
    )
    assert recs_basic[0].kind == "user_material"
    assert recs_basic[1].url == "https://oer.edu/hash-intro"

    # K-12 adult gate remains intact
    adult_doc = SimpleNamespace(text="NSFW 18+ gambling mature audience", lang="en", adult=True)
    assert content_failure(adult_doc, Learner(langs=("vi", "en"), k12=True)) == "age"


def test_assessment_submit_drives_adaptive_recommendations_api(app, client, clock):
    headers = _auth(client, "adapt_api@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures and Algorithms", "code": "CS163", "language": "en"},
    ).json()

    # Seed verified basic and advanced catalog resources on Hash Tables
    with app.state.database.sessions() as db:
        now = clock[0]
        basic = Resource(
            url="https://visualgo.net/en/hashtable",
            canonical_url="https://visualgo.net/en/hashtable",
            title="Hash Tables Visualized Beginner Guide",
            provider="curated",
            kind="article",
            format="article",
            lang="en",
            license="CC-BY-4.0",
            is_free=True,
            verification_status="verified",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"basic-hash").hexdigest(),
            domain="visualgo.net",
            http_status=200,
        )
        adv = Resource(
            url="https://ocw.mit.edu/hash-advanced-proof",
            canonical_url="https://ocw.mit.edu/hash-advanced-proof",
            title="Advanced Hash Tables Amortization Proofs",
            provider="curated",
            kind="article",
            format="article",
            lang="en",
            license="CC-BY-NC-SA-4.0",
            is_free=True,
            verification_status="verified",
            proficiency_level="advanced",
            content_hash=hashlib.sha256(b"adv-hash").hexdigest(),
            domain="ocw.mit.edu",
            http_status=200,
        )
        db.add_all([basic, adv])
        db.flush()
        for res in (basic, adv):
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
        tag_records(
            db,
            "resource",
            [
                {"id": basic.id, "title": basic.title, "course": "Data Structures and Algorithms"},
                {"id": adv.id, "title": adv.title, "course": "Data Structures and Algorithms"},
            ],
        )
        basic_id, adv_id = basic.id, adv.id
        db.commit()

    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Hash Tables", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]

    # The stage test cites the learner's own slide (ADR 004 Option B)
    upload = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={"file": ("hashing.txt", (
            b"Hash Tables use a compression map to index buckets evenly. "
            b"Separate chaining stores colliding keys inside dynamic linked lists at each bucket. "
            b"Universal hashing picks a hash function uniformly at random to guarantee O(1) expected chain length."
        ), "text/plain")},
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text

    questions = client.get(
        f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers
    ).json()["questions"]
    from assistant.backend.models import FormativeAssessment

    with app.state.database.sessions() as db:
        from sqlalchemy import select

        key = {
            row.id: (row.correct_index, len(json.loads(row.choices_json)))
            for row in db.scalars(
                select(FormativeAssessment).where(FormativeAssessment.node_id == node_id)
            )
        }

    # Failing quiz (<70%) recommends basic resource first
    fail_sub = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={
            "answers": [
                {"question_id": q["id"], "selected_index": (key[q["id"]][0] + 1) % key[q["id"]][1]}
                for q in questions
            ]
        },
    ).json()
    assert fail_sub["recommended_level"] == "basic"
    fail_catalog = [r for r in fail_sub["recommended_resources"] if r["url"]]
    assert fail_catalog, "Expected catalog matches on failing assessment submit"
    assert fail_catalog[0]["id"] == basic_id
    assert fail_catalog[0]["proficiency_level"] == "basic"
    if len(fail_catalog) > 1:
        assert [r["id"] for r in fail_catalog[:2]] == [basic_id, adv_id]

    # Passing with 100% recommends advanced resource first on recommendation refresh
    pass_sub = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={
            "answers": [
                {"question_id": q["id"], "selected_index": key[q["id"]][0]}
                for q in questions
            ]
        },
    ).json()
    assert pass_sub["recommended_level"] == "advanced"
    pass_catalog = [r for r in pass_sub["recommended_resources"] if r["url"]]
    assert pass_catalog, "Expected catalog matches on passing assessment submit"
    assert pass_catalog[0]["id"] == adv_id
    assert pass_catalog[0]["proficiency_level"] == "advanced"


def test_catalog_index_never_lets_level_fit_override_topical_threshold():
    subject = "cs.algorithms.hashing"
    index = CatalogIndex(
        [
            {
                "id": "res-unrelated",
                "title": "Database Locks Concurrency Primer",
                "url": "https://mit.edu/db-locks",
                "domain": "mit.edu",
                "lang": "en",
                "level": "undergrad",
                "tier": 1,
                "is_free": True,
                "proficiency_level": "basic",
                "verification_status": "verified",
                "subjects": {subject},
                "vector": None,
                "vector_model": None,
                "format": "article",
            }
        ]
    )
    matches = index.match(
        {
            "title": "Hash Tables",
            "language": "en",
            "level": "undergrad",
            "subjects": [subject],
            "best_test_score": 40.0,
        },
        limit=5,
    )
    assert matches == []


def test_enrich_resource_proficiencies_and_ingest_retag_isolation(app, client, clock, monkeypatch):
    from app.catalog.connectors import CatalogRecord
    from app.catalog.sources import load_sources
    from assistant.backend.catalog_ingest import (
        enrich_resource_proficiencies,
        upsert_records,
    )
    from assistant.backend.catalog_models import ResourceSubject

    del client
    now = clock[0]

    def _rec(prof_title: str = "Algorithms Notes"):
        return CatalogRecord(
            provider="mit_ocw",
            external_id="cs-200",
            url="https://ocw.mit.edu/cs-200",
            title=prof_title,
            format="article",
            language="en",
            license="CC-BY-4.0",
            is_free=True,
            level="undergrad",
            code="CS200",
            department="EECS",
            description="Standard notes",
        )

    sources = load_sources()
    monkeypatch.setattr("assistant.backend.catalog_ingest.check_record", lambda r, s: None)

    with app.state.database.sessions() as db:
        upsert_records(db, [_rec()], connector="mit_ocw", now=now, sources=sources)
        res = db.query(Resource).filter(Resource.canonical_url == "https://ocw.mit.edu/cs-200").one()
        assert res.proficiency_level == "intermediate"

        # Simulate manual/LLM enrichment + semantic tag; null proficiency backfill must not retag subjects.
        res.proficiency_level = None
        db.query(ResourceSubject).filter(ResourceSubject.resource_id == res.id).delete()
        db.add(ResourceSubject(resource_id=res.id, subject_id="ds", confidence=0.95, method="llm"))
        db.commit()

        tag_calls = []
        import assistant.backend.catalog_ingest as ci_mod

        orig_tag_records = ci_mod.tag_records
        monkeypatch.setattr(ci_mod, "tag_records", lambda *a, **kw: tag_calls.append(a[2]) or orig_tag_records(*a, **kw))

        report = upsert_records(db, [_rec()], connector="mit_ocw", now=now, sources=sources)
        db.commit()
        assert report.updated == 1
        assert tag_calls == [[]]  # proficiency-only fill did NOT enqueue retagging
        assert res.proficiency_level == "intermediate"
        assert db.query(ResourceSubject).filter(ResourceSubject.resource_id == res.id, ResourceSubject.method == "llm").count() == 1

        # enrich_resource_proficiencies persists LLM classification and preserves it across offline re-ingest.
        llm = FakeLLM({"Algorithms": json.dumps({"proficiency_level": "advanced"})})
        updated = enrich_resource_proficiencies(db, llm=llm, resource_ids=[res.id])
        db.commit()
        assert updated == 1
        db.refresh(res)
        assert res.proficiency_level == "advanced"

        upsert_records(db, [_rec()], connector="mit_ocw", now=now, sources=sources)
        db.commit()
        db.refresh(res)
        assert res.proficiency_level == "advanced"


def test_recommendation_cache_invalidation_fsrs_mastery_and_race_guard(app, client, clock, monkeypatch):
    from datetime import timedelta

    from sqlalchemy import select

    from assistant.backend.catalog_models import Concept, Item
    from assistant.backend.models import (
        Recommendation,
        ReviewCard,
        RoadmapNode,
        Source,
    )
    from assistant.backend.recommendations_repository import (
        get_or_generate_node_recommendations,
    )

    headers = _auth(client, "rec_cache@example.com")
    now = clock[0]
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures and Algorithms", "language": "en"},
    ).json()
    with app.state.database.sessions() as db:
        basic = Resource(
            url="https://visualgo.net/en/cache-bst",
            canonical_url="https://visualgo.net/en/cache-bst",
            title="Binary Search Trees Beginner Guide",
            provider="curated",
            kind="article",
            format="article",
            lang="en",
            license="CC-BY-4.0",
            is_free=True,
            verification_status="verified",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"cache-b").hexdigest(),
            domain="visualgo.net",
            http_status=200,
        )
        adv = Resource(
            url="https://ocw.mit.edu/cache-bst-adv",
            canonical_url="https://ocw.mit.edu/cache-bst-adv",
            title="Advanced Binary Search Trees Proofs",
            provider="curated",
            kind="article",
            format="article",
            lang="en",
            license="CC-BY-4.0",
            is_free=True,
            verification_status="verified",
            proficiency_level="advanced",
            content_hash=hashlib.sha256(b"cache-a").hexdigest(),
            domain="ocw.mit.edu",
            http_status=200,
        )
        db.add_all([basic, adv])
        db.flush()
        for res in (basic, adv):
            for chk in CHECKS:
                db.add(ResourceVerification(resource_id=res.id, check_name=chk, result=PASS, checked_at=now, checked_by="test"))
        tag_records(
            db,
            "resource",
            [
                {"id": basic.id, "title": basic.title, "course": "Data Structures and Algorithms"},
                {"id": adv.id, "title": adv.title, "course": "Data Structures and Algorithms"},
            ],
        )
        db.commit()
        basic_id, adv_id = basic.id, adv.id

    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Binary Search Trees", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]

    # 1. No test score -> FSRS mastery (>= 0.85 -> advanced) drives target proficiency and ranks advanced first.
    with app.state.database.sessions() as db:
        src = Source(course_id=course["id"], file_name="n.txt", page=1, text="BST", kind="material")
        concept = Concept(course_id=course["id"], slug="bst", title="Binary Search Trees")
        db.add_all([src, concept])
        db.flush()
        item = Item(concept_id=concept.id, source_id=src.id, type="short", prompt="Q", answer="A")
        db.add(item)
        db.flush()
        db.add(
            ReviewCard(
                user_id=user_id,
                item_id=item.id,
                node_id=node_id,
                due_at=now + timedelta(days=5),
                stability=30.0,
                difficulty=2.0,
                state=2,
                step=0,
                last_review=now,
            )
        )
        db.commit()
        node = db.get(RoadmapNode, node_id)
        recs = get_or_generate_node_recommendations(db, node, user_id, now)
        assert recs[0].resource_ref == f"catalog:{adv_id}"
        active_rows = list(
            db.scalars(
                select(Recommendation).where(
                    Recommendation.node_id == node_id, Recommendation.dismissed_at.is_(None)
                )
            )
        )
        assert all(r.target_proficiency == "advanced" for r in active_rows)

        # 2. Target proficiency change (best_test_score drops to 50 -> basic) invalidates cached list within TTL!
        node.best_test_score = 50.0
        db.commit()
        recs_basic = get_or_generate_node_recommendations(db, node, user_id, now + timedelta(minutes=1))
        assert recs_basic[0].resource_ref == f"catalog:{basic_id}"
        active_after = list(
            db.scalars(
                select(Recommendation).where(
                    Recommendation.node_id == node_id, Recommendation.dismissed_at.is_(None)
                )
            )
        )
        assert all(r.target_proficiency == "basic" for r in active_after)

        # 3. Race guard: if best_test_score changes mid-refresh before insert, persisted rows reflect fresh target.
        for r in active_after:
            r.dismissed_at = now
        db.commit()
        node.best_test_score = 50.0  # stale in-memory value before compute

        import assistant.backend.recommendations_repository as rec_repo

        orig_recommend = rec_repo.recommend
        raced = False

        def racing_recommend(*args, **kwargs):
            nonlocal raced
            if not raced:
                raced = True
                with app.state.database.sessions() as other_db:
                    other_node = other_db.get(RoadmapNode, node_id)
                    other_node.best_test_score = 95.0
                    other_db.commit()
            return orig_recommend(*args, **kwargs)

        monkeypatch.setattr(rec_repo, "recommend", racing_recommend)
        recs_raced = get_or_generate_node_recommendations(
            db, node, user_id, now + timedelta(minutes=2)
        )
        assert recs_raced[0].resource_ref == f"catalog:{adv_id}"
        persisted_raced = list(
            db.scalars(
                select(Recommendation)
                .where(
                    Recommendation.node_id == node_id,
                    Recommendation.dismissed_at.is_(None),
                )
                .order_by(Recommendation.rank)
            )
        )
        assert persisted_raced
        assert all(r.target_proficiency == "advanced" for r in persisted_raced)
        assert persisted_raced[0].resource_ref == f"catalog:{adv_id}"
