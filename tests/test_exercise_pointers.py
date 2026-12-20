"""Issue #227 done-when: exercise pointers for link-only sources (OpenStax).

1. Every CSC10014 week has a pointer, or is listed in NO_POINTER with the reason.
2. A no_ai_ingest page is never downloaded and never reaches a prompt.
3. A self-assessment after a pointer updates FSRS and the node's mastery.
"""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from conftest import register
from pydantic import ValidationError
from sqlalchemy import select
from test_catalog_verification import make_admin

from app.catalog.demand import SyllabusDemand
from app.catalog.pointers import Pointer, load_pointers
from app.catalog.sources import load_sources
from app.llm import FakeLLM
from app.vetting import fetch, links
from assistant.backend import maintenance
from assistant.backend.catalog_models import ExercisePointer, PointerReview
from assistant.backend.pointer_repository import save_pointer

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "eval/syllabus/01_csc10014_problem_framing.gold.json"
# CSC10014 weeks the OpenStax book has no chapter for (data/catalog/exercise_pointers.yaml).
NO_POINTER = {
    3: "success pipelines, human-in-the-loop",
    5: "red-teaming, benchmarks, AI evaluation",
    6: "midterm report and presentation",
    7: "retrieval, LLM interface, citations",
    8: "application caching, job queues, workers",
    10: "capstone defense",
}
POINTER = {
    "provider": "openstax",
    "title": "Introduction to Computer Science",
    "url": "https://openstax.org/books/introduction-computer-science/pages/2-review-questions",
    "section": "chapter 2",
    "exercises": "the Review Questions",
    "license": "CC-BY-NC-SA-4.0",
    "subjects": ["ct.ladder"],
}


def seed(app):
    with app.state.database.sessions() as db:
        for pointer in load_pointers():
            save_pointer(db, pointer)
        db.commit()


def generate(client, headers, nodes):
    course = client.post(
        "/api/v1/courses", headers=headers, json={"title": "CSC10014", "language": "en"}
    ).json()["id"]
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate", headers=headers, json={"nodes": nodes}
    )
    assert response.status_code == 201, response.text
    return response.json()


def pointers(client, headers, node_id):
    response = client.get(f"/api/v1/roadmap-nodes/{node_id}/exercise-pointers", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["pointers"]


def mastery(client, headers, roadmap_id, node_id):
    graph = client.get(f"/api/v1/roadmaps/{roadmap_id}/graph", headers=headers).json()
    return next(n["mastery"] for n in graph["nodes"] if n["id"] == node_id)


# --- the schema --------------------------------------------------------------------


def test_the_reviewed_pointers_are_valid_link_only_and_no_ai_ingest():
    sources = load_sources()
    loaded = load_pointers()
    assert loaded and len({p.id for p in loaded}) == len(loaded)
    assert all(
        p.no_ai_ingest
        and p.provider in sources.providers
        and p.license in sources.providers[p.provider].licenses
        for p in loaded
    )


@pytest.mark.parametrize("field", ["prompt", "choices", "answer", "solution"])
def test_a_pointer_with_exercise_text_is_refused(field):
    with pytest.raises(ValidationError, match="extra"):
        Pointer(**POINTER, **{field: "Define a use case."})
    assert field not in ExercisePointer.__table__.columns  # nowhere to store it either


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"url": "https://example.com/openstax-copy"}, "url_not_on_provider_domain"),
        ({"url": "http://openstax.org/books/x"}, "url_not_on_provider_domain"),
        ({"license": "CC-BY-SA-4.0"}, "license_not_allowed_for_provider"),
        ({"provider": "ror"}, "unknown_provider"),
        ({"subjects": ["ct.nope"]}, "unknown_subject"),
        ({"subjects": ["ct.ladder", "ct.ladder"]}, "duplicate_subject"),
        ({"exercises": "Exercise 3: " + "explain why a solution ladder has rungs " * 3}, "80"),
    ],
)
def test_a_pointer_must_stay_on_its_provider_and_license(change, reason):
    with pytest.raises(ValidationError, match=reason):
        Pointer(**{**POINTER, **change})


