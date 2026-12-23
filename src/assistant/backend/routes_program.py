"""Program Map, Course Workspace, Stage Gating, and Assessment API routes (#322, #323, #332)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.llm import can_invoke_llm

from .dependencies import DB, LLM, CurrentUser
from .formative_repository import generate_practice, get_or_create_stage_assessment
from .gating_repository import (
    latest_stage_assessment_summary,
    open_stage_material,
    stage_assessment_history,
    submit_stage_assessment,
    update_stage_progress,
)
from .library_repository import open_library_item, unified_library
from .llm_usage import track_llm_usage
from .models import Course, Roadmap, RoadmapNode
from .prepared_courses import list_prepared_courses, set_enrollment
from .program_repository import (
    build_course_workspace,
    build_program_map,
    import_program_curriculum,
    propose_and_save_course_prereqs,
    will_invoke_program_import_llm,
)
from .rate_limit import (
    ASSESSMENT_GEN_PER_DAY,
    ASSESSMENT_GEN_PER_MINUTE,
    ASSESSMENT_GRADE_PER_DAY,
    ASSESSMENT_GRADE_PER_MINUTE,
    PRACTICE_PER_DAY,
    PRACTICE_PER_MINUTE,
    PROGRAM_IMPORT_PER_DAY,
    PROGRAM_IMPORT_PER_MINUTE,
    PROGRAM_PREREQS_PER_DAY,
    PROGRAM_PREREQS_PER_MINUTE,
    enforce_rate_limit,
    rate_limit_response,
)
from .routes_courses import owned_course
from .schemas import (
    AssessmentSubmitIn,
    AssessmentSubmitOut,
    CourseWorkspaceOut,
    LibraryOpenIn,
    LibraryOut,
    PracticeIn,
    PracticeOut,
    PreparedCourseOut,
    ProgramImportIn,
    ProgramMapViewOut,
    ProgramPrereqProposeOut,
    StageAssessmentHistoryOut,
    StageAssessmentOut,
    StageProgressIn,
    StageProgressOut,
)

router = APIRouter(tags=["Program Map"])


def _owned_node_context(
    db, node_id: str, user_id: str
) -> tuple[RoadmapNode, Roadmap, Course]:
    row = db.execute(
        select(RoadmapNode, Roadmap, Course)
        .join(Roadmap, RoadmapNode.roadmap_id == Roadmap.id)
        .join(Course, Roadmap.course_id == Course.id)
        .where(
            RoadmapNode.id == node_id,
            Roadmap.user_id == user_id,
            Course.owner_id == user_id,
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Roadmap node not found")
    return row[0], row[1], row[2]


@router.get("/program-map", response_model=ProgramMapViewOut)
def get_program_map(request: Request, db: DB, user: CurrentUser):
    """Return the learner's tiered program map, up-next focus, and course edges."""
    return build_program_map(db, user, request.app.state.now())


@router.post(
    "/program-map:import",
    response_model=ProgramMapViewOut,
    status_code=201,
    responses=rate_limit_response("Program import rate limit reached"),
)
def post_program_map_import(
    data: ProgramImportIn,
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
):
    """Import a multi-course curriculum table and persist cycle-free prerequisites (#329)."""
    payload = data.model_dump()
    if "language" not in data.model_fields_set:
        # The schema's "vi" default is not a choice: let the curriculum decide (#530).
        payload["language"] = None
    if will_invoke_program_import_llm(db, user, payload, llm):
        enforce_rate_limit(
            db,
            user.id,
            "program_import",
            per_minute=PROGRAM_IMPORT_PER_MINUTE,
            per_day=PROGRAM_IMPORT_PER_DAY,
            detail="Program import rate limit reached",
            now_fn=request.app.state.now,
        )
    try:
        with track_llm_usage(db, "program_import", request.app.state.now()):
            return import_program_curriculum(
                db,
                user,
                payload,
                request.app.state.now(),
                llm=llm,
            )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post(
    "/program-map/prereqs:propose",
    response_model=ProgramPrereqProposeOut,
    responses=rate_limit_response("Prerequisite proposal rate limit reached"),
)
def post_program_prereqs_propose(
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
    persist: bool = Query(True),
):
    """Infer cycle-free cross-course prerequisite edges across owned courses (#329)."""
    if can_invoke_llm(llm):
        course_count = (
            db.scalar(
                select(func.count())
                .select_from(Course)
                .where(Course.owner_id == user.id)
            )
            or 0
        )
        if course_count >= 2:
            enforce_rate_limit(
                db,
                user.id,
                "program_prereqs",
                per_minute=PROGRAM_PREREQS_PER_MINUTE,
                per_day=PROGRAM_PREREQS_PER_DAY,
                detail="Prerequisite proposal rate limit reached",
                now_fn=request.app.state.now,
            )
    with track_llm_usage(db, "program_prereqs", request.app.state.now()):
        return propose_and_save_course_prereqs(db, user, llm=llm, persist=persist)


