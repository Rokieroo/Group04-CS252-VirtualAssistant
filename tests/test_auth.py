"""Accounts (#14): validation, argon2, lockout, expiry, isolation and the 18+ gate."""

import logging
from datetime import UTC, timedelta

import pytest
from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from assistant.backend.config import Settings
from assistant.backend.main import create_app
from assistant.backend.models import UnknownLoginLockout, User

PASSWORD = "correct-horse-123"


@pytest.fixture
def app(clock, database_url):
    # Production defaults (60-minute sessions), unlike the scheduling fixture.
    return create_app(
        Settings(database_url=database_url, girlfriend_enabled=True),
        now=lambda: clock[0],
    )


@pytest.fixture
def client(app):
    with TestClient(app) as instance:
        yield instance


def body(**changes):
    return {
        "name": "Minh",
        "email": "minh@example.com",
        "password": PASSWORD,
        "birth_year": 2004,
        **changes,
    }


def login(client, password=PASSWORD):
    return client.post(
        "/api/v1/auth/login", json={"email": "minh@example.com", "password": password}
    )


def auth(token):
    return {"Authorization": "Bearer " + token}


def test_register_stores_argon2_hash_and_age_gate_fields(client, app):
    response = client.post("/api/v1/auth/register", json=body(account_level="k12"))
    assert response.status_code == 201, response.text
    user = response.json()["user"]
    assert (user["birth_year"], user["account_level"]) == (2004, "k12")
    assert (user["role"], user["companion_mode"]) == ("student", "buddy")
    with app.state.database.sessions() as db:
        row = db.get(User, user["id"])
        assert row.password_hash.startswith("$argon2id$")
        assert PASSWORD not in row.password_hash
        assert row.adult_verified == 0


def test_duplicate_email_is_409(client):
    assert client.post("/api/v1/auth/register", json=body()).status_code == 201
    duplicate = client.post(
        "/api/v1/auth/register", json=body(email="MINH@example.com")
    )
    assert duplicate.status_code == 409


@pytest.mark.parametrize(
    "changes",
    [
        {"password": "short1"},
        {"password": "only-letters-here"},
        {"password": "1234567890"},
        {"birth_year": 1899},
        {"birth_year": 2999},
        {"account_level": "teacher"},
        {"email": "not-an-email"},
    ],
)
def test_weak_or_invalid_registration_is_422(client, changes):
    assert client.post("/api/v1/auth/register", json=body(**changes)).status_code == 422


def test_wrong_password_and_unknown_email_are_401(client):
    register(client)
    assert login(client, "wrong-password-1").status_code == 401
    unknown = client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": PASSWORD}
    )
    assert unknown.status_code == 401


def test_five_failures_lock_the_account_for_15_minutes(client, clock):
    register(client)
    for _ in range(4):
        assert login(client, "wrong-password-1").status_code == 401
    assert login(client).status_code == 200  # success resets the counter
    for _ in range(5):
        assert login(client, "wrong-password-1").status_code == 401
    locked = login(client)  # even the right password is refused while locked
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) == 15 * 60
    clock[0] += timedelta(minutes=15, seconds=1)
    assert login(client).status_code == 200


def test_unknown_email_locks_exactly_like_a_real_account(client, clock):
    # Before, only a registered email could ever answer 429, so five wrong guesses
    # told anyone whether an account existed.
    register(client)

    def attempt(email):
        return client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password-1"}
        )

    for _ in range(5):
        assert attempt("minh@example.com").status_code == 401
        assert attempt("nobody@example.com").status_code == 401
    real, unknown = attempt("minh@example.com"), attempt("nobody@example.com")
    assert real.status_code == unknown.status_code == 429
    assert real.json() == unknown.json()
    assert real.headers["Retry-After"] == unknown.headers["Retry-After"] == str(15 * 60)
    # Another unknown email is not affected, and the lock ends after 15 minutes.
    assert attempt("someone-else@example.com").status_code == 401
    clock[0] += timedelta(minutes=15, seconds=1)
    assert attempt("nobody@example.com").status_code == 401


def test_session_expires_after_60_minutes(client, clock):
    token = register(client)["access_token"]
    clock[0] += timedelta(minutes=59)
    assert client.get("/api/v1/me", headers=auth(token)).status_code == 200
    clock[0] += timedelta(minutes=1)
    assert client.get("/api/v1/me", headers=auth(token)).status_code == 401


