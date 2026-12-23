"""An exercise is shown only with source evidence, permission and current verification."""

import hashlib
import json
from collections import defaultdict
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from app.catalog.exercises import (
    classify,
    collapse,
    exact,
    extract_numbered,
    file_documents,
    order_for,
    quote_hash,
    quoted_in,
)
from app.catalog.grading import gradable, grade
from app.catalog.sources import load_sources
from app.catalog.taxonomy import ensure_taxonomy, save_tags, tag_resource
from app.materials import REVIEW
from app.roadmap import decode_covers

from .catalog_models import (
    Exercise,
    ExerciseAttempt,
    ExerciseSubject,
    NodeExercise,
    NodeMaterial,
    NodeSubject,
    ResourceSubject,
)
from .catalog_repository import verified_resources
from .models import Resource, RoadmapNode, Source

# A checkpoint is a test: too few questions say nothing about mastery.
REQUIRED = {"practice": 1, "checkpoint": 10}
# A learner removes a wrong quote of their own material; it is kept, never shown.
VERIFIED, REMOVED = "verified", "rejected"


def _sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


# --- catalog -------------------------------------------------------------------------


def _catalog_source(db, resource_id, now):
    """A currently verified tier 1-2 resource and its license rule (ADR 004)."""
    resource = next(
        (r for r in verified_resources(db, now) if r["id"] == resource_id), None
    )
    if resource is None or resource["tier"] > 2:
        raise ValueError("unverified_exercise_source")
    row = db.get(Resource, resource_id)
    license_rule = load_sources().licenses.get(row.license)
    if not license_rule:
        raise ValueError("missing_license_or_location")
    return row, license_rule


def import_catalog_exercise(
    db, resource_id, source_text, item, now, *, content_hash=None, page=None
):
    """Store one exercise quoted from ``source_text``, the readable text of the page.

    ``content_hash`` is the hash of the bytes that were fetched and verified; it
    defaults to hashing ``source_text`` when the two are the same.
    """
    row, license_rule = _catalog_source(db, resource_id, now)
    return _save_catalog_exercise(
        db,
        row,
        license_rule,
        source_text,
        item,
        content_hash or _sha256(source_text),
        page,
    )


def harvest_catalog_exercises(db, resource_id, pages, content_hash, now):
    """Quote every numbered exercise on a fetched, verified page (#115 step 2).

    ``pages`` is the readable text of each page; page numbers are kept only for a
    multi-page document. A source that is not verified tier 1-2 yields nothing.
    """
    try:
        row, license_rule = _catalog_source(db, resource_id, now)
    except ValueError:
        return []
    return [
        _save_catalog_exercise(
            db,
            row,
            license_rule,
            text,
            item,
            content_hash,
            number if len(pages) > 1 else None,
        )
        for number, text in enumerate(pages, start=1)
        for item in extract_numbered(text)
    ]


def _save_catalog_exercise(db, row, license_rule, source_text, item, source_hash, page):
    if row.content_hash != source_hash:
        raise ValueError("source_hash_mismatch")
    if not item.get("location"):
        raise ValueError("missing_license_or_location")
    if not exact(item, source_text):
        raise ValueError("exercise_not_in_source")
    # A link-only license keeps the exercise number and the link, never its text.
    verbatim = license_rule["verbatim"]
    choices = item.get("choices") or []
    labels = {**classify(item["prompt"], choices, item.get("answer")), **item}
    digest = quote_hash(item["prompt"], choices, item.get("answer"))
    identifier = str(uuid5(NAMESPACE_URL, row.id + ":" + digest))
    values = {
        "origin": "catalog",
        "resource_id": row.id,
        "page": page,
        "quote_hash": digest,
        "source_hash": source_hash,
        "type": labels["type"],
        "prompt": item["prompt"] if verbatim else None,
        "choices": json.dumps(choices, ensure_ascii=False) if verbatim else None,
        "answer": item.get("answer") if verbatim else None,
        "location": item["location"],
        "license": row.license,
        "solution_ref": item.get("solution_ref"),
        "difficulty": labels["difficulty"],
        "bloom_level": labels["bloom_level"],
    }
    exercise = db.get(Exercise, identifier)
    if exercise is not None:
        for key, value in values.items():
            setattr(exercise, key, value)
        db.flush()
        return exercise
    exercise = Exercise(id=identifier, **values)
    db.add(exercise)
    db.flush()
    # Tag through the same taxonomy, then copy subject IDs to the exercise.
    ensure_taxonomy(db)
    if (
        db.scalar(
            select(ResourceSubject.resource_id)
            .where(ResourceSubject.resource_id == row.id)
            .limit(1)
        )
        is None
    ):
        save_tags(db, "resource", row.id, tag_resource({"title": row.title}), row.title)
    for tag in tag_resource({"title": item["prompt"]}):
        if not tag.needs_review:
            db.add(ExerciseSubject(exercise_id=identifier, subject_id=tag.subject_id))
    return exercise


