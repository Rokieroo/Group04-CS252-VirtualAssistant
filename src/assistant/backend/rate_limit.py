"""Per-user and optional global DB-backed rate limiter for heavy LLM endpoints (#550).

Follows the same admission-locking and ``Retry-After`` pattern as
``personalize_repository._enforce_propose_rate_limit``: PostgreSQL takes
transaction-scoped advisory locks in sorted key order so multiple API workers
serialize admissions without deadlocks; SQLite uses per-key process locks
released when the outer transaction ends.
"""

from __future__ import annotations

import math
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from weakref import WeakValueDictionary

from fastapi import HTTPException
from sqlalchemy import delete, event, func, select
from sqlalchemy.orm import Session

from .models import RateLimitEvent, utcnow
from .provider_quota import parse_limits

SYLLABUS_PARSE_PER_MINUTE = 5
SYLLABUS_PARSE_PER_DAY = 30
PROGRAM_IMPORT_PER_MINUTE = 5
PROGRAM_IMPORT_PER_DAY = 20
PROGRAM_PREREQS_PER_MINUTE = 5
PROGRAM_PREREQS_PER_DAY = 20
PRACTICE_PER_MINUTE = 5
PRACTICE_PER_DAY = 40
SOURCE_VISION_PER_MINUTE = 10
SOURCE_VISION_PER_DAY = 40
CONCEPTS_PROPOSE_PER_MINUTE = 5
CONCEPTS_PROPOSE_PER_DAY = 20
ROADMAP_GENERATE_PER_MINUTE = 5
ROADMAP_GENERATE_PER_DAY = 20
DIAGNOSTIC_START_PER_MINUTE = 5
DIAGNOSTIC_START_PER_DAY = 20
ASK_PER_MINUTE = 10
ASK_PER_DAY = 60
ASSESSMENT_GEN_PER_MINUTE = 5
ASSESSMENT_GEN_PER_DAY = 30
ASSESSMENT_GRADE_PER_MINUTE = 10  # short answers, up to 5 a submission
ASSESSMENT_GRADE_PER_DAY = 60

LLM_DAILY_QUOTA_ENV = "LLM_DAILY_QUOTA"

# Weak: a key's lock lives while a request holds or waits for it, then goes away, so the
# map cannot grow. Not striped: one admission holds up to three keys, and two on the same
# stripe would deadlock it.
_LOCAL_LOCKS: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()
_LOCAL_LOCKS_GUARD = threading.Lock()
_LOCAL_LOCK_TIMEOUT_SECONDS = 60
_HELD_LOCKS_KEY = "_held_rate_limit_locks"


def rate_limit_response(description: str) -> dict[int | str, dict[str, object]]:
    """OpenAPI ``429`` response metadata with the ``Retry-After`` header."""
    return {
        429: {
            "description": description,
            "headers": {
                "Retry-After": {
                    "description": "Seconds to wait before retrying.",
                    "schema": {"type": "integer", "minimum": 1},
                }
            },
        }
    }


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _hold_local_lock(db: Session, key: str) -> bool:
    held: dict[str, threading.Lock] = db.info.setdefault(_HELD_LOCKS_KEY, {})
    if key in held:
        return False
    with _LOCAL_LOCKS_GUARD:
        lock = _LOCAL_LOCKS.setdefault(key, threading.Lock())
    if not lock.acquire(timeout=_LOCAL_LOCK_TIMEOUT_SECONDS):
        raise HTTPException(
            429,
            "Another request is still being processed. Please try again shortly.",
            headers={"Retry-After": "5"},
        )
    held[key] = lock
    if not event.contains(db, "after_transaction_end", _release_local_locks):
        event.listen(db, "after_transaction_end", _release_local_locks)
    return True


def _release_local_locks(session: Session, transaction) -> None:
    if transaction.parent is not None:
        return
    held: dict[str, threading.Lock] = session.info.get(_HELD_LOCKS_KEY) or {}
    while held:
        _, lock = held.popitem()
        lock.release()


def _acquire_locks(db: Session, keys: list[str]) -> None:
    is_pg = db.get_bind().dialect.name == "postgresql"
    acquired: list[str] = []
    try:
        for key in sorted(keys):
            if is_pg:
                db.execute(
                    select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0)))
                )
            elif _hold_local_lock(db, key):
                acquired.append(key)
    except BaseException:
        held: dict[str, threading.Lock] = db.info.get(_HELD_LOCKS_KEY) or {}
        for key in acquired:
            lock = held.pop(key, None)
            if lock is not None:
                lock.release()
        raise


def _global_daily_limits() -> dict[str, int]:
    return parse_limits(LLM_DAILY_QUOTA_ENV, os.getenv(LLM_DAILY_QUOTA_ENV, ""))


