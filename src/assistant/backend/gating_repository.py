"""Stage opening, manual progress, prerequisite gating, and assessment submit (#323)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.concepts.normalize import slugify
from app.formative import (
    CHOICE_KINDS,
    grade_formative_answer,
    normalize_question_level,
)
from app.formative.grading import needs_model_grading
from app.llm import LLMClient, can_invoke_llm, is_live_client
from app.materials import REVIEW
from app.planner.fsrs import schedule_card_review
from app.roadmap import (
    PASS_THRESHOLD_PCT,
    compute_gate_locks,
    effective_stage_status,
    evaluate_assessment_outcome,
    next_manual_stage_status,
    recommended_level_for_score,
    resolve_persisted_status,
)

from .catalog_models import (
    Concept,
    Exercise,
    ExerciseAttempt,
    Item,
    NodeMaterial,
    RoadmapEdge,
)
from .catalog_repository import node_sources
from .exercise_repository import checkpoint_exercise_ids
from .material_repository import REJECTED
from .models import (
    NODE_TASK_ORDER,
    Course,
    FormativeAssessment,
    NodeStatusEvent,
    Recommendation,
    ReviewCard,
    ReviewLog,
    Roadmap,
    RoadmapNode,
    Task,
    User,
)


def _strict_edges_for_roadmap(db, roadmap_id: str) -> list[tuple[str, str]]:
    return [
        (edge.parent_id, edge.child_id)
        for edge in db.scalars(
            select(RoadmapEdge).where(
                RoadmapEdge.roadmap_id == roadmap_id,
                RoadmapEdge.kind == "strict",
            )
        )
    ]


DONE_STATUSES = frozenset({"verified_passed", "self_marked"})
_STAGE_LOCK_STRIPES = 64
_STAGE_LOCKS: tuple[threading.Lock, ...] = tuple(
    threading.Lock() for _ in range(_STAGE_LOCK_STRIPES)
)


@contextmanager
def _stage_write_lock(db, node: RoadmapNode) -> Iterator[None]:
    """Serialize gate-changing writes on one roadmap across threads and processes.

    Gate state (locks before, unlocks after) spans the whole roadmap, so two stages of
    the same roadmap must not be decided concurrently: a child with two prerequisites
    passed at once would otherwise record no ``unlocked_by:`` event.

    On SQLite, a no-op UPDATE runs first in a fresh transaction to acquire the
    database's RESERVED write lock across worker processes before any read
    (avoiding deferred-read upgrade deadlocks and cross-process lost updates).
    On PostgreSQL, the roadmap row is locked first (``FOR NO KEY UPDATE``, the same
    lock a syllabus save's roadmap UPDATE takes, so stage writes and syllabus saves
    queue on the roadmap before either locks a node or the learner), then the node
    ``FOR UPDATE``. The node is refreshed under the lock so decisions see the latest
    committed state.
    """
    node_id = node.id
    roadmap_id = node.roadmap_id
    # Release the connection before queueing on the stripe: a request waiting here must
    # not hold a pool connection the request holding the stripe needs.
    db.rollback()
    with _STAGE_LOCKS[hash(roadmap_id) % _STAGE_LOCK_STRIPES]:
        if db.get_bind().dialect.name == "sqlite":
            touched = db.execute(
                update(RoadmapNode)
                .where(
                    RoadmapNode.id == node_id,
                    RoadmapNode.archived_at.is_(None),
                )
                .values(status=RoadmapNode.status)
            )
            if touched.rowcount == 0:  # archived or deleted while this request waited
                db.rollback()
                raise HTTPException(404, "Roadmap node not found")
        else:
            db.scalar(
                select(Roadmap.id)
                .where(Roadmap.id == roadmap_id)
                .with_for_update(key_share=True)
            )
            locked = db.scalar(
                select(RoadmapNode.id).where(RoadmapNode.id == node_id).with_for_update()
            )
            if locked is None:  # archived or deleted while this request waited
                db.rollback()
                raise HTTPException(404, "Roadmap node not found")
        db.refresh(node)
        try:
            yield
        except BaseException:
            db.rollback()
            raise


def canonical_progress_pct(nodes: Sequence[RoadmapNode], raw_statuses: dict[str, str]) -> float:
    """Course progress: completed canonical stages over all canonical stages.

    Completion counts from the raw statuses, before the gate overlay: a completed stage
    a new strict prerequisite locks keeps its credit (it stays locked for display).
    A learner's own topics stay out of canonical progress (pathly-v1), and so do
    milestones: an exam date is not a stage to study, and every screen counts topics (#580).
    """
    canonical = [
        node for node in nodes if node.origin != "user_custom" and node.type != "milestone"
    ]
    if not canonical:
        return 0.0
    done = sum(raw_statuses.get(node.id) in DONE_STATUSES for node in canonical)
    return round(100.0 * done / len(canonical), 1)


def stage_task_statuses(db, user_id: str, node_ids: list[str]) -> dict[str, str]:
    if not node_ids:
        return {}
    return dict(
        db.execute(
            select(Task.roadmap_node_id, Task.status)
            .where(
                Task.owner_id == user_id,
                Task.roadmap_node_id.in_(node_ids),
            )
            .order_by(*NODE_TASK_ORDER)
        ).all()
    )


def compute_roadmap_stage_states(
    nodes: Sequence[RoadmapNode],
    strict_edges: Sequence[tuple[str, str]],
    *,
    task_statuses: dict[str, str] | None = None,
    gating_mode: str = "strict",
) -> tuple[dict[str, str], dict[str, bool], dict[str, str]]:
    """Compute (raw_statuses, gate_locked, effective_statuses) for a roadmap."""
    tasks = task_statuses or {}
    raw_statuses: dict[str, str] = {}
    for node in nodes:
        best_mastery = (node.best_test_score or 0.0) / 100.0
        raw_statuses[node.id] = resolve_persisted_status(
            node.status,
            known=node.known,
            task_status=tasks.get(node.id),
            mastery=best_mastery,
        )
    node_ids = [n.id for n in nodes]
    # A placement-inferred prerequisite satisfies a strict gate like a tested one; an
    # ordinary manual self-mark still does not (only for the parents it gates).
    inferred = {
        n.id for n in nodes if n.known == "inferred" and raw_statuses[n.id] == "self_marked"
    }
    gate_statuses = raw_statuses | {nid: "verified_passed" for nid in inferred}
    locks = compute_gate_locks(node_ids, strict_edges, gate_statuses, gating_mode=gating_mode)
    for nid in inferred:  # its own lock still follows its parents
        locks[nid] = compute_gate_locks(
            node_ids, strict_edges, gate_statuses | {nid: raw_statuses[nid]},
            gating_mode=gating_mode,
        )[nid]
    effective = {
        nid: effective_stage_status(raw_statuses[nid], gate_locked=locks[nid])
        for nid in raw_statuses
    }
    return raw_statuses, locks, effective


def open_stage_material(db, node: RoadmapNode, now: datetime) -> None:
    """Record first material-open timestamp for study-to-test analytics."""
    if node.material_opened_at is None:
        node.material_opened_at = now
        db.commit()


def update_stage_progress(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    user: User,
    requested_status: str,
    now: datetime,
) -> dict:
    """Transition manual stage progress while enforcing gate locks and no-downgrade."""
    with _stage_write_lock(db, node):
        return _update_stage_progress(db, node, roadmap, course, user, requested_status, now)


def _update_stage_progress(db, node, roadmap, course, user, requested_status, now) -> dict:
    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap.id))
    )
    strict_edges = _strict_edges_for_roadmap(db, roadmap.id)
    tasks = stage_task_statuses(db, user.id, [n.id for n in nodes])
    raw_statuses, locks, _ = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=course.gating_mode,
    )
    is_locked = locks.get(node.id, False)
    previous_status = raw_statuses.get(node.id, node.status)
    try:
        new_status = next_manual_stage_status(
            previous_status, requested_status, gate_locked=is_locked
        )
    except ValueError as exc:
        if str(exc) == "stage_locked":
            raise HTTPException(409, "stage_locked") from None
        raise HTTPException(422, str(exc)) from None

    if new_status != node.status:
        prev_db = node.status
        node.status = new_status
        db.add(
            NodeStatusEvent(
                id=str(uuid4()),
                node_id=node.id,
                user_id=user.id,
                from_status=prev_db,
                to_status=new_status,
                reason="manual_progress",
                created_at=now,
            )
        )
    raw_after, locks_after, effective_after = compute_roadmap_stage_states(
        nodes, strict_edges, task_statuses=tasks, gating_mode=course.gating_mode
    )
    # In soft mode a self-mark can open the stages it gates: record those unlocks too.
    _record_unlocks(
        db, nodes, locks, locks_after, effective_after, by_node_id=node.id, user_id=user.id,
        now=now,
    )
    progress_pct = canonical_progress_pct(nodes, raw_after)  # before commit expires nodes
    db.commit()
    return {
        "node_id": node.id,
        "status": new_status,
        "course_progress_pct": progress_pct,
    }


def _update_fsrs_cards_for_node(
    db, user_id: str, node: RoadmapNode, *, score_pct: float, passed: bool, now: datetime
) -> None:
    """Apply FSRS scheduling update to ReviewCards associated with this stage."""
    rating = 4 if score_pct >= 85.0 else (3 if passed else 1)
    existing_cards = list(
        db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user_id,
                ReviewCard.node_id == node.id,
            )
        )
    )
    seen_item_ids = {card.item_id for card in existing_cards}

    # Also locate course items linked via node concept or attached materials.
    # Only accepted attachments: a page the learner rejected keeps its row at confidence 0.
    source_ids = list(
        db.scalars(
            select(NodeMaterial.source_id).where(
                NodeMaterial.node_id == node.id, NodeMaterial.confidence >= REVIEW
            )
        )
    )
    # A page the learner rejected for this stage gives it no cards, whichever way its
    # items are found; pages with no attachment row for the stage still count.
    rejected_ids = set(
        db.scalars(
            select(NodeMaterial.source_id).where(
                NodeMaterial.node_id == node.id, NodeMaterial.confidence <= REJECTED
            )
        )
    )
    non_formative = (Item.status != "formative") & (~Item.id.startswith("formative:"))
    candidate_items: list[Item] = []
    if node.concept_id:
        candidate_items.extend(
            item
            for item in db.scalars(
                select(Item).where(Item.concept_id == node.concept_id, non_formative)
            )
            if item.source_id not in rejected_ids
        )
    if source_ids:
        candidate_items.extend(
            db.scalars(select(Item).where(Item.source_id.in_(source_ids), non_formative))
        )
    has_non_formative_existing = any(
        not card.item_id.startswith("formative:") for card in existing_cards
    )
    if not candidate_items and not has_non_formative_existing:
        # A generated stage tested only by its formative questions still gets reviews (#407).
        # Selected strictly by owning stage so cards never drift across stages sharing a concept.
        candidate_items = _formative_review_items(
            db, user_id, node, rejected_ids=rejected_ids
        )

    for item in candidate_items:
        if item.id in seen_item_ids:
            continue
        card = db.get(ReviewCard, (user_id, item.id))
        if card is not None:
            existing_cards.append(card)
            seen_item_ids.add(item.id)
            continue
        res = schedule_card_review(rating=rating, reviewed_at=now)
        db.add(
            ReviewCard(
                user_id=user_id,
                item_id=item.id,
                node_id=node.id,
                due_at=res.due_at,
                stability=res.stability,
                difficulty=res.difficulty,
                state=res.state,
                step=res.step,
                last_review=res.last_review,
            )
        )
        db.add(
            ReviewLog(
                id=str(uuid4()),
                user_id=user_id,
                item_id=item.id,
                node_id=node.id,
                rating=rating,
                reviewed_at=now,
                elapsed_days=res.elapsed_days,
                scheduled_days=res.scheduled_days,
                stability=res.stability,
                difficulty=res.difficulty,
            )
        )
        seen_item_ids.add(item.id)

    for card in existing_cards:
        res = schedule_card_review(
            rating=rating,
            reviewed_at=now,
            current_state=card.state,
            current_step=card.step,
            stability=card.stability,
            difficulty=card.difficulty,
            due_at=card.due_at,
            last_review=card.last_review,
        )
        card.due_at = res.due_at
        card.stability = res.stability
        card.difficulty = res.difficulty
        card.state = res.state
        card.step = res.step
        card.last_review = res.last_review
        card.node_id = node.id
        db.add(
            ReviewLog(
                id=str(uuid4()),
                user_id=user_id,
                item_id=card.item_id,
                node_id=node.id,
                rating=rating,
                reviewed_at=now,
                elapsed_days=res.elapsed_days,
                scheduled_days=res.scheduled_days,
                stability=res.stability,
                difficulty=res.difficulty,
            )
        )


def _ensure_concept(db, node: RoadmapNode) -> str:
    """The stage's concept, created from its title when it has none; every item needs one."""
    if node.concept_id is None:
        course_id = db.scalar(select(Roadmap.course_id).where(Roadmap.id == node.roadmap_id))
        slug = slugify(node.title) or f"stage-{node.id}"
        concept = db.scalar(
            select(Concept).where(Concept.course_id == course_id, Concept.slug == slug)
        )
        if concept is None:
            try:
                with db.begin_nested():
                    concept = Concept(
                        course_id=course_id, slug=slug, title=node.title, confirmed=1
                    )
                    db.add(concept)
                    db.flush()
            except IntegrityError:
                concept = db.scalar(
                    select(Concept).where(
                        Concept.course_id == course_id, Concept.slug == slug
                    )
                )
                if concept is None:
                    raise
        node.concept_id = concept.id
    return node.concept_id


def exercise_review_item(db, node: RoadmapNode, exercise: Exercise) -> str:
    """ID of the review item of a quote from the learner's own file, made on first use (#633).

    A catalog exercise has no page in ``sources``, so it cannot have an item.
    """
    item_id = db.scalar(select(Item.id).where(Item.exercise_id == exercise.id).limit(1))
    if item_id is None:
        item_id = exercise.id  # one item per exercise: two first ratings cannot add two
        db.add(
            Item(
                id=item_id,
                exercise_id=exercise.id,
                concept_id=_ensure_concept(db, node),
                source_id=exercise.source_id,
                type=exercise.type,
                prompt=exercise.prompt,
                choices=exercise.choices,
                answer=exercise.answer or "",
                status="ready",
            )
        )
        db.flush()
    return item_id


def _formative_review_items(
    db, user_id: str, node: RoadmapNode, *, rejected_ids: set[str] | None = None
) -> list[Item]:
    """Review items for a stage whose only questions are its formative ones (#407).

    Each cited question becomes an item under the stage's concept (created for the
    stage when it has none), so FSRS can schedule the stage. The review queue never
    shows an item's text without a verified quoted exercise behind it (ADR 004), so
    these items only carry the schedule. A question without a cited source is skipped.
    """
    if rejected_ids is None:
        rejected_ids = set(
            db.scalars(
                select(NodeMaterial.source_id).where(
                    NodeMaterial.node_id == node.id, NodeMaterial.confidence <= REJECTED
                )
            )
        )
    questions = [
        q
        for q in db.scalars(
            select(FormativeAssessment)
            .where(FormativeAssessment.node_id == node.id, FormativeAssessment.user_id == user_id)
            .order_by(FormativeAssessment.question_index, FormativeAssessment.id)
        )
        if q.source_id and q.source_id not in rejected_ids
    ]
    if not questions:
        return []
    concept_id = _ensure_concept(db, node)
    items: list[Item] = []
    for q in questions:
        item_id = f"formative:{q.id}"
        item = db.get(Item, item_id)
        if item is None:
            q_kind = q.kind or "multiple_choice"
            item = Item(
                id=item_id,
                concept_id=concept_id,
                source_id=q.source_id,
                type="mcq" if q_kind in CHOICE_KINDS else "short",
                prompt=q.prompt,
                choices=q.choices_json,
                answer=(
                    str(q.correct_index)
                    if q.correct_index is not None
                    else (q.expected_answer or "")
                ),
                graded=1,
                status="formative",
            )
            db.add(item)
        items.append(item)
    db.flush()
    return items


CHECKPOINT_REQUIRED_ANSWERS = 10  # exercise_repository.REQUIRED["checkpoint"]


def sync_checkpoint_score(
    db,
    node: RoadmapNode,
    user_id: str,
    now: datetime,
    *,
    roadmap: Roadmap | None = None,
    course: Course | None = None,
) -> list[str]:
    """Carry checkpoint exercise attempts into the stage's test score and status (#407).

    Once every answer of a full checkpoint is in, its latest answers score the stage
    like an assessment submit: ``best_test_score`` only rises, and the status follows
    the same ``PASS_THRESHOLD_PCT`` (80%) rule (a verified stage is never downgraded). Uses the checkpoint
    endpoint's pool/membership rules, respects effective prerequisite gates (locked
    stages keep graded attempts without verification), and records downstream unlocks.
    """
    checkpoint_ids = checkpoint_exercise_ids(db, node, user_id=user_id)
    if not checkpoint_ids:
        return []
    latest: dict[str, bool] = {}
    sorted_ids = sorted(checkpoint_ids)
    if len(sorted_ids) <= 500:
        rows = db.execute(
            select(ExerciseAttempt.exercise_id, ExerciseAttempt.correct)
            .where(
                ExerciseAttempt.user_id == user_id,
                ExerciseAttempt.node_id == node.id,
                ExerciseAttempt.exercise_id.in_(sorted_ids),
                ExerciseAttempt.correct.is_not(None),
            )
            .order_by(ExerciseAttempt.created_at, ExerciseAttempt.id)
        )
        for exercise_id, correct in rows:
            latest[exercise_id] = bool(correct)
    else:
        for exercise_id, correct in db.execute(
            select(ExerciseAttempt.exercise_id, ExerciseAttempt.correct)
            .where(
                ExerciseAttempt.user_id == user_id,
                ExerciseAttempt.node_id == node.id,
                ExerciseAttempt.correct.is_not(None),
            )
            .order_by(ExerciseAttempt.created_at, ExerciseAttempt.id)
        ):
            if exercise_id in checkpoint_ids:
                latest[exercise_id] = bool(correct)
    if len(latest) < CHECKPOINT_REQUIRED_ANSWERS:
        return []

    if roadmap is None:
        roadmap = db.get(Roadmap, node.roadmap_id)
    if course is None and roadmap is not None:
        course = db.get(Course, roadmap.course_id)
    gating_mode = course.gating_mode if course is not None else "strict"
    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == node.roadmap_id))
    )
    if not any(n.id == node.id for n in nodes):
        nodes.append(node)
    strict_edges = _strict_edges_for_roadmap(db, node.roadmap_id)
    tasks = stage_task_statuses(db, user_id, [n.id for n in nodes])
    raw_before, locks_before, _ = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=gating_mode,
    )
    if locks_before.get(node.id, False):
        return []

    score_pct = round(100.0 * sum(latest.values()) / len(latest), 1)
    node.best_test_score = (
        max(node.best_test_score, score_pct)
        if node.best_test_score is not None
        else score_pct
    )
    prev_db = node.status
    prev_status = raw_before.get(node.id, prev_db or "available")
    new_status, passed = evaluate_assessment_outcome(score_pct, prev_status)
    if new_status != prev_db:
        node.status = new_status
        db.add(
            NodeStatusEvent(
                id=str(uuid4()),
                node_id=node.id,
                user_id=user_id,
                from_status=prev_db,
                to_status=new_status,
                score_pct=score_pct,
                passed=passed,
                reason="checkpoint_attempts",
                created_at=now,
            )
        )

    _, locks_after, effective_after = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=gating_mode,
    )
    return _record_unlocks(
        db,
        nodes,
        locks_before,
        locks_after,
        effective_after,
        by_node_id=node.id,
        user_id=user_id,
        now=now,
    )


