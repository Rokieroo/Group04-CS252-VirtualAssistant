"""Persistence and transaction boundaries for personalized roadmap proposals (#331)."""
from __future__ import annotations

import hashlib
import json
import math
import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, time, timedelta
from typing import Any
from weakref import WeakValueDictionary

from fastapi import HTTPException
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.orm import Session

from app.llm import LLMClient
from app.planner.fsrs import compute_node_mastery
from app.roadmap.personalize import (
    PersonalizeInput,
    StageSnapshot,
    propose_personalization,
)

from .catalog_models import ExerciseAttempt
from .models import (
    NODE_TASK_ORDER,
    Availability,
    Course,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    RoadmapProposal,
    Task,
    User,
    utcnow,
)
from .placement_repository import set_known
from .services import invalidate_future

_PROPOSAL_TTL_SECONDS = 24 * 3600
# A committed accept stays recoverable until this long after its proposal expires.
_REPLAY_GRACE = timedelta(hours=1)
_IDEMPOTENCY_RECORDS_KEY = "_idempotency_records"


def _public_proposal_payload(row: RoadmapProposal) -> dict[str, Any]:
    """Return proposal read-back payload with committed metadata and without internal keys."""
    payload = json.loads(row.proposal)
    payload.pop(_IDEMPOTENCY_RECORDS_KEY, None)
    payload["applied_indices"] = sorted(set(json.loads(row.applied_indices or "[]")))
    payload["applied_node_ids"] = list(dict.fromkeys(payload.get("applied_node_ids") or []))
    return payload


PROPOSALS_PER_MINUTE = 5
PROPOSALS_PER_DAY = 30


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


# SQLite has no advisory locks, so a per-learner process lock stands in for
# pg_advisory_xact_lock: it is held from admission until the session's outer
# transaction ends, exactly like the PostgreSQL lock (#410).
# Weak, so a learner's lock goes away once no request holds or waits for it.
_LOCAL_PROPOSE_LOCKS: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()
_LOCAL_PROPOSE_LOCKS_GUARD = threading.Lock()
_LOCAL_PROPOSE_LOCK_TIMEOUT_SECONDS = 60
_HELD_PROPOSE_LOCKS_KEY = "_held_roadmap_propose_locks"


def _hold_local_propose_lock(db: Session, user_id: str) -> None:
    held: dict[str, threading.Lock] = db.info.setdefault(_HELD_PROPOSE_LOCKS_KEY, {})
    if user_id in held:  # this transaction already holds it
        return
    with _LOCAL_PROPOSE_LOCKS_GUARD:
        lock = _LOCAL_PROPOSE_LOCKS.setdefault(user_id, threading.Lock())
    if not lock.acquire(timeout=_LOCAL_PROPOSE_LOCK_TIMEOUT_SECONDS):
        raise HTTPException(
            429,
            "Another roadmap proposal is still being prepared. Please try again shortly.",
            headers={"Retry-After": "5"},
        )
    held[user_id] = lock
    if not event.contains(db, "after_transaction_end", _release_local_propose_locks):
        event.listen(db, "after_transaction_end", _release_local_propose_locks)


def _release_local_propose_locks(session: Session, transaction) -> None:
    """Release this session's proposal locks once its outermost transaction ends."""
    if transaction.parent is not None:
        return  # a savepoint or inner transaction ended; keep the locks
    held: dict[str, threading.Lock] = session.info.get(_HELD_PROPOSE_LOCKS_KEY) or {}
    while held:
        _, lock = held.popitem()
        lock.release()

