"""Program Map and Course Workspace API routes (issue #322)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .dependencies import DB, CurrentUser
from .program_repository import build_course_workspace, build_program_map
from .routes_courses import owned_course
from .schemas import CourseWorkspaceOut, ProgramMapViewOut

router = APIRouter(tags=["Program Map"])


@router.get("/program-map", response_model=ProgramMapViewOut)
def get_program_map(request: Request, db: DB, user: CurrentUser):
    """Return the learner's tiered program map, up-next focus, and course edges."""
    return build_program_map(db, user, request.app.state.now())


@router.get("/courses/{course_id}/workspace", response_model=CourseWorkspaceOut)
def get_course_workspace(course_id: str, request: Request, db: DB, user: CurrentUser):
    """Return the 5-block syllabus view, ordered stages, and intra-course edges."""
    course = owned_course(db, course_id, user.id)
    return build_course_workspace(db, course, user, request.app.state.now())
