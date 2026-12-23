"""Per-user and global DB-backed rate limits for heavy LLM endpoints (#550)."""

from __future__ import annotations

import io
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from alembic import command
from app.llm import FakeLLM, get_client, get_vision_client
from assistant.backend.models import Base, RateLimitEvent, User
from assistant.backend.rate_limit import (
    LLM_DAILY_QUOTA_ENV,
    PROGRAM_IMPORT_PER_DAY,
    PROGRAM_IMPORT_PER_MINUTE,
    PROGRAM_PREREQS_PER_MINUTE,
    SOURCE_VISION_PER_MINUTE,
    SYLLABUS_PARSE_PER_MINUTE,
    enforce_rate_limit,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SYLLABUS_TEXT = (
    "CS101 Intro to Algorithms\n"
    "Course outcomes:\n"
    "CLO1 Analyze asymptotic running time of recursive algorithms.\n"
    "Week 1: Asymptotic notation and recurrences\n"
    "Week 2: Sorting and divide-and-conquer\n"
    "Assessment: Midterm 40%, Final 60%\n"
)


def _tiny_pdf(pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _CountingFakeLLM(FakeLLM):
    def __init__(self, payload: str = "{}"):
        super().__init__(responses={"": payload})
        self.call_count = 0

    def complete(self, *args, **kwargs):
        self.call_count += 1
        return super().complete(*args, **kwargs)


def _register(client: TestClient, email: str) -> tuple[dict[str, str], str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "name": email.split("@")[0],
            "password": "Password1",
            "birth_year": 2002,
            "account_level": "university",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


def _create_course(client: TestClient, headers: dict[str, str], title: str = "CS101") -> str:
    resp = client.post("/api/v1/courses", json={"title": title}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _event_count(app, user_id: str, bucket: str) -> int:
    with app.state.database.sessions() as db:
        return len(
            db.scalars(
                select(RateLimitEvent).where(
                    RateLimitEvent.user_id == user_id,
                    RateLimitEvent.bucket == bucket,
                )
            ).all()
        )


def test_syllabus_parse_rate_limits_live_calls_and_isolates_users(
    app, client, clock, monkeypatch: pytest.MonkeyPatch
):
    llm = _CountingFakeLLM('{"course_info":{"title":"CS101"},"weeks":[]}')
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: llm)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: llm)

    alice, alice_id = _register(client, "alice@example.com")
    bob, _ = _register(client, "bob@example.com")
    alice_course = _create_course(client, alice)
    bob_course = _create_course(client, bob)

    # Non-syllabus input fails pre-check (422) and must not consume LLM quota.
    not_syl = client.post(
        f"/api/v1/courses/{alice_course}/syllabus:parse",
        json={"text": "Just a quick note about lunch tomorrow.", "use_llm": True},
        headers=alice,
    )
    assert not_syl.status_code == 422
    assert _event_count(app, alice_id, "syllabus_parse") == 0

    # First SYLLABUS_PARSE_PER_MINUTE requests are admitted (even if the model returns
    # invalid/empty JSON and the endpoint returns 502, failed attempts still count).
    statuses = []
    for _ in range(SYLLABUS_PARSE_PER_MINUTE):
        r = client.post(
            f"/api/v1/courses/{alice_course}/syllabus:parse",
            json={"text": SYLLABUS_TEXT, "use_llm": True},
            headers=alice,
        )
        statuses.append(r.status_code)
    assert all(code != 429 for code in statuses)

    blocked = client.post(
        f"/api/v1/courses/{alice_course}/syllabus:parse",
        json={"text": SYLLABUS_TEXT, "use_llm": True},
        headers=alice,
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1

    # Another learner has an independent quota.
    bob_resp = client.post(
        f"/api/v1/courses/{bob_course}/syllabus:parse",
        json={"text": SYLLABUS_TEXT, "use_llm": True},
        headers=bob,
    )
    assert bob_resp.status_code != 429

    # Offline opt-out bypasses the LLM limiter even while Alice is rate-limited.
    offline = client.post(
        f"/api/v1/courses/{alice_course}/syllabus:parse",
        json={"text": SYLLABUS_TEXT, "use_llm": False},
        headers=alice,
    )
    assert offline.status_code == 200

    # Window resets after one minute.
    clock[0] += timedelta(minutes=1, seconds=1)
    recovered = client.post(
        f"/api/v1/courses/{alice_course}/syllabus:parse",
        json={"text": SYLLABUS_TEXT, "use_llm": True},
        headers=alice,
    )
    assert recovered.status_code != 429


def test_program_import_burst_and_daily_limits_with_no_llm_bypass(app, client, clock):
    scripted = FakeLLM(responses={"": '{"edges":[]}'})
    app.dependency_overrides[get_client] = lambda: scripted
    try:
        headers, user_id = _register(client, "prog@example.com")

        # Empty/unparseable import fails 422 and must not spend quota.
        empty = client.post(
            "/api/v1/program-map:import",
            json={"raw_text": "no courses here", "auto_link_prereqs": True},
            headers=headers,
        )
        assert empty.status_code == 422
        assert _event_count(app, user_id, "program_import") == 0

        # Importing (and re-importing) a single course (< 2 total) never calls the LLM.
        single = {"courses": [{"code": "CS101", "title": "Intro CS"}], "auto_link_prereqs": True}
        for _ in range(2):
            r = client.post("/api/v1/program-map:import", json=single, headers=headers)
            assert r.status_code == 201, r.text
        assert _event_count(app, user_id, "program_import") == 0

        body = {
            "courses": [
                {"code": "CS101", "title": "Intro CS"},
                {"code": "CS102", "title": "Data Structures"},
            ],
            "auto_link_prereqs": True,
        }
        for _ in range(PROGRAM_IMPORT_PER_MINUTE):
            r = client.post("/api/v1/program-map:import", json=body, headers=headers)
            assert r.status_code == 201, r.text

        blocked = client.post("/api/v1/program-map:import", json=body, headers=headers)
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1

        # Skipping LLM prereq linking bypasses the limiter.
        manual = client.post(
            "/api/v1/program-map:import",
            json={**body, "auto_link_prereqs": False},
            headers=headers,
        )
        assert manual.status_code == 201

        # Drain the remaining daily quota across spaced minutes.
        sent = PROGRAM_IMPORT_PER_MINUTE
        while sent < PROGRAM_IMPORT_PER_DAY:
            clock[0] += timedelta(minutes=2)
            r = client.post("/api/v1/program-map:import", json=body, headers=headers)
            assert r.status_code == 201, r.text
            sent += 1

        clock[0] += timedelta(minutes=2)
        daily_blocked = client.post("/api/v1/program-map:import", json=body, headers=headers)
        assert daily_blocked.status_code == 429
        assert "day" in daily_blocked.json()["detail"].lower()
        assert int(daily_blocked.headers["Retry-After"]) > 60
    finally:
        app.dependency_overrides.pop(get_client, None)


def test_program_prereqs_propose_rate_limits_only_with_two_plus_courses(app, client, clock):
    scripted = _CountingFakeLLM('{"edges":[]}')
    app.dependency_overrides[get_client] = lambda: scripted
    try:
        headers, user_id = _register(client, "prereqs@example.com")
        _create_course(client, headers, "CS101")

        # Fewer than 2 courses never invokes the LLM and spends no quota.
        for _ in range(PROGRAM_PREREQS_PER_MINUTE + 2):
            r = client.post("/api/v1/program-map/prereqs:propose", headers=headers)
            assert r.status_code == 200, r.text
        assert _event_count(app, user_id, "program_prereqs") == 0

        _create_course(client, headers, "CS102")
        for _ in range(PROGRAM_PREREQS_PER_MINUTE):
            r = client.post("/api/v1/program-map/prereqs:propose", headers=headers)
            assert r.status_code == 200, r.text

        calls_before = scripted.call_count
        blocked = client.post("/api/v1/program-map/prereqs:propose", headers=headers)
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert scripted.call_count == calls_before
    finally:
        app.dependency_overrides.pop(get_client, None)


def test_source_upload_rate_limits_pdf_vision_only(app, client, clock):
    vision = _CountingFakeLLM("No diagrams.")
    app.dependency_overrides[get_vision_client] = lambda: vision
    try:
        headers, _ = _register(client, "pdf@example.com")
        course_id = _create_course(client, headers)
        pdf_bytes = _tiny_pdf()

        for i in range(SOURCE_VISION_PER_MINUTE):
            r = client.post(
                f"/api/v1/courses/{course_id}/sources",
                files={"file": (f"notes-{i}.pdf", pdf_bytes, "application/pdf")},
                headers=headers,
            )
            assert r.status_code == 201, r.text

        calls_before_block = vision.call_count
        blocked = client.post(
            f"/api/v1/courses/{course_id}/sources",
            files={"file": ("notes-extra.pdf", pdf_bytes, "application/pdf")},
            headers=headers,
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert vision.call_count == calls_before_block

        # Non-PDF uploads never invoke vision and remain allowed.
        txt = client.post(
            f"/api/v1/courses/{course_id}/sources",
            files={"file": ("notes.txt", b"Plain text notes", "text/plain")},
            headers=headers,
        )
        assert txt.status_code == 201
    finally:
        app.dependency_overrides.pop(get_vision_client, None)


def test_global_daily_quota_caps_across_users_and_buckets(
    app, client, clock, monkeypatch: pytest.MonkeyPatch
):
    llm = _CountingFakeLLM('{"course_info":{"title":"CS101"},"weeks":[]}')
    vision = _CountingFakeLLM("No diagrams.")
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: llm)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: llm)
    app.dependency_overrides[get_client] = lambda: FakeLLM(responses={"": '{"edges":[]}'})
    app.dependency_overrides[get_vision_client] = lambda: vision
    try:
        alice, _ = _register(client, "ga@example.com")
        bob, _ = _register(client, "gb@example.com")
        charlie, _ = _register(client, "gc@example.com")
        alice_course = _create_course(client, alice)
        bob_course = _create_course(client, bob)
        charlie_course = _create_course(client, charlie)

        # Per-bucket shared cap across users.
        monkeypatch.setenv(LLM_DAILY_QUOTA_ENV, "syllabus_parse=2")
        r1 = client.post(
            f"/api/v1/courses/{alice_course}/syllabus:parse",
            json={"text": SYLLABUS_TEXT, "use_llm": True},
            headers=alice,
        )
        r2 = client.post(
            f"/api/v1/courses/{bob_course}/syllabus:parse",
            json={"text": SYLLABUS_TEXT, "use_llm": True},
            headers=bob,
        )
        assert r1.status_code != 429 and r2.status_code != 429
        r3 = client.post(
            f"/api/v1/courses/{charlie_course}/syllabus:parse",
            json={"text": SYLLABUS_TEXT, "use_llm": True},
            headers=charlie,
        )
        assert r3.status_code == 429
        assert int(r3.headers["Retry-After"]) >= 1

        # Catch-all shared cap across different buckets after advancing to next day.
        clock[0] += timedelta(days=1, minutes=1)
        monkeypatch.setenv(LLM_DAILY_QUOTA_ENV, "all=2")
        s1 = client.post(
            f"/api/v1/courses/{alice_course}/syllabus:parse",
            json={"text": SYLLABUS_TEXT, "use_llm": True},
            headers=alice,
        )
        assert s1.status_code != 429
        p1 = client.post(
            "/api/v1/program-map:import",
            json={
                "courses": [
                    {"code": "CS101", "title": "Intro CS"},
                    {"code": "CS102", "title": "Data Structures"},
                ],
                "auto_link_prereqs": True,
            },
            headers=bob,
        )
        assert p1.status_code == 201
        v1 = client.post(
            f"/api/v1/courses/{charlie_course}/sources",
            files={"file": ("cap.pdf", _tiny_pdf(), "application/pdf")},
            headers=charlie,
        )
        assert v1.status_code == 429
        assert int(v1.headers["Retry-After"]) >= 1

        # Zero limit blocks cleanly without IndexError.
        clock[0] += timedelta(days=1, minutes=1)
        monkeypatch.setenv(LLM_DAILY_QUOTA_ENV, "all=0")
        z1 = client.post(
            f"/api/v1/courses/{charlie_course}/sources",
            files={"file": ("zero.pdf", _tiny_pdf(), "application/pdf")},
            headers=charlie,
        )
        assert z1.status_code == 429
        assert int(z1.headers["Retry-After"]) >= 1
    finally:
        app.dependency_overrides.pop(get_client, None)
        app.dependency_overrides.pop(get_vision_client, None)


def test_sqlite_concurrency_serializes_last_slot(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'conc.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    with Session(engine) as db:
        db.add(
            User(
                id="conc-u1",
                email="conc@example.com",
                password_hash="x",
                name="Conc",
                birth_year=2000,
                account_level="university",
            )
        )
        db.commit()

    barrier = threading.Barrier(2)

    def attempt() -> int:
        with Session(engine) as db:
            barrier.wait()
            try:
                enforce_rate_limit(
                    db,
                    "conc-u1",
                    "syllabus_parse",
                    per_minute=1,
                    per_day=1,
                    detail="limit",
                    now=now,
                )
                return 200
            except HTTPException as exc:
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(lambda _: attempt(), range(2)))
    assert results == [200, 429]
    engine.dispose()


class _FakeDialectSession:
    """Minimal Session stand-in that records compiled SQL for a chosen dialect."""

    def __init__(self, dialect_name: str):
        self._dialect_name = dialect_name
        self.executed: list[str] = []
        self.info: dict = {}

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect_name))

    def execute(self, stmt):
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
        )
        self.executed.append(sql)
        return []

    def scalars(self, _stmt):
        return []

    def add(self, _obj):
        return None

    def commit(self):
        return None

    def rollback(self):
        return None