def exceeds_rate_limit_window(
    bucket: str,
    *,
    per_minute: int,
    per_day: int,
    units: int,
) -> bool:
    """Return True when ``units`` can never fit in a single positive quota window."""
    cost = max(1, int(units))
    global_limits = _global_daily_limits()
    limits = [per_minute, per_day]
    if bucket in global_limits:
        limits.append(global_limits[bucket])
    if "all" in global_limits:
        limits.append(global_limits["all"])
    return any(limit > 0 and cost > limit for limit in limits)


def enforce_rate_limit(
    db: Session,
    user_id: str,
    bucket: str,
    *,
    per_minute: int,
    per_day: int,
    detail: str,
    now: datetime | None = None,
    now_fn: Callable[[], datetime] | None = None,
    units: int = 1,
) -> datetime:
    """Enforce per-user burst/daily and optional global daily quotas.

    Raises ``HTTPException(429, ..., headers={"Retry-After": ...})`` when any
    window is full, rolling back so locks release immediately. Recording and
    committing immediately on admission ensures failed/retried LLM requests
    still count toward quota. ``units`` reserves multiple quota slots at once
    (for example, one per 20-page PDF vision chunk).
    """
    cost = max(1, int(units))
    global_limits = _global_daily_limits()
    has_bucket_global = bucket in global_limits
    has_all_global = "all" in global_limits

    lock_keys = [f"rate_limit:{bucket}:{user_id}"]
    if has_bucket_global:
        lock_keys.append(f"rate_limit:global:{bucket}")
    if has_all_global:
        lock_keys.append("rate_limit:global:all")
    _acquire_locks(db, lock_keys)

    admitted_at = (
        now if now is not None else (now_fn() if now_fn is not None else utcnow())
    )
    now_utc = _as_utc(admitted_at)
    day_cutoff = now_utc - timedelta(days=1)
    minute_cutoff = now_utc - timedelta(minutes=1)

    if has_all_global:
        db.execute(delete(RateLimitEvent).where(RateLimitEvent.created_at <= day_cutoff))
    elif has_bucket_global:
        db.execute(
            delete(RateLimitEvent).where(
                RateLimitEvent.bucket == bucket,
                RateLimitEvent.created_at <= day_cutoff,
            )
        )
    else:
        db.execute(
            delete(RateLimitEvent).where(
                RateLimitEvent.user_id == user_id,
                RateLimitEvent.bucket == bucket,
                RateLimitEvent.created_at <= day_cutoff,
            )
        )

    recent_timestamps = [
        _as_utc(ts)
        for ts in db.scalars(
            select(RateLimitEvent.created_at)
            .where(
                RateLimitEvent.user_id == user_id,
                RateLimitEvent.bucket == bucket,
                RateLimitEvent.created_at > day_cutoff,
            )
            .order_by(RateLimitEvent.created_at.asc())
        )
    ]
    minute_timestamps = [ts for ts in recent_timestamps if ts > minute_cutoff]
    windows: list[tuple[list[datetime], int, timedelta, str]] = [
        (
            minute_timestamps,
            per_minute,
            timedelta(minutes=1),
            f"{detail} ({per_minute} requests per minute)",
        ),
        (
            recent_timestamps,
            per_day,
            timedelta(days=1),
            f"{detail} ({per_day} requests per day)",
        ),
    ]
    if has_bucket_global:
        bucket_limit = global_limits[bucket]
        bucket_timestamps = [
            _as_utc(ts)
            for ts in db.scalars(
                select(RateLimitEvent.created_at)
                .where(
                    RateLimitEvent.bucket == bucket,
                    RateLimitEvent.created_at > day_cutoff,
                )
                .order_by(RateLimitEvent.created_at.asc())
            )
        ]
        windows.append(
            (
                bucket_timestamps,
                bucket_limit,
                timedelta(days=1),
                f"Shared daily LLM quota reached for {bucket} ({bucket_limit} requests per day)",
            )
        )
    if has_all_global:
        all_limit = global_limits["all"]
        all_timestamps = [
            _as_utc(ts)
            for ts in db.scalars(
                select(RateLimitEvent.created_at)
                .where(RateLimitEvent.created_at > day_cutoff)
                .order_by(RateLimitEvent.created_at.asc())
            )
        ]
        windows.append(
            (
                all_timestamps,
                all_limit,
                timedelta(days=1),
                f"Shared daily LLM quota reached ({all_limit} requests per day)",
            )
        )

    blocked = [w for w in windows if len(w[0]) + cost > w[1]]
    if blocked:
        blocked_retries = [
            (
                int(span.total_seconds())
                if limit <= 0 or cost > limit
                else math.ceil(
                    (stamps[len(stamps) + cost - limit - 1] + span - now_utc).total_seconds()
                ),
                msg,
            )
            for stamps, limit, span, msg in blocked
        ]
        retry_after, message = max(blocked_retries, key=lambda item: item[0])
        db.rollback()
        raise HTTPException(
            429, message, headers={"Retry-After": str(max(1, retry_after))}
        )

    for _ in range(cost):
        db.add(RateLimitEvent(user_id=user_id, bucket=bucket, created_at=now_utc))
    db.commit()
    return now_utc