@router.get("/courses/{course_id}/workspace", response_model=CourseWorkspaceOut)
def get_course_workspace(course_id: str, request: Request, db: DB, user: CurrentUser):
    """Return the 5-block syllabus view, ordered stages, and intra-course edges."""
    course = owned_course(db, course_id, user.id)
    return build_course_workspace(db, course, user, request.app.state.now())


@router.get(
    "/roadmap-nodes/{node_id}/assessment",
    response_model=StageAssessmentOut,
    responses=rate_limit_response("Assessment generation rate limit reached"),
)
def get_stage_assessment(
    node_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
    mode: Literal["mcq", "mixed"] = Query("mcq"),
):
    """Return 3-5 citation-grounded formative questions for a stage (never leaks answers)."""
    node, roadmap, course = _owned_node_context(db, node_id, user.id)
    now = request.app.state.now()

    def _limit_generation() -> None:
        if can_invoke_llm(llm):
            enforce_rate_limit(
                db,
                user.id,
                "assessment_gen",
                per_minute=ASSESSMENT_GEN_PER_MINUTE,
                per_day=ASSESSMENT_GEN_PER_DAY,
                detail="Assessment generation rate limit reached",
                now=now,
            )

    # Most reads serve the stored set, so only a read that generated is logged (#433).
    with track_llm_usage(db, "exercise_gen", now, keep_empty=False):
        assessment = get_or_create_stage_assessment(
            db,
            node,
            roadmap,
            course,
            user,
            llm=llm,
            mode=mode,
            now=now,
            before_generate=_limit_generation,
        )
    assessment["last_attempt"] = latest_stage_assessment_summary(db, node, user.id)
    return assessment


@router.post(
    "/roadmap-nodes/{node_id}/practice:generate",
    response_model=PracticeOut,
    responses=rate_limit_response("Practice rate limit reached"),
)
def post_practice(
    node_id: str, data: PracticeIn, request: Request, db: DB, user: CurrentUser, llm: LLM
):
    """Write a new set of cited, ungraded practice questions for a stage (#600)."""
    node, _, course = _owned_node_context(db, node_id, user.id)
    now = request.app.state.now()
    if can_invoke_llm(llm):
        enforce_rate_limit(
            db,
            user.id,
            "practice",
            per_minute=PRACTICE_PER_MINUTE,
            per_day=PRACTICE_PER_DAY,
            detail="Practice rate limit reached",
            now=now,
        )
    with track_llm_usage(db, "practice_gen", now, keep_empty=False):
        return generate_practice(
            db, node, course, user, llm=llm, avoid=data.avoid, now=now
        )


@router.get(
    "/roadmap-nodes/{node_id}/assessment/attempts",
    response_model=StageAssessmentHistoryOut,
)
def get_stage_assessment_attempts(
    node_id: str,
    db: DB,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
):
    """Return persisted stage assessment submission history for the learner."""
    node, _, _ = _owned_node_context(db, node_id, user.id)
    return {
        "node_id": node.id,
        "attempts": stage_assessment_history(db, node, user.id, limit=limit),
    }


@router.post("/roadmap-nodes/{node_id}/open", status_code=204)
def post_stage_open(node_id: str, request: Request, db: DB, user: CurrentUser):
    """Record first study-material open timestamp for study-to-test analytics."""
    node, _, _ = _owned_node_context(db, node_id, user.id)
    open_stage_material(db, node, request.app.state.now())
    return Response(status_code=204)


@router.patch("/roadmap-nodes/{node_id}/progress", response_model=StageProgressOut)
def patch_stage_progress(
    node_id: str, data: StageProgressIn, request: Request, db: DB, user: CurrentUser
):
    """Update manual stage progress while enforcing prerequisite gates and anti-downgrade."""
    node, roadmap, course = _owned_node_context(db, node_id, user.id)
    return update_stage_progress(
        db, node, roadmap, course, user, data.status, request.app.state.now()
    )