# --- reading -------------------------------------------------------------------------


def pool_nodes(db, node):
    """A milestone's checkpoint draws on every topic it covers (the syllabus test)."""
    if node.type != "milestone":
        return [node.id]
    same_roadmap = (RoadmapNode.roadmap_id == node.roadmap_id) & (
        RoadmapNode.type == "topic"
    )
    covered = decode_covers(node.covers)
    if covered:
        query = select(RoadmapNode.id).where(same_roadmap, RoadmapNode.id.in_(covered))
    else:  # no list: a milestone covers every topic before it
        query = select(RoadmapNode.id).where(same_roadmap)
        if node.week is not None:
            query = query.where(RoadmapNode.week <= node.week)
    return [node.id, *db.scalars(query)]


def _candidate_ids(db, node_ids, roles):
    explicit_checkpoint: set[str] = set()
    explicit_practice: set[str] = set()
    for exercise_id, role in db.execute(
        select(NodeExercise.exercise_id, NodeExercise.role).where(
            NodeExercise.node_id.in_(node_ids)
        )
    ):
        if role == "checkpoint":
            explicit_checkpoint.add(exercise_id)
        elif role == "practice":
            explicit_practice.add(exercise_id)
    linked: set[str] = set()
    if "checkpoint" in roles:
        linked |= explicit_checkpoint
    if "practice" in roles:
        linked |= explicit_practice
    linked.update(
        db.scalars(
            select(ExerciseSubject.exercise_id).where(
                ExerciseSubject.subject_id.in_(
                    select(NodeSubject.subject_id).where(
                        NodeSubject.node_id.in_(node_ids), NodeSubject.confidence >= 0.6
                    )
                )
            )
        )
    )
    linked.update(_material_exercise_ids(db, node_ids))
    if "practice" not in roles:
        # Exercises explicitly pinned as practice-only in this pool never count as checkpoint.
        linked -= explicit_practice - explicit_checkpoint
    return linked


