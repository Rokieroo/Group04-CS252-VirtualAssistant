"""Node learning sources, quoted exercises, exercise pointers and graph write contracts."""

import hashlib
import json
import re
import threading
from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.planner.fsrs import compute_node_mastery
from app.qa import answer_question, exercise_hint
from app.roadmap import (
    layers,
    link_outcomes,
    local_graph,
    prerequisites,
    should_repropose_after_score,
    transitive_reduction,
)

from .catalog_models import Concept, ExerciseAttempt, GraphLayout, RoadmapEdge
from .catalog_repository import node_sources
from .dependencies import DB, CurrentUser
from .exercise_repository import (
    exercises_for_node,
    material_exercises,
    record_attempt,
    review_exercise,
    visible_exercise,
)
from .gating_repository import (
    _stage_write_lock,
    compute_roadmap_stage_states,
    sync_checkpoint_score,
)
from .library_repository import edit_library, library_items, personal_states
from .material_repository import decide, node_materials
from .models import (
    Course,
    LearningOutcome,
    Notification,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    Source,
    Task,
)
from .pointer_repository import mastery_cards, pointers_for_node, review_pointer
from .roadmap_repository import (
    CycleError,
    add_roadmap_edge,
    node_resolved_weeks,
    ordered_nodes,
    owned_node,
    save_layouts,
    undated_milestone,
)
from .routes_core import _owned_roadmap
from .schemas import RoadmapGraphOut
from .syllabus_repository import latest_syllabus

router = APIRouter(tags=["Node learning and graph"])

EDGE_EDITS_PER_MINUTE = 120  # issue #103
_EDGE_EDIT_WINDOW_SECONDS = 60
_EDGE_EDIT_CACHE_CAP = 1024
# shortcut: counted per worker process, so N workers allow N x 120/min and a restart
# forgets; move to a shared store (an edge-edit log table or Redis) if edits get abused.
_edge_edits: dict[str, list[float]] = defaultdict(list)
_edge_edits_lock = threading.Lock()


def _check_edge_rate_limit(user_id: str, now_ts: float):
    cutoff = now_ts - _EDGE_EDIT_WINDOW_SECONDS
    with _edge_edits_lock:
        if len(_edge_edits) > _EDGE_EDIT_CACHE_CAP:
            stale_users = [
                uid
                for uid, timestamps in _edge_edits.items()
                if not any(t > cutoff for t in timestamps)
            ]
            for uid in stale_users:
                del _edge_edits[uid]
        recent = [t for t in _edge_edits.get(user_id, ()) if t > cutoff]
        if len(recent) >= EDGE_EDITS_PER_MINUTE:
            _edge_edits[user_id] = recent
            raise HTTPException(
                429, "Edge edit rate limit reached (120/min)", headers={"Retry-After": "60"}
            )
        _edge_edits[user_id] = [*recent, now_ts]


def _mark_replan_needed(db, user_id: str, roadmap: Roadmap) -> None:
    """Edge edits change what can be studied when: one unread nudge to replan (#65).

    The learner reads it, so it names the roadmap, never its id (#292).
    """
    # Titles are unbounded; Notification.message holds 500 characters.
    title = roadmap.title if len(roadmap.title) <= 200 else roadmap.title[:199] + "…"
    message = f"Prerequisites in “{title}” changed; replan your schedule."
    unread = db.scalar(
        select(Notification.id).where(
            Notification.user_id == user_id,
            Notification.message == message,
            Notification.read.is_(False),
        )
    )
    if unread is None:
        db.add(Notification(user_id=user_id, message=message))


class RankedSourceOut(BaseModel):
    kind: Literal["user_material", "catalog", "web"]
    id: str
    title: str
    url: str | None = None
    source_id: str | None = None
    pages: list[int] = Field(default_factory=list)
    provider: str
    institution: str | None = None
    license: str
    format: str
    duration_min: int | None = None
    verification_status: str
    personal_state: str = "none"
    score: float
    reason: str


