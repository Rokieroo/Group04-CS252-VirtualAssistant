"""The pages of an uploaded file: storing them, and replacing them without losing work (#626).

What a learner does with a file hangs on its page rows (stage links, review schedules) and on
the exercises quoted from them (answers, removed quotes). A new version of the file therefore
updates the rows it continues (``app.catalog.requote``) and deletes only what it no longer
has. ``plan_upload`` says beforehand what that would cost, so the learner can be asked.
"""

import hashlib
import json
from collections import defaultdict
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
    same: bool = False  # every page has the words it had
    # (ID of the page a question was on, number of the new page that prints it)
    moves: list[tuple[str, int]] = field(default_factory=list)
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
    if len(kept) == len(stored) == len(texts) and all(
        row.page == number and page_key(row.text) == page_key(texts[number - 1])
        for number, row in kept.items()
    ):
        # Nothing is lost: a question that only a newer parser skips is still printed there.
        return UploadPlan(kept=kept, same=True)
    unprinted, moves = (
        _requoted(db, course, file_name, texts, kept) if kind == "material" else (None, [])
    )
    lost = _lost_work(db, course, file_name, {row.id for row in gone}, unprinted, moves)
    return UploadPlan(kept=kept, gone=gone, moves=moves, lost=lost)


def _requoted(db, course, file_name, texts, kept) -> tuple[list[Exercise], list[tuple[str, int]]]:
    """The file's stored exercises that its new pages no longer print, and where the
    others move to (``UploadPlan.moves``)."""
    stored = db.scalars(
        select(Exercise)
        .join(Source, Source.id == Exercise.source_id)
        .where(_of_file(course.id, file_name), Exercise.owner_id == course.owner_id)
        .order_by(Exercise.page, Exercise.quote_start, Exercise.id)  # as in store_private
        .execution_options(populate_existing=True)
    ).all()
    if not stored:
        return [], []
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
    matched = match_quotes(rows, items)
    moves = [
        (stored[old].source_id, items[new]["page"])
        for old, new in matched.same + matched.reread
        if stored[old].source_id != items[new]["source_id"]
        and stored[old].verification_status != REMOVED
    ]
    return [stored[index] for index in matched.gone], moves


def _lost_work(db, course, file_name, gone_pages: set[str], unprinted, moves) -> dict | None:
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
    # A pin, hide or note on the file is kept under the ID of one of its pages.
    marks = db.scalars(
        select(PersonalSource.source_key)
        .join(Source, Source.id == PersonalSource.source_key)
        .where(of_file, (PersonalSource.state != "none") | (PersonalSource.note != ""))
    )
    # A stage keeps the file while it has another page of it, or a question that moves to one.
    leaving = gone_pages - {page for page, _ in moves}
    staying = {node_id for page, node_id, _ in links if page not in leaving}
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
) -> tuple[bool, list[dict], list[str]]:
    """Store the new version as planned: (whether it differs, the exercises it prints, the
    IDs of pages that need a place on the roadmap)."""
    changed = bool(plan.gone) or len(plan.kept) < len(texts)
    unplaced = []
    for number, row in plan.kept.items():
        if row.page != number:
            changed = True
            row.page = _ASIDE + number
    for row in plan.gone:
        row.page += 2 * _ASIDE
    db.flush()
    for number, row in plan.kept.items():
        text, note = texts[number - 1], notes[number - 1] or None
        words = page_key(text)
        if words != page_key(row.text):
            changed = True
            row.created_at = now  # a stage check written from the old page is stale
            unplaced.append(row.id)
        elif not words:
            changed = True  # only a picture: another one would look the same from here
            if note != row.visual_notes:
                unplaced.append(row.id)
        row.page, row.text, row.visual_notes = number, text, note
        row.material_kind = material_kind or row.material_kind
    db.flush()
    added = {
        number: Source(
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
    }
    db.add_all(added.values())
    db.flush()
    unplaced += [row.id for row in added.values()]
    rows = plan.kept | added
    _follow_questions(db, course.id, file_name, {(old, rows[new].id) for old, new in plan.moves})
    gone_ids = [row.id for row in plan.gone]
    # Before the old pages go: a question that is printed on another page now takes its
    # answers there. The learner has agreed to lose what is no longer printed.
    exercises = (
        store_private(
            db, course.id, file_name, course.owner_id, leaving=gone_ids, drop_unprinted=not plan.same
        )
        if kind == "material"
        else []
    )
    for start in range(0, len(gone_ids), 500):
        chunk = gone_ids[start : start + 500]
        db.execute(delete(PersonalSource).where(PersonalSource.source_key.in_(chunk)))
        db.execute(delete(Source).where(Source.id.in_(chunk)))
    return changed, exercises, unplaced


def _follow_questions(db, course_id: str, file_name: str, moves: set[tuple[str, str]]) -> None:
    """A question that moves to another page takes its stages along, unless the learner
    took that page off them."""
    if not moves:
        return
    links = defaultdict(dict)  # page ID -> stage ID -> link
    for link in db.scalars(
        select(NodeMaterial)
        .join(Source, Source.id == NodeMaterial.source_id)
        .where(_of_file(course_id, file_name))
    ):
        links[link.source_id][link.node_id] = link
    attached = {
        page: [(link.node_id, link.confidence, link.method) for link in stages.values()
               if link.confidence >= REVIEW]
        for page, stages in links.items()
    }
    for old, new in sorted(moves):
        for node_id, confidence, method in attached.get(old, ()):
            there = links[new].get(node_id)
            if there is None:
                there = links[new][node_id] = NodeMaterial(node_id=node_id, source_id=new)
                db.add(there)
            elif there.method == "manual" or there.confidence >= confidence:
                continue
            there.confidence, there.method = confidence, method
    db.flush()