def checkpoint_exercise_ids(db, node, *, user_id=None):
    """IDs of verified, auto-gradable exercises eligible for ``node``'s checkpoint.

    Shares the checkpoint endpoint's pool/membership rules (``pool_nodes`` +
    ``_candidate_ids(..., ("checkpoint",))``): explicit ``checkpoint`` links on
    the node or its covered topics, subject matches (confidence >= 0.6), and
    attached material quotes (confidence >= REVIEW), while excluding practice-only
    links, rejected/unverified exercises, broken catalog resources, other learners'
    private material, and non-auto-gradable exercises.

    Like the listing, a quote counts only while its evidence still holds: the stored
    quote is intact (``quote_hash``) and its source is unchanged since it was quoted
    (a catalog resource's ``content_hash``, or the learner's page text). A question that
    changed upstream gets a new exercise; the old one's answers cannot count here.
    """
    candidates = sorted(_candidate_ids(db, pool_nodes(db, node), ("checkpoint",)))
    if not candidates:
        return set()
    eligible: set[str] = set()
    copies = defaultdict(list)
    for start in range(0, len(candidates), 500):
        chunk = candidates[start : start + 500]
        rows = db.execute(
            select(
                Exercise.id,
                Exercise.origin,
                Exercise.owner_id,
                Exercise.type,
                Exercise.prompt,
                Exercise.answer,
                Resource.verification_status,
                Resource.failed_checks,
                Exercise.choices,
                Exercise.quote_hash,
                Exercise.source_hash,
                Resource.content_hash,
                Source.text,
                Source.file_name,
                Source.page,
            )
            .outerjoin(Resource, Resource.id == Exercise.resource_id)
            .outerjoin(Source, Source.id == Exercise.source_id)
            .where(
                Exercise.id.in_(chunk),
                Exercise.verification_status == VERIFIED,
                Exercise.prompt.is_not(None),
            )
        )
        for (
            exercise_id,
            origin,
            owner_id,
            kind,
            prompt,
            answer,
            res_status,
            failed_checks,
            choices,
            stored_quote_hash,
            source_hash,
            resource_hash,
            source_text,
            file_name,
            page,
        ) in rows:
            if origin == "user_material":
                if user_id is not None and owner_id != user_id:
                    continue
                if source_text is None or _sha256(source_text) != source_hash:
                    continue
            elif origin == "catalog":
                if res_status != "verified" or (failed_checks or 0) >= 2:
                    continue
                if resource_hash is None or resource_hash != source_hash:
                    continue
            else:
                continue
            if prompt is None or not gradable(kind, answer):
                continue
            if quote_hash(prompt, json.loads(choices or "[]"), answer) != stored_quote_hash:
                continue
            eligible.add(exercise_id)
            if origin == "user_material":
                copies[stored_quote_hash].append((file_name, page, exercise_id))
    return eligible - _extra_copies(db, user_id, copies)


def _extra_copies(db, user_id, copies):
    """IDs to leave out so that each question of the learner's material counts once.

    The same exam uploaded under two names, or printed twice, is quoted twice (#626).
    ``copies`` maps a quote hash to its (file name, page, exercise ID); the copy the
    learner has answered stays, so their work shows, otherwise the first one.
    """
    repeated = [group for group in copies.values() if len(group) > 1]
    if not repeated:
        return set()
    ids = [exercise_id for group in repeated for _, _, exercise_id in group]
    answered = set()
    for start in range(0, len(ids), 500):
        answered.update(
            db.scalars(
                select(ExerciseAttempt.exercise_id).where(
                    ExerciseAttempt.user_id == user_id,
                    ExerciseAttempt.exercise_id.in_(ids[start : start + 500]),
                )
            )
        )
    extra = set(ids)
    for group in repeated:
        extra.discard(min(group, key=lambda copy: (copy[2] not in answered, copy))[2])
    return extra


def _material_exercise_ids(db, node_ids):
    """Exercises quoted from a page of the learner's material attached to these nodes."""
    return set(
        db.scalars(
            select(Exercise.id)
            .join(NodeMaterial, NodeMaterial.source_id == Exercise.source_id)
            .where(NodeMaterial.node_id.in_(node_ids), NodeMaterial.confidence >= REVIEW)
        )
    )


def _private_citation(exercise, item, roadmap, course, source, source_hash, document):
    """Only the owner sees it, and only while the cited page is unchanged and its file
    still says it word for word (a question may run onto the next page, #226)."""
    if (
        exercise.owner_id != roadmap.user_id
        or not source
        or source.course_id != course.id
        or exercise.page != source.page
        or source_hash != exercise.source_hash
        or document is None
        or not quoted_in(item, document)
    ):
        return None
    return {
        "source_id": source.id,
        "resource_id": None,
        "title": source.file_name,
        "page": source.page,
        "url": None,
        "institution": None,
        "license": "private",
    }


def _catalog_citation(exercise, item, public, licenses, original):
    """Only while the resource is verified tier 1-2 and unchanged since the quote."""
    resource = public.get(exercise.resource_id)
    if (
        not resource
        or resource["tier"] > 2
        or not original
        or original.content_hash != exercise.source_hash
        or original.license != exercise.license
    ):
        return None
    license_rule = licenses.get(original.license)
    stored_text = item["prompt"] is not None or item["choices"] or item["answer"] is not None
    if not license_rule or (not license_rule["verbatim"] and stored_text):
        return None
    citation = {k: resource.get(k) for k in ("title", "url", "institution", "license")}
    citation.update(resource_id=exercise.resource_id, source_id=None, page=exercise.page)
    return citation