def test_a_pointer_id_cannot_be_forged_by_moving_text_between_its_parts():
    first = Pointer(**{**POINTER, "section": "chapter 2", "exercises": "1#2"})
    second = Pointer(**{**POINTER, "section": "chapter 2#1", "exercises": "2"})
    assert first.id != second.id
    assert first.id == Pointer(**first.model_dump()).id  # stable across saves


# --- done-when 1: CSC10014 coverage ------------------------------------------------


def test_each_csc10014_week_has_a_pointer_or_is_listed_as_having_none(app, client, headers):
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    nodes = [
        {"title": n.title, "week": n.week, "type": n.kind}
        for n in SyllabusDemand.from_gold(gold).nodes()
    ]
    roadmap = generate(client, headers, nodes)
    seed(app)

    shown = {
        (node["type"], node["week"]): pointers(client, headers, node["id"])
        for node in roadmap["nodes"]
    }
    topics = {week: found for (kind, week), found in shown.items() if kind == "topic"}
    assert {week for week, found in topics.items() if not found} == set(NO_POINTER)
    assert {
        week: sorted(p["section"] for p in found) for week, found in topics.items() if found
    } == {1: ["chapter 2", "chapter 9"], 2: ["chapter 9"], 4: ["chapter 10"], 9: ["chapter 12"]}
    # A milestone is a test of the topics before it, so it points to their exercises too.
    assert all(found for (kind, _), found in shown.items() if kind == "milestone")


# --- done-when 2: never downloaded, never prompted ---------------------------------


def test_a_no_ai_ingest_page_is_never_downloaded_or_prompted(app, client, headers, clock, monkeypatch):
    requests, prompts = [], []

    def send(self, request, **kwargs):
        requests.append((request.method, request.headers["host"], request.url.path))
        return httpx.Response(200, request=request)

    def complete(self, prompt, *, system="", **kwargs):
        prompts.append(system + "\n" + prompt)
        return original(self, prompt, system=system, **kwargs)

    original = FakeLLM.complete
    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr(FakeLLM, "complete", complete)
    monkeypatch.setattr(fetch, "public_address", lambda url, *args: "203.0.113.7")

    roadmap = generate(client, headers, [{"title": "Solution ladder", "week": 1}])
    node = roadmap["nodes"][0]
    seed(app)
    shown = pointers(client, headers, node["id"])
    assert [p["section"] for p in shown] == ["chapter 2"]
    reviewed = client.post(
        f"/api/v1/roadmap-nodes/{node['id']}/exercise-pointers/{shown[0]['id']}/reviews",
        headers=headers,
        json={"rating": 3},
    )
    assert reviewed.status_code == 201, reviewed.text
    client.get(f"/api/v1/roadmaps/{roadmap['id']}/graph", headers=headers)
    sources = load_sources()
    all_pointers = load_pointers()
    automated_pointers = [p for p in all_pointers if sources.providers[p.provider].automated]
    manual_hosts = {
        httpx.URL(p.url).host for p in all_pointers if not sources.providers[p.provider].automated
    }
    with app.state.database.sessions() as db:
        total_checked = 0
        while (batch := maintenance.check_pointer_links(db, {}, clock[0])["checked"]) > 0:
            total_checked += batch
        assert total_checked == len(automated_pointers)
        db.commit()

    automated_hosts = {httpx.URL(p.url).host for p in automated_pointers}
    checked = [r for r in requests if r[1] in automated_hosts]
    assert {(host, path) for _, host, path in checked} == {
        (httpx.URL(p.url).host, httpx.URL(p.url).path) for p in automated_pointers
    }
    assert {method for method, _, _ in checked} == {"HEAD"}  # the status, never the page
    assert not any(host in manual_hosts for _, host, _ in requests)  # automated=false skipped
    leaked = [p for p in prompts for pointer in all_pointers if pointer.url in p]
    assert not leaked and not any("openstax" in p.casefold() for p in prompts)