def test_postgres_advisory_locks_in_sorted_order_and_sqlite_skips(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv(LLM_DAILY_QUOTA_ENV, "all=10,syllabus_parse=5")
    now = datetime(2030, 1, 7, 12, tzinfo=UTC)

    pg_db = _FakeDialectSession("postgresql")
    enforce_rate_limit(
        pg_db,
        "learner-1",
        "syllabus_parse",
        per_minute=5,
        per_day=30,
        detail="limit",
        now=now,
    )
    lock_sql = [sql for sql in pg_db.executed if "pg_advisory_xact_lock" in sql]
    assert len(lock_sql) == 3
    assert "rate_limit:global:all" in lock_sql[0]
    assert "rate_limit:global:syllabus_parse" in lock_sql[1]
    assert "rate_limit:syllabus_parse:learner-1" in lock_sql[2]
    assert pg_db.executed[:3] == lock_sql

    sqlite_engine = create_engine("sqlite://")
    Base.metadata.create_all(sqlite_engine)
    sqlite_executed: list[str] = []
    event.listen(
        sqlite_engine,
        "before_cursor_execute",
        lambda _conn, _cursor, stmt, *_args: sqlite_executed.append(stmt),
    )
    with Session(sqlite_engine) as sqlite_db:
        sqlite_db.add(
            User(
                id="learner-1",
                email="sqlite-lock@example.com",
                password_hash="x",
                name="SQLite Lock",
                birth_year=2000,
                account_level="university",
            )
        )
        sqlite_db.commit()
        enforce_rate_limit(
            sqlite_db,
            "learner-1",
            "syllabus_parse",
            per_minute=5,
            per_day=30,
            detail="limit",
            now=now,
        )
    sqlite_engine.dispose()
    assert all("pg_advisory_xact_lock" not in sql for sql in sqlite_executed)


def _alembic_config(connection) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    cfg.attributes["connection"] = connection
    return cfg


def test_enforce_rate_limit_prunes_stale_rows_and_migration_round_trips(tmp_path: Path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'mig.db').as_posix()}")
    with engine.begin() as conn:
        command.upgrade(_alembic_config(conn), "head")
    with engine.connect() as conn:
        assert "rate_limit_events" in inspect(conn).get_table_names()

    with engine.begin() as conn:
        command.downgrade(_alembic_config(conn), "0048_user_language")
    with engine.connect() as conn:
        assert "rate_limit_events" not in inspect(conn).get_table_names()

    with engine.begin() as conn:
        command.upgrade(_alembic_config(conn), "head")
    engine.dispose()

    unit_engine = create_engine(f"sqlite:///{tmp_path / 'unit.db'}")
    Base.metadata.create_all(unit_engine)
    now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    with Session(unit_engine) as db:
        user = User(
            id="u1",
            email="u1@example.com",
            password_hash="x",
            name="U1",
            birth_year=2000,
            account_level="university",
        )
        db.add(user)
        db.add(
            RateLimitEvent(
                user_id="u1",
                bucket="syllabus_parse",
                created_at=now - timedelta(days=2),
            )
        )
        db.commit()

        enforce_rate_limit(
            db, "u1", "syllabus_parse", per_minute=1, per_day=1, detail="limit", now=now
        )
        rows = db.scalars(select(RateLimitEvent)).all()
        assert len(rows) == 1

        with pytest.raises(HTTPException) as exc:
            enforce_rate_limit(
                db,
                "u1",
                "syllabus_parse",
                per_minute=1,
                per_day=1,
                detail="limit",
                now=now + timedelta(seconds=10),
            )
        assert exc.value.status_code == 429
        assert exc.value.headers and int(exc.value.headers["Retry-After"]) >= 1
    unit_engine.dispose()


