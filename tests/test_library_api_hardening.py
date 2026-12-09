"""Library API hardening from the PR #364 review backlog (#392)."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from sqlalchemy import select

from app.catalog.taxonomy import tag_records
from app.catalog.verification import CHECKS, PASS
from assistant.backend.catalog_models import NodeMaterial
from assistant.backend.models import (
    CourseTextbook,
    NodeResource,
    Resource,
    ResourceVerification,
    RoadmapNode,
    Source,
)


def _learner(client, email, *, k12=False):
    payload = {"name": "Lan", "email": email, "password": "correct-horse-123",
               "birth_year": 2010 if k12 else 2004}
    if k12:
        payload["account_level"] = "k12"
    body = client.post("/api/v1/auth/register", json=payload).json()
    return {"Authorization": f"Bearer {body['access_token']}"}


def _course_with_stage(client, headers, title="Binary Search Trees", **course):
    c = client.post("/api/v1/courses", headers=headers,
                    json={"title": "Algorithms", "code": "CS163", "language": "en", **course}).json()
    rm = client.post(f"/api/v1/courses/{c['id']}/roadmap:generate", headers=headers,
                     json={"nodes": [{"title": title, "week": 1, "type": "topic"}]}).json()
    return c["id"], rm["nodes"][0]["id"]


def _resource(db, now, url, title, *, is_free=True, checked_at=None, lang="en"):
    res = Resource(url=url, canonical_url=url, title=title, provider="curated", kind="article",
                   format="article", lang=lang, license="CC-BY-4.0", is_free=is_free,
                   verification_status="verified", proficiency_level="basic",
                   content_hash=hashlib.sha256(url.encode()).hexdigest(),
                   domain=url.split("/")[2], http_status=200)
    db.add(res)
    db.flush()
    for chk in CHECKS:
        db.add(ResourceVerification(resource_id=res.id, check_name=chk, result=PASS,
                                    checked_at=checked_at or now, checked_by="test"))
    return res


def _titles(client, headers, course_id):
    res = client.get(f"/api/v1/library?course_id={course_id}", headers=headers)
    assert res.status_code == 200, res.text
    return [i["title"] for i in res.json()["items"]]


def _opened(app, node_id):
    with app.state.database.sessions() as db:
        return db.scalar(select(RoadmapNode.material_opened_at).where(RoadmapNode.id == node_id))


def test_saved_resources_pass_the_read_gate_and_need_stated_free_access(app, client, clock):
    headers = _learner(client, "lib-gate@example.com")
    course_id, node_id = _course_with_stage(client, headers)
    with app.state.database.sessions() as db:
        now = clock[0]
        fresh = _resource(db, now, "https://visualgo.net/en/bst-fresh", "Fresh BST guide")
        expired = _resource(db, now, "https://visualgo.net/en/bst-old", "Expired BST guide",
                            checked_at=now - timedelta(days=90))
        unknown = _resource(db, now, "https://visualgo.net/en/bst-free", "Maybe free BST guide",
                            is_free=None)
        for res in (fresh, expired, unknown):
            db.add(NodeResource(node_id=node_id, resource_id=res.id, status="shown"))
        db.commit()
    titles = _titles(client, headers, course_id)
    assert "Fresh BST guide" in titles
    assert "Expired BST guide" not in titles  # its checks lapsed: no longer verified
    assert "Maybe free BST guide" not in titles  # free access was never stated


def test_paywalled_textbook_keeps_its_entry_without_a_link(app, client):
    headers = _learner(client, "lib-paywall@example.com")
    course_id, _ = _course_with_stage(client, headers)
    with app.state.database.sessions() as db:
        db.add_all([
            CourseTextbook(course_id=course_id, title="Paywalled Book", required=True,
                           url="https://www.oreilly.com/library/view/algorithms", source_page=3),
            CourseTextbook(course_id=course_id, title="Open Book", required=False,
                           url="https://visualgo.net/en/book", source_page=None),
        ])
        db.commit()
    items = client.get(f"/api/v1/library?course_id={course_id}", headers=headers).json()["items"]
    books = {i["title"]: i for i in items if i["kind"] == "textbook"}
    assert books["Paywalled Book"]["url"] is None
    assert books["Paywalled Book"]["source_page"] == 3
    assert books["Open Book"]["url"] == "https://visualgo.net/en/book"
    # The openable book comes before the entry without a link.
    titles = [i["title"] for i in items]
    assert titles.index("Open Book") < titles.index("Paywalled Book")


def test_k12_stage_keeps_official_sources_and_drops_out_of_scope_ones(app, client, clock):
    headers = _learner(client, "lib-k12-scope@example.com", k12=True)
    course_id, node_id = _course_with_stage(client, headers, title="Hàm số cơ bản",
                                            language="vi", level="k12")
    with app.state.database.sessions() as db:
        now = clock[0]
        official = _resource(db, now, "https://moet.gov.vn/ham-so-co-ban", "Hàm số cơ bản (Bộ GD)",
                             lang="vi")
        university = _resource(db, now, "https://www.coursera.org/learn/functions",
                               "Functions free audit", lang="vi")
        for res in (official, university):
            db.add(NodeResource(node_id=node_id, resource_id=res.id, status="shown"))
        db.commit()
    titles = _titles(client, headers, course_id)
    assert "Hàm số cơ bản (Bộ GD)" in titles
    assert "Functions free audit" not in titles  # a source the registry serves to universities


def test_uploads_do_not_use_up_the_external_slots(app, client, clock):
    headers = _learner(client, "lib-slots@example.com")
    course_id, node_id = _course_with_stage(client, headers)
    with app.state.database.sessions() as db:
        now = clock[0]
        res = _resource(db, now, "https://visualgo.net/en/bst", "Binary Search Trees Visualized")
        tag_records(db, "resource", [{"id": res.id, "title": res.title}])
        for i in range(5):
            src = Source(id=f"slot-{i}", course_id=course_id, kind="material",
                         file_name=f"bst-part-{i}.pdf", page=1, text="Binary search trees notes")
            db.add(src)
            db.flush()
            db.add(NodeMaterial(node_id=node_id, source_id=src.id, confidence=1.0, method="manual"))
        db.commit()
    titles = _titles(client, headers, course_id)
    assert sum(t.startswith("bst-part-") for t in titles) == 5
    assert "Binary Search Trees Visualized" in titles


def test_upload_open_resolves_the_whole_file_and_skips_rejected_pages(app, client):
    headers = _learner(client, "lib-open-file@example.com")
    course_id, node_id = _course_with_stage(client, headers)
    _, other_node = _course_with_stage(client, headers, title="Heaps")
    with app.state.database.sessions() as db:
        for page in (1, 2, 3):
            db.add(Source(id=f"file-p{page}", course_id=course_id, kind="material",
                          file_name="bst.pdf", page=page, text=f"page {page}"))
        db.flush()
        db.add(NodeMaterial(node_id=node_id, source_id="file-p2", confidence=1.0, method="manual"))
        db.add(NodeMaterial(node_id=other_node, source_id="file-p3", confidence=0.0,
                            method="manual"))
        db.commit()
    items = client.get(f"/api/v1/library?course_id={course_id}", headers=headers).json()["items"]
    file_id = next(i["id"] for i in items if i["title"] == "bst.pdf")
    assert file_id == "file-p1"  # the listing's representative page is not the attached one
    assert client.post(f"/api/v1/library/{file_id}:open", headers=headers).status_code == 204
    assert _opened(app, node_id) is not None
    assert _opened(app, other_node) is None  # a rejected page opens nothing


def test_open_refuses_a_stage_of_another_course(app, client):
    headers = _learner(client, "lib-open-target@example.com")
    course_a, node_a = _course_with_stage(client, headers)
    _, node_b = _course_with_stage(client, headers, title="Heaps")
    with app.state.database.sessions() as db:
        book = CourseTextbook(course_id=course_a, title="CLRS", required=True)
        db.add(book)
        db.commit()
        book_id = book.id
    res = client.post(f"/api/v1/library/{book_id}:open", headers=headers, json={"node_id": node_b})
    assert res.status_code == 404
    assert _opened(app, node_b) is None
    res = client.post(f"/api/v1/library/{book_id}:open", headers=headers, json={"node_id": node_a})
    assert res.status_code == 204
    assert _opened(app, node_a) is not None


def test_external_open_follows_the_stages_that_list_it(app, client, clock):
    headers = _learner(client, "lib-open-ext@example.com")
    _, node_a = _course_with_stage(client, headers)
    _, node_b = _course_with_stage(client, headers, title="Heaps")
    _, unrelated = _course_with_stage(client, headers, title="Graphs")
    with app.state.database.sessions() as db:
        res = _resource(db, clock[0], "https://visualgo.net/en/shared", "Shared guide")
        hidden = _resource(db, clock[0], "https://visualgo.net/en/hidden", "Hidden guide")
        db.add(NodeResource(node_id=node_a, resource_id=res.id, status="shown"))
        db.add(NodeResource(node_id=node_b, resource_id=res.id, status="shown"))
        db.add(NodeResource(node_id=node_a, resource_id=hidden.id, status="removed"))
        db.commit()
        res_id, hidden_id = res.id, hidden.id
    url = f"/api/v1/library/{res_id}:open"
    assert client.post(url, headers=headers, json={"node_id": unrelated}).status_code == 404
    assert client.post(url, headers=headers, json={"node_id": node_b}).status_code == 204
    assert _opened(app, node_b) is not None and _opened(app, node_a) is None
    # A removed link does not make the resource openable on its old stage.
    assert client.post(f"/api/v1/library/{hidden_id}:open", headers=headers).status_code == 404
    assert _opened(app, node_a) is None
    # The current client sends no stage: the open counts for every stage listing it.
    assert client.post(url, headers=headers).status_code == 204
    assert _opened(app, node_a) is not None
    assert _opened(app, unrelated) is None


def test_explicit_upload_open_needs_a_confirmed_attachment_to_that_stage(app, client):
    headers = _learner(client, "lib-open-rejected@example.com")
    course_id, node_id = _course_with_stage(client, headers)
    with app.state.database.sessions() as db:
        course_stage = db.get(RoadmapNode, node_id)
        sibling = RoadmapNode(id="lib-rejected-sibling", roadmap_id=course_stage.roadmap_id,
                              title="Heaps", type="topic", week=2)
        db.add(sibling)
        for page in (1, 2):
            db.add(Source(id=f"rej-p{page}", course_id=course_id, kind="material",
                          file_name="trees.pdf", page=page, text=f"page {page}"))
        db.flush()
        db.add(NodeMaterial(node_id=node_id, source_id="rej-p1", confidence=1.0,
                            method="manual"))
        for page in (1, 2):  # every page of the file is rejected on the same-course sibling
            db.add(NodeMaterial(node_id=sibling.id, source_id=f"rej-p{page}", confidence=0.0,
                                method="manual"))
        db.commit()
    url = "/api/v1/library/rej-p1:open"
    res = client.post(url, headers=headers, json={"node_id": "lib-rejected-sibling"})
    assert res.status_code == 404
    assert _opened(app, "lib-rejected-sibling") is None
    assert client.post(url, headers=headers, json={"node_id": node_id}).status_code == 204
    assert _opened(app, node_id) is not None


def test_an_upload_does_not_shrink_the_catalog_budget_of_its_stage(app, client, clock):
    headers = _learner(client, "lib-budget@example.com")
    course_id, node_id = _course_with_stage(client, headers)
    with app.state.database.sessions() as db:
        now = clock[0]
        hosts = ["visualgo.net", "visualgo.net", "en.wikipedia.org", "en.wikipedia.org",
                 "ocw.mit.edu"]  # the matcher keeps at most two per domain
        guides = [
            _resource(db, now, f"https://{host}/bst-{i}", f"Binary Search Trees guide {i}")
            for i, host in enumerate(hosts)
        ]
        tag_records(db, "resource", [{"id": r.id, "title": r.title} for r in guides])
        db.add(Source(id="budget-upload", course_id=course_id, kind="material",
                      file_name="bst-notes.pdf", page=1, text="Unrelated lecture notes"))
        db.flush()
        db.add(NodeMaterial(node_id=node_id, source_id="budget-upload", confidence=1.0,
                            method="manual"))
        db.commit()
    titles = _titles(client, headers, course_id)
    assert "bst-notes.pdf" in titles
    assert sum(t.startswith("Binary Search Trees guide") for t in titles) == 5