class NodeSourceSummary(BaseModel):
    node_id: str
    status: Literal["ready", "insufficient"]
    source_count: int
    user_material_count: int


class NodeSourcesOut(NodeSourceSummary):
    sources: list[RankedSourceOut]


class SourceSummaryOut(BaseModel):
    roadmap_id: str
    nodes: list[NodeSourceSummary]


class ExerciseCitationOut(BaseModel):
    source_id: str | None
    resource_id: str | None
    title: str
    page: int | None = None
    url: str | None
    institution: str | None
    license: str

    @model_validator(mode="after")
    def _cites_one_source(self):
        # Last line of defence (#115): no question leaves the API without its source.
        if (self.source_id is None) == (self.resource_id is None):
            raise ValueError("an exercise cites exactly one source_id or resource_id")
        return self


class ExerciseOut(BaseModel):
    id: str
    origin: Literal["catalog", "user_material"]
    type: Literal["mcq", "numeric", "short", "proof", "code"]
    prompt: str | None
    choices: list[str]
    difficulty: int
    bloom_level: str
    auto_grade: bool
    location: str  # the source's own exercise number, e.g. "Exercise 3"
    citation: ExerciseCitationOut


class ExercisesOut(BaseModel):
    node_id: str
    role: Literal["practice", "checkpoint"]
    status: Literal["ready", "insufficient"]
    required: int
    count: int
    exercises: list[ExerciseOut]
    # Too few exercises: the node's verified reading to study from instead.
    sources: list[RankedSourceOut] = Field(default_factory=list)


class ReviewExerciseOut(ExerciseOut):
    answer: str | None  # the source's own answer, so the learner can check the quote
    removed: bool


class ExerciseReviewOut(BaseModel):
    node_id: str
    exercises: list[ReviewExerciseOut]


class ExerciseReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    removed: bool


class AttemptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response: str = Field(min_length=1, max_length=4000)


class AttemptOut(BaseModel):
    id: str
    exercise_id: str
    mode: Literal["auto", "self_check"]
    correct: bool | None
    source_answer: str | None  # the source's own answer or worked solution, quoted
    solution_ref: str | None
    location: str
    citation: ExerciseCitationOut


def _node(db, node_id, user_id):
    try:
        return owned_node(db, node_id, user_id)
    except LookupError:
        raise HTTPException(404, "Node not found") from None


@router.get("/concepts/{node_id}/sources", response_model=NodeSourcesOut)
def sources(
    node_id: str,
    db: DB,
    user: CurrentUser,
    request: Request,
    limit: int = Query(5, ge=1, le=5),
):
    node, roadmap, course = _node(db, node_id, user.id)
    result = node_sources(
        db, [node], roadmap, course, request.app.state.now(), limit=limit
    )[node.id]
    states = personal_states(db, node.id)
    for source in result["sources"]:
        source["personal_state"] = states.get(source["id"], "none")
    return result


class LibraryEdit(BaseModel):
    source_key: str = Field(min_length=1, max_length=500)
    state: Literal["pinned", "hidden", "none"] | None = None
    note: str | None = Field(default=None, max_length=2000)


class LibraryItem(BaseModel):
    url: str | None = None
    page: int | None = None
    node_id: str
    node_title: str
    course_id: str
    course_title: str
    roadmap_id: str
    source_key: str
    title: str
    state: str
    note: str


@router.get(
    "/me/library",
    response_model=list[LibraryItem],
    deprecated=True,
)
def personal_library(db: DB, user: CurrentUser, request: Request):
    return library_items(db, user.id, request.app.state.now())


@router.patch(
    "/concepts/{node_id}/library",
    status_code=204,
    deprecated=True,
)
def edit_personal_source(
    node_id: str, data: LibraryEdit, db: DB, user: CurrentUser, request: Request
):
    node, roadmap, course = _node(db, node_id, user.id)
    now = request.app.state.now()
    if not edit_library(db, node, roadmap, course, data.source_key, data.state, data.note, now):
        raise HTTPException(404, "Source not available for this node")
    db.commit()


