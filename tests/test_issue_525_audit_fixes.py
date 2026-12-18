"""#525: Library shows only the newest roadmap's stages; resource search holds the
learner's quota lock before counting."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from conftest import register

from app.catalog.verification import CHECKS, PASS
from assistant.backend import routes_resources
from assistant.backend.models import NodeResource, Resource, ResourceVerification


def _auth(client, email):
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _verified_resource(db, now, slug: str, title: str) -> Resource:
    res = Resource(
        url=f"https://ocw.mit.edu/{slug}",
        canonical_url=f"https://ocw.mit.edu/{slug}",
        title=title,
        provider="curated",
        kind="article",
        format="article",
        lang="en",
        license="open",
        is_free=True,
        verification_status="verified",
        proficiency_level="basic",
        content_hash=hashlib.sha256(slug.encode()).hexdigest(),
        domain="ocw.mit.edu",
        http_status=200,
    )
    db.add(res)
    db.flush()
    for check in CHECKS:
        db.add(
            ResourceVerification(
                resource_id=res.id, check_name=check, result=PASS, checked_at=now, checked_by="test"
            )
        )
    return res


def _generate(client, headers, course_id, title):
    response = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": title, "week": 1, "type": "topic"}]},
    )
    assert response.status_code == 201, response.text
    return response.json()["nodes"][0]["id"]


def test_library_leaves_out_resources_of_a_replaced_roadmap(app, client, clock):
    headers = _auth(client, "lib525@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS161", "language": "en"},
    ).json()

    old_node = _generate(client, headers, course["id"], "Recursion")
    with app.state.database.sessions() as db:
        old = _verified_resource(db, clock[0], "old-recursion", "Old recursion notes")
        db.add(NodeResource(node_id=old_node, resource_id=old.id, status="shown"))
        db.commit()

    clock[0] += timedelta(hours=1)
    new_node = _generate(client, headers, course["id"], "Recursion again")
    with app.state.database.sessions() as db:
        new = _verified_resource(db, clock[0], "new-recursion", "New recursion notes")
        db.add(NodeResource(node_id=new_node, resource_id=new.id, status="shown"))
        db.commit()

    items = client.get(f"/api/v1/library?course_id={course['id']}", headers=headers).json()["items"]
    titles = [item["title"] for item in items]
    assert "New recursion notes" in titles
    assert "Old recursion notes" not in titles


def test_resource_search_takes_the_quota_lock_before_counting(app, client, monkeypatch):
    headers = _auth(client, "search525@example.com")
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS161", "language": "en"},
    ).json()
    node_id = _generate(client, headers, course["id"], "Recursion")

    calls: list[str] = []
    real_count = routes_resources.recent_searches
    monkeypatch.setattr(routes_resources, "_lock_search_quota", lambda db, uid: calls.append(f"lock:{uid}"))

    def counting(db, uid, now):
        calls.append(f"count:{uid}")
        return real_count(db, uid, now)

    monkeypatch.setattr(routes_resources, "recent_searches", counting)

    response = client.post(f"/api/v1/roadmap-nodes/{node_id}/resources:search", headers=headers)
    assert response.status_code == 202
    assert calls[:2] == [f"lock:{user_id}", f"count:{user_id}"]