def test_naive_timestamp_is_normalized_and_partial_lock_failure_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from assistant.backend import rate_limit

    unit_engine = create_engine(f"sqlite:///{(tmp_path / 'edge.db').as_posix()}")
    Base.metadata.create_all(unit_engine)
    with Session(unit_engine) as db:
        db.add(
            User(
                id="edge-u1",
                email="edge@example.com",
                password_hash="x",
                name="Edge",
                birth_year=2000,
                account_level="university",
            )
        )
        db.commit()
        naive_now = datetime(2026, 12, 19, 12, 0)
        admitted = enforce_rate_limit(
            db, "edge-u1", "syllabus_parse", per_minute=5, per_day=5, detail="limit", now=naive_now
        )
        assert admitted == naive_now.replace(tzinfo=UTC)
        assert db.scalars(select(RateLimitEvent)).one().created_at == admitted

        busy_key = "rate_limit:syllabus_parse:edge-u2"
        free_key = "rate_limit:global:all"
        with rate_limit._LOCAL_LOCKS_GUARD:
            busy_lock = rate_limit._LOCAL_LOCKS.setdefault(busy_key, threading.Lock())
            free_lock = rate_limit._LOCAL_LOCKS.setdefault(free_key, threading.Lock())
        busy_lock.acquire()
        monkeypatch.setattr(rate_limit, "_LOCAL_LOCK_TIMEOUT_SECONDS", 0.01)
        try:
            with Session(unit_engine) as lock_db, pytest.raises(HTTPException) as exc:
                rate_limit._acquire_locks(lock_db, [free_key, busy_key])
            assert exc.value.status_code == 429
            assert free_key not in lock_db.info.get(rate_limit._HELD_LOCKS_KEY, {})
            assert not free_lock.locked()
        finally:
            busy_lock.release()
    unit_engine.dispose()