@router.get("/roadmaps/{roadmap_id}/sources:summary", response_model=SourceSummaryOut)
def summary(roadmap_id: str, db: DB, user: CurrentUser, request: Request):
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap_id))
    )
    values = node_sources(
        db, nodes, roadmap, db.get(Course, roadmap.course_id), request.app.state.now()
    )
    return {
        "roadmap_id": roadmap_id,
        "nodes": [
            {k: v for k, v in value.items() if k != "sources"}
            for value in values.values()
        ],
    }


@router.get("/roadmap-nodes/{node_id}/exercises", response_model=ExercisesOut)
def exercises(
    node_id: str,
    db: DB,
    user: CurrentUser,
    request: Request,
    role: Literal["practice", "checkpoint"] = "practice",
    limit: int = Query(10, ge=1, le=50),
):
    node, roadmap, course = _node(db, node_id, user.id)
    now = request.app.state.now()
    result = exercises_for_node(db, node, roadmap, course, now, role=role, limit=limit)
    if result["status"] == "insufficient":
        result["sources"] = node_sources(db, [node], roadmap, course, now)[node.id]["sources"]
    return result


@router.get("/roadmap-nodes/{node_id}/exercises:review", response_model=ExerciseReviewOut)
def list_exercise_review(node_id: str, db: DB, user: CurrentUser, request: Request):
    """Exercises quoted from the learner's own material on this node, removed ones too,
    so a wrong quote can be taken out before it is practised (#226)."""
    node, roadmap, course = _node(db, node_id, user.id)
    now = request.app.state.now()
    return {"node_id": node.id, "exercises": material_exercises(db, node, roadmap, course, now)}


@router.put(
    "/roadmap-nodes/{node_id}/exercises/{exercise_id}/review",
    response_model=ReviewExerciseOut,
)
def set_exercise_review(
    node_id: str,
    exercise_id: str,
    data: ExerciseReviewIn,
    db: DB,
    user: CurrentUser,
    request: Request,
):
    """Remove one quote of the learner's material from practice, or bring it back."""
    node, roadmap, course = _node(db, node_id, user.id)
    now = request.app.state.now()
    try:
        result = review_exercise(
            db, node, roadmap, course, now, exercise_id, removed=data.removed
        )
    except LookupError:
        raise HTTPException(404, "Exercise not found") from None
    db.commit()
    return result


@router.post(
    "/roadmap-nodes/{node_id}/exercises/{exercise_id}/attempts",
    response_model=AttemptOut,
    status_code=201,
)
def attempt(
    node_id: str,
    exercise_id: str,
    body: AttemptIn,
    db: DB,
    user: CurrentUser,
    request: Request,
):
    """Mark an answer against the source's own key; no model writes or judges one."""
    node, roadmap, course = _node(db, node_id, user.id)
    with _stage_write_lock(db, node):
        now = request.app.state.now()
        prev_gradable = list(
            db.scalars(
                select(ExerciseAttempt.correct).where(
                    ExerciseAttempt.user_id == user.id,
                    ExerciseAttempt.node_id == node.id,
                    ExerciseAttempt.correct.is_not(None),
                )
            )
        )
        prev_pct = (
            round(sum(1 for ok in prev_gradable if ok) * 100 / len(prev_gradable))
            if prev_gradable
            else None
        )
        try:
            result = record_attempt(
                db,
                node,
                roadmap,
                course,
                now,
                exercise_id,
                user.id,
                body.response,
            )
        except LookupError:
            raise HTTPException(404, "Exercise not found") from None
        if result.get("correct") is not None:
            sync_checkpoint_score(
                db, node, user.id, now, roadmap=roadmap, course=course
            )
            new_gradable = [*prev_gradable, bool(result["correct"])]
            new_pct = round(sum(1 for ok in new_gradable if ok) * 100 / len(new_gradable))
            if should_repropose_after_score(prev_pct, new_pct):
                title = node.title if len(node.title) <= 120 else node.title[:119] + "…"
                msg = (
                    f"Test score ({new_pct}%) on “{title}” suggests reviewing a new "
                    "personalized roadmap proposal."
                )
                exists = db.scalar(
                    select(Notification.id).where(
                        Notification.user_id == user.id,
                        Notification.message == msg,
                        Notification.read.is_(False),
                    )
                )
                if exists is None:
                    db.add(Notification(user_id=user.id, message=msg))
        db.commit()
    return result


