"""Persistence and transaction boundaries for personalized roadmap proposals (#331)."""
from __future__ import annotations

import threading
import time
from collections import OrderedDict, defaultdict
from dataclasses import asdict
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.llm import LLMClient
from app.planner.fsrs import compute_node_mastery
from app.roadmap.personalize import (
    PersonalizeInput,
    RoadmapProposal,
    StageSnapshot,
    propose_personalization,
)

from .catalog_models import ExerciseAttempt
from .models import (
    Availability,
    Course,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    Task,
    User,
)

_PROPOSAL_TTL_SECONDS = 24 * 3600
_PROPOSAL_MAX_ENTRIES = 512
_PROPOSALS: OrderedDict[tuple[str, str, str], tuple[float, str, RoadmapProposal]] = OrderedDict()
_PROPOSALS_LOCK = threading.Lock()


def _store_proposal(
    user_id: str, course_id: str, roadmap_id: str, proposal: RoadmapProposal
) -> None:
    key = (user_id, course_id, proposal.proposal_id)
    now_mono = time.monotonic()
    with _PROPOSALS_LOCK:
        expired = [
            k
            for k, (created_at, _, _) in _PROPOSALS.items()
            if now_mono - created_at > _PROPOSAL_TTL_SECONDS
        ]
        for k in expired:
            del _PROPOSALS[k]
        _PROPOSALS[key] = (now_mono, roadmap_id, proposal)
        _PROPOSALS.move_to_end(key)
        while len(_PROPOSALS) > _PROPOSAL_MAX_ENTRIES:
            _PROPOSALS.popitem(last=False)


def _get_proposal(
    user_id: str, course_id: str, proposal_id: str
) -> tuple[str, RoadmapProposal] | None:
    key = (user_id, course_id, proposal_id)
    now_mono = time.monotonic()
    with _PROPOSALS_LOCK:
        entry = _PROPOSALS.get(key)
        if entry is None:
            return None
        created_at, roadmap_id, proposal = entry
        if now_mono - created_at > _PROPOSAL_TTL_SECONDS:
            del _PROPOSALS[key]
            return None
        return roadmap_id, proposal


def _weekly_availability_hours(db: Session, user_id: str) -> float | None:
    windows = list(
        db.scalars(select(Availability).where(Availability.user_id == user_id)).all()
    )
    if not windows:
        return None
    total_minutes = sum(
        max(0.0, (w.ends_at - w.starts_at).total_seconds() / 60.0) for w in windows
    )
    if total_minutes <= 0:
        return None
    return round(total_minutes / 60.0, 2)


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
) -> dict[str, Any]:
    """Generate and cache a non-destructive roadmap personalization proposal."""
    course, roadmap, nodes = _owned_course_and_roadmap(db, user.id, course_id)
    node_ids = [n.id for n in nodes]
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
            .order_by(ExerciseAttempt.created_at.asc())
        ):
            if attempt.node_id:
                attempts_by_node[attempt.node_id].append(attempt)

    stages: list[StageSnapshot] = []
    for node in nodes:
        node_cards = cards_by_node.get(node.id, [])
        mastery = compute_node_mastery(node_cards) if node_cards else None
        node_attempts = attempts_by_node.get(node.id, [])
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
    _store_proposal(user.id, course_id, roadmap.id, proposal)
    return {
        "proposal_id": proposal.proposal_id,
        "provider": proposal.provider,
        "fallback_reason": proposal.fallback_reason,
        "summary": proposal.summary,
        "changes": [asdict(c) for c in proposal.changes],
    }


def accept_course_roadmap(
    db: Session,
    user: User,
    course_id: str,
    *,
    proposal_id: str,
    accepted_change_indices: list[int] | None = None,
) -> dict[str, Any]:
    """Apply accepted proposal changes in one transaction without deleting syllabus nodes."""
    course = db.get(Course, course_id)
    if course is None or course.owner_id != user.id:
        raise HTTPException(404, "Course not found")

    stored = _get_proposal(user.id, course_id, proposal_id)
    if stored is None:
        raise HTTPException(404, "Proposal not found")
    roadmap_id, proposal = stored

    roadmap = db.get(Roadmap, roadmap_id)
    if roadmap is None or roadmap.course_id != course_id or roadmap.user_id != user.id:
        raise HTTPException(404, "Roadmap not found")

    total = len(proposal.changes)
    if accepted_change_indices is None:
        indices = list(range(total))
    else:
        for idx in accepted_change_indices:
            if idx < 0 or idx >= total:
                raise HTTPException(422, f"invalid_change_index:{idx}")
        indices = list(dict.fromkeys(accepted_change_indices))

    nodes = {
        n.id: n
        for n in db.scalars(
            select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap.id)
        )
    }
    tasks_by_node = {
        t.roadmap_node_id: t
        for t in db.scalars(
            select(Task).where(
                Task.assignee_id == user.id,
                Task.roadmap_node_id.in_(list(nodes)),
                Task.status == "pending",
            )
        )
        if t.roadmap_node_id
    }

    applied_count = 0
    updated_node_ids: list[str] = []
    for idx in indices:
        change = proposal.changes[idx]
        node = nodes.get(change.node_id)
        if node is None:
            continue
        if change.action == "skip_known":
            node.known = "learner"
            updated_node_ids.append(node.id)
            applied_count += 1
        elif change.action == "adjust_minutes":
            try:
                minutes_val = max(15, int(change.to_value))
            except (TypeError, ValueError):
                continue
            node.duration_minutes = minutes_val
            task = tasks_by_node.get(node.id)
            if task is not None:
                task.duration_minutes = minutes_val
                task.completed_minutes = min(task.completed_minutes, minutes_val)
            updated_node_ids.append(node.id)
            applied_count += 1
        elif change.action == "add_foundation":
            if isinstance(change.to_value, dict):
                prep_title = str(
                    change.to_value.get("title") or f"Foundation Review: {node.title}"
                )[:200]
                try:
                    prep_minutes = max(15, int(change.to_value.get("duration_minutes", 35)))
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
        elif change.action == "split_week":
            if isinstance(change.to_value, dict):
                try:
                    part_minutes = max(20, int(change.to_value.get("part_minutes", 45)))
                except (TypeError, ValueError):
                    part_minutes = 45
                try:
                    next_week = int(
                        change.to_value.get("next_week", (node.week or 1) + 1)
                    )
                except (TypeError, ValueError):
                    next_week = (node.week or 1) + 1
            else:
                part_minutes = max(20, (node.duration_minutes or 60) // 2)
                next_week = (node.week or 1) + 1
            node.duration_minutes = part_minutes
            task = tasks_by_node.get(node.id)
            if task is not None:
                task.duration_minutes = part_minutes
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
        elif change.action == "reorder_within_week":
            if isinstance(change.to_value, int):
                node.week = max(1, change.to_value)
            elif isinstance(change.to_value, dict) and isinstance(
                change.to_value.get("week"), int
            ):
                node.week = max(1, change.to_value["week"])
            updated_node_ids.append(node.id)
            applied_count += 1

    db.commit()
    return {
        "proposal_id": proposal_id,
        "roadmap_id": roadmap.id,
        "applied_count": applied_count,
        "updated_node_ids": list(dict.fromkeys(updated_node_ids)),
    }


def propose_roadmap_change_tool(
    db: Session,
    user: User,
    course_id: str,
    message: str,
    llm: LLMClient | None = None,
) -> dict[str, Any] | None:
    """Assistant tool for Mina/chat: proposes roadmap edits without auto-committing."""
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
        )
    except HTTPException:
        return None
