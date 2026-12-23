"""#525: Audit fixes for library filtering, search/provider quota locking,
Alembic URL normalization, single-pointer admin response, and SQLite lockout."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import alembic.context
import pytest
from conftest import register
from sqlalchemy.dialects import postgresql

import alembic
from app.catalog.verification import CHECKS, PASS
from assistant.backend import (
    provider_quota,
    routes_admin,
    routes_auth,
    routes_resources,
)
from assistant.backend.models import (
    NodeResource,
    Resource,
    ResourceVerification,
    UnknownLoginLockout,
    User,
)

ROOT = Path(__file__).resolve().parents[1]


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
    monkeypatch.setattr(
        routes_resources, "lock_search_quota", lambda db, uid: calls.append(f"lock:{uid}")
    )

    def counting(db, uid, now):
        calls.append(f"count:{uid}")
        return real_count(db, uid, now)

    monkeypatch.setattr(routes_resources, "recent_searches", counting)

    response = client.post(f"/api/v1/roadmap-nodes/{node_id}/resources:search", headers=headers)
    assert response.status_code == 202
    assert calls[:2] == [f"lock:{user_id}", f"count:{user_id}"]


def _load_alembic_env(monkeypatch):
    """Load ``alembic/env.py`` against a stubbed offline ``alembic.context``."""
    configured_urls: list[str] = []
    fake_context = SimpleNamespace(
        config=SimpleNamespace(attributes={"connection": None}, config_file_name=None),
        is_offline_mode=lambda: True,
        configure=lambda **kwargs: configured_urls.append(kwargs["url"]),
        begin_transaction=nullcontext,
        run_migrations=lambda: None,
    )
    monkeypatch.setattr(alembic, "context", fake_context)
    monkeypatch.setitem(sys.modules, "alembic.context", fake_context)
    spec = importlib.util.spec_from_file_location("_alembic_env_525", ROOT / "alembic" / "env.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, configured_urls


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        (
            "postgres://user:pass@db.example:5432/pathly",
            "postgresql+psycopg://user:pass@db.example:5432/pathly",
        ),
        (
            "postgresql://user:pass@db.example:5432/pathly",
            "postgresql+psycopg://user:pass@db.example:5432/pathly",
        ),
        (
            "postgresql+psycopg://user:pass@db.example:5432/pathly",
            "postgresql+psycopg://user:pass@db.example:5432/pathly",
        ),
        ("sqlite:///./local.db", "sqlite:///./local.db"),
    ],
)
def test_alembic_psycopg_url_normalizes_postgres_schemes(monkeypatch, raw_url, expected):
    monkeypatch.setenv("DATABASE_URL", raw_url)
    module, configured_urls = _load_alembic_env(monkeypatch)
    assert module._psycopg_url(raw_url) == expected
    assert module.DATABASE_URL == expected
    assert configured_urls == [expected]


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_alembic_locks_inside_the_transaction_before_reading_revisions(monkeypatch, dialect):
    """``_run_on`` serves the API's startup and ``alembic upgrade head`` alike (#637)."""
    module, _ = _load_alembic_env(monkeypatch)
    steps: list[str] = []

    @contextmanager
    def transaction():
        steps.append("begin")
        yield
        steps.append("commit")

    monkeypatch.setattr(module.context, "configure", lambda **_kwargs: None)
    monkeypatch.setattr(module.context, "begin_transaction", transaction)
    monkeypatch.setattr(module.context, "run_migrations", lambda: steps.append("migrate"))
    module._run_on(
        SimpleNamespace(
            dialect=SimpleNamespace(name=dialect), execute=lambda sql: steps.append(str(sql))
        )
    )

    locks = [step for step in steps if "pg_advisory_xact_lock" in step]
    assert len(locks) == (dialect == "postgresql")
    assert steps == ["begin", *locks, "migrate", "commit"]


class _FakeDialectSession:
    """Minimal Session stand-in that records compiled SQL for a chosen dialect."""

    def __init__(self, dialect_name: str):
        self._dialect_name = dialect_name
        self.executed: list[str] = []

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect_name))

    def execute(self, stmt):
        sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        self.executed.append(sql)
        return []


