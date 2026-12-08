"""Program Map, Course Workspace, Stage Gating, and Assessment API routes (#322, #323, #332)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select

from app.llm import LLMClient, get_client

from .dependencies import DB, CurrentUser
from .formative_repository import get_or_create_stage_assessment
from .gating_repository import (
    open_stage_material,
    submit_stage_assessment,
    update_stage_progress,
)
from .models import Course, Roadmap, RoadmapNode
from .program_repository import build_course_workspace, build_program_map
from .routes_courses import owned_course
from .schemas import (
    AssessmentSubmitIn,
    AssessmentSubmitOut,
    CourseWorkspaceOut,
    ProgramMapViewOut,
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


@router.get("/courses/{course_id}/workspace", response_model=CourseWorkspaceOut)
def get_course_workspace(course_id: str, request: Request, db: DB, user: CurrentUser):
    """Return the 5-block syllabus view, ordered stages, and intra-course edges."""
    course = owned_course(db, course_id, user.id)
    return build_course_workspace(db, course, user, request.app.state.now())


@router.get("/roadmap-nodes/{node_id}/assessment", response_model=StageAssessmentOut)
def get_stage_assessment(
    node_id: str, db: DB, user: CurrentUser, llm: Annotated[LLMClient, Depends(get_client)]
):
    """Return 3-5 citation-grounded formative questions for a stage (never leaks answers)."""
    node, roadmap, course = _owned_node_context(db, node_id, user.id)
    return get_or_create_stage_assessment(db, node, roadmap, course, user, llm=llm)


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