def _record_unlocks(
    db,
    nodes: Sequence[RoadmapNode],
    locks_before: dict[str, bool],
    locks_after: dict[str, bool],
    effective_after: dict[str, str],
    *,
    by_node_id: str,
    user_id: str,
    now: datetime,
) -> list[str]:
    """Audit every effective locked -> open transition ``by_node_id`` caused.

    Generated stages persist ``available`` and are locked only by the gate overlay, so
    the transition is read from the gate before and after, not from the stored status.
    """
    node_by_id = {n.id: n for n in nodes}
    unlocked: list[str] = []
    for nid, was_locked in locks_before.items():
        if nid == by_node_id or not was_locked or locks_after.get(nid, True):
            continue
        unlocked.append(nid)
        child = node_by_id.get(nid)
        if child is None:
            continue
        if child.status == "locked":
            child.status = "available"
        db.add(
            NodeStatusEvent(
                id=str(uuid4()),
                node_id=child.id,
                user_id=user_id,
                from_status="locked",
                to_status=effective_after.get(nid, "available"),
                reason=f"unlocked_by:{by_node_id}",
                created_at=now,
            )
        )
    return unlocked


def _recommended_resources_for_submit(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    *,
    recommended_level: str,
    passed: bool,
    now: datetime,
) -> list[dict]:
    summary = node_sources(
        db,
        [node],
        roadmap,
        course,
        now,
        target_proficiency_by_node={node.id: recommended_level},
    ).get(node.id, {})
    candidates = list(summary.get("sources") or [])
    reason = (
        f"Next-level enrichment calibrated for {recommended_level} mastery."
        if passed
        else "Focused foundational review material matching your current review areas."
    )
    out: list[dict] = []
    for item in candidates[:5]:
        url = str(item.get("url") or "")
        if not url and item.get("kind") != "user_material":
            continue
        out.append(
            {
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or node.title),
                "url": url,
                "format": str(item.get("format") or "article"),
                "proficiency_level": str(
                    item.get("proficiency_level") or recommended_level
                ),
                "verified": bool(
                    item.get("verification_status", "verified") == "verified"
                    or item.get("kind") == "user_material"
                ),
                "reason": reason,
            }
        )
    return out


