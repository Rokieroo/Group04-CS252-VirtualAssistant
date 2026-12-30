"""The authenticated-request and login hot paths (#168, #233)."""

from __future__ import annotations

import asyncio
import threading
from datetime import timedelta

import httpx
from argon2 import PasswordHasher
from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from assistant.backend import maintenance, routes_auth, security
from assistant.backend.config import Settings
from assistant.backend.main import create_app
from assistant.backend.models import AuthSession, User


def _statements(app, action):
    executed: list[str] = []

    def track(conn, cursor, statement, parameters, context, executemany):
        executed.append(statement.lower())

    engine = app.state.database.engine
    event.listen(engine, "before_cursor_execute", track)
    try:
        result = action()
    finally:
        event.remove(engine, "before_cursor_execute", track)
    return result, executed


def _sessions_of(app, user_id):
    with app.state.database.sessions() as db:
        return set(db.scalars(select(AuthSession.token_hash).where(AuthSession.user_id == user_id)))


def _login(client, email):
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": "correct-horse-123"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_an_authenticated_request_reads_session_and_user_in_one_query(app, client, clock):
    headers = {"Authorization": "Bearer " + register(client)["access_token"]}
    response, executed = _statements(app, lambda: client.get("/api/v1/me", headers=headers))
    assert response.status_code == 200
    assert len(executed) == 1
    assert "auth_sessions" in executed[0] and "users" in executed[0]

    clock[0] += timedelta(minutes=app.state.settings.session_minutes + 1)
    assert client.get("/api/v1/me", headers=headers).status_code == 401


def test_login_does_not_delete_expired_sessions_on_hot_path(app, client, clock):
    reg_a = register(client, name="A", email="a@example.com")
    a = reg_a["user"]["id"]
    b = register(client, name="B", email="b@example.com")["user"]["id"]
    expired_a_token = reg_a["access_token"]
    expired_b = _sessions_of(app, b)
    clock[0] += timedelta(minutes=app.state.settings.session_minutes + 1)

    fresh_a, executed = _statements(app, lambda: _login(client, "a@example.com"))

    deletes = [s for s in executed if s.startswith("delete from auth_sessions")]
    assert deletes == []
    # Expired sessions remain rejected at auth time until swept by the background job.
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer " + expired_a_token}).status_code == 401
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer " + fresh_a["access_token"]}).status_code == 200
    assert len(_sessions_of(app, a)) == 2
    assert _sessions_of(app, b) == expired_b

    with app.state.database.sessions() as db:
        assert maintenance.prune_sessions(db, {}, clock[0]) == {"auth_sessions": 2}
        db.commit()
        assert len(_sessions_of(app, a)) == 1
        assert _sessions_of(app, b) == set()


def test_the_daily_prune_job_sweeps_every_expired_session(app, client, clock):
    register(client, name="A", email="a@example.com")
    b = register(client, name="B", email="b@example.com")["user"]["id"]
    clock[0] += timedelta(minutes=app.state.settings.session_minutes + 1)
    fresh = _login(client, "b@example.com")

    with app.state.database.sessions() as db:
        # Both A's and B's expired sessions are swept by the periodic prune job (#233).
        assert maintenance.prune(db, {}, clock[0])["auth_sessions"] == 2
        db.commit()
        assert db.scalars(select(AuthSession.user_id)).all() == [b]
    me = client.get("/api/v1/me", headers={"Authorization": "Bearer " + fresh["access_token"]})
    assert me.status_code == 200


def test_login_releases_db_connection_and_runs_argon2_off_event_loop(tmp_path, clock, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'pool.db').as_posix()}"
    local_app = create_app(Settings(database_url=url), now=lambda: clock[0])

    active_checkouts = 0
    observed: list[tuple[int, int]] = []
    real_verify = security.verify_password

    def on_checkout(*_):
        nonlocal active_checkouts
        active_checkouts += 1

    def on_checkin(*_):
        nonlocal active_checkouts
        active_checkouts -= 1

    def spy_verify(password: str, stored: str) -> bool:
        observed.append((active_checkouts, threading.get_ident()))
        return real_verify(password, stored)

    event.listen(local_app.state.database.engine, "checkout", on_checkout)
    event.listen(local_app.state.database.engine, "checkin", on_checkin)
    monkeypatch.setattr(security, "verify_password", spy_verify)

    caller_thread = threading.get_ident()
    try:
        with TestClient(local_app) as local_client:
            register(local_client, name="Pool", email="pool@example.com")
            _login(local_client, "pool@example.com")
    finally:
        event.remove(local_app.state.database.engine, "checkout", on_checkout)
        event.remove(local_app.state.database.engine, "checkin", on_checkin)

    assert len(observed) == 1
    checkouts_during_verify, verify_thread = observed[0]
    assert checkouts_during_verify == 0
    assert verify_thread != caller_thread


