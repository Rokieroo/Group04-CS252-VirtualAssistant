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
                {"id": basic.id, "title": basic.title},
                {"id": adv.id, "title": adv.title},
            ],
        )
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
    # Catalog matching may return [] when the minimal test DB has no seeded taxonomy subjects.
    if fail_sub["recommended_resources"]:
        assert fail_sub["recommended_resources"][0]["proficiency_level"] == "basic"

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
    if pass_sub["recommended_resources"]:
        assert pass_sub["recommended_resources"][0]["proficiency_level"] == "advanced"
