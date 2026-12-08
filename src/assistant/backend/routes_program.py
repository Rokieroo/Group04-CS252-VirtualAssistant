"""Program Map, Course Workspace, and Stage Assessment API routes (#322, #332)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from app.llm import LLMClient, get_client

from .dependencies import DB, CurrentUser
from .formative_repository import get_or_create_stage_assessment
from .models import Course, Roadmap, RoadmapNode
from .program_repository import build_course_workspace, build_program_map
from .routes_courses import owned_course
from .schemas import CourseWorkspaceOut, ProgramMapViewOut, StageAssessmentOut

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