class PointerReviewOut(BaseModel):
    rating: int
    reviewed_at: datetime
    due_at: datetime


class ExercisePointerOut(BaseModel):
    """Where to do a source's own exercises; never the exercises themselves (#227)."""

    id: str
    provider: str
    title: str
    url: str
    section: str  # e.g. "chapter 2"
    exercises: str  # e.g. "the Review Questions"
    license: str
    license_name: str
    license_url: str | None
    no_ai_ingest: bool
    review: PointerReviewOut | None  # the learner's latest self-assessment


class ExercisePointersOut(BaseModel):
    node_id: str
    pointers: list[ExercisePointerOut]


class PointerReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: int = Field(ge=1, le=4)  # the learner's own confidence: 1 Again .. 4 Easy


@router.get("/roadmap-nodes/{node_id}/exercise-pointers", response_model=ExercisePointersOut)
def exercise_pointers(node_id: str, db: DB, user: CurrentUser):
    """Exercises in sources we may only link to, for the learner to do there."""
    node, _, _ = _node(db, node_id, user.id)
    return {"node_id": node.id, "pointers": pointers_for_node(db, node, user.id)}


@router.post(
    "/roadmap-nodes/{node_id}/exercise-pointers/{pointer_id}/reviews",
    response_model=ExercisePointerOut,
    status_code=201,
)
def review_exercise_pointer(
    node_id: str,
    pointer_id: str,
    body: PointerReviewIn,
    db: DB,
    user: CurrentUser,
    request: Request,
):
    """Mark a pointer's exercises done with a self-rated confidence; it is scheduled
    like any review card and counts toward the node's mastery."""
    node, _, _ = _node(db, node_id, user.id)
    try:
        result = review_pointer(
            db, node, pointer_id, user.id, body.rating, request.app.state.now()
        )
        db.commit()
    except LookupError:
        raise HTTPException(404, "Exercise pointer not found") from None
    except IntegrityError:  # a second submit raced this one for the same card
        db.rollback()
        raise HTTPException(409, "Review already recorded; reload and try again") from None
    return result


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1000)


class AnswerCitationOut(BaseModel):
    source_id: str
    page: int | None
    quote: str
    file_name: str | None


class AnswerOut(BaseModel):
    answer: str
    found: bool
    citations: list[AnswerCitationOut]
    # Only when nothing was found: the node's verified reading instead (issue #163).
    sources: list[RankedSourceOut] = Field(default_factory=list)
    provider: Literal["llm", "offline"] = "offline"
    fallback_reason: str | None = None


class HintIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: int = Field(1, ge=1, le=3)


class HintOut(BaseModel):
    exercise_id: str
    level: int
    content: str
    refused: bool
    reason: str | None
    citation: ExerciseCitationOut


@router.post("/roadmap-nodes/{node_id}/ask", response_model=AnswerOut)
def ask(node_id: str, body: AskIn, db: DB, user: CurrentUser, request: Request):
    """Answer from the learner's own pages, every claim quoted verbatim (issue #163)."""
    node, roadmap, course = _node(db, node_id, user.id)
    # shortcut: BM25 is rebuilt from every page of the course per question; index
    # the pages once per upload if courses grow past a few thousand pages.
    pages = db.scalars(select(Source).where(Source.course_id == course.id)).all()
    answer = answer_question(body.question, pages)
    reading = (
        []
        if answer.found
        else node_sources(db, [node], roadmap, course, request.app.state.now())[node.id][
            "sources"
        ]
    )
    return {
        "answer": answer.text,
        "found": answer.found,
        "citations": [vars(citation) for citation in answer.citations],
        "sources": reading,
        "provider": answer.provider,
        "fallback_reason": answer.fallback_reason,
    }


