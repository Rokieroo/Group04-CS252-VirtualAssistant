"""Regression tests for zero-schema worker stall observability on /api/v1/health (#700)."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from assistant.backend.config import Settings
from assistant.backend.main import create_app
from assistant.backend.models import Job


def test_health_reports_worker_suspect_stopped_when_queue_stalls(client, app, clock):
    now = clock[0]

    empty = client.get("/api/v1/health")
    assert empty.status_code == 200
    body = empty.json()
    assert body["status"] == "ok"
    assert body["worker_queued_jobs"] == 0
    assert body["worker_oldest_queued_seconds"] == 0
    assert body["worker_last_activity_at"] is None
    assert body["worker_suspect_stopped"] is False

    # Seed a stalled queued job (60s old) with zero running jobs.
    with app.state.database.sessions() as db:
        job = Job(
            kind="search_resources",
            payload="{}",
            status="queued",
            created_at=now - timedelta(seconds=60),
            updated_at=now - timedelta(seconds=60),
            run_after=now - timedelta(seconds=60),
        )
        db.add(job)
        db.commit()
        job_id = job.id

    stalled = client.get("/api/v1/health")
    assert stalled.status_code == 200
    sbody = stalled.json()
    assert sbody["status"] == "ok"
    assert sbody["worker_queued_jobs"] == 1
    assert sbody["worker_oldest_queued_seconds"] >= 60
    assert sbody["worker_suspect_stopped"] is True

    # Once a worker picks up the job, stall warning clears and last activity updates.
    with app.state.database.sessions() as db:
        job = db.get(Job, job_id)
        job.status = "running"
        job.updated_at = now - timedelta(seconds=5)
        db.commit()

    running = client.get("/api/v1/health")
    assert running.status_code == 200
    rbody = running.json()
    assert rbody["status"] == "ok"
    assert rbody["worker_queued_jobs"] == 0
    assert rbody["worker_suspect_stopped"] is False
    assert rbody["worker_last_activity_at"] is not None


def test_health_stays_ok_when_database_is_unmigrated(tmp_path):
    url = f"sqlite:///{(tmp_path / 'empty_health.db').as_posix()}"
    with TestClient(create_app(Settings(database_url=url, run_migrations=False))) as c:
        resp = c.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["worker_suspect_stopped"] is False