def _shown(
    exercise, roadmap, course, public, licenses, sources, source_hashes, documents, originals
):
    """The exercise as a learner sees it, or None when its evidence does not hold."""
    item = {
        "prompt": exercise.prompt,
        "choices": json.loads(exercise.choices or "[]"),
        "answer": exercise.answer,
    }
    if exercise.origin == "user_material":
        source = sources.get(exercise.source_id)
        citation = _private_citation(
            exercise,
            item,
            roadmap,
            course,
            source,
            source_hashes.get(exercise.source_id),
            documents.get(source.file_name) if source else None,
        )
    else:
        citation = _catalog_citation(
            exercise, item, public, licenses, originals.get(exercise.resource_id)
        )
    if citation is None or (
        exercise.prompt
        and quote_hash(exercise.prompt, item["choices"], exercise.answer)
        != exercise.quote_hash
    ):
        return None
    return {
        "id": exercise.id,
        "origin": exercise.origin,
        "type": exercise.type,
        "prompt": exercise.prompt,
        "choices": item["choices"],
        "difficulty": exercise.difficulty,
        "bloom_level": exercise.bloom_level,
        "auto_grade": exercise.prompt is not None
        and gradable(exercise.type, exercise.answer),
        "location": exercise.location,
        "citation": citation,
    }


def _visible(db, node, roadmap, course, now, roles, only=None, statuses=(VERIFIED,)):
    """(row, learner view) of every exercise in the node's pool whose evidence holds.

    The node listing and the marking of an answer both go through here, so an
    exercise the learner cannot see can never be marked either. ``only`` narrows
    the pool to the given exercise IDs; only the review lists removed ones too.
    """
    candidates = _candidate_ids(db, pool_nodes(db, node), roles)
    if only is not None:
        candidates &= set(only)
    if not candidates:
        return []
    exercises = db.scalars(
        select(Exercise).where(
            Exercise.id.in_(candidates),
            Exercise.verification_status.in_(statuses),
        )
    ).all()
    if not exercises:
        return []
    source_ids = {
        e.source_id
        for e in exercises
        if e.origin == "user_material" and e.source_id is not None
    }
    sources = (
        {s.id: s for s in db.scalars(select(Source).where(Source.id.in_(source_ids)))}
        if source_ids
        else {}
    )
    source_hashes = {sid: _sha256(src.text) for sid, src in sources.items()}
    documents = {
        name: collapse(document)
        for name, document in file_documents(
            db, course.id, {src.file_name for src in sources.values()}
        ).items()
    }

    if any(e.origin != "user_material" for e in exercises):
        public = {r["id"]: r for r in verified_resources(db, now)}
        licenses = load_sources().licenses
        resource_ids = {
            e.resource_id
            for e in exercises
            if e.origin != "user_material" and e.resource_id is not None
        }
        originals = (
            {
                r.id: r
                for r in db.scalars(select(Resource).where(Resource.id.in_(resource_ids)))
            }
            if resource_ids
            else {}
        )
    else:
        public, licenses, originals = {}, {}, {}

    args = (roadmap, course, public, licenses, sources, source_hashes, documents, originals)
    shown = [
        (exercise, view)
        for exercise in exercises
        if (view := _shown(exercise, *args)) is not None
    ]
    copies = defaultdict(list)
    for exercise, view in shown:
        if exercise.origin == "user_material":
            citation = view["citation"]
            copies[exercise.quote_hash].append((citation["title"], citation["page"], exercise.id))
    extra = _extra_copies(db, roadmap.user_id, copies)
    return [pair for pair in shown if pair[0].id not in extra]


def visible_exercise(db, node, roadmap, course, now, exercise_id):
    """(row, learner view) of one exercise; LookupError when the learner cannot see it here."""
    found = _visible(
        db, node, roadmap, course, now, tuple(REQUIRED), only={exercise_id}
    )
    if not found:
        raise LookupError("Exercise not found")
    return found[0]


