"""Per-user DB-backed rate limiter for heavy LLM endpoints (#550).

Follows the same admission-locking and ``Retry-After`` pattern as
``personalize_repository._enforce_propose_rate_limit``: PostgreSQL takes a
transaction-scoped advisory lock per ``(bucket, user_id)`` so multiple API
workers serialize admissions; SQLite uses a per-``(bucket, user_id)`` process
lock released when the outer transaction ends.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, event, func, select
from sqlalchemy.orm import Session

from .models import RateLimitEvent, utcnow

SYLLABUS_PARSE_PER_MINUTE = 5
SYLLABUS_PARSE_PER_DAY = 30
PROGRAM_IMPORT_PER_MINUTE = 5
PROGRAM_IMPORT_PER_DAY = 20
SOURCE_VISION_PER_MINUTE = 10
SOURCE_VISION_PER_DAY = 40

_LOCAL_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()
_LOCAL_LOCK_TIMEOUT_SECONDS = 60
_HELD_LOCKS_KEY = "_held_rate_limit_locks"


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _hold_local_lock(db: Session, key: tuple[str, str]) -> None:
    held: dict[tuple[str, str], threading.Lock] = db.info.setdefault(_HELD_LOCKS_KEY, {})
    if key in held:
        return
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


def _release_local_locks(session: Session, transaction) -> None:
    if transaction.parent is not None:
        return
    held: dict[tuple[str, str], threading.Lock] = session.info.get(_HELD_LOCKS_KEY) or {}
    while held:
        _, lock = held.popitem()
        lock.release()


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
) -> datetime:
    """Enforce per-user burst and daily quotas and commit an admission record.

    Raises ``HTTPException(429, ..., headers={"Retry-After": ...})`` when either
    window is full. Recording and committing immediately ensures failed/retried
    LLM requests still count toward the user's quota.
    """
    lock_key = (bucket, user_id)
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"rate_limit:{bucket}:{user_id}", 0)
                )
            )
        )
    else:
        _hold_local_lock(db, lock_key)

    admitted_at = (
        now if now is not None else (now_fn() if now_fn is not None else utcnow())
    )
    now_utc = _as_utc(admitted_at)
    day_cutoff = now_utc - timedelta(days=1)
    minute_cutoff = now_utc - timedelta(minutes=1)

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
    windows = [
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
    blocked = [w for w in windows if len(w[0]) >= w[1]]
    if blocked:
        retry_after = max(
            math.ceil((stamps[len(stamps) - limit] + span - now_utc).total_seconds())
            for stamps, limit, span, _ in blocked
        )
        raise HTTPException(
            429, blocked[0][3], headers={"Retry-After": str(max(1, retry_after))}
        )

    db.add(
        RateLimitEvent(user_id=user_id, bucket=bucket, created_at=admitted_at)
    )
    db.commit()
    return admitted_at
