"""Exercise pointers on nodes, and the learner's self-assessment of them (#227).

A node shows the pointers of its subjects (a milestone: also of the topics it
covers, like its checkpoint), unless the link was dead twice in a row. Having done
the exercises, the learner rates their own confidence 1-4; that review is scheduled
like any FSRS card and counts toward the node's mastery. Nothing here reads a
pointer's page.
"""

from collections import defaultdict

from sqlalchemy import delete, func, select, update

from app.catalog.pointers import Pointer
from app.catalog.sources import load_sources
from app.catalog.taxonomy import ensure_taxonomy
from app.materials import REVIEW
from app.planner.fsrs import schedule_card_review

from .catalog_models import (
    ExercisePointer,
    ExercisePointerSubject,
    NodeSubject,
    PointerReview,
)
from .exercise_repository import pool_nodes
from .maintenance import DEAD_AFTER
from .models import RoadmapNode

FIELDS = ("provider", "title", "url", "section", "exercises", "license", "no_ai_ingest")


# --- catalog (admin) ---------------------------------------------------------------


def save_pointer(db, pointer: Pointer, *, by: str | None = None) -> ExercisePointer:
    """Insert or update by the pointer's stable id; its subjects are replaced."""
    ensure_taxonomy(db)
    row = db.get(ExercisePointer, pointer.id)
    if row is None:
        row = ExercisePointer(id=pointer.id, created_by=by, failed_checks=0)
        db.add(row)
    for field in FIELDS:
        setattr(row, field, getattr(pointer, field))
    row.retired_at = None  # saving a retired pointer again brings it back
    db.execute(delete(ExercisePointerSubject).where(ExercisePointerSubject.pointer_id == row.id))
    db.add_all(ExercisePointerSubject(pointer_id=row.id, subject_id=s) for s in pointer.subjects)
    db.flush()
    return row


def retire_pointer(db, pointer_id: str, now) -> None:
    """Take a pointer out of the catalog. The row stays, so learners keep their reviews
    of it and the mastery those reviews give; account deletion removes those apart."""
    row = db.get(ExercisePointer, pointer_id)
    if row is None or row.retired_at is not None:
        raise LookupError("pointer_not_found")
    row.retired_at = now
    db.flush()


def _admin_row(row: ExercisePointer, subjects: list[str]) -> dict:
    return {
        **_shown(row),
        "subjects": subjects,
        "http_status": row.http_status,
        "last_checked_at": row.last_checked_at,
        "alive": row.failed_checks < DEAD_AFTER,
    }


def all_pointers(db) -> list[dict]:
    """Every pointer in the catalog with its subjects and last link check, for the admin page."""
    subjects = defaultdict(list)
    for link in db.scalars(select(ExercisePointerSubject).order_by(ExercisePointerSubject.subject_id)):
        subjects[link.pointer_id].append(link.subject_id)
    rows = db.scalars(
        select(ExercisePointer)
        .where(ExercisePointer.retired_at.is_(None))
        .order_by(ExercisePointer.title, ExercisePointer.section)
    )
    return [_admin_row(row, subjects[row.id]) for row in rows]


def admin_pointer(db, row: ExercisePointer) -> dict:
    """One pointer as the admin page lists it, without reading the whole catalog."""
    subjects = list(
        db.scalars(
            select(ExercisePointerSubject.subject_id)
            .where(ExercisePointerSubject.pointer_id == row.id)
            .order_by(ExercisePointerSubject.subject_id)
        )
    )
    return _admin_row(row, subjects)


# --- nodes (learner) ---------------------------------------------------------------


