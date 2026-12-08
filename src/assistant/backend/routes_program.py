"""Program Map, Course Workspace, Stage Gating, and Assessment API routes (#322, #323, #332)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import select

from .dependencies import DB, LLM, CurrentUser
from .formative_repository import get_or_create_stage_assessment
from .gating_repository import (
    compute_course_insights,
    open_stage_material,
    submit_stage_assessment,
    update_stage_progress,
)
from .library_repository import open_library_item, unified_library
from .models import Course, Roadmap, RoadmapNode
from .program_repository import (
    accept_course_roadmap_proposal,
    build_course_workspace,
    build_program_map,
    check_propose_rate_limit,
    import_program_curriculum,
    propose_and_save_course_prereqs,
    propose_course_roadmap,
    start_diagnostic_session,
    submit_diagnostic_session,
)
from .routes_courses import owned_course
from .schemas import (
    AssessmentSubmitIn,
    AssessmentSubmitOut,
    CourseInsightsOut,
    CourseWorkspaceOut,
    DiagnosticStartIn,
    DiagnosticStartOut,
    DiagnosticSubmitIn,
    DiagnosticSubmitOut,
    LibraryOpenIn,
    LibraryOut,
    ProgramImportIn,
    ProgramMapOut,
    ProgramPrereqProposeOut,
    RoadmapAcceptIn,
    RoadmapAcceptOut,
    RoadmapProposalOut,
    RoadmapProposeIn,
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


@router.get("/program-map", response_model=ProgramMapOut)
def get_program_map(request: Request, db: DB, user: CurrentUser):
    """Return the learner's tiered program map, up-next focus, and course edges."""
    return build_program_map(db, user, request.app.state.now())


@router.post("/program-map:import", response_model=ProgramMapOut, status_code=201)
def post_program_map_import(
    data: ProgramImportIn,
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
):
    """Import a multi-course curriculum table and persist cycle-free prerequisites (#329)."""
    return import_program_curriculum(
        db,
        user,
        data.model_dump(),
        request.app.state.now(),
        llm=llm,
    )


@router.post("/program-map/prereqs:propose", response_model=ProgramPrereqProposeOut)
def post_program_prereqs_propose(
    db: DB,
    user: CurrentUser,
    llm: LLM,
    persist: bool = Query(True),
):
    """Infer cycle-free cross-course prerequisite edges across owned courses (#329)."""
    return propose_and_save_course_prereqs(db, user, llm=llm, persist=persist)


@router.get("/courses/{course_id}/workspace", response_model=CourseWorkspaceOut)
def get_course_workspace(course_id: str, request: Request, db: DB, user: CurrentUser):
    """Return the 5-block syllabus view, ordered stages, and intra-course edges."""
    course = owned_course(db, course_id, user.id)
    return build_course_workspace(db, course, user, request.app.state.now())


@router.get("/roadmap-nodes/{node_id}/assessment", response_model=StageAssessmentOut)
def get_stage_assessment(node_id: str, db: DB, user: CurrentUser):
    """Return 3-5 citation-grounded formative questions for a stage (never leaks answers)."""
    node, roadmap, course = _owned_node_context(db, node_id, user.id)
    return get_or_create_stage_assessment(db, node, roadmap, course, user)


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
)
def post_stage_assessment_submit(
    node_id: str, data: AssessmentSubmitIn, request: Request, db: DB, user: CurrentUser
):
    """Grade stage quiz (>= 70%), update FSRS & gating states, unlock dependents."""
    node, roadmap, course = _owned_node_context(db, node_id, user.id)
    return submit_stage_assessment(
        db,
        node,
        roadmap,
        course,
        user,
        [item.model_dump() for item in data.answers],
        request.app.state.now(),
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
        course_id=data.course_id if data else None,
    )
    if not ok:
        raise HTTPException(404, "Library item not found")
    return Response(status_code=204)


@router.post(
    "/onboarding/diagnostic:start",
    response_model=DiagnosticStartOut,
    tags=["Onboarding"],
)
def post_diagnostic_start(
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
    data: DiagnosticStartIn,
):
    """Start Goal -> Level -> Diagnostic assessment without exposing answer keys."""
    return start_diagnostic_session(
        db,
        user,
        track=data.track,
        goal_text=data.goal_text,
        self_level=data.self_level,
        weekly_hours=data.weekly_hours,
        target_deadline=data.target_deadline,
        now=request.app.state.now(),
        llm=llm,
    )


@router.post(
    "/onboarding/diagnostic/{diagnostic_id}:submit",
    response_model=DiagnosticSubmitOut,
    tags=["Onboarding"],
)
def post_diagnostic_submit(
    diagnostic_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: DiagnosticSubmitIn,
):
    """Grade onboarding diagnostic answers and generate a personalized Tiered Program Map."""
    result = submit_diagnostic_session(
        db,
        user,
        diagnostic_id,
        [ans.model_dump() for ans in data.answers],
        request.app.state.now(),
    )
    if result is None:
        raise HTTPException(404, "Diagnostic session not found")
    return result


@router.post(
    "/courses/{course_id}/roadmap:propose",
    response_model=RoadmapProposalOut,
    responses={429: {"description": "Proposal rate limit or daily quota reached"}},
    tags=["Roadmap"],
)
def post_roadmap_propose(
    course_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
    data: RoadmapProposeIn | None = None,
):
    """Propose safe roadmap pacing/foundation personalizations without deleting syllabus topics."""
    course = owned_course(db, course_id, user.id)
    now = request.app.state.now()
    check_propose_rate_limit(db, user.id, now)
    payload = data or RoadmapProposeIn()
    out = propose_course_roadmap(
        db,
        user,
        course,
        weekly_hours=payload.weekly_hours,
        target_goal=payload.target_goal,
        current_level=payload.current_level,
        now=now,
        llm=llm,
    )
    if out is None:
        raise HTTPException(404, "Roadmap not found")
    return out


@router.post(
    "/courses/{course_id}/roadmap:accept",
    response_model=RoadmapAcceptOut,
    responses={409: {"description": "Proposal already accepted or roadmap snapshot is stale"}},
    tags=["Roadmap"],
)
def post_roadmap_accept(
    course_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: RoadmapAcceptIn,
):
    """Apply accepted roadmap personalization proposal changes cleanly."""
    course = owned_course(db, course_id, user.id)
    out = accept_course_roadmap_proposal(
        db,
        user,
        course,
        proposal_id=data.proposal_id,
        accepted_change_indices=data.accepted_change_indices,
        now=request.app.state.now(),
    )
    if out is None:
        raise HTTPException(404, "Roadmap proposal not found")
    return out


@router.get(
    "/courses/{course_id}/insights",
    response_model=CourseInsightsOut,
    tags=["Insights"],
)
def get_course_insights(
    course_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
):
    """Return Tab 3 study-to-test behavioral insights and coaching tone for a course."""
    course = owned_course(db, course_id, user.id)
    return compute_course_insights(
        db,
        user,
        course,
        request.app.state.now(),
        llm=llm,
    )