def test_missing_or_garbage_token_is_401(client):
    assert client.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/me", headers=auth("forged")).status_code == 401


def test_user_cannot_read_another_users_course(client):
    owner = register(client)["access_token"]
    other = register(client, "Thang", "thang@example.com")["access_token"]
    course = client.post(
        "/api/v1/courses", headers=auth(owner), json={"title": "CSC10014"}
    ).json()
    response = client.get(
        f"/api/v1/courses/{course['id']}/sources", headers=auth(other)
    )
    assert response.status_code == 404


def test_logs_never_contain_passwords_or_tokens(client, caplog):
    caplog.set_level(logging.INFO)
    token = register(client)["access_token"]
    login(client, "wrong-password-1")
    issued = login(client).json()["access_token"]
    text = caplog.text
    for secret in (PASSWORD, "wrong-password-1", token, issued):
        assert secret not in text
    assert "result=ok" in text and "result=invalid" in text


def test_girlfriend_mode_needs_a_verified_adult_university_account(client, app, clock):
    response = client.post(
        "/api/v1/auth/register",
        json=body(birth_year=clock[0].year - 17, parental_consent=True),
    )
    assert response.status_code == 201
    account = response.json()
    headers = auth(account["access_token"])
    choose = {"companion_mode": "girlfriend"}
    assert (
        client.get("/api/v1/me", headers=headers).json()["girlfriend_access"]
        == "locked"
    )
    assert client.post("/api/v1/me/confirm-adult", headers=headers).status_code == 403
    assert client.patch("/api/v1/me", headers=headers, json=choose).status_code == 403
    with app.state.database.sessions() as db:
        user = db.get(User, account["user"]["id"])
        user.birth_year = clock[0].year - 18  # birthday may not have happened yet
        db.commit()
    assert client.post("/api/v1/me/confirm-adult", headers=headers).status_code == 403
    assert client.patch("/api/v1/me", headers=headers, json=choose).status_code == 403
    with app.state.database.sessions() as db:
        db.get(User, account["user"]["id"]).birth_year = clock[0].year - 19
        db.commit()
    assert (
        client.get("/api/v1/me", headers=headers).json()["girlfriend_access"]
        == "confirm"
    )
    assert client.patch("/api/v1/me", headers=headers, json=choose).status_code == 403
    assert client.post("/api/v1/me/confirm-adult", headers=headers).status_code == 204
    assert (
        client.get("/api/v1/me", headers=headers).json()["girlfriend_access"]
        == "available"
    )


def test_register_requires_consent_when_turning_18_this_year(client, clock):
    year = clock[0].year
    blocked = client.post(
        "/api/v1/auth/register",
        json=body(email="turn18@example.com", birth_year=year - 18, parental_consent=False),
    )
    assert blocked.status_code == 422

    allowed_with_consent = client.post(
        "/api/v1/auth/register",
        json=body(email="turn18ok@example.com", birth_year=year - 18, parental_consent=True),
    )
    assert allowed_with_consent.status_code == 201

    allowed_adult = client.post(
        "/api/v1/auth/register",
        json=body(email="adult19@example.com", birth_year=year - 19, parental_consent=False),
    )
    assert allowed_adult.status_code == 201
    accepted = client.patch("/api/v1/me", headers=headers, json=choose)
    assert accepted.json()["companion_mode"] == "girlfriend"
    with app.state.database.sessions() as db:
        db.get(User, account["user"]["id"]).account_level = "k12"
        db.commit()
    assert (
        client.get("/api/v1/me", headers=headers).json()["girlfriend_access"]
        == "hidden"
    )
    assert client.post("/api/v1/me/confirm-adult", headers=headers).status_code == 403
    # A stored mode is re-checked at chat time, so the persona falls back to buddy.
    reply = client.post("/api/v1/ai/chat", headers=headers, json={"message": "hi"})
    assert reply.status_code == 200