def test_the_link_check_does_not_fall_back_to_get_for_a_pointer(monkeypatch):
    sent = []

    def head_not_allowed(request):
        sent.append(request.method)
        return httpx.Response(405)

    monkeypatch.setattr(fetch, "public_address", lambda url, *args: "203.0.113.7")
    transport = httpx.MockTransport(head_not_allowed)
    assert links.check_url(POINTER["url"], transport=transport, methods=("HEAD",)) == 405
    assert sent == ["HEAD"]
    links.check_url(POINTER["url"], transport=transport)  # other links may try a GET
    assert sent == ["HEAD", "HEAD", "GET"]


def test_a_dead_pointer_stops_showing_after_two_checks(app, client, headers, clock, monkeypatch):
    monkeypatch.setattr(maintenance.vetting, "check_url", lambda url, methods: 404)
    node = generate(client, headers, [{"title": "Solution ladder", "week": 1}])["nodes"][0]
    seed(app)
    for day in range(2):
        with app.state.database.sessions() as db:
            while maintenance.check_pointer_links(db, {}, clock[0] + timedelta(days=day))["checked"]:
                pass
            db.commit()
        assert bool(pointers(client, headers, node["id"])) is (day == 0)


def test_a_server_that_refuses_head_does_not_hide_the_pointer(app, client, headers, clock, monkeypatch):
    monkeypatch.setattr(maintenance.vetting, "check_url", lambda url, methods: 405)
    node = generate(client, headers, [{"title": "Solution ladder", "week": 1}])["nodes"][0]
    seed(app)
    for day in range(3):
        with app.state.database.sessions() as db:
            while (
                res := maintenance.check_pointer_links(db, {}, clock[0] + timedelta(days=day))
            )["checked"]:
                assert res["dead"] == 0
            db.commit()
    assert [p["section"] for p in pointers(client, headers, node["id"])] == ["chapter 2"]


def test_a_manual_only_provider_is_never_checked_automatically(app, client, headers, clock, monkeypatch):
    checked = []
    monkeypatch.setattr(
        maintenance.vetting, "check_url", lambda url, methods: checked.append(url) or 404
    )
    node = generate(client, headers, [{"title": "Solution ladder", "week": 1}])["nodes"][0]
    openlearn = Pointer(  # automated: false in data/policy/catalog_sources.yaml
        **{**POINTER, "provider": "openlearn", "title": "OpenLearn course",
           "url": "https://www.open.edu/openlearn/some-course/exercises"}
    )
    with app.state.database.sessions() as db:
        save_pointer(db, openlearn)
        assert maintenance.check_pointer_links(db, {}, clock[0]) == {"checked": 0, "dead": 0}
        db.commit()
    assert checked == []
    assert [p["provider"] for p in pointers(client, headers, node["id"])] == [
        "OpenLearn (The Open University)"
    ]


# --- done-when 3: FSRS and mastery -------------------------------------------------


def test_a_self_assessment_schedules_fsrs_and_raises_mastery(app, client, headers, clock):
    roadmap = generate(client, headers, [{"title": "Solution ladder", "week": 1}])
    node = roadmap["nodes"][0]
    seed(app)
    pointer = pointers(client, headers, node["id"])[0]
    url = f"/api/v1/roadmap-nodes/{node['id']}/exercise-pointers/{pointer['id']}/reviews"
    assert pointer["review"] is None
    assert mastery(client, headers, roadmap["id"], node["id"]) == 0.0

    first = client.post(url, headers=headers, json={"rating": 3})
    assert first.status_code == 201, first.text
    assert first.json()["review"]["rating"] == 3
    assert mastery(client, headers, roadmap["id"], node["id"]) > 0.0

    clock[0] += timedelta(days=3)
    second = client.post(url, headers=headers, json={"rating": 4}).json()["review"]
    assert second["due_at"] > first.json()["review"]["due_at"]  # scheduled from the first
    assert pointers(client, headers, node["id"])[0]["review"]["rating"] == 4
    with app.state.database.sessions() as db:
        rows = db.scalars(select(PointerReview).order_by(PointerReview.number)).all()
        assert [(r.number, r.rating, r.node_id) for r in rows] == [
            (1, 3, node["id"]),
            (2, 4, node["id"]),
        ]
    exported = client.get("/api/v1/me/export", headers=headers).json()["pointer_reviews"]
    assert [(r["number"], r["rating"]) for r in exported] == [(1, 3), (2, 4)]
    assert {"stability", "difficulty", "state", "step"} <= exported[0].keys()