@router.post(
    "/roadmap-nodes/{node_id}/exercises/{exercise_id}/hints", response_model=HintOut
)
def hint(
    node_id: str,
    exercise_id: str,
    body: HintIn,
    db: DB,
    user: CurrentUser,
    request: Request,
):
    """The next rung of the hint ladder; a milestone's checkpoint never gets a solution."""
    node, roadmap, course = _node(db, node_id, user.id)
    now = request.app.state.now()
    try:
        exercise, view = visible_exercise(db, node, roadmap, course, now, exercise_id)
    except LookupError:
        raise HTTPException(404, "Exercise not found") from None
    attempts = db.scalars(
        select(ExerciseAttempt)
        .where(
            ExerciseAttempt.user_id == user.id,
            ExerciseAttempt.exercise_id == exercise.id,
        )
        .order_by(ExerciseAttempt.created_at)
    ).all()
    reading = None
    if body.level == 1:
        ranked = node_sources(db, [node], roadmap, course, now)[node.id]["sources"]
        reading = ranked[0]["title"] if ranked else None
    result = exercise_hint(
        exercise,
        view["citation"],
        level=body.level,
        graded=node.type == "milestone",  # checkpoints are taken at milestones (#115)
        attempts=attempts,
        concept=node.title,
        reading=reading,
    )
    return {"exercise_id": exercise.id, **vars(result), "citation": view["citation"]}


class MaterialIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attached: bool


class MaterialPageOut(BaseModel):
    source_id: str
    page: int
    confidence: float
    method: Literal["auto", "manual"]


class MaterialFileOut(BaseModel):
    file_name: str
    status: Literal["attached", "suggested"]
    pages: list[MaterialPageOut]


class NodeMaterialsOut(BaseModel):
    node_id: str
    files: list[MaterialFileOut]


def _course_page(db, course, source_id) -> Source:
    source = db.get(Source, source_id)
    if source is None or source.course_id != course.id:
        raise HTTPException(404, "Source not found")  # never reveal others' material
    return source


@router.get("/roadmap-nodes/{node_id}/materials", response_model=NodeMaterialsOut)
def list_materials(node_id: str, db: DB, user: CurrentUser):
    """The learner's own pages on this node: attached, then those awaiting one tap."""
    node, _, _ = _node(db, node_id, user.id)
    return {"node_id": node.id, "files": node_materials(db, node)}


@router.post("/roadmap-nodes/{node_id}/materials", status_code=201)
def attach_material(node_id: str, data: MaterialIn, db: DB, user: CurrentUser):
    node, _, course = _node(db, node_id, user.id)
    source = _course_page(db, course, data.source_id)
    decide(db, node, source, attached=True, owner_id=user.id)
    db.commit()
    return {"node_id": node_id, "source_id": source.id, "pages": [source.page]}


@router.put(
    "/roadmap-nodes/{node_id}/materials/{source_id}", response_model=MaterialPageOut
)
def decide_material(
    node_id: str, source_id: str, data: DecisionIn, db: DB, user: CurrentUser
):
    """One tap: confirm a suggested page for this node, or reject it for good."""
    node, _, course = _node(db, node_id, user.id)
    source = _course_page(db, course, source_id)
    row = decide(db, node, source, attached=data.attached, owner_id=user.id)
    db.commit()
    return {
        "source_id": source.id,
        "page": source.page,
        "confidence": row.confidence,
        "method": row.method,
    }


