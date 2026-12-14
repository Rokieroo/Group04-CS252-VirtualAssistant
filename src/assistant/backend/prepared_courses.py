"""Library prepared courses and each learner's enrollment in them (#430).

Prepared courses ship with the app (the classic TutorialCourses "Getting Started");
only the learner's enroll/leave choice is stored, so it follows them across devices.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import PreparedCourseEnrollment

PREPARED_COURSES: tuple[dict, ...] = (
    {
        "id": "builtin:getting-started:v1",
        "title": "Getting Started",
        "lessons": (
            {
                "title": "Add your syllabus",
                "text": "Open Courses. Upload PDF or DOCX, or paste syllabus text. "
                "Continue to review the extracted content.",
            },
            {
                "title": "Review before confirming",
                "text": "Use the four review tabs to correct outcomes, weeks, assessments "
                "and textbooks. Open a page citation to check the source and resolve "
                "blocking warnings before confirming.",
            },
            {
                "title": "Explore your roadmap",
                "text": "Select a week to inspect topics and milestones. Use Graph "
                "prerequisites to review or change the learning order. Cyclic "
                "prerequisites are rejected.",
            },
            {
                "title": "Plan your study time",
                "text": "After approving a roadmap, choose Add to schedule and enter weekly "
                "and daily study limits. Schedule shows sessions and any work that could "
                "not fit. The live planner needs your availability.",
            },
        ),
    },
)
_BY_ID = {course["id"]: course for course in PREPARED_COURSES}
# A learner who never chose is enrolled, as the classic UI assumed (pathly.preview...).
DEFAULT_ENROLLED = True


def _payload(course: dict, enrolled: bool) -> dict:
    return {
        "id": course["id"],
        "title": course["title"],
        "lessons": [dict(lesson) for lesson in course["lessons"]],
        "enrolled": enrolled,
    }


def list_prepared_courses(db: Session, user_id: str) -> list[dict]:
    chosen = dict(
        db.execute(
            select(
                PreparedCourseEnrollment.prepared_course_id,
                PreparedCourseEnrollment.enrolled,
            ).where(PreparedCourseEnrollment.user_id == user_id)
        ).all()
    )
    return [
        _payload(course, chosen.get(course["id"], DEFAULT_ENROLLED))
        for course in PREPARED_COURSES
    ]


def set_enrollment(
    db: Session, user_id: str, course_id: str, enrolled: bool, now: datetime
) -> dict | None:
    """Enroll in or leave a prepared course; repeating the same call changes nothing.
    ``None`` when no prepared course has this id."""
    course = _BY_ID.get(course_id)
    if course is None:
        return None
    row = db.get(PreparedCourseEnrollment, (user_id, course_id))
    if row is None:
        db.add(
            PreparedCourseEnrollment(
                user_id=user_id,
                prepared_course_id=course_id,
                enrolled=enrolled,
                updated_at=now,
            )
        )
    elif row.enrolled != enrolled:
        row.enrolled = enrolled
        row.updated_at = now
    return _payload(course, enrolled)