def test_reviewing_a_pointer_on_its_milestone_keeps_the_topics_mastery(app, client, headers, clock):
    roadmap = generate(
        client,
        headers,
        [{"title": "Solution ladder", "week": 1}, {"title": "Midterm", "type": "milestone", "week": 1}],
    )
    topic, milestone = roadmap["nodes"]
    seed(app)
    for node in (topic, milestone):
        pointer = next(p for p in pointers(client, headers, node["id"]) if p["section"] == "chapter 2")
        reviewed = client.post(
            f"/api/v1/roadmap-nodes/{node['id']}/exercise-pointers/{pointer['id']}/reviews",
            headers=headers,
            json={"rating": 3},
        )
        assert reviewed.status_code == 201, reviewed.text
        clock[0] += timedelta(days=1)
    assert mastery(client, headers, roadmap["id"], topic["id"]) > 0.0
    assert mastery(client, headers, roadmap["id"], milestone["id"]) > 0.0


def test_retiring_a_pointer_hides_it_but_keeps_learners_reviews(app, client, headers, account):
    roadmap = generate(client, headers, [{"title": "Solution ladder", "week": 1}])
    node = roadmap["nodes"][0]
    seed(app)
    pointer = pointers(client, headers, node["id"])[0]
    client.post(
        f"/api/v1/roadmap-nodes/{node['id']}/exercise-pointers/{pointer['id']}/reviews",
        headers=headers,
        json={"rating": 3},
    )
    make_admin(app, account["user"]["id"])
    url = f"/api/v1/admin/catalog/exercise-pointers/{pointer['id']}"
    assert client.delete(url, headers=headers).status_code == 204

    assert pointers(client, headers, node["id"]) == []
    assert mastery(client, headers, roadmap["id"], node["id"]) > 0.0
    assert len(client.get("/api/v1/me/export", headers=headers).json()["pointer_reviews"]) == 1
    seed(app)  # saving the same pointer again brings it back, with the learner's rating
    assert pointers(client, headers, node["id"])[0]["review"]["rating"] == 3


def test_a_review_needs_a_rating_and_a_pointer_the_node_shows(app, client, headers):
    roadmap = generate(
        client, headers, [{"title": "Solution ladder", "week": 1}, {"title": "Deployment", "week": 2}]
    )
    ladder, deployment = roadmap["nodes"]
    seed(app)
    chapter_12 = pointers(client, headers, deployment["id"])[0]["id"]
    base = f"/api/v1/roadmap-nodes/{ladder['id']}/exercise-pointers"
    assert client.post(f"{base}/{chapter_12}/reviews", headers=headers, json={"rating": 3}).status_code == 404
    chapter_2 = pointers(client, headers, ladder["id"])[0]["id"]
    for body in ({"rating": 0}, {"rating": 5}, {"rating": 3, "correct": True}):
        assert client.post(f"{base}/{chapter_2}/reviews", headers=headers, json=body).status_code == 422
    stranger = {"Authorization": "Bearer " + register(client, "Lan", "lan@example.com")["access_token"]}
    assert client.get(base, headers=stranger).status_code == 404


# --- the admin catalog page --------------------------------------------------------


def test_admins_add_list_and_remove_pointers_by_hand(app, client, headers, account):
    url = "/api/v1/admin/catalog/exercise-pointers"
    assert client.post(url, headers=headers, json=POINTER).status_code == 403
    make_admin(app, account["user"]["id"])

    refused = client.post(url, headers=headers, json={**POINTER, "answer": "B"})
    assert refused.status_code == 422
    added = client.post(url, headers=headers, json=POINTER)
    assert added.status_code == 201, added.text
    assert added.json()["subjects"] == ["ct.ladder"] and added.json()["alive"] is True
    assert [p["id"] for p in client.get(url, headers=headers).json()] == [added.json()["id"]]

    assert client.delete(f"{url}/{added.json()['id']}", headers=headers).status_code == 204
    assert client.delete(f"{url}/{added.json()['id']}", headers=headers).status_code == 404
    assert client.get(url, headers=headers).json() == []
