"""DB&Security contract gaps found while porting the Night UI (#430, #432, #433, #436)."""

from __future__ import annotations

from conftest import register

PREPARED = "/api/v1/prepared-courses"
GETTING_STARTED = "builtin:getting-started:v1"


def _auth(client, email):
    return {"Authorization": "Bearer " + register(client, email=email)["access_token"]}


# --- #430: prepared courses ------------------------------------------------------


def test_prepared_course_enrollment_follows_the_learner_and_is_idempotent(client):
    headers = _auth(client, "prep_a@example.com")
    other = _auth(client, "prep_b@example.com")

    listed = client.get(PREPARED, headers=headers)
    assert listed.status_code == 200, listed.text
    [course] = listed.json()
    assert course["id"] == GETTING_STARTED
    assert course["title"] == "Getting Started"
    assert [lesson["title"] for lesson in course["lessons"]] == [
        "Add your syllabus",
        "Review before confirming",
        "Explore your roadmap",
        "Plan your study time",
    ]
    assert course["enrolled"] is True  # never chosen: enrolled, as in the classic UI

    enrollment = f"{PREPARED}/{GETTING_STARTED}/enrollment"
    for _ in range(2):  # leaving twice is not an error
        left = client.delete(enrollment, headers=headers)
        assert left.status_code == 200, left.text
        assert left.json()["enrolled"] is False
    # A fresh login (another device) reads the stored choice.
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "prep_a@example.com", "password": "correct-horse-123"},
    )
    device = {"Authorization": "Bearer " + login.json()["access_token"]}
    assert client.get(PREPARED, headers=device).json()[0]["enrolled"] is False
    # Another learner's choice is their own.
    assert client.get(PREPARED, headers=other).json()[0]["enrolled"] is True

    for _ in range(2):
        joined = client.put(enrollment, headers=headers)
        assert joined.status_code == 200, joined.text
        assert joined.json()["enrolled"] is True
    assert client.get(PREPARED, headers=device).json()[0]["enrolled"] is True


def test_prepared_course_enrollment_needs_a_known_course_and_a_login(client):
    headers = _auth(client, "prep_c@example.com")
    assert client.put(f"{PREPARED}/builtin:nope/enrollment", headers=headers).status_code == 404
    assert client.delete(f"{PREPARED}/builtin:nope/enrollment", headers=headers).status_code == 404
    assert client.get(PREPARED).status_code == 401
    assert client.put(f"{PREPARED}/{GETTING_STARTED}/enrollment").status_code == 401