def _build_roadmap_graph(
    db: DB, roadmap_id: str, user_id: str, now: datetime, *, reduce: bool = False
) -> dict:
    roadmap = _owned_roadmap(db, roadmap_id, user_id)
    course = db.get(Course, roadmap.course_id)
    nodes = list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap_id)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
        )
    )
    if not nodes:
        return {"nodes": [], "edges": []}

    resolved = node_resolved_weeks(nodes, term_start=roadmap.created_at)
    nodes = ordered_nodes(nodes, resolved)
    node_ids = [n.id for n in nodes]
    task_status = dict(
        db.execute(
            select(Task.roadmap_node_id, Task.status).where(
                Task.owner_id == user_id,
                Task.roadmap_node_id.in_(node_ids),
            )
        ).all()
    )

    concept_ids = [n.concept_id for n in nodes if n.concept_id]
    concept_pages = (
        dict(
            db.execute(
                select(Concept.id, Concept.source_pages).where(Concept.id.in_(concept_ids))
            ).all()
        )
        if concept_ids
        else {}
    )

    syllabus = latest_syllabus(db, course.id)
    outcomes = (
        {
            o.id: o.description or o.code
            for o in db.scalars(
                select(LearningOutcome).where(
                    LearningOutcome.syllabus_id == syllabus.id
                )
            )
        }
        if syllabus
        else {}
    )
    outcomes_of = link_outcomes({n.title for n in nodes if n.type == "topic"}, outcomes)

    # One bulk read for every node, the same one GET sources:summary makes (#102).
    sources_by_node = node_sources(db, nodes, roadmap, course, now)

    # Plain dicts: the route's response_model validates them once (300 nodes and ~1.4k
    # edges validated twice took most of the p95 budget, issue #103).
    edges = [
        dict(row)
        for row in db.execute(
            select(
                RoadmapEdge.parent_id.label("parent"),
                RoadmapEdge.child_id.label("child"),
                RoadmapEdge.kind,
                RoadmapEdge.origin,
                RoadmapEdge.confidence,
                RoadmapEdge.reason,
            ).where(RoadmapEdge.roadmap_id == roadmap_id)
        ).mappings()
    ] + [
        {
            "parent": topic_id,
            "child": milestone_id,
            "kind": "covers",
            "origin": "milestone_covers",
            "confidence": 1.0,
            "reason": "Milestone covers topic",
        }
        for milestone_id, topic_ids in prerequisites(nodes).items()
        for topic_id in topic_ids
    ]
    layer_of = layers(
        [
            {
                "id": node.id,
                "type": node.type,
                "week": node.week,
                # An undated milestone goes after every topic layer, not at its fallback week.
                "resolved_week": None if undated_milestone(node) else resolved.get(node.id),
            }
            for node in nodes
        ],
        edges,
    )

    # Calculate mastery per node for the current user (issue #162, UC-11)
    cards = list(
        db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user_id,
                ReviewCard.node_id.in_(node_ids),
            )
        )
    )
    # A self-assessed exercise pointer is a card too (#227): its newest review on each node.
    cards += mastery_cards(db, user_id, node_ids)
    # Only nodes with cards; the rest read as 0.0 below, as compute_node_mastery([]) does.
    cards_by_node: dict[str, list] = defaultdict(list)
    for c in cards:
        cards_by_node[c.node_id].append(c)
    mastery_by_node = {
        nid: compute_node_mastery(node_cards, now)
        for nid, node_cards in cards_by_node.items()
    }

    strict_edges = [
        (edge["parent"], edge["child"])
        for edge in edges
        if edge["kind"] == "strict"
    ]
    _, gate_locks, effective_statuses = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=task_status,
        gating_mode=course.gating_mode if course is not None else "strict",
    )

    graph_nodes = []
    for node in nodes:
        summary = sources_by_node.get(node.id, {})
        unified_mastery = max(
            mastery_by_node.get(node.id, 0.0),
            round((node.best_test_score or 0.0) / 100.0, 4),
        )
        graph_nodes.append(
            {
                "id": node.id,
                "type": node.type,
                "title": node.title,
                "week": node.week,
                "resolved_week": resolved.get(node.id),
                "origin": node.origin,
                "source_page": node.source_page,
                "est_minutes": node.duration_minutes,
                "due_at": node.due_at,
                "outcome_ids": outcomes_of.get(node.title, []),
                "source_pages": json.loads(concept_pages.get(node.concept_id) or "[]"),
                "status": task_status.get(node.id, "pending"),
                "stage_status": effective_statuses.get(node.id, node.status),
                "gate_locked": gate_locks.get(node.id, False),
                "best_test_score": node.best_test_score,
                "source_count": summary.get("source_count", 0),
                "user_material_count": summary.get("user_material_count", 0),
                "sources_status": summary.get("status", "insufficient"),
                "layer": layer_of[node.id],
                "mastery": unified_mastery,
                "known": node.known,
            }
        )

    return {
        "nodes": graph_nodes,
        "edges": transitive_reduction(nodes, edges) if reduce else edges,
    }