def _enforce_propose_rate_limit(
    db: Session,
    user_id: str,
    now: datetime | None = None,
    *,
    now_fn: Callable[[], datetime] | None = None,
) -> datetime:
    """Enforce per-user burst and daily proposal quotas before invoking any LLM (#374).

    On PostgreSQL the check holds a per-learner transaction lock until the proposal row
    is committed, so concurrent requests cannot all pass against the same history.
    The admission clock is sampled after the lock is acquired so waiting requests
    evaluate eligibility, ``Retry-After``, and ``created_at`` at admission time.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"roadmap_propose:{user_id}", 0)
                )
            )
        )
    else:
        _hold_local_propose_lock(db, user_id)
    admitted_at = now if now is not None else (now_fn() if now_fn is not None else utcnow())
    now_utc = _as_utc(admitted_at)
    day_cutoff = now_utc - timedelta(days=1)
    minute_cutoff = now_utc - timedelta(minutes=1)
    recent_timestamps = [
        _as_utc(ts)
        for ts in db.scalars(
            select(RoadmapProposal.created_at)
            .where(
                RoadmapProposal.user_id == user_id,
                RoadmapProposal.created_at > day_cutoff,
            )
            .order_by(RoadmapProposal.created_at.asc())
        )
    ]
    minute_timestamps = [ts for ts in recent_timestamps if ts > minute_cutoff]
    windows = [
        (minute_timestamps, PROPOSALS_PER_MINUTE, timedelta(minutes=1),
         f"Roadmap proposal rate limit reached ({PROPOSALS_PER_MINUTE} requests per minute)"),
        (recent_timestamps, PROPOSALS_PER_DAY, timedelta(days=1),
         f"Daily roadmap proposal quota reached ({PROPOSALS_PER_DAY} requests per day)"),
    ]
    blocked = [w for w in windows if len(w[0]) >= w[1]]
    if blocked:
        # A slot frees once the row that leaves exactly ``limit - 1`` in the window expires;
        # wait for every blocked window so the client is not refused again by the other.
        retry_after = max(
            math.ceil((stamps[len(stamps) - limit] + span - now_utc).total_seconds())
            for stamps, limit, span, _ in blocked
        )
        raise HTTPException(429, blocked[0][3], headers={"Retry-After": str(max(1, retry_after))})
    return admitted_at


def _snapshot_hash(nodes: list[RoadmapNode]) -> str:
    payload = [
        [
            n.id,
            n.title,
            n.type,
            n.week,
            n.position,
            n.duration_minutes,
            n.known,
            n.archived_at.isoformat() if n.archived_at else None,
        ]
        for n in sorted(nodes, key=lambda item: item.id)
    ]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def get_course_proposal(
    db: Session, user: User, course_id: str, proposal_id: str, *, now=None
) -> dict[str, Any]:
    course = db.get(Course, course_id)
    if course is None or course.owner_id != user.id:
        raise HTTPException(404, "Course not found")
    now = now or utcnow()
    row = db.get(RoadmapProposal, (user.id, course_id, proposal_id))
    # After expiry only an accepted proposal can be read back, within the replay grace.
    if (
        row is None
        or row.expires_at + _REPLAY_GRACE <= now
        or (row.expires_at <= now and not json.loads(row.applied_indices or "[]"))
    ):
        raise HTTPException(404, "Proposal not found")
    return _public_proposal_payload(row)


def _weekly_availability_hours(db: Session, user_id: str) -> float | None:
    windows = list(
        db.scalars(select(Availability).where(Availability.user_id == user_id)).all()
    )
    if not windows:
        return None
    weekly: dict[tuple[int, int], float] = defaultdict(float)
    for window in windows:
        cursor = window.starts_at
        while cursor < window.ends_at:
            iso = cursor.isocalendar()
            next_monday = cursor.date() + timedelta(days=8 - cursor.isoweekday())
            if cursor.tzinfo is not None:
                week_end = datetime.combine(
                    next_monday, time.min, cursor.tzinfo
                ).astimezone(UTC)
            else:
                week_end = datetime.combine(next_monday, time.min)
            end = min(window.ends_at, week_end)
            weekly[(iso.year, iso.week)] += max(0.0, (end - cursor).total_seconds() / 3600)
            cursor = end
    if not weekly:
        return None
    return round(sum(weekly.values()) / len(weekly), 2)


def _owned_course_and_roadmap(
    db: Session, user_id: str, course_id: str
) -> tuple[Course, Roadmap, list[RoadmapNode]]:
    course = db.get(Course, course_id)
    if course is None or course.owner_id != user_id:
        raise HTTPException(404, "Course not found")
    roadmap = db.scalar(
        select(Roadmap)
        .where(Roadmap.course_id == course_id, Roadmap.user_id == user_id)
        .order_by(Roadmap.created_at.desc())
        .limit(1)
    )
    if roadmap is None:
        raise HTTPException(404, "Roadmap not found")
    nodes = list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap.id)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id.asc())
            .execution_options(include_archived=True)
        ).all()
    )
    return course, roadmap, nodes


def propose_course_roadmap(
    db: Session,
    user: User,
    course_id: str,
    *,
    weekly_hours: float,
    target_goal: str,
    current_level: str,
    llm: LLMClient | None = None,
    now: datetime | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Generate and cache a non-destructive roadmap personalization proposal."""
    course, roadmap, nodes = _owned_course_and_roadmap(db, user.id, course_id)
    now = _enforce_propose_rate_limit(db, user.id, now, now_fn=now_fn)
    node_ids = [n.id for n in nodes]
    active_nodes = [n for n in nodes if n.archived_at is None]
    cards_by_node: dict[str, list[ReviewCard]] = defaultdict(list)
    attempts_by_node: dict[str, list[ExerciseAttempt]] = defaultdict(list)
    if node_ids:
        for card in db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user.id, ReviewCard.node_id.in_(node_ids)
            )
        ):
            if card.node_id:
                cards_by_node[card.node_id].append(card)
        for attempt in db.scalars(
            select(ExerciseAttempt)
            .where(
                ExerciseAttempt.user_id == user.id,
                ExerciseAttempt.node_id.in_(node_ids),
                ExerciseAttempt.correct.is_not(None),
            )
            .order_by(ExerciseAttempt.created_at.desc(), ExerciseAttempt.id.desc())
        ):
            if attempt.node_id:
                attempts_by_node[attempt.node_id].append(attempt)

    stages: list[StageSnapshot] = []
    for node in active_nodes:
        node_cards = cards_by_node.get(node.id, [])
        mastery = compute_node_mastery(node_cards) if node_cards else None
        latest_by_exercise = {}
        for attempt in attempts_by_node.get(node.id, []):
            latest_by_exercise.setdefault(attempt.exercise_id, attempt)
        node_attempts = list(latest_by_exercise.values())
        last_score_pct = (
            round(
                sum(1 for a in node_attempts if a.correct) * 100 / len(node_attempts)
            )
            if node_attempts
            else None
        )
        stages.append(
            StageSnapshot(
                node_id=node.id,
                title=node.title,
                kind=node.type,
                week=node.week,
                duration_minutes=node.duration_minutes,
                known=node.known,
                origin=getattr(node, "origin", "syllabus") or "syllabus",
                mastery=mastery,
                last_score_pct=last_score_pct,
            )
        )

    avail_hours = _weekly_availability_hours(db, user.id)
    proposal = propose_personalization(
        PersonalizeInput(
            course_title=course.title,
            stages=stages,
            weekly_hours=weekly_hours,
            target_goal=target_goal,
            current_level=current_level,  # type: ignore[arg-type]
            availability_hours=avail_hours,
        ),
        llm=llm,
    )
    response = {
        "course_id": course.id,
        "course_title": course.title,
        "proposal_id": proposal.proposal_id,
        "provider": proposal.provider,
        "fallback_reason": proposal.fallback_reason,
        "summary": proposal.summary,
        "changes": [
            {
                "index": i,
                "node_title": next((n.title for n in nodes if n.id == c.node_id), ""),
                **asdict(c),
            }
            for i, c in enumerate(proposal.changes)
        ],
        "applied_indices": [],
        "applied_node_ids": [],
    }
    db.execute(
        delete(RoadmapProposal).where(
            RoadmapProposal.user_id == user.id,
            RoadmapProposal.course_id == course_id,
            RoadmapProposal.expires_at <= now - _REPLAY_GRACE,  # keep replays recoverable
        )
    )
    db.add(
        RoadmapProposal(
            user_id=user.id,
            course_id=course_id,
            proposal_id=proposal.proposal_id,
            roadmap_id=roadmap.id,
            proposal=json.dumps(response),
            snapshot_hash=_snapshot_hash(nodes),
            applied_indices="[]",
            created_at=now,
            expires_at=now + timedelta(seconds=_PROPOSAL_TTL_SECONDS),
        )
    )
    db.commit()
    return response