def pointers_for_node(db, node, user_id: str) -> list[dict]:
    """Live pointers whose subjects the node (or a topic its milestone covers) is
    tagged with, each with the learner's latest self-assessment."""
    tagged = select(NodeSubject.subject_id).where(
        NodeSubject.node_id.in_(pool_nodes(db, node)), NodeSubject.confidence >= REVIEW
    )
    rows = db.scalars(
        select(ExercisePointer)
        .where(
            ExercisePointer.id.in_(
                select(ExercisePointerSubject.pointer_id).where(
                    ExercisePointerSubject.subject_id.in_(tagged)
                )
            ),
            ExercisePointer.failed_checks < DEAD_AFTER,
            ExercisePointer.retired_at.is_(None),
        )
        .order_by(ExercisePointer.title, ExercisePointer.section)
    ).all()
    latest = latest_reviews(db, user_id, [row.id for row in rows])
    return [{**_shown(row), "review": _review(latest.get(row.id))} for row in rows]


def review_pointer(db, node, pointer_id: str, user_id: str, rating: int, now) -> dict:
    """Log the learner's own 1-4 rating after doing the exercises and schedule the
    next review from their previous one. LookupError when the node does not show it."""
    shown = next((p for p in pointers_for_node(db, node, user_id) if p["id"] == pointer_id), None)
    if shown is None:
        raise LookupError("pointer_not_found")
    # Serialize with concurrent recommendation refreshes reading node mastery (#390).
    db.execute(
        update(RoadmapNode).where(RoadmapNode.id == node.id).values(status=RoadmapNode.status)
    )
    last = latest_reviews(db, user_id, [pointer_id]).get(pointer_id)
    previous = {} if last is None else {
        "current_state": last.state,
        "current_step": last.step,
        "stability": last.stability,
        "difficulty": last.difficulty,
        "due_at": last.due_at,
        "last_review": last.reviewed_at,
    }
    card = schedule_card_review(rating=rating, reviewed_at=now, **previous)
    review = PointerReview(
        user_id=user_id,
        pointer_id=pointer_id,
        number=1 if last is None else last.number + 1,
        node_id=node.id,
        rating=rating,
        reviewed_at=now,
        due_at=card.due_at,
        stability=card.stability,
        difficulty=card.difficulty,
        state=card.state,
        step=card.step,
    )
    db.add(review)
    db.flush()
    return {**shown, "review": _review(review)}


def latest_reviews(db, user_id: str, pointer_ids) -> dict[str, PointerReview]:
    """pointer id -> the learner's newest review of it: their FSRS card for it."""
    newest = _newest(db, user_id, PointerReview.pointer_id.in_(pointer_ids), PointerReview.pointer_id)
    return {review.pointer_id: review for review in newest}


def mastery_cards(db, user_id: str, node_ids) -> list[PointerReview]:
    """Each node's newest review of each pointer: reviewing a pointer again on a
    milestone keeps the evidence it left on the topic it was first done on."""
    return _newest(
        db, user_id, PointerReview.node_id.in_(node_ids), PointerReview.pointer_id, PointerReview.node_id
    )


def _newest(db, user_id: str, condition, *keys) -> list[PointerReview]:
    """The highest-numbered review per ``keys`` among the learner's reviews that match."""
    newest = (
        select(PointerReview.pointer_id, func.max(PointerReview.number).label("number"))
        .where(PointerReview.user_id == user_id, condition)
        .group_by(*keys)
        .subquery()
    )
    # (user, pointer, number) is unique, so the join finds exactly one row per group.
    return list(
        db.scalars(
            select(PointerReview)
            .join(
                newest,
                (PointerReview.pointer_id == newest.c.pointer_id)
                & (PointerReview.number == newest.c.number),
            )
            .where(PointerReview.user_id == user_id)
        )
    )


def _shown(row: ExercisePointer) -> dict:
    license_rule = load_sources().licenses.get(row.license, {})
    provider = load_sources().providers.get(row.provider)
    return {
        "id": row.id,
        "provider": provider.name if provider else row.provider,
        "title": row.title,
        "url": row.url,
        "section": row.section,
        "exercises": row.exercises,
        "license": row.license,
        "license_name": license_rule.get("name", row.license),
        "license_url": license_rule.get("url"),
        "no_ai_ingest": row.no_ai_ingest,
    }


def _review(review: PointerReview | None) -> dict | None:
    if review is None:
        return None
    return {"rating": review.rating, "reviewed_at": review.reviewed_at, "due_at": review.due_at}