# RFC 9110: an entity-tag is [W/] and a quoted string without quotes, commas allowed.
_ENTITY_TAG = re.compile(r'(?:W/)?("[^"]*")')


def _conditional_json(request: Request, model: type[BaseModel], payload) -> Response:
    """``payload`` validated as ``model``, tagged so an unchanged copy costs a 304 (#232).

    The tag hashes the bytes, so it changes exactly when the response does, mastery
    included, which moves with time. ``no-cache`` makes the browser ask every time, and
    it turns a 304 back into its stored 200 for ``fetch``.
    """
    body = model.model_validate(payload).model_dump_json().encode()
    etag = f'"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    field = request.headers.get("if-none-match", "").strip()
    if field == "*" or etag in _ENTITY_TAG.findall(field):  # weak tags match too
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@router.get(
    "/roadmaps/{roadmap_id}/graph",
    response_model=RoadmapGraphOut,
    responses={304: {"description": "The graph is unchanged since the ETag sent"}},
)
def get_roadmap_graph(
    roadmap_id: str,
    db: DB,
    user: CurrentUser,
    request: Request,
    reduce: bool = Query(False),
):
    """Retrieve full course roadmap graph (issue #103, spec 8, UC-03)."""
    graph = _build_roadmap_graph(
        db, roadmap_id, user.id, request.app.state.now(), reduce=reduce
    )
    return _conditional_json(request, RoadmapGraphOut, graph)


@router.get("/roadmap-nodes/{node_id}/graph", response_model=RoadmapGraphOut)
def get_node_subgraph(
    node_id: str,
    db: DB,
    user: CurrentUser,
    request: Request,
    depth: int = Query(2, ge=1, le=5),
    direction: Literal["ancestors", "descendants", "both"] = Query("both"),
):
    """Retrieve local subgraph centered on a roadmap node (issue #97, #103)."""
    _, roadmap, _ = _node(db, node_id, user.id)
    graph = _build_roadmap_graph(db, roadmap.id, user.id, request.app.state.now())
    kept, edges = local_graph(
        graph["nodes"], graph["edges"], node_id, depth=depth, direction=direction
    )
    kept = set(kept)
    return {"nodes": [n for n in graph["nodes"] if n["id"] in kept], "edges": edges}


class EdgeIn(BaseModel):
    """``parent``/``child`` as in spec 8; the older ``parent_id``/``child_id`` still parse."""

    model_config = ConfigDict(extra="forbid")
    parent_id: str = Field(validation_alias=AliasChoices("parent", "parent_id"))
    child_id: str = Field(validation_alias=AliasChoices("child", "child_id"))
    kind: Literal["soft", "strict"] = "strict"
    reason: str = Field("", max_length=300)


@router.get("/roadmaps/{roadmap_id}/edges")
def list_edges(roadmap_id: str, db: DB, user: CurrentUser):
    _owned_roadmap(db, roadmap_id, user.id)
    return [
        {
            "parent_id": e.parent_id,
            "child_id": e.child_id,
            "kind": e.kind,
            "origin": e.origin,
            "confidence": e.confidence,
            "reason": e.reason,
        }
        for e in db.scalars(
            select(RoadmapEdge).where(RoadmapEdge.roadmap_id == roadmap_id)
        )
    ]


EDGE_ERRORS = {
    409: {"description": "Dependency cycle detected"},
    429: {"description": "Rate limit exceeded"},
}