def _load_choice_explanations(q: FormativeAssessment) -> list[str]:
    try:
        parsed = json.loads(q.choice_explanations_json or "[]")
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def submit_stage_assessment(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    user: User,
    answers: Sequence[dict],
    now: datetime,
    *,
    llm: LLMClient | None = None,
    allow_model: Callable[[int], bool] | None = None,
) -> dict:
    """Grade stage quiz, update FSRS + gating state, unlock dependents, recommend level.

    Any optional live-LLM short_answer grading runs outside ``_stage_write_lock`` so no
    database lock is held during network calls. ``allow_model`` is told how many answers
    need the model; when it returns False the offline rules grade them (#625).
    """
    precomputed_grades: dict[tuple[str, str], bool] = {}
    if llm is not None and can_invoke_llm(llm) and is_live_client(llm):
        answer_map = {a["question_id"]: a for a in answers if isinstance(a, dict) and "question_id" in a}
        short_questions = list(
            db.scalars(
                select(FormativeAssessment).where(
                    FormativeAssessment.node_id == node.id,
                    FormativeAssessment.user_id == user.id,
                    FormativeAssessment.kind == "short_answer",
                )
            )
        )
        # Copy values before releasing the read transaction.
        short_specs = [
            (
                q.id,
                str((answer_map.get(q.id) or {}).get("answer_text") or "").strip(),
                q.expected_answer or "",
                q.quote or "",
            )
            for q in short_questions
            if q.id in answer_map
        ]
        short_specs = [spec for spec in short_specs if needs_model_grading(*spec[1:3])]
        if short_specs:
            db.rollback()
            if allow_model is not None and not allow_model(len(short_specs)):
                short_specs = []
            for qid, ans_text, exp_text, quote_text in short_specs:
                precomputed_grades[(qid, ans_text)] = grade_formative_answer(
                    "short_answer",
                    answer_text=ans_text,
                    expected_answer=exp_text,
                    quote=quote_text,
                    llm=llm,
                )
    with _stage_write_lock(db, node):
        return _submit_stage_assessment(
            db, node, roadmap, course, user, answers, now, precomputed_grades=precomputed_grades
        )