def test_enforce_rate_limit_multi_unit_admission(tmp_path: Path):
    unit_engine = create_engine(f"sqlite:///{(tmp_path / 'multi.db').as_posix()}")
    Base.metadata.create_all(unit_engine)
    try:
        with Session(unit_engine) as db:
            db.add(
                User(
                    id="multi-u1",
                    email="multi@example.com",
                    password_hash="x",
                    name="Multi",
                    birth_year=2000,
                    account_level="university",
                )
            )
            db.commit()
            t0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
            enforce_rate_limit(
                db,
                "multi-u1",
                "source_upload",
                per_minute=5,
                per_day=10,
                detail="limit",
                now=t0,
                units=3,
            )
            assert len(list(db.scalars(select(RateLimitEvent)))) == 3

            with pytest.raises(HTTPException) as exc:
                enforce_rate_limit(
                    db,
                    "multi-u1",
                    "source_upload",
                    per_minute=5,
                    per_day=10,
                    detail="limit",
                    now=t0,
                    units=3,
                )
            assert exc.value.status_code == 429
            assert exc.value.headers["Retry-After"] == "60"
            assert len(list(db.scalars(select(RateLimitEvent)))) == 3

            with pytest.raises(HTTPException) as exc_big:
                enforce_rate_limit(
                    db,
                    "multi-u1",
                    "source_upload",
                    per_minute=5,
                    per_day=10,
                    detail="limit",
                    now=t0,
                    units=6,
                )
            assert exc_big.value.status_code == 429
            assert exc_big.value.headers["Retry-After"] == "60"

            with pytest.raises(HTTPException) as exc_day:
                enforce_rate_limit(
                    db,
                    "multi-u1",
                    "source_upload",
                    per_minute=5,
                    per_day=10,
                    detail="limit",
                    now=t0,
                    units=11,
                )
            assert exc_day.value.status_code == 429
            assert exc_day.value.headers["Retry-After"] == "86400"
            assert "10 requests per day" in str(exc_day.value.detail)
    finally:
        unit_engine.dispose()


