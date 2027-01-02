"""Daily upkeep jobs: re-check the links learners see (spec 11.7) and exercise pointers'
links (#227, HEAD only), verify the shared catalog (#101, ``catalog_verification``),
grow it where nodes lack sources (#105, ``catalog_jobs``), renew studied nodes' search
results at night (#161, ``resources.refresh_searches``) and prune old rows."""

from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app import vetting
from app.catalog.sources import load_sources

# Importing these registers their job handlers.
from . import catalog_jobs, catalog_verification, resources
from .catalog_models import ExercisePointer
from .jobs import NetworkDown, enqueue, handler
from .models import AuthSession, Job, NodeResource, Resource, SearchCacheEntry

CHECK_EVERY = timedelta(hours=24)
DEAD_AFTER = 2  # consecutive dead checks before a link is removed (spec 11.7)
BATCH = 25  # links per job: worst case 25 requests x 5 s stays inside the lease
JOB_RETENTION = timedelta(days=30)
HEAD_REFUSED = {405, 501}  # Method Not Allowed / Not Implemented: no verdict on the page
DAILY = ("check_links", "check_pointer_links", "prune", catalog_verification.KIND)
HOURLY = ("prune_sessions",)


def schedule_daily(db: Session, now: datetime) -> None:
    """Enqueue today's upkeep once; the dedupe key makes extra workers harmless."""
    today = now.date().isoformat()
    for kind in DAILY:
        enqueue(db, kind, now=now, dedupe_key=f"{kind}:{today}")
    resources.schedule_nightly(db, now)
    catalog_jobs.schedule_nightly(db, now)


def schedule_hourly(db: Session, now: datetime) -> None:
    """Enqueue hourly upkeep once per UTC hour across all workers (#233)."""
    hour = now.strftime("%Y-%m-%dT%H")
    for kind in HOURLY:
        enqueue(db, kind, now=now, dedupe_key=f"{kind}:{hour}")


@handler("check_links")
def check_links(db: Session, payload: dict, now: datetime) -> dict:
    """Check one batch of shown links that are due; chain a job for the rest."""
    was_in_txn = db.in_transaction()
    shown = select(NodeResource.resource_id).where(NodeResource.status == "shown")
    due = db.scalars(
        select(Resource)
        .where(
            Resource.id.in_(shown),
            or_(
                Resource.last_checked_at.is_(None),
                Resource.last_checked_at <= now - CHECK_EVERY,
            ),
        )
        .order_by(Resource.id)
        .limit(BATCH)
    ).all()
    due_items = [(resource.id, resource.url) for resource in due]
    # Close the read transaction before sequential HTTP checks (#704), unless the caller
    # already had an open transaction before calling this handler.
    if not was_in_txn:
        db.rollback()
    statuses = [vetting.check_url(url) for _, url in due_items]
    if len(due_items) >= 3 and all(status is None for status in statuses):
        raise NetworkDown  # retried later with backoff
    removed = 0
    for (resource_id, _), status in zip(due_items, statuses):
        resource = db.get(Resource, resource_id)
        if resource is not None and _record_check(resource, status, now):
            removed += _remove_everywhere(db, resource.id)
    if len(due_items) == BATCH:
        enqueue(db, "check_links", now=now)
    return {"checked": len(due_items), "removed": removed}


@handler("check_pointer_links")
def check_pointer_links(db: Session, payload: dict, now: datetime) -> dict:
    """HEAD one batch of exercise pointers that are due (#227); never GET, so a
    ``no_ai_ingest`` page is not downloaded. A dead pointer stops showing on nodes.

    Pointers of an ``automated: false`` provider are left to an admin (ADR 004
    section 7), and a server that refuses HEAD has said nothing about the page.
    """
    was_in_txn = db.in_transaction()
    automated = [p.id for p in load_sources().providers.values() if p.automated]
    due = db.scalars(
        select(ExercisePointer)
        .where(
            ExercisePointer.retired_at.is_(None),
            ExercisePointer.provider.in_(automated),
            or_(
                ExercisePointer.last_checked_at.is_(None),
                ExercisePointer.last_checked_at <= now - CHECK_EVERY,
            ),
        )
        .order_by(ExercisePointer.id)
        .limit(BATCH)
    ).all()
    due_items = [(pointer.id, pointer.url) for pointer in due]
    # Close the read transaction before sequential HEAD requests (#704), unless the caller
    # already had an open transaction before calling this handler.
    if not was_in_txn:
        db.rollback()
    statuses = [vetting.check_url(url, head_only=True) for _, url in due_items]
    if len(due_items) >= 3 and all(status is None for status in statuses):
        raise NetworkDown
    dead = 0
    for (pointer_id, _), status in zip(due_items, statuses):
        pointer = db.get(ExercisePointer, pointer_id)
        if pointer is None:
            continue
        if status in HEAD_REFUSED:  # only a GET could tell, and we may not send one
            pointer.last_checked_at, pointer.http_status = now, status
        else:
            dead += _record_check(pointer, status, now)
    if len(due_items) == BATCH:
        enqueue(db, "check_pointer_links", now=now)
    return {"checked": len(due_items), "dead": dead}


def _record_check(row: Resource | ExercisePointer, status: int | None, now: datetime) -> bool:
    """Record one check; True when it makes the link dead DEAD_AFTER times in a row."""
    row.last_checked_at, row.http_status = now, status
    alive = vetting.link_verdict(status)
    if alive:
        row.failed_checks = 0
    elif alive is False:
        row.failed_checks += 1
    return alive is False and row.failed_checks >= DEAD_AFTER


def _remove_everywhere(db: Session, resource_id: str) -> int:
    """A dead link leaves every node that shows it (spec 11.6)."""
    return db.execute(
        update(NodeResource)
        .where(NodeResource.resource_id == resource_id, NodeResource.status == "shown")
        .values(status="removed")
    ).rowcount


@handler("prune_sessions")
def prune_sessions(db: Session, payload: dict, now: datetime) -> dict:
    """Sweep expired auth sessions off the login hot path (#233)."""
    sessions = db.execute(delete(AuthSession).where(AuthSession.expires_at <= now)).rowcount
    return {"auth_sessions": sessions}


@handler("prune")
def prune(db: Session, payload: dict, now: datetime) -> dict:
    """Keep the cache, the job table and expired logins from growing without bound."""
    cache = db.execute(
        delete(SearchCacheEntry).where(SearchCacheEntry.expires_at <= now)
    ).rowcount
    jobs = db.execute(
        delete(Job).where(
            Job.status.in_(("done", "failed")),
            Job.updated_at <= now - JOB_RETENTION,
        )
    ).rowcount
    # Sweeps any expired sessions remaining since the last hourly prune_sessions run (#233).
    sessions = db.execute(delete(AuthSession).where(AuthSession.expires_at <= now)).rowcount
    return {"cache_entries": cache, "jobs": jobs, "auth_sessions": sessions}

