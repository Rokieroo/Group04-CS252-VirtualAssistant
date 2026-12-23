"""FSRS Spaced Repetition review endpoints (UC-11, issue #162)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.planner.fsrs import schedule_card_review

from .catalog_models import Exercise, Item, NodeExercise
from .dependencies import DB, CurrentUser
from .models import Course, ReviewCard, ReviewLog, Roadmap, RoadmapNode, Source
from .schemas import ReviewCardOut, ReviewResultOut, ReviewSubmitIn

router = APIRouter(tags=["FSRS Spaced Repetition Reviews"])


def visible_due_cards(query, user_id: str, now):
    """Restrict ``query`` to the due cards a learner is shown: no schedule-only
    formative cards and no items backed by an unverified or rejected exercise.
    The weekly summary uses the same rule so it never lists a card the queue hides."""
    return (
        query.select_from(ReviewCard)
        .join(Item, Item.id == ReviewCard.item_id)
        .outerjoin(
            Exercise,
            (Exercise.id == Item.exercise_id) & (Exercise.verification_status == "verified"),
        )
        .outerjoin(Source, Source.id == Item.source_id)
        .outerjoin(Course, Course.id == Source.course_id)
        .where(
            ReviewCard.user_id == user_id,
            ReviewCard.due_at <= now,
            Item.status != "formative",
            ~Item.id.startswith("formative:"),
            (Item.exercise_id.is_(None)) | (Exercise.id.is_not(None)),
            # Match _can_review: catalog exercises have no owner; legacy items
            # (exercise_id IS NULL) must belong to one of this learner's courses.
            (
                (Item.exercise_id.is_not(None))
                & ((Exercise.owner_id.is_(None)) | (Exercise.owner_id == user_id))
            )
            | (Item.exercise_id.is_(None) & (Course.owner_id == user_id)),
        )
    )


def _can_review(db: DB, item: Item, user_id: str) -> bool:
    """A card may come from the shared catalog or from the learner's own course only."""
    if item.exercise_id is not None:
        exercise = db.get(Exercise, item.exercise_id)
        # A removed quote is out of the queue too; catalog exercises have no owner.
        return exercise.verification_status == "verified" and exercise.owner_id in (None, user_id)
    return (
        db.scalar(
            select(Course.id)
            .join(Source, Source.course_id == Course.id)
            .where(Source.id == item.source_id, Course.owner_id == user_id)
        )
        is not None
    )


def _resolve_user_node_id(
    db: DB,
    user_id: str,
    requested_node_id: str | None,
    card: ReviewCard | None,
    item: Item,
) -> str | None:
    """The node this review counts toward; only ever one of ``user_id``'s own roadmaps."""
    owned = (
        select(RoadmapNode.id)
        .join(Roadmap, Roadmap.id == RoadmapNode.roadmap_id)
        .where(Roadmap.user_id == user_id)
    )
    if requested_node_id:
        node_id = db.scalar(owned.where(RoadmapNode.id == requested_node_id))
        if not node_id:
            raise HTTPException(status_code=404, detail="Roadmap node not found")
        return node_id

    # Otherwise infer it, most specific first: the card's node, the exercise's, the concept's.
    candidates = []
    if card and card.node_id:
        candidates.append(RoadmapNode.id == card.node_id)
    if item.exercise_id:
        candidates.append(
            RoadmapNode.id.in_(
                select(NodeExercise.node_id).where(NodeExercise.exercise_id == item.exercise_id)
            )
        )
    if item.concept_id:
        candidates.append(RoadmapNode.concept_id == item.concept_id)
    for condition in candidates:
        if node_id := db.scalar(owned.where(condition).limit(1)):
            return node_id
    return None


@router.get("/reviews/due", response_model=list[ReviewCardOut])
def get_due_reviews(
    db: DB,
    user: CurrentUser,
    request: Request,
    limit: int = Query(50, ge=1, le=100),
):
    """Retrieve review cards due for the current user (issue #162, UC-11)."""
    now = request.app.state.now()
    # Keep schedule-only formative cards and items backed by unverified/rejected
    # exercises out of the learner-facing queue BEFORE applying LIMIT, while preserving
    # them in review_cards for internal FSRS scheduling and keeping legacy #115 uncited
    # items (non-formative, exercise_id IS NULL) blanked rather than exposing raw text.
    rows = list(
        db.execute(
            visible_due_cards(select(ReviewCard, Item, Exercise), user.id, now)
            .order_by(ReviewCard.due_at, ReviewCard.item_id)
            .limit(limit)
        ).all()
    )
    if not rows:
        return []

    results: list[ReviewCardOut] = []
    for c, raw_item, exercise in rows:
        # No verified quoted exercise behind it: keep legacy schedule, never show its text.
        item = raw_item if exercise else None
        choices_raw = item.choices if item else None
        choices: list[str] | None = None
        if choices_raw:
            try:
                parsed = json.loads(choices_raw)
                if isinstance(parsed, list):
                    choices = [str(x) for x in parsed]
            except (json.JSONDecodeError, TypeError, ValueError):
                choices = None

        results.append(
            ReviewCardOut(
                item_id=c.item_id,
                user_id=c.user_id,
                node_id=c.node_id,
                due_at=c.due_at,
                stability=c.stability,
                difficulty=c.difficulty,
                state=c.state,
                step=c.step,
                last_review=c.last_review,
                prompt=item.prompt if item else "",
                choices=choices,
                type=item.type if item else "mcq",
                source_id=item.source_id if item else None,
                origin=exercise.origin if item else None,
                location=exercise.location if item else None,
            )
        )
    return results


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _replay_or_conflict(
    db: DB,
    existing: ReviewLog,
    user_id: str,
    item_id: str,
    data: ReviewSubmitIn,
) -> ReviewResultOut:
    existing_reviewed_at = _as_utc(existing.reviewed_at)
    if (
        existing.item_id != item_id
        or existing.rating != data.rating
        or (data.reviewed_at is not None and existing_reviewed_at != data.reviewed_at)
        or (data.node_id is not None and existing.node_id != data.node_id)
    ):
        raise HTTPException(
            409, "Idempotency-Key already used for a different review"
        ) from None
    if existing.result_json:
        return ReviewResultOut.model_validate_json(existing.result_json)
    card = db.get(ReviewCard, (user_id, item_id))
    return ReviewResultOut(
        item_id=existing.item_id,
        user_id=existing.user_id,
        node_id=existing.node_id,
        rating=existing.rating,
        due_at=(
            _as_utc(card.due_at)
            if card is not None
            else existing_reviewed_at + timedelta(days=existing.scheduled_days)
        ),
        stability=existing.stability,
        difficulty=existing.difficulty,
        state=card.state if card is not None else 1,
        step=card.step if card is not None else 0,
        last_review=existing_reviewed_at,
        elapsed_days=existing.elapsed_days,
        scheduled_days=existing.scheduled_days,
        retrievability=1.0,
    )