def test_enforce_rate_limit_retry_after_with_staggered_timestamps(tmp_path: Path):
    unit_engine = create_engine(f"sqlite:///{(tmp_path / 'stagger.db').as_posix()}")
    Base.metadata.create_all(unit_engine)
    try:
        with Session(unit_engine) as db:
            db.add(
                User(
                    id="stagger-u1",
                    email="stagger@example.com",
                    password_hash="x",
                    name="Stagger",
                    birth_year=2000,
                    account_level="university",
                )
            )
            t0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
            for offset in (0, 10, 20, 30):
                db.add(
                    RateLimitEvent(
                        user_id="stagger-u1",
                        bucket="source_upload",
                        created_at=t0 + timedelta(seconds=offset),
                    )
                )
            db.commit()

            with pytest.raises(HTTPException) as exc:
                enforce_rate_limit(
                    db,
                    "stagger-u1",
                    "source_upload",
                    per_minute=5,
                    per_day=10,
                    detail="limit",
                    now=t0 + timedelta(seconds=30),
                    units=3,
                )
            assert exc.value.status_code == 429
            assert exc.value.headers["Retry-After"] == "40"
    finally:
        unit_engine.dispose()


def test_source_upload_charges_chunks_and_skips_oversized_vision(
    app, client, clock, monkeypatch: pytest.MonkeyPatch
):
    vision = _CountingFakeLLM("No diagrams.")
    app.dependency_overrides[get_vision_client] = lambda: vision
    try:
        headers, user_id = _register(client, "chunks@example.com")
        course_id = _create_course(client, headers)

        r20 = client.post(
            f"/api/v1/courses/{course_id}/sources",
            files={"file": ("p20.pdf", _tiny_pdf(20), "application/pdf")},
            headers=headers,
        )
        assert r20.status_code == 201, r20.text
        assert _event_count(app, user_id, "source_upload") == 1

        r21 = client.post(
            f"/api/v1/courses/{course_id}/sources",
            files={"file": ("p21.pdf", _tiny_pdf(21), "application/pdf")},
            headers=headers,
        )
        assert r21.status_code == 201, r21.text
        assert _event_count(app, user_id, "source_upload") == 3

        # Consume 6 more slots so only 1 slot remains in the 10/min window.
        pdf_21 = _tiny_pdf(21)
        for idx in range(3):
            extra = client.post(
                f"/api/v1/courses/{course_id}/sources",
                files={"file": (f"fill-{idx}.pdf", pdf_21, "application/pdf")},
                headers=headers,
            )
            assert extra.status_code == 201, extra.text
        assert _event_count(app, user_id, "source_upload") == SOURCE_VISION_PER_MINUTE - 1

        calls_before_block = vision.call_count
        blocked = client.post(
            f"/api/v1/courses/{course_id}/sources",
            files={"file": ("blocked-21.pdf", pdf_21, "application/pdf")},
            headers=headers,
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert vision.call_count == calls_before_block
        assert _event_count(app, user_id, "source_upload") == SOURCE_VISION_PER_MINUTE - 1

        # A 201-page PDF needs 11 chunks (> 10/min): skip vision, still save text with 201.
        r201 = client.post(
            f"/api/v1/courses/{course_id}/sources",
            files={"file": ("book-201.pdf", _tiny_pdf(201), "application/pdf")},
            headers=headers,
        )
        assert r201.status_code == 201, r201.text
        body = r201.json()
        assert body["pages"] == 201
        assert body["provider"] == "offline"
        assert body["fallback_reason"] == "vision_chunk_exceeds_quota"
        assert vision.call_count == calls_before_block
        assert _event_count(app, user_id, "source_upload") == SOURCE_VISION_PER_MINUTE - 1
        saved = client.get(f"/api/v1/courses/{course_id}/sources", headers=headers).json()
        assert sum(1 for row in saved if row["file_name"] == "book-201.pdf") == 201

        # Shared daily cap smaller than the upload's chunk count also skips vision cleanly.
        clock[0] += timedelta(minutes=2)
        monkeypatch.setenv(LLM_DAILY_QUOTA_ENV, "all=1")
        r_global = client.post(
            f"/api/v1/courses/{course_id}/sources",
            files={"file": ("global-21.pdf", pdf_21, "application/pdf")},
            headers=headers,
        )
        assert r_global.status_code == 201, r_global.text
        assert r_global.json()["provider"] == "offline"
        assert r_global.json()["fallback_reason"] == "vision_chunk_exceeds_quota"
        assert vision.call_count == calls_before_block
    finally:
        app.dependency_overrides.pop(get_vision_client, None)