def exercises_for_node(db, node, roadmap, course, now, *, role="practice", limit=10, offset=0):
    """Quoted exercises for a node, chosen by subject, difficulty and Bloom level.

    Too few is reported as ``insufficient``; nothing is ever written to fill the gap.
    ``total`` counts all of them, so every page of the list can be asked for (#634).
    """
    shown = [view for _, view in _visible(db, node, roadmap, course, now, (role,))]
    ordered = order_for(role, shown)
    result = ordered[offset : offset + limit]
    required = REQUIRED[role]
    return {
        "node_id": node.id,
        "role": role,
        "status": "ready" if len(ordered) >= required else "insufficient",
        "required": required,
        "count": len(result),
        "total": len(ordered),
        "exercises": result,
    }


def markable_exercise(db, node, roadmap, course, now, *, only=None):
    """The hardest exercise at ``node`` whose source prints a key to mark, or None.

    A placement question (#166) is always marked: a learner's own verdict on a
    proof cannot be what marks a concept as known. ``only`` as in :func:`_visible`.
    """
    markable = [
        view
        for _, view in _visible(db, node, roadmap, course, now, tuple(REQUIRED), only)
        if view["auto_grade"]
    ]
    return max(markable, key=lambda view: (view["difficulty"], view["id"]), default=None)


# --- review --------------------------------------------------------------------------


def material_exercises(db, node, roadmap, course, now):
    """Every exercise quoted from the learner's material on ``node``, removed ones too,
    in reading order, with the source's own answer so the learner can check the quote."""
    found = _visible(
        db,
        node,
        roadmap,
        course,
        now,
        tuple(REQUIRED),
        only=_material_exercise_ids(db, [node.id]),
        statuses=(VERIFIED, REMOVED),
    )
    found.sort(key=lambda pair: (pair[1]["citation"]["title"], pair[0].page, pair[0].quote_start or 0))
    return [
        {**view, "answer": exercise.answer, "removed": exercise.verification_status == REMOVED}
        for exercise, view in found
    ]


def review_exercise(db, node, roadmap, course, now, exercise_id, *, removed):
    """Remove a wrong quote from practice, or bring it back; LookupError when it is not
    one of this node's quotes of the learner's own material. Copies of the quote in the
    course's other files follow, or the next one would take its place (#626)."""
    found = next(
        (view for view in material_exercises(db, node, roadmap, course, now) if view["id"] == exercise_id),
        None,
    )
    if found is None:
        raise LookupError("Exercise not found")
    quote = select(Exercise.quote_hash).where(Exercise.id == exercise_id).scalar_subquery()
    for copy in db.scalars(
        select(Exercise)
        .join(Source, Source.id == Exercise.source_id)
        .where(
            Source.course_id == course.id,
            Exercise.owner_id == roadmap.user_id,
            Exercise.quote_hash == quote,
        )
    ):
        copy.verification_status = REMOVED if removed else VERIFIED
    db.flush()
    return {**found, "removed": removed}


# --- attempts ------------------------------------------------------------------------


def record_attempt(db, node, roadmap, course, now, exercise_id, user_id, response):
    """Mark ``response`` against the source's own key and keep the attempt.

    A key too long to match (a worked solution, a proof, a program) or a source
    that prints none is self-checked: the learner gets the source's text and its
    citation back, and ``correct`` stays None. A milestone is a test, so it gives the
    mark alone, as its hints do. Raises LookupError when the exercise is not one this
    learner can see at this node.
    """
    exercise, view = visible_exercise(db, node, roadmap, course, now, exercise_id)
    correct = grade(exercise.type, view["choices"], exercise.answer, response)
    attempt = ExerciseAttempt(
        user_id=user_id,
        exercise_id=exercise.id,
        node_id=node.id,
        response=response,
        correct=correct,
        created_at=now,
    )
    db.add(attempt)
    db.flush()
    graded = node.type == "milestone"
    return {
        "id": attempt.id,
        "exercise_id": exercise.id,
        "mode": "self_check" if correct is None else "auto",
        "correct": correct,
        "source_answer": None if graded else exercise.answer,
        "solution_ref": None if graded else exercise.solution_ref,
        "location": exercise.location,
        "citation": view["citation"],
    }
