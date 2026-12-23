"""The pages of an uploaded file: storing them, and replacing them without losing work (#626).

What a learner does with a file hangs on its page rows (stage links, review schedules) and on
the exercises quoted from them (answers, removed quotes). A new version of the file therefore
updates the rows it continues (``app.catalog.requote``) and deletes only what it no longer
has. ``plan_upload`` says beforehand what that would cost, so the learner can be asked.
"""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import delete, func, select

from app.catalog.exercises import extract_document, store_private
from app.catalog.requote import match_pages, match_quotes, once_per_page, page_key
from app.materials import REVIEW

from .catalog_models import Exercise, ExerciseAttempt, Item, NodeMaterial
from .exercise_repository import REMOVED
from .models import Course, PersonalSource, ReviewCard, RoadmapNode, Source

# Page numbers are unique per file and checked row by row, so pages that move or leave step
# out of the way first. No document has this many pages.
_ASIDE = 1_000_000


@dataclass(frozen=True)
class UploadPlan:
    """What a new version of a file does to the pages stored for it."""

    kept: dict[int, Source] = field(default_factory=dict)  # new page number -> its row
    gone: list[Source] = field(default_factory=list)
    # Work the learner would lose, as the API reports it (see _lost_work).
    lost: dict | None = None

    def notes(self, page_count: int) -> list[str]:
        """The vision notes kept from last time, which a re-upload revises; a failed chunk
        keeps them."""
        rows = [self.kept.get(number) for number in range(1, page_count + 1)]
        return [(row.visual_notes or "") if row else "" for row in rows]


def _of_file(course_id: str, file_name: str):
    return (Source.course_id == course_id) & (Source.file_name == file_name)


def plan_upload(
    db, course: Course, file_name: str, texts: Sequence[str], kind: str
) -> UploadPlan:
    """Compare the new pages with the stored ones; nothing is written."""
    stored = db.scalars(
        select(Source)
        .where(_of_file(course.id, file_name))
        .order_by(Source.page)
        # Reading the pictures may have taken minutes: never plan on rows loaded before it.
        .execution_options(populate_existing=True)
    ).all()
    if not stored:
        return UploadPlan()
    # A syllabus uploaded again as material (or the reverse) is another use of the file.
    matched = (
        match_pages([row.text for row in stored], texts) if stored[0].kind == kind else {}
    )
    kept = {new + 1: stored[old] for new, old in matched.items()}
    kept_ids = {row.id for row in kept.values()}
    gone = [row for row in stored if row.id not in kept_ids]
    unprinted = _unprinted(db, course, file_name, texts, kept) if kind == "material" else None
    lost = _lost_work(db, course, file_name, {row.id for row in gone}, unprinted)
    return UploadPlan(kept=kept, gone=gone, lost=lost)


def _unprinted(db, course, file_name, texts, kept) -> list[Exercise]:
    """The file's stored exercises that its new pages no longer print."""
    stored = db.scalars(
        select(Exercise)
        .join(Source, Source.id == Exercise.source_id)
        .where(_of_file(course.id, file_name), Exercise.owner_id == course.owner_id)
        .order_by(Source.page, Exercise.quote_start, Exercise.id)
        .execution_options(populate_existing=True)
    ).all()
    if not stored:
        return []
    hashes = [hashlib.sha256(text.encode()).hexdigest() for text in texts]
    # A new page has no row yet; its number stands for it.
    items = once_per_page(
        [
            {
                **item,
                "source_id": kept[item["page"]].id if item["page"] in kept else item["page"],
                "source_hash": hashes[item["page"] - 1],
            }
            for item in extract_document(list(texts))
        ]
    )
    rows = [
        {
            "source_id": row.source_id,
            "source_hash": row.source_hash,
            "quote_start": row.quote_start,
            "quote_hash": row.quote_hash,
            "location": row.location,
            "prompt": row.prompt,
            "choices": json.loads(row.choices or "[]"),
        }
        for row in stored
    ]
    return [stored[index] for index in match_quotes(rows, items).gone]