def test_provider_quota_locks_sorted_providers_on_postgres_and_noops_on_sqlite(monkeypatch):
    monkeypatch.setenv(provider_quota.DAILY_ENV, "youtube=10,web=20")
    monkeypatch.delenv(provider_quota.LEARNER_ENV, raising=False)
    now = datetime(2030, 1, 7, 12, tzinfo=UTC)

    pg_db = _FakeDialectSession("postgresql")
    assert provider_quota.remaining_calls(pg_db, "learner-1", now) == {"web": 20, "youtube": 10}
    lock_sql = [sql for sql in pg_db.executed if "pg_advisory_xact_lock" in sql]
    assert len(lock_sql) == 2
    assert "provider_quota:web" in lock_sql[0]
    assert "provider_quota:youtube" in lock_sql[1]
    assert pg_db.executed[:2] == lock_sql

    sqlite_db = _FakeDialectSession("sqlite")
    provider_quota._lock_providers(sqlite_db, ["youtube", "web"])
    assert sqlite_db.executed == []
    assert provider_quota.remaining_calls(sqlite_db, "learner-1", now) == {"web": 20, "youtube": 10}
    assert all("pg_advisory_xact_lock" not in sql for sql in sqlite_db.executed)


def test_add_exercise_pointer_uses_admin_pointer_without_calling_all_pointers(
    app, client, monkeypatch
):
    account = register(client, email="admin525@example.com")
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with app.state.database.sessions() as db:
        db.get(User, account["user"]["id"]).role = "admin"
        db.commit()

    def _fail_all_pointers(_db):
        raise AssertionError("all_pointers must not be called by add_exercise_pointer")

    monkeypatch.setattr(routes_admin, "all_pointers", _fail_all_pointers)

    payload = {
        "provider": "openstax",
        "title": "Introduction to Computer Science",
        "url": "https://openstax.org/books/introduction-computer-science/pages/2-review-questions",
        "section": "chapter 2",
        "exercises": "the Review Questions",
        "license": "CC-BY-NC-SA-4.0",
        "subjects": ["ct.ladder", "ct.framing"],
    }
    response = client.post(
        "/api/v1/admin/catalog/exercise-pointers", headers=headers, json=payload
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == payload["title"]
    assert body["url"] == payload["url"]
    assert body["subjects"] == ["ct.framing", "ct.ladder"]
    assert body["alive"] is True


def test_unknown_email_lockout_on_sqlite_counts_and_triggers_429(app, client, clock):
    email = "unknown525@example.com"
    key = routes_auth._unknown_email_key(email)

    for attempt in range(1, routes_auth.MAX_FAILED_LOGINS + 1):
        response = client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password-123"}
        )
        assert response.status_code == 401
        with app.state.database.sessions() as db:
            row = db.get(UnknownLoginLockout, key)
            assert row is not None
            if attempt < routes_auth.MAX_FAILED_LOGINS:
                assert row.failed_attempts == attempt
                assert row.locked_until is None
            else:
                assert row.failed_attempts == 0
                assert row.locked_until is not None
                expected_until = (clock[0] + routes_auth.LOCKOUT).replace(tzinfo=None)
                assert row.locked_until.replace(tzinfo=None) == expected_until

    # Next attempt is rejected with 429 while the lockout is active.
    locked = client.post(
        "/api/v1/auth/login", json={"email": email, "password": "wrong-password-123"}
    )
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) > 0

    # Calling _record_unknown_email_failure directly while locked preserves locked_until and count.
    with app.state.database.sessions() as db:
        active_until = routes_auth._record_unknown_email_failure(db, key, clock[0])
        assert active_until is not None
        row = db.get(UnknownLoginLockout, key)
        assert row.failed_attempts == 0
        assert row.locked_until == active_until


def test_bare_alembic_ignores_the_database_in_dotenv(monkeypatch):
    """``alembic upgrade head`` migrates only what the real environment names."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delitem(sys.modules, "app.db", raising=False)
    monkeypatch.setattr(
        "dotenv.load_dotenv",
        lambda *_args, **_kwargs: monkeypatch.setenv("DATABASE_URL", "postgresql://shared/prod"),
    )
    module, _ = _load_alembic_env(monkeypatch)
    assert module.DATABASE_URL == "sqlite:///./local.db"