def accept_course_roadmap(
    db: Session,
    user: User,
    course_id: str,
    *,
    proposal_id: str,
    accepted_change_indices: list[int] | None = None,
    idempotency_key: str | None = None,
    now: datetime | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Apply accepted proposal changes in one transaction without deleting syllabus nodes.

    With ``now_fn`` expiry is judged after the proposal lock, so a request that waited on
    the lock past expiry cannot apply changes to a row kept only for replays.
    """
    course = db.get(Course, course_id)
    if course is None or course.owner_id != user.id:
        raise HTTPException(404, "Course not found")

    clock = (lambda: now) if now is not None else (now_fn or utcnow)
    arrived_at = clock()  # replay eligibility is judged at arrival, new changes after the lock
    # Serialize writers on both SQLite and PostgreSQL before reading proposal/nodes.
    proposal_lock = db.execute(
        update(RoadmapProposal)
        .where(
            RoadmapProposal.user_id == user.id,
            RoadmapProposal.course_id == course_id,
            RoadmapProposal.proposal_id == proposal_id,
        )
        .values(applied_indices=RoadmapProposal.applied_indices)
    )
    if proposal_lock.rowcount == 0:
        raise HTTPException(404, "Proposal not found")
    row = db.execute(
        select(RoadmapProposal).where(
            RoadmapProposal.user_id == user.id,
            RoadmapProposal.course_id == course_id,
            RoadmapProposal.proposal_id == proposal_id,
        ).with_for_update()
    ).scalar_one_or_none()
    now = clock()
    if row is None or row.expires_at + _REPLAY_GRACE <= arrived_at:
        raise HTTPException(404, "Proposal not found")
    cached = json.loads(row.proposal)
    if row.expires_at <= now:
        # Past expiry only an exact replay answers, before the roadmap lock and before any
        # proposal-specific error; every other request finds the proposal gone.
        records = cached.get(_IDEMPOTENCY_RECORDS_KEY)
        recorded = records.get(idempotency_key) if isinstance(records, dict) else None
        requested = (
            list(range(len(cached["changes"])))
            if accepted_change_indices is None
            else list(dict.fromkeys(accepted_change_indices))
        )
        if isinstance(recorded, dict) and recorded.get("indices") == requested:
            return dict(recorded["result"])
        raise HTTPException(404, "Proposal not found")
    roadmap_id = row.roadmap_id
    db.execute(
        update(Roadmap)
        .where(Roadmap.id == roadmap_id, Roadmap.course_id == course_id, Roadmap.user_id == user.id)
        .values(title=Roadmap.title)
    )

    roadmap = db.get(Roadmap, roadmap_id)
    if roadmap is None or roadmap.course_id != course_id or roadmap.user_id != user.id:
        raise HTTPException(404, "Roadmap not found")

    changes = cached["changes"]
    total = len(changes)
    if accepted_change_indices is None:
        indices = list(range(total))
    else:
        for idx in accepted_change_indices:
            if idx < 0 or idx >= total:
                raise HTTPException(422, f"invalid_change_index:{idx}")
        indices = list(dict.fromkeys(accepted_change_indices))

    idempotency_records = cached.get(_IDEMPOTENCY_RECORDS_KEY)
    if not isinstance(idempotency_records, dict):
        idempotency_records = {}
    if idempotency_key is not None and idempotency_key in idempotency_records:
        recorded = idempotency_records[idempotency_key]
        if recorded.get("indices") != indices:
            raise HTTPException(409, "idempotency_key_mismatch")
        return dict(recorded["result"])
    if idempotency_key is not None and not indices:
        # Storing a keyed empty accept would grow the replay store; not storing it would
        # leave the key unbound. There is nothing to recover, so it is refused instead.
        raise HTTPException(422, "idempotency_key_requires_changes")

    applied_indices = set(json.loads(row.applied_indices or "[]"))
    if any(idx in applied_indices for idx in indices):
        raise HTTPException(409, "proposal_index_already_applied")

    if indices:
        # Take the learner's planner lock before reading or writing any node, in the order
        # syllabus preview/apply take it (user, then nodes), so the two cannot deadlock on
        # one node. Task progress and the snapshot below are read after it.
        db.execute(select(User).where(User.id == user.id).with_for_update()).scalar_one()
    nodes_list = list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap.id)
            .execution_options(include_archived=True)
        )
    )
    if _snapshot_hash(nodes_list) != row.snapshot_hash:
        raise HTTPException(409, "proposal_stale")
    if not indices:
        db.rollback()
        return {
            "proposal_id": proposal_id,
            "roadmap_id": roadmap.id,
            "applied_count": 0,
            "updated_node_ids": [],
        }
    nodes = {n.id: n for n in nodes_list if n.archived_at is None}
    applied_count = 0
    updated_node_ids: list[str] = []
    tasks_changed = False
    invalidated_task_ids: list[str] = []
    # Task progress is read after the per-user writer lock taken above. Concurrent
    # progress updates are then visible to the duration guards below.
    tasks_by_node = {
        t.roadmap_node_id: t
        for t in db.scalars(
            select(Task)
            .where(
                Task.assignee_id == user.id,
                Task.roadmap_node_id.in_(list(nodes)),
            )
            .order_by(*NODE_TASK_ORDER)
        )
        if t.roadmap_node_id
    }
    for idx in indices:
        change = changes[idx]
        node = nodes.get(change["node_id"])
        if node is None:
            raise HTTPException(409, "proposal_stale")
        if change["action"] == "skip_known":
            if node.type != "topic":
                raise HTTPException(422, "only_topic_can_be_marked_known")
            updated_node_ids.extend(set_known(db, node, True))
            applied_count += 1
        elif change["action"] == "adjust_minutes":
            try:
                minutes_val = max(15, int(change["to_value"]))
            except (TypeError, ValueError):
                raise HTTPException(422, "invalid_duration") from None
            task = tasks_by_node.get(node.id)
            if task is not None:
                if minutes_val < task.completed_minutes:
                    raise HTTPException(422, "duration_below_completed_minutes")
                task.duration_minutes = minutes_val
                tasks_changed = True
                invalidated_task_ids.append(task.id)
            node.duration_minutes = minutes_val
            updated_node_ids.append(node.id)
            applied_count += 1
        elif change["action"] == "add_foundation":
            if isinstance(change["to_value"], dict):
                prep_title = str(
                    change["to_value"].get("title") or f"Foundation Review: {node.title}"
                )[:200]
                try:
                    prep_minutes = max(15, int(change["to_value"].get("duration_minutes", 35)))
                except (TypeError, ValueError):
                    prep_minutes = 35
            else:
                prep_title = f"Foundation Review: {node.title}"[:200]
                prep_minutes = 35
            prep_node = RoadmapNode(
                roadmap_id=roadmap.id,
                type="topic",
                title=prep_title,
                week=node.week,
                duration_minutes=prep_minutes,
            )
            if hasattr(prep_node, "origin"):
                prep_node.origin = "user_custom"
            db.add(prep_node)
            db.flush()
            updated_node_ids.append(prep_node.id)
            applied_count += 1
        elif change["action"] == "split_week":
            if isinstance(change["to_value"], dict):
                try:
                    part_minutes = max(20, int(change["to_value"].get("part_minutes", 45)))
                except (TypeError, ValueError):
                    part_minutes = 45
                try:
                    next_week = int(
                        change["to_value"].get("next_week", (node.week or 1) + 1)
                    )
                except (TypeError, ValueError):
                    next_week = (node.week or 1) + 1
            else:
                part_minutes = max(20, (node.duration_minutes or 60) // 2)
                next_week = (node.week or 1) + 1
            task = tasks_by_node.get(node.id)
            if task is not None:
                if part_minutes < task.completed_minutes:
                    raise HTTPException(422, "duration_below_completed_minutes")
                task.duration_minutes = part_minutes
                tasks_changed = True
                invalidated_task_ids.append(task.id)
            node.duration_minutes = part_minutes
            part2 = RoadmapNode(
                roadmap_id=roadmap.id,
                type="topic",
                title=f"{node.title} (Part 2)"[:200],
                week=next_week,
                duration_minutes=part_minutes,
            )
            if hasattr(part2, "origin"):
                part2.origin = "user_custom"
            db.add(part2)
            db.flush()
            updated_node_ids.extend([node.id, part2.id])
            applied_count += 1
        elif change["action"] == "reorder_within_week":
            if node.type != "topic":
                raise HTTPException(422, "only_topic_can_be_reordered")
            value = change["to_value"]
            position = value if isinstance(value, int) and not isinstance(value, bool) else (
                value.get("position", value.get("order")) if isinstance(value, dict) else None
            )
            if not isinstance(position, int) or isinstance(position, bool) or position < 1:
                raise HTTPException(422, "invalid_position")
            siblings = sorted(
                (
                    sibling
                    for sibling in nodes.values()
                    if sibling.type == "topic" and sibling.week == node.week
                ),
                key=lambda sibling: (
                    sibling.position is None,
                    sibling.position if sibling.position is not None else 0,
                    sibling.id,
                ),
            )
            siblings.remove(node)
            target_index = min(position - 1, len(siblings))
            siblings.insert(target_index, node)
            for index, sibling in enumerate(siblings, start=1):
                sibling.position = index
            updated_node_ids.append(node.id)
            applied_count += 1

    if tasks_changed:
        for task_id in set(invalidated_task_ids):
            invalidate_future(db, user.id, now, task_id=task_id)
    result = {
        "proposal_id": proposal_id,
        "roadmap_id": roadmap.id,
        "applied_count": applied_count,
        "updated_node_ids": list(dict.fromkeys(updated_node_ids)),
    }
    applied_indices.update(indices)
    sorted_applied = sorted(applied_indices)
    row.applied_indices = json.dumps(sorted_applied)
    cached["applied_indices"] = sorted_applied
    existing_node_ids = cached.get("applied_node_ids")
    merged_node_ids = list(
        dict.fromkeys(
            [
                *(existing_node_ids if isinstance(existing_node_ids, list) else []),
                *result["updated_node_ids"],
            ]
        )
    )
    cached["applied_node_ids"] = merged_node_ids
    if idempotency_key is not None and indices:
        idempotency_records[idempotency_key] = {
            "indices": indices,
            "result": result,
        }
        cached[_IDEMPOTENCY_RECORDS_KEY] = idempotency_records
    row.proposal = json.dumps(cached)
    row.snapshot_hash = _snapshot_hash(
        list(
            db.scalars(
                select(RoadmapNode)
                .where(RoadmapNode.roadmap_id == roadmap.id)
                .execution_options(include_archived=True)
            )
        )
    )

    db.commit()
    return result


def propose_roadmap_change_tool(
    db: Session,
    user: User,
    course_id: str,
    message: str,
    llm: LLMClient | None = None,
    now: datetime | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> dict[str, Any] | None:
    """Assistant tool for Mina/chat: proposes roadmap edits without auto-committing.

    With ``now_fn`` the proposal quota reads the clock after its lock, like the
    direct route; a fixed ``now`` remains for tests.
    """
    try:
        avail = _weekly_availability_hours(db, user.id) or 6.0
        return propose_course_roadmap(
            db,
            user,
            course_id,
            weekly_hours=avail,
            target_goal=message[:300],
            current_level="intermediate",
            llm=llm,
            now=None if now_fn is not None else now,
            now_fn=now_fn,
        )
    except HTTPException as exc:
        if exc.status_code == 429:
            retry_after = int((exc.headers or {}).get("Retry-After", 60))
            return {
                "rate_limited": True,
                "retry_after": retry_after,
                "detail": str(exc.detail),
            }
        return None