# The /edges and /layout paths predate the spec 8 /graph/... ones; ui/src/api/core.ts
# still calls them, so they stay as undocumented aliases.
@router.post(
    "/roadmaps/{roadmap_id}/graph/edges", status_code=201, responses=EDGE_ERRORS
)
@router.post("/roadmaps/{roadmap_id}/edges", status_code=201, include_in_schema=False)
def add_edge(
    roadmap_id: str, data: EdgeIn, request: Request, db: DB, user: CurrentUser
):
    """Add a prerequisite edge; one that would close a cycle is a 409 with its path."""
    _check_edge_rate_limit(user.id, request.app.state.now().timestamp())
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    try:
        edge = add_roadmap_edge(db, roadmap_id, **data.model_dump(), created_by=user.id)
        _mark_replan_needed(db, user.id, roadmap)
        db.commit()
        return {
            "parent_id": edge.parent_id,
            "child_id": edge.child_id,
            "kind": edge.kind,
            "origin": edge.origin,
            "confidence": edge.confidence,
            "reason": edge.reason,
        }
    except CycleError as exc:
        db.rollback()
        raise HTTPException(409, {"error": "cycle", "path": exc.path}) from None
    except (ValueError, LookupError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from None


@router.delete(
    "/roadmaps/{roadmap_id}/graph/edges/{parent_id}/{child_id}",
    status_code=204,
    responses={429: EDGE_ERRORS[429]},
)
@router.delete(
    "/roadmaps/{roadmap_id}/edges/{parent_id}/{child_id}",
    status_code=204,
    include_in_schema=False,
)
def remove_edge(
    roadmap_id: str,
    parent_id: str,
    child_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
):
    _check_edge_rate_limit(user.id, request.app.state.now().timestamp())
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    # Same roadmap row lock as additions; deletion cannot race a cycle check.
    db.execute(
        update(Roadmap).where(Roadmap.id == roadmap_id).values(title=Roadmap.title)
    )
    db.execute(
        delete(RoadmapEdge).where(
            RoadmapEdge.roadmap_id == roadmap_id,
            RoadmapEdge.parent_id == parent_id,
            RoadmapEdge.child_id == child_id,
        )
    )
    _mark_replan_needed(db, user.id, roadmap)
    db.commit()


class PositionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str
    x: float = Field(allow_inf_nan=False, ge=-1e7, le=1e7)
    y: float = Field(allow_inf_nan=False, ge=-1e7, le=1e7)
    pinned: bool = False


Positions = Annotated[list[PositionIn], Field(max_length=1000)]


class LayoutIn(BaseModel):
    positions: Positions


@router.put("/roadmaps/{roadmap_id}/graph/layout")
@router.put("/roadmaps/{roadmap_id}/layout", include_in_schema=False)
def put_layout(roadmap_id: str, data: Positions | LayoutIn, db: DB, user: CurrentUser):
    """Save this user's node positions: a bare list (spec 8) or the older {positions}."""
    _owned_roadmap(db, roadmap_id, user.id)
    positions = data if isinstance(data, list) else data.positions
    try:
        save_layouts(db, user.id, roadmap_id, [p.model_dump() for p in positions])
    except LookupError as error:
        _node(db, error.args[0], user.id)  # 404 unless the user owns it on another roadmap
        raise HTTPException(422, "node_outside_roadmap") from None
    db.commit()
    return {"saved": len(positions)}


@router.get("/roadmaps/{roadmap_id}/graph/layout")
@router.get("/roadmaps/{roadmap_id}/layout", include_in_schema=False)
def get_layout(roadmap_id: str, db: DB, user: CurrentUser):
    _owned_roadmap(db, roadmap_id, user.id)
    rows = db.scalars(
        select(GraphLayout)
        .join(RoadmapNode, GraphLayout.node_id == RoadmapNode.id)
        .where(GraphLayout.user_id == user.id, RoadmapNode.roadmap_id == roadmap_id)
    )
    return {
        "positions": [
            {"node_id": r.node_id, "x": r.x, "y": r.y, "pinned": r.pinned} for r in rows
        ]
    }