def _submit_stage_assessment(
    db,
    node,
    roadmap,
    course,
    user,
    answers,
    now,
    *,
    precomputed_grades: dict[tuple[str, str], bool] | None = None,
) -> dict:
    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap.id))
    )
    strict_edges = _strict_edges_for_roadmap(db, roadmap.id)
    tasks = stage_task_statuses(db, user.id, [n.id for n in nodes])
    raw_before, locks_before, _ = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=course.gating_mode,
    )
    if locks_before.get(node.id, False):
        raise HTTPException(409, "stage_locked")

    questions = list(
        db.scalars(
            select(FormativeAssessment)
            .where(
                FormativeAssessment.node_id == node.id,
                FormativeAssessment.user_id == user.id,
            )
            .order_by(FormativeAssessment.question_index.asc(), FormativeAssessment.id)
        )
    )
    if not questions:
        raise HTTPException(404, "assessment_not_found")

    current_ids = {q.id for q in questions}
    submitted_ids = [a["question_id"] for a in answers]
    # Stale ids (e.g. a tab opened before the file was replaced) must not score 0%.
    # Unanswered questions still count as wrong, as the contract allows partial answers.
    if len(submitted_ids) != len(set(submitted_ids)) or not set(submitted_ids) <= current_ids:
        raise HTTPException(409, "assessment_changed")

    answer_map = {a["question_id"]: a for a in answers}
    correct_count = 0
    question_results: list[dict] = []
    weak_topics: list[str] = []
    seen_weak: set[str] = set()

    for q in questions:
        submitted = answer_map.get(q.id)
        q_kind = q.kind or "multiple_choice"
        q_level = normalize_question_level(q.level)
        choice_explanations = _load_choice_explanations(q)
        if q_kind in CHOICE_KINDS:
            raw_selected = submitted.get("selected_index") if submitted else None
            selected = int(raw_selected) if raw_selected is not None else -1
            is_correct = grade_formative_answer(
                q_kind,
                selected_index=selected,
                correct_index=q.correct_index,
                quote=q.quote,
            )
            result_row = {
                "question_id": q.id,
                "level": q_level,
                "correct": is_correct,
                "selected_index": selected,
                "correct_index": q.correct_index,
                "answer_text": None,
                "expected_answer": None,
                "explanation": q.explanation,
                "choice_explanations": choice_explanations,
                "source_ref": q.source_ref,
                "source_page": q.source_page,
                "quote": q.quote,
            }
        else:
            raw_text = submitted.get("answer_text") if submitted else None
            ans_text = str(raw_text).strip() if raw_text is not None else ""
            if precomputed_grades is not None and (q.id, ans_text) in precomputed_grades:
                is_correct = precomputed_grades[(q.id, ans_text)]
            else:
                is_correct = grade_formative_answer(
                    q_kind,
                    answer_text=ans_text,
                    expected_answer=q.expected_answer,
                    quote=q.quote,
                )
            result_row = {
                "question_id": q.id,
                "level": q_level,
                "correct": is_correct,
                "selected_index": None,
                "correct_index": None,
                "answer_text": ans_text,
                "expected_answer": q.expected_answer,
                "explanation": q.explanation,
                "choice_explanations": [],
                "source_ref": q.source_ref,
                "source_page": q.source_page,
                "quote": q.quote,
            }
        if is_correct:
            correct_count += 1
        elif q.source_ref not in seen_weak:
            weak_topics.append(q.source_ref)
            seen_weak.add(q.source_ref)
        question_results.append(result_row)

    score_pct = round(100.0 * correct_count / len(questions), 1)
    prev_status = raw_before.get(node.id, node.status)
    new_status, passed = evaluate_assessment_outcome(
        score_pct, prev_status, threshold_pct=PASS_THRESHOLD_PCT
    )
    best_score = (
        max(node.best_test_score, score_pct)
        if node.best_test_score is not None
        else score_pct
    )

    prev_db = node.status
    node.status = new_status
    node.best_test_score = best_score
    attempt_id = str(uuid4())
    status_event = NodeStatusEvent(
        id=attempt_id,
        node_id=node.id,
        user_id=user.id,
        from_status=prev_db,
        to_status=new_status,
        score_pct=score_pct,
        passed=passed,
        reason="assessment_submit",
        created_at=now,
    )
    db.add(status_event)

    _update_fsrs_cards_for_node(
        db, user.id, node, score_pct=score_pct, passed=passed, now=now
    )

    _, locks_after, effective_after = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=course.gating_mode,
    )
    unlocked_ids = _record_unlocks(
        db, nodes, locks_before, locks_after, effective_after, by_node_id=node.id,
        user_id=user.id, now=now,
    )

    recommended_level = recommended_level_for_score(score_pct)
    # Invalidate active recommendation cache so next read reflects new proficiency level.
    db.execute(
        update(Recommendation)
        .where(
            Recommendation.node_id == node.id,
            Recommendation.user_id == user.id,
            Recommendation.dismissed_at.is_(None),
        )
        .values(dismissed_at=now)
    )
    recommended_resources = _recommended_resources_for_submit(
        db,
        node,
        roadmap,
        course,
        recommended_level=recommended_level,
        passed=passed,
        now=now,
    )
    result_payload = {
        "attempt_id": attempt_id,
        "submitted_at": now.isoformat(),
        "score_pct": score_pct,
        "best_test_score": best_score,
        "passed": passed,
        "threshold_pct": PASS_THRESHOLD_PCT,
        "new_status": new_status,
        "unlocked_next_node_ids": unlocked_ids,
        "weak_topics": ([] if passed else weak_topics),
        "recommended_level": recommended_level,
        "question_results": question_results,
        "recommended_resources": recommended_resources,
    }
    stored_payload = {
        **result_payload,
        "seen_prompts": [q.prompt for q in questions],
    }
    status_event.result_json = json.dumps(stored_payload, ensure_ascii=False)
    db.commit()

    return {**result_payload, "submitted_at": now}