@router.post("/reviews/{item_id}", response_model=ReviewResultOut)
def submit_review(
    item_id: str,
    data: ReviewSubmitIn,
    db: DB,
    user: CurrentUser,
    request: Request,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)
    ] = None,
):
    """Submit a rating (1-4) for an item review card (issue #162, UC-11, #431)."""
    clean_key: str | None = None
    if idempotency_key is not None:
        clean_key = idempotency_key.strip()
        if not clean_key:
            raise HTTPException(422, "Idempotency-Key must not be blank")
        existing = db.scalar(
            select(ReviewLog).where(
                ReviewLog.user_id == user.id,
                ReviewLog.idempotency_key == clean_key,
            )
        )
        if existing is not None:
            return _replay_or_conflict(db, existing, user.id, item_id, data)

    item = db.get(Item, item_id)
    if item is None or not _can_review(db, item, user.id):
        raise HTTPException(status_code=404, detail="Item not found")

    now = request.app.state.now()
    if data.reviewed_at is not None:
        if data.reviewed_at < now - timedelta(days=7) or data.reviewed_at > now:
            raise HTTPException(
                422,
                "reviewed_at must be within the last 7 days and not in the future",
            )
        reviewed_at = data.reviewed_at
    else:
        reviewed_at = now

    card = db.scalar(
        select(ReviewCard)
        .where(ReviewCard.user_id == user.id, ReviewCard.item_id == item_id)
        .with_for_update()
    )
    if (
        card is not None
        and card.last_review is not None
        and reviewed_at < _as_utc(card.last_review)
    ):
        raise HTTPException(
            409,
            "reviewed_at cannot be earlier than the card's last review",
        )
    node_id = _resolve_user_node_id(db, user.id, data.node_id, card, item)

    if card is None:
        result = schedule_card_review(
            rating=data.rating,
            reviewed_at=reviewed_at,
        )
        card = ReviewCard(
            user_id=user.id,
            item_id=item_id,
            node_id=node_id,
            due_at=result.due_at,
            stability=result.stability,
            difficulty=result.difficulty,
            state=result.state,
            step=result.step,
            last_review=result.last_review,
        )
        db.add(card)
    else:
        result = schedule_card_review(
            rating=data.rating,
            reviewed_at=reviewed_at,
            current_state=card.state,
            current_step=card.step,
            stability=card.stability,
            difficulty=card.difficulty,
            due_at=card.due_at,
            last_review=card.last_review,
        )
        card.due_at = result.due_at
        card.stability = result.stability
        card.difficulty = result.difficulty
        card.state = result.state
        card.step = result.step
        card.last_review = result.last_review
        card.node_id = node_id

    response_out = ReviewResultOut(
        item_id=item_id,
        user_id=user.id,
        node_id=node_id,
        rating=data.rating,
        due_at=result.due_at,
        stability=result.stability,
        difficulty=result.difficulty,
        state=result.state,
        step=result.step,
        last_review=result.last_review,
        elapsed_days=result.elapsed_days,
        scheduled_days=result.scheduled_days,
        retrievability=result.retrievability,
    )
    review_log = ReviewLog(
        id=str(uuid4()),
        user_id=user.id,
        item_id=item_id,
        node_id=node_id,
        rating=data.rating,
        reviewed_at=reviewed_at,
        elapsed_days=result.elapsed_days,
        scheduled_days=result.scheduled_days,
        stability=result.stability,
        difficulty=result.difficulty,
        idempotency_key=clean_key,
        result_json=response_out.model_dump_json() if clean_key is not None else None,
    )
    db.add(review_log)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if clean_key is not None:
            existing = db.scalar(
                select(ReviewLog).where(
                    ReviewLog.user_id == user.id,
                    ReviewLog.idempotency_key == clean_key,
                )
            )
            if existing is not None:
                return _replay_or_conflict(db, existing, user.id, item_id, data)
        if db.get(ReviewCard, (user.id, item_id)) is not None:
            raise HTTPException(
                409, "Review already submitted concurrently; retry"
            ) from None
        raise

    return response_out