def test_argon2_uses_owasp_parameters_and_upgrades_legacy_hashes(app, client):
    assert security.ARGON2_MEMORY_COST >= 19456
    assert security.ARGON2_TIME_COST >= 2
    assert security.ARGON2_PARALLELISM == 1

    reg = register(client, name="Legacy", email="legacy@example.com")
    user_id = reg["user"]["id"]
    legacy_hash = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4).hash(
        "correct-horse-123"
    )
    with app.state.database.sessions() as db:
        db.get(User, user_id).password_hash = legacy_hash
        db.commit()

    _login(client, "legacy@example.com")

    with app.state.database.sessions() as db:
        updated = db.get(User, user_id).password_hash
    assert updated != legacy_hash
    assert f"m={security.ARGON2_MEMORY_COST},t={security.ARGON2_TIME_COST},p={security.ARGON2_PARALLELISM}" in updated
    assert security.verify_password("correct-horse-123", updated)


def test_concurrent_logins_do_not_starve_event_loop_reads(tmp_path, clock):
    url = f"sqlite:///{(tmp_path / 'concurrent.db').as_posix()}"
    local_app = create_app(Settings(database_url=url), now=lambda: clock[0])
    with TestClient(local_app) as seed_client:
        tokens = []
        for idx in range(10):
            reg = register(
                seed_client,
                name=f"Learner {idx}",
                email=f"learner{idx}@example.com",
            )
            tokens.append(reg["access_token"])

    async def burst():
        transport = httpx.ASGITransport(app=local_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            logins = [
                ac.post(
                    "/api/v1/auth/login",
                    json={"email": f"learner{idx}@example.com", "password": "correct-horse-123"},
                )
                for idx in range(10)
            ]
            reads = [
                ac.get("/api/v1/me", headers={"Authorization": f"Bearer {tokens[idx]}"})
                for idx in range(10)
            ]
            return await asyncio.gather(*logins, *reads)

    responses = asyncio.run(burst())
    assert all(r.status_code == 200 for r in responses)


def test_auth_ip_rate_limit_blocks_login_and_register_bursts(client, clock, monkeypatch):
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
    monkeypatch.setattr(routes_auth, "AUTH_LOGIN_IP_PER_MINUTE", 3)
    monkeypatch.setattr(routes_auth, "AUTH_REGISTER_IP_PER_MINUTE", 2)
    ip_a = {"X-Forwarded-For": "203.0.113.42"}
    ip_b = {"X-Forwarded-For": "203.0.113.99"}

    for idx in range(2):
        resp = client.post(
            "/api/v1/auth/register",
            headers=ip_a,
            json={
                "name": f"User {idx}",
                "email": f"ipreg{idx}@example.com",
                "password": "correct-horse-123",
                "birth_year": 2000,
            },
        )
        assert resp.status_code == 201
    blocked_reg = client.post(
        "/api/v1/auth/register",
        headers=ip_a,
        json={
            "name": "User 2",
            "email": "ipreg2@example.com",
            "password": "correct-horse-123",
            "birth_year": 2000,
        },
    )
    assert blocked_reg.status_code == 429
    assert int(blocked_reg.headers["Retry-After"]) >= 1

    # Login burst from the same IP hits its own per-IP cap; another IP is unaffected.
    for idx in range(3):
        resp = client.post(
            "/api/v1/auth/login",
            headers=ip_a,
            json={"email": f"missing{idx}@example.com", "password": "wrong-password-1"},
        )
        assert resp.status_code == 401
    blocked_login = client.post(
        "/api/v1/auth/login",
        headers=ip_a,
        json={"email": "missing3@example.com", "password": "wrong-password-1"},
    )
    assert blocked_login.status_code == 429
    assert int(blocked_login.headers["Retry-After"]) >= 1

    other_ip = client.post(
        "/api/v1/auth/login",
        headers=ip_b,
        json={"email": "missing0@example.com", "password": "wrong-password-1"},
    )
    assert other_ip.status_code == 401

    clock[0] += timedelta(minutes=1)
    recovered = client.post(
        "/api/v1/auth/login",
        headers=ip_a,
        json={"email": "missing4@example.com", "password": "wrong-password-1"},
    )
    assert recovered.status_code == 401


def test_argon2_semaphore_bounds_concurrency(monkeypatch):
    monkeypatch.setattr(security, "ARGON2_MAX_CONCURRENCY", 2)
    security._argon2_semaphores.clear()
    lock = threading.Lock()
    active = 0
    peak = 0

    def slow_verify(password: str, stored: str) -> bool:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        threading.Event().wait(0.03)
        with lock:
            active -= 1
        return True

    monkeypatch.setattr(security, "verify_password", slow_verify)

    async def run():
        return await asyncio.gather(
            *(security.verify_password_async("pw", "hash") for _ in range(6))
        )

    assert asyncio.run(run()) == [True] * 6
    assert peak <= 2


def test_auth_ip_rate_limit_ignores_untrusted_forwarded_header(client, monkeypatch):
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    monkeypatch.setattr(routes_auth, "AUTH_LOGIN_IP_PER_MINUTE", 2)
    for idx in range(2):
        r = client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": f"198.51.100.{idx}"},
            json={"email": f"spoof{idx}@example.com", "password": "wrong-password-1"},
        )
        assert r.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "198.51.100.99"},
        json={"email": "spoof99@example.com", "password": "wrong-password-1"},
    )
    assert blocked.status_code == 429

