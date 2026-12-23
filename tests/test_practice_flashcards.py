"""Issue #633: a practice card quoted from the learner's own file is scheduled for review."""

from datetime import timedelta

import pytest
from conftest import register
from sqlalchemy import select
from test_exercise_bank import PROBLEMS, Fetcher, _attach
from test_role_catalog import add_resource

from assistant.backend.catalog_models import Exercise, Item, NodeExercise
from assistant.backend.catalog_verification import verify_resource
from assistant.backend.models import ReviewCard


@pytest.fixture
def deck(app, client, headers, milestone_roadmap):
    """The topic "Use case" with its own exercises: (node IDs by title, exercises by number)."""
    nodes = {n["title"]: n["id"] for n in milestone_roadmap["nodes"]}
    _attach(app, client, headers, milestone_roadmap, nodes["Use case"], PROBLEMS)
    listed = client.get(
        f"/api/v1/roadmap-nodes/{nodes['Use case']}/exercises?limit=12", headers=headers
    ).json()["exercises"]
    return nodes, {e["location"]: e for e in listed}


@pytest.fixture
def post(client, headers):
    def send(node_id, exercise_id, what, body, user=headers):
        return client.post(
            f"/api/v1/roadmap-nodes/{node_id}/exercises/{exercise_id}/{what}",
            headers=user,
            json=body,
        )

    return send


def test_a_rated_exercise_is_due_in_review_later(client, headers, clock, deck, post):
    nodes, exercises = deck
    node, card = nodes["Use case"], exercises["Exercise 8:"]
    assert post(node, card["id"], "attempts", {"response": "I don't know"}).json()["correct"] is False

    rated = post(node, card["id"], "reviews", {"rating": 3})
    assert rated.status_code == 201, rated.text
    assert rated.json()["node_id"] == node and rated.json()["rating"] == 3
    due = lambda: client.get("/api/v1/reviews/due", headers=headers).json()
    assert due() == []  # not before its time

    clock[0] += timedelta(days=1)
    (shown,) = due()
    assert (shown["prompt"], shown["choices"]) == (card["prompt"], card["choices"])
    assert (shown["node_id"], shown["source_id"]) == (node, card["citation"]["source_id"])
    assert shown["origin"] == "user_material"

    # Rating it again, here or in Review, moves the same card on.
    again = post(node, card["id"], "reviews", {"rating": 3}).json()
    assert again["item_id"] == shown["item_id"] and again["due_at"] > rated.json()["due_at"]
    assert client.post(
        f"/api/v1/reviews/{shown['item_id']}", headers=headers, json={"rating": 4}
    ).status_code == 200
    assert due() == []


def test_a_card_is_rated_only_after_an_attempt(deck, post):
    nodes, exercises = deck
    card = exercises["Exercise 1:"]["id"]
    refused = post(nodes["Use case"], card, "reviews", {"rating": 4})
    assert (refused.status_code, refused.json()["detail"]) == (409, "attempt_first")
    assert post(nodes["Use case"], card, "reviews", {"rating": 5}).status_code == 422


def test_milestone_exercises_are_no_cards_and_never_show_their_solution(deck, post):
    nodes, exercises = deck
    card = exercises["Exercise 3:"]["id"]
    marked = post(nodes["Midterm"], card, "attempts", {"response": "12"}).json()
    assert marked["correct"] is True
    assert marked["source_answer"] is None and marked["solution_ref"] is None
    refused = post(nodes["Midterm"], card, "reviews", {"rating": 3})
    assert (refused.status_code, refused.json()["detail"]) == (409, "graded")


def test_a_foreign_or_removed_exercise_is_not_found(client, headers, clock, deck, post):
    nodes, exercises = deck
    node, card = nodes["Use case"], exercises["Exercise 1:"]["id"]
    post(node, card, "attempts", {"response": "x"})
    item = post(node, card, "reviews", {"rating": 1}).json()["item_id"]

    stranger = register(client, name="Han", email="han@example.com")
    other = {"Authorization": "Bearer " + stranger["access_token"]}
    assert post(node, card, "reviews", {"rating": 3}, other).status_code == 404
    course = client.post(
        "/api/v1/courses", headers=other, json={"title": "CSC10014", "language": "en"}
    ).json()["id"]
    theirs = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=other,
        json={"nodes": [{"title": "Use case", "week": 1}]},
    ).json()["nodes"][0]["id"]
    assert post(theirs, card, "reviews", {"rating": 3}, other).status_code == 404
    review = {"json": {"rating": 3}, "headers": other}
    assert client.post(f"/api/v1/reviews/{item}", **review).status_code == 404
    assert post(node, "missing", "reviews", {"rating": 3}).status_code == 404

    removed = client.put(
        f"/api/v1/roadmap-nodes/{node}/exercises/{card}/review",
        headers=headers,
        json={"removed": True},
    )
    assert removed.status_code == 200, removed.text
    assert post(node, card, "reviews", {"rating": 3}).status_code == 404
    clock[0] += timedelta(days=1)
    assert client.get("/api/v1/reviews/due", headers=headers).json() == []
    assert client.post(
        f"/api/v1/reviews/{item}", headers=headers, json={"rating": 3}
    ).status_code == 404


def test_a_catalog_exercise_is_never_scheduled(app, client, clock, milestone_roadmap, post):
    node = milestone_roadmap["nodes"][0]["id"]
    with app.state.database.sessions() as db:
        resource = add_resource(db, clock[0])
        verify_resource(db, resource.id, clock[0], fetcher=Fetcher(PROBLEMS.encode()))
        exercise = db.scalars(select(Exercise).where(Exercise.resource_id == resource.id)).first()
        db.add(NodeExercise(node_id=node, exercise_id=exercise.id, role="practice"))
        db.commit()
        card = exercise.id
    assert post(node, card, "attempts", {"response": "x"}).status_code == 201
    assert post(node, card, "reviews", {"rating": 3}).status_code == 404
    with app.state.database.sessions() as db:
        assert db.scalars(select(Item)).all() == []


@pytest.mark.parametrize("gone", ["file", "course", "account"])
def test_a_scheduled_exercise_goes_with_its_file_course_or_account(
    app, client, headers, milestone_roadmap, deck, post, gone
):
    nodes, exercises = deck
    card = exercises["Exercise 1:"]
    post(nodes["Use case"], card["id"], "attempts", {"response": "x"})
    assert post(nodes["Use case"], card["id"], "reviews", {"rating": 1}).status_code == 201

    course = f"/api/v1/courses/{milestone_roadmap['course_id']}"
    path = {
        "file": f"{course}/sources/{card['citation']['title']}",
        "course": f"{course}?confirm=true",
        "account": "/api/v1/me?confirm=true",
    }[gone]
    deleted = client.delete(path, headers=headers)
    assert deleted.status_code == 204, deleted.text
    with app.state.database.sessions() as db:
        assert db.scalars(select(Item)).all() == []
        assert db.scalars(select(ReviewCard)).all() == []
