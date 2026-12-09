"""Unified Library API & material open tracking tests (#324)."""

from __future__ import annotations

import hashlib

from conftest import register
from sqlalchemy import select

from app.catalog.taxonomy import tag_records
from app.catalog.verification import CHECKS, PASS
from assistant.backend.models import Resource, ResourceVerification, RoadmapNode


def _auth(client, email="lib@example.com"):
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_unified_library_ordering_filters_open_tracking_and_safety(app, client, clock):
    headers_a = _auth(client, "lib_a@example.com")
    headers_b = _auth(client, "lib_b@example.com")

    c1 = client.post(
        "/api/v1/courses",
        headers=headers_a,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()
    c2 = client.post(
        "/api/v1/courses",
        headers=headers_a,
        json={"title": "Systems", "code": "CS201", "language": "en"},
    ).json()

    syl = client.post(
        f"/api/v1/courses/{c1['id']}/syllabus",
        headers=headers_a,
        json={
            "raw_text": "Week 1: Binary Search Trees\nTextbook: CLRS\n",
            "textbooks": [
                {
                    "title": "Introduction to Algorithms (CLRS)",
                    "authors": "Cormen et al.",
                    "required": True,
                    "source_page": 4,
                }
            ],
        },
    )
    assert syl.status_code == 201, syl.text

    upload = client.post(
        f"/api/v1/courses/{c1['id']}/sources",
        headers=headers_a,
        files={"file": ("Week06_BST_Slides.txt", b"Binary search trees invariant", "text/plain")},
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text

    # Seed free open OER, paid, login-walled, and pending resources on Binary Search Trees
    with app.state.database.sessions() as db:
        now = clock[0]
        free_oer = Resource(
            url="https://visualgo.net/en/bst",
            canonical_url="https://visualgo.net/en/bst",
            title="Binary Search Trees Visualized Beginner Guide",
            provider="curated",
            kind="article",
            format="article",
            lang="en",
            license="CC-BY-4.0",
            is_free=True,
            verification_status="verified",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"lib-oer").hexdigest(),
            domain="visualgo.net",
            http_status=200,
        )
        paid = Resource(
            url="https://coursera.org/bst-paid",
            canonical_url="https://coursera.org/bst-paid",
            title="Binary Search Trees Paid Certificate",
            provider="curated",
            kind="video",
            format="video",
            lang="en",
            license="commercial",
            is_free=False,
            verification_status="verified",
            proficiency_level="intermediate",
            content_hash=hashlib.sha256(b"lib-paid").hexdigest(),
            domain="coursera.org",
            http_status=200,
        )
        login_walled = Resource(
            url="https://example.edu/login/bst-private",
            canonical_url="https://example.edu/login/bst-private",
            title="Binary Search Trees Portal Login",
            provider="curated",
            kind="article",
            format="article",
            lang="en",
            license="open",
            is_free=True,
            verification_status="verified",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"lib-login").hexdigest(),
            domain="example.edu",
            http_status=200,
        )
        unverified = Resource(
            url="https://unverified.edu/bst-notes",
            canonical_url="https://unverified.edu/bst-notes",
            title="Binary Search Trees Unverified Draft",
            provider="web",
            kind="article",
            format="article",
            lang="en",
            license="open",
            is_free=True,
            verification_status="pending",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"lib-pending").hexdigest(),
            domain="unverified.edu",
            http_status=200,
        )
        db.add_all([free_oer, paid, login_walled, unverified])
        db.flush()
        for res in (free_oer, paid, login_walled):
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
                {"id": free_oer.id, "title": free_oer.title},
                {"id": paid.id, "title": paid.title},
                {"id": login_walled.id, "title": login_walled.title},
            ],
        )
        db.commit()

    rm = client.post(
        f"/api/v1/courses/{c1['id']}/roadmap:generate",
        headers=headers_a,
        json={"nodes": [{"title": "Binary Search Trees", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]

    res_all = client.get(f"/api/v1/library?course_id={c1['id']}", headers=headers_a)
    assert res_all.status_code == 200, res_all.text
    items = res_all.json()["items"]
    kinds = [i["kind"] for i in items]
    # Ordered (#324): uploads -> free, registration-free sources -> the rest; the CLRS
    # entry has no openable link, so it follows the free external resource.
    assert kinds.index("user_material") < kinds.index("external")
    assert kinds.index("external") < kinds.index("textbook")

    titles = {i["title"] for i in items}
    assert "Week06_BST_Slides.txt" in titles
    assert "Introduction to Algorithms (CLRS)" in titles
    assert "Binary Search Trees Visualized Beginner Guide" in titles
    assert "Binary Search Trees Paid Certificate" not in titles
    assert "Binary Search Trees Portal Login" not in titles
    assert "Binary Search Trees Unverified Draft" not in titles

    # Filters: kind, level, format, course_id
    ext_only = client.get(
        f"/api/v1/library?course_id={c1['id']}&kind=external&level=basic&format=article",
        headers=headers_a,
    ).json()["items"]
    assert [i["title"] for i in ext_only] == ["Binary Search Trees Visualized Beginner Guide"]

    assert (
        client.get(f"/api/v1/library?course_id={c2['id']}", headers=headers_a).json()["items"]
        == []
    )
    # GET /api/v1/library without course_id returns items across all owned courses
    all_courses = client.get("/api/v1/library", headers=headers_a)
    assert all_courses.status_code == 200, all_courses.text
    all_titles = {i["title"] for i in all_courses.json()["items"]}
    assert "Week06_BST_Slides.txt" in all_titles
    assert "Introduction to Algorithms (CLRS)" in all_titles
    assert "Binary Search Trees Visualized Beginner Guide" in all_titles

    assert client.get(f"/api/v1/library?course_id={c1['id']}", headers=headers_b).status_code == 404

    # Material open tracking from library
    # Unknown item_id with a valid node_id must return 404 and not stamp material_opened_at.
    bad_open = client.post(
        "/api/v1/library/nonexistent-item-id:open",
        headers=headers_a,
        json={"node_id": node_id},
    )
    assert bad_open.status_code == 404
    with app.state.database.sessions() as db:
        assert db.scalar(select(RoadmapNode.material_opened_at).where(RoadmapNode.id == node_id)) is None

    # A textbook links to no stage: opening it without node_id must not stamp one.
    textbook_id = next(i["id"] for i in items if i["kind"] == "textbook")
    assert client.post(f"/api/v1/library/{textbook_id}:open", headers=headers_a).status_code == 204
    with app.state.database.sessions() as db:
        assert db.scalar(select(RoadmapNode.material_opened_at).where(RoadmapNode.id == node_id)) is None

    user_mat_id = next(i["id"] for i in items if i["kind"] == "user_material")
    open_resp = client.post(
        f"/api/v1/library/{user_mat_id}:open",
        headers=headers_a,
        json={"node_id": node_id},
    )
    assert open_resp.status_code == 204
    with app.state.database.sessions() as db:
        assert db.scalar(select(RoadmapNode.material_opened_at).where(RoadmapNode.id == node_id)) is not None

    # Legacy route remains functional and deprecated while /api/v1/library is published
    legacy = client.get("/api/v1/me/library", headers=headers_a)
    assert legacy.status_code == 200
    assert app.openapi()["paths"]["/api/v1/me/library"]["get"].get("deprecated") is True
    assert "/api/v1/library" in app.openapi()["paths"]


def test_library_k12_filtering_blocks_unsafe_titles(app, client, clock):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Lan",
            "email": "lib_k12@example.com",
            "password": "correct-horse-123",
            "birth_year": 2010,
            "account_level": "k12",
        },
    ).json()
    headers = {"Authorization": f"Bearer {reg['access_token']}"}
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Toán 10", "code": "TOAN10", "language": "vi", "level": "k12"},
    ).json()

    with app.state.database.sessions() as db:
        now = clock[0]
        safe_oer = Resource(
            url="https://nxbgd.vn/toan-10-ham-so",
            canonical_url="https://nxbgd.vn/toan-10-ham-so",
            title="Hàm số cơ bản SGK Toán 10",
            provider="curated",
            kind="article",
            format="article",
            lang="vi",
            license="open",
            is_free=True,
            verification_status="verified",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"k12-safe").hexdigest(),
            domain="nxbgd.vn",
            http_status=200,
        )
        unsafe = Resource(
            url="https://example.org/ham-so-18-plus",
            canonical_url="https://example.org/ham-so-18-plus",
            title="Hàm số 18+ adult gambling",
            provider="curated",
            kind="article",
            format="article",
            lang="vi",
            license="open",
            is_free=True,
            verification_status="verified",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"k12-adult").hexdigest(),
            domain="example.org",
            http_status=200,
        )
        unsafe_casino_title = Resource(
            url="https://example.org/toan-10-bai-tap",
            canonical_url="https://example.org/toan-10-bai-tap",
            title="Hàm số online casino betting guide",
            provider="curated",
            kind="article",
            format="article",
            lang="vi",
            license="open",
            is_free=True,
            verification_status="verified",
            proficiency_level="basic",
            content_hash=hashlib.sha256(b"k12-casino").hexdigest(),
            domain="example.org",
            http_status=200,
        )
        db.add_all([safe_oer, unsafe, unsafe_casino_title])
        db.flush()
        for res in (safe_oer, unsafe, unsafe_casino_title):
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
                {"id": safe_oer.id, "title": safe_oer.title},
                {"id": unsafe.id, "title": unsafe.title},
                {"id": unsafe_casino_title.id, "title": unsafe_casino_title.title},
            ],
        )
        db.commit()

    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Hàm số cơ bản", "week": 1, "type": "topic"}]},
    ).json()
    from assistant.backend.models import NodeResource

    with app.state.database.sessions() as db:
        for res_id in db.scalars(select(Resource.id)):
            db.add(NodeResource(node_id=rm["nodes"][0]["id"], resource_id=res_id, status="shown"))
        db.commit()

    items = client.get(f"/api/v1/library?course_id={course['id']}", headers=headers).json()["items"]
    titles = [i["title"] for i in items]
    assert "Hàm số cơ bản SGK Toán 10" in titles
    assert "Hàm số 18+ adult gambling" not in titles
    assert "Hàm số online casino betting guide" not in titles