def _lost_work(db, course, file_name, gone_pages: set[str], unprinted) -> dict | None:
    """Count what hangs on the pages and exercises a new version drops; None when nothing.

    ``unprinted`` None: the file stops being material, so all its exercises go.
    """
    if not gone_pages and not unprinted:
        return None
    of_file, user_id = _of_file(course.id, file_name), course.owner_id
    if unprinted is None:
        unprinted = db.scalars(
            select(Exercise).join(Source, Source.id == Exercise.source_id).where(of_file)
        ).all()
    dropped = {row.id for row in unprinted}
    answers = db.execute(
        select(ExerciseAttempt.exercise_id, func.count())
        .join(Exercise, Exercise.id == ExerciseAttempt.exercise_id)
        .join(Source, Source.id == Exercise.source_id)
        .where(of_file, ExerciseAttempt.user_id == user_id)
        .group_by(ExerciseAttempt.exercise_id)
    )
    cards = db.execute(
        select(Item.exercise_id, Item.source_id)
        .join(ReviewCard, ReviewCard.item_id == Item.id)
        .join(Source, Source.id == Item.source_id)
        .where(of_file, ReviewCard.user_id == user_id)
    )
    links = db.execute(
        select(NodeMaterial.source_id, RoadmapNode.id, RoadmapNode.title)
        .join(RoadmapNode, RoadmapNode.id == NodeMaterial.node_id)
        .join(Source, Source.id == NodeMaterial.source_id)
        .where(of_file, NodeMaterial.method == "manual", NodeMaterial.confidence >= REVIEW)
    ).all()
    # A pin, hide or note on the file is kept under the ID of its first page on the stage.
    marks = db.scalars(
        select(PersonalSource.source_key)
        .join(Source, Source.id == PersonalSource.source_key)
        .where(of_file, (PersonalSource.state != "none") | (PersonalSource.note != ""))
    )
    # A stage that keeps another page of the file has not lost the file.
    staying = {node_id for page, node_id, _ in links if page not in gone_pages}
    lost = {
        "answers": sum(count for exercise_id, count in answers if exercise_id in dropped),
        "removed_quotes": sum(row.verification_status == REMOVED for row in unprinted),
        "review_cards": sum(
            (exercise_id in dropped) if exercise_id else (page in gone_pages)
            for exercise_id, page in cards
        ),
        "notes": sum(page in gone_pages for page in marks),
        "stages": sorted(
            {title for page, node_id, title in links if page in gone_pages and node_id not in staying}
        ),
    }
    return lost if any(lost.values()) else None


def save_upload(
    db,
    course: Course,
    file_name: str,
    texts: Sequence[str],
    notes: Sequence[str],
    plan: UploadPlan,
    *,
    kind: str,
    material_kind: str | None,
    now: datetime,
) -> tuple[bool, list[dict]]:
    """Store the new version as planned: (whether it differs, the exercises it prints)."""
    changed = bool(plan.gone) or len(plan.kept) < len(texts)
    for number, row in plan.kept.items():
        if row.page != number:
            changed = True
            row.page = _ASIDE + number
    for row in plan.gone:
        row.page += 2 * _ASIDE
    db.flush()
    for number, row in plan.kept.items():
        text = texts[number - 1]
        words = page_key(text)
        if words != page_key(row.text):
            changed = True
            row.created_at = now  # a stage check written from the old page is stale
        elif not words:
            changed = True  # only a picture: another one would look the same from here
        row.page, row.text = number, text
        row.visual_notes = notes[number - 1] or None
        row.material_kind = material_kind or row.material_kind
    db.flush()
    db.add_all(
        Source(
            course_id=course.id,
            file_name=file_name,
            page=number,
            text=text,
            visual_notes=note or None,
            kind=kind,
            material_kind=material_kind,
            created_at=now,
        )
        for number, (text, note) in enumerate(zip(texts, notes, strict=True), start=1)
        if number not in plan.kept
    )
    db.flush()
    gone_ids = [row.id for row in plan.gone]
    # Before the old pages go: a question that is printed on another page now takes its
    # answers there. The learner has agreed to lose what is no longer printed.
    exercises = (
        store_private(
            db, course.id, file_name, course.owner_id, leaving=gone_ids, drop_unprinted=True
        )
        if kind == "material"
        else []
    )
    for start in range(0, len(gone_ids), 500):
        chunk = gone_ids[start : start + 500]
        db.execute(delete(PersonalSource).where(PersonalSource.source_key.in_(chunk)))
        db.execute(delete(Source).where(Source.id.in_(chunk)))
    return changed, exercises
