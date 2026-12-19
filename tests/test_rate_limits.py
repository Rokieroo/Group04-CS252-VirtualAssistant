"""Per-user DB-backed rate limits for heavy LLM endpoints (#550)."""

from __future__ import annotations

import io
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from alembic import command
from app.llm import FakeLLM, get_client, get_vision_client
from assistant.backend.config import Settings
from assistant.backend.main import create_app
from assistant.backend.models import Base, RateLimitEvent, User
from assistant.backend.rate_limit import (
    PROGRAM_IMPORT_PER_DAY,
    PROGRAM_IMPORT_PER_MINUTE,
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


def _tiny_pdf() -> bytes:
    writer = PdfWriter()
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


@contextmanager
def _make_client(
    tmp_path: Path,
    *,
    clock: list[datetime],
    llm: FakeLLM | None = None,
    vision: FakeLLM | None = None,
):
    db_path = tmp_path / "rate_limit.db"
    app = create_app(Settings(database_url=f"sqlite:///{db_path.as_posix()}"))
    app.state.now = lambda: clock[0]
    if llm is not None:
        app.dependency_overrides[get_client] = lambda: llm
    if vision is not None:
        app.dependency_overrides[get_vision_client] = lambda: vision
    with TestClient(app) as client:
        yield client, app


def _register(client: TestClient, email: str) -> dict[str, str]:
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
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_course(client: TestClient, headers: dict[str, str], title: str = "CS101") -> str:
    resp = client.post("/api/v1/courses", json={"title": title}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_syllabus_parse_rate_limits_live_calls_and_isolates_users(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    clock = [datetime(2026, 12, 19, 10, 0, tzinfo=UTC)]
    llm = _CountingFakeLLM('{"course_info":{"title":"CS101"},"weeks":[]}')
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: llm)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: llm)

    with _make_client(tmp_path, clock=clock) as (client, _):
        alice = _register(client, "alice@example.com")
        bob = _register(client, "bob@example.com")
        alice_course = _create_course(client, alice)
        bob_course = _create_course(client, bob)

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


def test_program_import_burst_and_daily_limits_with_offline_bypass(tmp_path: Path):
    clock = [datetime(2026, 12, 19, 10, 0, tzinfo=UTC)]
    scripted = FakeLLM(responses={"": '{"edges":[]}'})

    with _make_client(tmp_path, clock=clock, llm=scripted) as (client, _):
        headers = _register(client, "prog@example.com")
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


def test_source_upload_rate_limits_pdf_vision_only(tmp_path: Path):
    clock = [datetime(2026, 12, 19, 10, 0, tzinfo=UTC)]
    vision = _CountingFakeLLM("No diagrams.")
    with _make_client(tmp_path, clock=clock, vision=vision) as (client, _):
        headers = _register(client, "pdf@example.com")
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