@router.post(
    "/roadmap-nodes/{node_id}/assessment:submit",
    response_model=AssessmentSubmitOut,
    responses={
        409: {
            "description": (
                "The answers do not match the stage's current questions "
                "(detail `assessment_changed`); reload the assessment and submit again"
            )
        }
    },
)
def post_stage_assessment_submit(
    node_id: str, data: AssessmentSubmitIn, request: Request, db: DB, user: CurrentUser, llm: LLM
):
    """Grade stage quiz (>= 80%), update FSRS & gating states, unlock dependents."""
    node, roadmap, course = _owned_node_context(db, node_id, user.id)
    now = request.app.state.now()

    def _allow_model(calls: int) -> bool:
        try:
            enforce_rate_limit(
                db,
                user.id,
                "assessment_grade",
                per_minute=ASSESSMENT_GRADE_PER_MINUTE,
                per_day=ASSESSMENT_GRADE_PER_DAY,
                detail="Assessment grading rate limit reached",
                now=now,
                units=calls,
            )
        except HTTPException as exc:
            if exc.status_code != 429:
                raise
            return False  # grade offline: a finished test must not be lost (#625)
        return True

    with track_llm_usage(db, "assessment_grade", now, keep_empty=False):
        return submit_stage_assessment(
            db,
            node,
            roadmap,
            course,
            user,
            [item.model_dump() for item in data.answers],
            now,
            llm=llm,
            allow_model=_allow_model,
        )


@router.get("/library", response_model=LibraryOut, tags=["Library"])
def get_unified_library(
    request: Request,
    db: DB,
    user: CurrentUser,
    course_id: str | None = Query(None),
    kind: Literal["textbook", "user_material", "external"] | None = Query(None),
    level: Literal["basic", "intermediate", "advanced"] | None = Query(None),
    format: str | None = Query(None),
):
    """Unified Tab-2 library ordered user_material -> textbook -> free open OER."""
    if course_id is not None:
        owned_course(db, course_id, user.id)
        course_ids = [course_id]
    else:
        course_ids = list(
            db.scalars(select(Course.id).where(Course.owner_id == user.id))
        )
    items = unified_library(
        db,
        user,
        request.app.state.now(),
        course_ids=course_ids,
        kind=kind,
        level=level,
        fmt=format,
    )
    return {"items": items}


@router.post("/library/{item_id}:open", status_code=204, tags=["Library"])
def post_library_open(
    item_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: LibraryOpenIn | None = None,
):
    """Record study material open timestamp from the unified Library tab."""
    ok = open_library_item(
        db,
        user,
        item_id,
        request.app.state.now(),
        node_id=data.node_id if data else None,
    )
    if not ok:
        raise HTTPException(404, "Library item not found")
    return Response(status_code=204)


@router.get(
    "/prepared-courses", response_model=list[PreparedCourseOut], tags=["Library"]
)
def get_prepared_courses(db: DB, user: CurrentUser):
    """Courses that ship with the Library (Getting Started) and the learner's enrollment (#430)."""
    return list_prepared_courses(db, user.id)


def _enroll(db, user_id: str, course_id: str, enrolled: bool, now) -> dict:
    for attempt in (1, 2):
        result = set_enrollment(db, user_id, course_id, enrolled, now)
        if result is None:
            raise HTTPException(404, "Prepared course not found")
        try:
            db.commit()
            return result
        except IntegrityError:
            # Another request stored the first choice at the same moment: apply ours on it.
            db.rollback()
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


@router.put(
    "/prepared-courses/{course_id}/enrollment",
    response_model=PreparedCourseOut,
    tags=["Library"],
)
def enroll_prepared_course(course_id: str, request: Request, db: DB, user: CurrentUser):
    """Enroll in a prepared course. Idempotent: enrolling twice is not an error."""
    return _enroll(db, user.id, course_id, True, request.app.state.now())


@router.delete(
    "/prepared-courses/{course_id}/enrollment",
    response_model=PreparedCourseOut,
    tags=["Library"],
)
def leave_prepared_course(course_id: str, request: Request, db: DB, user: CurrentUser):
    """Leave a prepared course. Idempotent: leaving twice is not an error."""
    return _enroll(db, user.id, course_id, False, request.app.state.now())
