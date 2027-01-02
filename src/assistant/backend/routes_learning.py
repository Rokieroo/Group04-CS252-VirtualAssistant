"""Node learning sources, quoted exercises, exercise pointers and graph write contracts."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.llm import can_invoke_llm, get_client
from app.qa import answer_question, exercise_hint
from app.roadmap import (
    should_repropose_after_score,
)

from .catalog_models import ExerciseAttempt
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
    exercise_review_item,
    sync_checkpoint_score,
)
from .library_repository import (
    edit_library,
    library_items,
    personal_states,
    record_source_feedback,
)
from .llm_usage import track_llm_usage
from .material_repository import decide, node_materials
from .models import (
    Course,
    Notification,
    RoadmapNode,
    Source,
)
from .pointer_repository import pointers_for_node, review_pointer
from .rate_limit import (
    ASK_PER_DAY,
    ASK_PER_MINUTE,
    enforce_rate_limit,
    rate_limit_response,
)
from .roadmap_repository import (
    owned_node,
)
from .routes_core import _owned_roadmap
from .routes_reviews import submit_review
from .schemas import ReviewResultOut, ReviewSubmitIn

router = APIRouter(tags=["Node learning and graph"])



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
    total: int = 0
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


class ExerciseAttemptItemOut(BaseModel):
    id: str
    exercise_id: str
    response: str
    correct: bool | None
    created_at: datetime


class ExerciseAttemptsOut(BaseModel):
    node_id: str
    attempts: list[ExerciseAttemptItemOut] = Field(default_factory=list)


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


class SourceFeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_key: str = Field(min_length=1, max_length=500)
    helpful: bool
    reason: str | None = Field(default=None, max_length=500)


class SourceFeedbackOut(BaseModel):
    status: Literal["ok"] = "ok"
    hidden: bool


@router.post("/roadmap-nodes/{node_id}/sources:feedback", response_model=SourceFeedbackOut)
def source_feedback(
    node_id: str, data: SourceFeedbackIn, db: DB, user: CurrentUser, request: Request
):
    """Thumbs up/down on any source the stage page shows, ranked or curated (#432).

    A thumbs-down hides the source on this stage; catalog and web resources also keep
    the rating as resource feedback."""
    node, roadmap, course = _node(db, node_id, user.id)
    result = record_source_feedback(
        db,
        user.id,
        node,
        roadmap,
        course,
        data.source_key,
        data.helpful,
        data.reason,
        request.app.state.now(),
    )
    if result is None:
        raise HTTPException(404, "Source not available for this node")
    db.commit()
    return result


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
    limit: int = Query(10, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    node, roadmap, course = _node(db, node_id, user.id)
    now = request.app.state.now()
    result = exercises_for_node(
        db, node, roadmap, course, now, role=role, limit=limit, offset=offset
    )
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
                        Notification.roadmap_id == roadmap.id,
                        Notification.message == msg,
                        Notification.read.is_(False),
                    )
                )
                if exists is None:
                    db.add(
                        Notification(user_id=user.id, roadmap_id=roadmap.id, message=msg)
                    )
        db.commit()
    return result


@router.get("/roadmap-nodes/{node_id}/exercises/attempts", response_model=ExerciseAttemptsOut)
def list_exercise_attempts(
    node_id: str,
    db: DB,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
):
    """Return the learner's persisted exercise attempt history for this stage."""
    node, _, _ = _node(db, node_id, user.id)
    rows = db.scalars(
        select(ExerciseAttempt)
        .where(
            ExerciseAttempt.user_id == user.id,
            ExerciseAttempt.node_id == node.id,
        )
        .order_by(ExerciseAttempt.created_at.desc(), ExerciseAttempt.id.desc())
        .limit(limit)
    ).all()
    return {
        "node_id": node.id,
        "attempts": [
            {
                "id": row.id,
                "exercise_id": row.exercise_id,
                "response": row.response,
                "correct": row.correct,
                "created_at": row.created_at,
            }
            for row in rows
        ],
    }


class ExerciseRatingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: int = Field(ge=1, le=4)  # how well the learner knew it: 1 Again .. 4 Easy


@router.post(
    "/roadmap-nodes/{node_id}/exercises/{exercise_id}/reviews",
    response_model=ReviewResultOut,
    status_code=201,
)
def rate_exercise(
    node_id: str,
    exercise_id: str,
    body: ExerciseRatingIn,
    db: DB,
    user: CurrentUser,
    request: Request,
):
    """Rate a practice card quoted from the learner's own file; it then comes back in
    GET /reviews/due (#633). A catalog exercise cannot be scheduled and is not found."""
    node, roadmap, course = _node(db, node_id, user.id)
    try:
        exercise, _ = visible_exercise(
            db, node, roadmap, course, request.app.state.now(), exercise_id
        )
    except LookupError:
        raise HTTPException(404, "Exercise not found") from None
    if exercise.origin != "user_material":
        raise HTTPException(404, "Exercise not found")
    if node.type == "milestone":
        raise HTTPException(409, "graded")  # a test question is not a practice card
    tried = select(ExerciseAttempt.id).where(
        ExerciseAttempt.user_id == user.id, ExerciseAttempt.exercise_id == exercise.id
    )
    if db.scalar(tried.limit(1)) is None:
        raise HTTPException(409, "attempt_first")
    try:
        item_id = exercise_review_item(db, node, exercise)
    except IntegrityError:  # a second first rating raced this one
        db.rollback()
        raise HTTPException(409, "Review already recorded; reload and try again") from None
    return submit_review(
        item_id, ReviewSubmitIn(rating=body.rating, node_id=node.id), db, user, request
    )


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


@router.post(
    "/roadmap-nodes/{node_id}/ask",
    response_model=AnswerOut,
    responses=rate_limit_response("Ask rate limit reached"),
)
def ask(node_id: str, body: AskIn, db: DB, user: CurrentUser, request: Request):
    """Answer from the learner's own pages, every claim quoted verbatim (issue #163)."""
    node, roadmap, course = _node(db, node_id, user.id)
    now = request.app.state.now()
    if can_invoke_llm(get_client()):
        enforce_rate_limit(
            db,
            user.id,
            "ask",
            per_minute=ASK_PER_MINUTE,
            per_day=ASK_PER_DAY,
            detail="Ask rate limit reached",
            now=now,
        )
    # shortcut: BM25 is rebuilt from every page of the course per question; index
    # the pages once per upload if courses grow past a few thousand pages.
    page_snapshots = [
        {"id": p.id, "page": p.page, "file_name": p.file_name, "text": p.text}
        for p in db.scalars(select(Source).where(Source.course_id == course.id)).all()
    ]
    user_id = user.id
    # Release the read transaction before live LLM call (#704).
    db.rollback()
    with track_llm_usage(db, "ask", now):
        answer = answer_question(body.question, page_snapshots)
    reading = []
    if not answer.found:
        node, roadmap, course = _node(db, node_id, user_id)
        reading = node_sources(db, [node], roadmap, course, request.app.state.now())[
            node.id
        ]["sources"]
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
    exercise_count: int = 0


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
    node, _, course = _node(db, node_id, user.id)
    return {"node_id": node.id, "files": node_materials(db, node, course_id=course.id)}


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



from .routes_graph import (
    _EDGE_EDIT_CACHE_CAP,
    _EDGE_EDIT_WINDOW_SECONDS,
    EDGE_EDITS_PER_MINUTE,
    EdgeIn,
    LayoutIn,
    PositionIn,
    _build_roadmap_graph,
    _check_edge_rate_limit,
    _conditional_json,
    _edge_edits,
    _edge_edits_lock,
    _mark_replan_needed,
    add_edge,
    get_layout,
    get_node_subgraph,
    get_roadmap_graph,
    list_edges,
    put_layout,
    remove_edge,
)
from .routes_graph import router as graph_router

__all__ = [
    "EDGE_EDITS_PER_MINUTE",
    "_EDGE_EDIT_CACHE_CAP",
    "_EDGE_EDIT_WINDOW_SECONDS",
    "EdgeIn",
    "LayoutIn",
    "PositionIn",
    "_build_roadmap_graph",
    "_check_edge_rate_limit",
    "_conditional_json",
    "_edge_edits",
    "_edge_edits_lock",
    "_mark_replan_needed",
    "_stage_write_lock",
    "add_edge",
    "get_layout",
    "get_node_subgraph",
    "get_roadmap_graph",
    "list_edges",
    "put_layout",
    "record_attempt",
    "remove_edge",
    "router",
    "sync_checkpoint_score",
]

router.include_router(graph_router)