def _event_to_attempt(row: NodeStatusEvent, node: RoadmapNode) -> dict:
    if row.result_json:
        try:
            payload = json.loads(row.result_json)
            if isinstance(payload, dict):
                payload.pop("seen_prompts", None)
                payload.setdefault("attempt_id", row.id)
                payload.setdefault("submitted_at", row.created_at)
                return payload
        except ValueError:
            pass
    return {
        "attempt_id": row.id,
        "submitted_at": row.created_at,
        "score_pct": row.score_pct,
        "best_test_score": node.best_test_score,
        "passed": row.passed,
        "threshold_pct": PASS_THRESHOLD_PCT,
        "new_status": row.to_status,
        "unlocked_next_node_ids": [],
        "weak_topics": [],
        "recommended_level": (
            recommended_level_for_score(row.score_pct)
            if row.score_pct is not None
            else None
        ),
        "question_results": [],
        "recommended_resources": [],
    }


def stage_assessment_history(
    db, node: RoadmapNode, user_id: str, *, limit: int = 50
) -> list[dict]:
    """Return persisted stage assessment submissions for this learner, newest first."""
    rows = db.scalars(
        select(NodeStatusEvent)
        .where(
            NodeStatusEvent.node_id == node.id,
            NodeStatusEvent.user_id == user_id,
            NodeStatusEvent.reason == "assessment_submit",
        )
        .order_by(NodeStatusEvent.created_at.desc(), NodeStatusEvent.id.desc())
        .limit(limit)
    ).all()
    return [_event_to_attempt(row, node) for row in rows]


def latest_stage_assessment_summary(db, node: RoadmapNode, user_id: str) -> dict | None:
    """Return an anti-cheat-safe summary of the learner's latest submission, if any."""
    attempts = stage_assessment_history(db, node, user_id, limit=1)
    if not attempts:
        return None
    attempt = attempts[0]
    return {
        "attempt_id": attempt["attempt_id"],
        "submitted_at": attempt.get("submitted_at"),
        "score_pct": attempt.get("score_pct"),
        "best_test_score": attempt.get("best_test_score"),
        "passed": attempt.get("passed"),
        "threshold_pct": attempt.get("threshold_pct", PASS_THRESHOLD_PCT),
        "new_status": attempt["new_status"],
        "weak_topics": attempt.get("weak_topics") or [],
        "recommended_level": attempt.get("recommended_level"),
    }