def test_companion_off_and_chat_rate_limit(client, clock):
    headers = auth(register(client)["access_token"])
    for _ in range(10):
        ok = client.post("/api/v1/ai/chat", headers=headers, json={"message": "hi"})
        assert ok.status_code == 200
    limited = client.post("/api/v1/ai/chat", headers=headers, json={"message": "hi"})
    assert limited.status_code == 429
    clock[0] += timedelta(minutes=1)
    assert (
        client.post(
            "/api/v1/ai/chat", headers=headers, json={"message": "hi"}
        ).status_code
        == 200
    )
    client.patch("/api/v1/me", headers=headers, json={"companion_mode": "off"})
    off = client.post("/api/v1/ai/chat", headers=headers, json={"message": "hi"})
    assert off.status_code == 403


def test_unknown_email_lockout_persists_across_workers(tmp_path, clock):
    db_url = f"sqlite:///{(tmp_path / 'shared.db').as_posix()}"
    settings = Settings(database_url=db_url, girlfriend_enabled=True)
    worker1 = create_app(settings, now=lambda: clock[0])
    worker2 = create_app(settings, now=lambda: clock[0])
    payload = {"email": "nobody@example.com", "password": "wrong-password-1"}

    with TestClient(worker1) as client1, TestClient(worker2) as client2:
        for _ in range(3):
            assert client1.post("/api/v1/auth/login", json=payload).status_code == 401
        for _ in range(2):
            assert client2.post("/api/v1/auth/login", json=payload).status_code == 401
        locked2 = client2.post("/api/v1/auth/login", json=payload)
        assert locked2.status_code == 429
        assert locked2.headers["Retry-After"] == str(15 * 60)
        assert locked2.json() == {"detail": "Too many failed attempts. Try again later."}
        assert client1.post("/api/v1/auth/login", json=payload).status_code == 429


def test_unknown_email_tracker_stays_bounded(client, app, monkeypatch):
    from datetime import datetime

    from assistant.backend import routes_auth

    monkeypatch.setattr(routes_auth, "_UNKNOWN_EMAIL_CACHE_CAP", 3)
    now = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    locked = routes_auth._unknown_email_key("locked@example.com")
    with app.state.database.sessions() as db:
        for _ in range(routes_auth.MAX_FAILED_LOGINS):
            assert routes_auth._record_unknown_email_failure(db, locked, now) is None
        for index in range(10):
            guess = routes_auth._unknown_email_key(f"guess{index}@example.com")
            assert routes_auth._record_unknown_email_failure(db, guess, now) is None
        total = db.scalar(select(func.count()).select_from(UnknownLoginLockout))
        assert total == 3
        # Unlocked guesses are dropped first, so a running lock survives the flood.
        row = db.get(UnknownLoginLockout, locked)
        assert row is not None
        assert row.locked_until == now + routes_auth.LOCKOUT


def test_unknown_email_inflight_failure_matches_real_account_429(
    client, app, clock, monkeypatch
):
    from assistant.backend import routes_auth

    email = "nobody@example.com"
    key = routes_auth._unknown_email_key(email)
    for _ in range(routes_auth.MAX_FAILED_LOGINS - 1):
        res = client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password-1"}
        )
        assert res.status_code == 401

    lock_time = clock[0]

    async def lock_while_verifying(_password: str, _stored_hash: str) -> bool:
        # Simulate a concurrent 5th failure completing while this request is in Argon2.
        with app.state.database.sessions() as db:
            assert (
                routes_auth._record_unknown_email_failure(db, key, lock_time) is None
            )
        return False

    monkeypatch.setattr(routes_auth, "verify_password_async", lock_while_verifying)
    inflight = client.post(
        "/api/v1/auth/login", json={"email": email, "password": "wrong-password-1"}
    )
    assert inflight.status_code == 429
    assert inflight.json() == {"detail": "Too many failed attempts. Try again later."}
    assert inflight.headers["Retry-After"] == str(15 * 60)

    # Subsequent record_failure calls while locked neither bump count nor extend the lock.
    expected_until = lock_time + routes_auth.LOCKOUT
    later = lock_time + timedelta(seconds=30)
    with app.state.database.sessions() as db:
        for _ in range(routes_auth.MAX_FAILED_LOGINS + 1):
            assert (
                routes_auth._record_unknown_email_failure(db, key, later)
                == expected_until
            )
        row = db.get(UnknownLoginLockout, key)
        assert row is not None
        assert (row.failed_attempts, row.locked_until) == (0, expected_until)
