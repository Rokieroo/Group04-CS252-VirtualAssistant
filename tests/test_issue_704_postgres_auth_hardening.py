"""Regression tests for #704 proxy hardening, E2E bypass lock, and txn release."""

from __future__ import annotations

import logging

from conftest import register
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.catalog.connectors import CatalogRecord
from assistant.backend import catalog_jobs, jobs, routes_auth, routes_core
from assistant.backend.config import Settings
from assistant.backend.main import create_app


def test_auth_ip_rate_limit_ignores_spoofed_xff_when_untrusted(client, monkeypatch):
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "0")
    monkeypatch.setattr(routes_auth, "AUTH_LOGIN_IP_PER_MINUTE", 2)
    monkeypatch.delenv("AUTH_LOGIN_IP_PER_MINUTE", raising=False)

    for idx in range(2):
        resp = client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": f"10.0.0.{idx + 1}"},
            json={"email": f"spoof-untrusted-{idx}@example.com", "password": "wrong-password-1"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "10.0.0.250"},
        json={"email": "spoof-untrusted-99@example.com", "password": "wrong-password-1"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1


def test_auth_ip_rate_limit_uses_rightmost_trusted_hop_and_handles_garbage_xff(
    client, monkeypatch
):
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    monkeypatch.setattr(routes_auth, "AUTH_LOGIN_IP_PER_MINUTE", 2)
    monkeypatch.delenv("AUTH_LOGIN_IP_PER_MINUTE", raising=False)

    # Varying forged leftmost hops must still collapse onto rightmost trusted hop 198.51.100.7.
    for idx, leftmost in enumerate(("203.0.113.9", "203.0.113.44")):
        resp = client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": f"{leftmost}, 198.51.100.7"},
            json={"email": f"xff-right-{idx}@example.com", "password": "wrong-password-1"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "203.0.113.200, ::ffff:198.51.100.7"},
        json={"email": "xff-right-3@example.com", "password": "wrong-password-1"},
    )
    assert blocked.status_code == 429

    # Distinct rightmost hop is unaffected; multi-hop skips 2 from right.
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    other = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "203.0.113.55, 198.51.100.88, 10.0.0.1"},
        json={"email": "xff-hop2@example.com", "password": "wrong-password-1"},
    )
    assert other.status_code == 401

    # Garbage header falls back safely to client.host without 500.
    garbage = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "not-an-ip"},
        json={"email": "xff-garbage@example.com", "password": "wrong-password-1"},
    )
    assert garbage.status_code == 401


def test_auth_ip_bypass_flag_ignored_in_production(client, monkeypatch, caplog):
    monkeypatch.setenv("AUTH_LOGIN_IP_PER_MINUTE", "0")
    monkeypatch.setenv("APP_ENV", "e2e")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.setattr(routes_auth, "AUTH_LOGIN_IP_PER_MINUTE", 2)

    with caplog.at_level(logging.WARNING, logger=routes_auth.__name__):
        for idx in range(2):
            resp = client.post(
                "/api/v1/auth/login",
                json={"email": f"prod-lock-{idx}@example.com", "password": "wrong-password-1"},
            )
            assert resp.status_code == 401
        blocked = client.post(
            "/api/v1/auth/login",
            json={"email": "prod-lock-2@example.com", "password": "wrong-password-1"},
        )
    assert blocked.status_code == 429
    assert any("Ignoring AUTH_LOGIN_IP_PER_MINUTE=0" in rec.message for rec in caplog.records)

    # VERCEL_ENV=production also locks out bypass even when ENVIRONMENT is unset.
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert routes_auth._auth_ip_limit("AUTH_REGISTER_IP_PER_MINUTE", 20) == 20

    # Outside test/e2e/pytest, bypass is also rejected.
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert routes_auth._auth_ip_limit("AUTH_LOGIN_IP_PER_MINUTE", 30) == 30


def test_ingest_catalog_and_generate_roadmap_release_txn_before_io(
    tmp_path, clock, monkeypatch
):
    url = f"sqlite:///{(tmp_path / 'txn704.db').as_posix()}"
    local_app = create_app(Settings(database_url=url), now=lambda: clock[0])

    # 1. Verify ingest_catalog job handler has no open DB transaction during connector.fetch().
    ingest_observed: list[bool] = []
    engine = local_app.state.database.engine
    active_txns: dict[int, bool] = {}

    def on_begin(conn):
        active_txns[id(conn)] = True

    def on_end(conn):
        active_txns[id(conn)] = False

    event.listen(engine, "begin", on_begin)
    event.listen(engine, "commit", on_end)
    event.listen(engine, "rollback", on_end)

    class _FakeConnector:
        name = "mit_ocw"
        last_skip_reason = None

        def fetch(self, subjects, since=None):
            ingest_observed.append(any(active_txns.values()))
            return [
                CatalogRecord(
                    provider="mit_ocw",
                    external_id="tx-test-1",
                    code="6.006",
                    title="Introduction to Algorithms",
                    level="undergrad",
                    language="en",
                    license="CC-BY-NC-SA-4.0",
                    url="https://ocw.mit.edu/courses/6-006-test/",
                    format="course",
                    is_free=True,
                )
            ]

    monkeypatch.setattr(
        catalog_jobs,
        "build_connectors",
        lambda fetcher, names, sources: [_FakeConnector()],
    )

    try:
        with TestClient(local_app) as local_client:
            with local_app.state.database.sessions() as db:
                jobs.enqueue(
                    db,
                    catalog_jobs.INGEST,
                    {"connector": "mit_ocw", "subject": "cs"},
                    now=clock[0],
                )
                db.commit()
            jobs.run_once(local_app.state.database.sessions, clock[0])
            assert ingest_observed == [False]

            # 2. Verify generate_roadmap releases its DB transaction before propose_prerequisites_outcome().
            roadmap_observed: list[bool] = []
            monkeypatch.setattr(routes_core, "can_invoke_llm", lambda llm: True)

            def fake_propose(llm, candidates, **kwargs):
                roadmap_observed.append(any(active_txns.values()))
                return [], None

            monkeypatch.setattr(routes_core, "propose_prerequisites_outcome", fake_propose)

            token = register(local_client, email="txn704@example.com")["access_token"]
            headers = {"Authorization": f"Bearer {token}"}
            course = local_client.post(
                "/api/v1/courses",
                headers=headers,
                json={"title": "Algorithms"},
            )
            assert course.status_code == 201
            course_id = course.json()["id"]
            gen = local_client.post(
                f"/api/v1/courses/{course_id}/roadmap:generate",
                headers=headers,
                json={
                    "nodes": [
                        {"title": "Asymptotics", "kind": "topic", "week": 1},
                        {"title": "Sorting", "kind": "topic", "week": 2},
                    ]
                },
            )
            assert gen.status_code == 201, gen.text
        assert roadmap_observed == [False]
    finally:
        event.remove(engine, "begin", on_begin)
        event.remove(engine, "commit", on_end)
        event.remove(engine, "rollback", on_end)
