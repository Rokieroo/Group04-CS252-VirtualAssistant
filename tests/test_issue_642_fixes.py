"""Regression tests for backend audit fixes in issue #642."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from assistant.backend.models import (
    Availability,
    Base,
    Course,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    User,
)
from assistant.backend.planning_service import schedule_roadmap
from assistant.backend.today_repository import today_plan


def _seed(db: Session, now: datetime):
    user = User(
        id="u-642",
        email="u642@example.com",
        password_hash="x",
        name="Audit",
        birth_year=2000,
        account_level="university",
        timezone="UTC",
    )
    course = Course(id="c-642", owner_id=user.id, title="CS101", language="en")
    roadmap = Roadmap(id="rm-642", course_id=course.id, user_id=user.id, title="CS101")
    node = RoadmapNode(
        id="n-642",
        roadmap_id=roadmap.id,
        type="topic",
        title="Intro",
        week=1,
        duration_minutes=60,
    )
    db.add_all([user, course, roadmap, node])
    db.flush()
    return user, roadmap, node


def test_schedule_roadmap_empty_tasks_returns_empty_plan(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    try:
        with Session(engine) as db:
            user, roadmap, node = _seed(db, now)
            tasks, entries, plan = schedule_roadmap(
                db, user, roadmap, [node], None, now, now, create_missing=False
            )
            assert tasks == []
            assert entries == []
            assert plan.committed is False
            assert plan.entries == []
    finally:
        engine.dispose()


def test_today_excludes_cancelled_task_and_completed_session_is_not_free_time(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'today.db').as_posix()}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    try:
        with Session(engine) as db:
            user, _, node = _seed(db, now)
            cancelled = Task(
                id="t-cancelled",
                owner_id=user.id,
                assignee_id=user.id,
                title="Cancelled",
                duration_minutes=60,
                priority=2,
                due_at=now + timedelta(days=1),
                status="cancelled",
                roadmap_node_id=node.id,
            )
            window = Availability(
                user_id=user.id,
                starts_at=now,
                ends_at=now + timedelta(hours=2),
            )
            active = Task(
                id="t-active",
                owner_id=user.id,
                assignee_id=user.id,
                title="Active",
                duration_minutes=60,
                priority=2,
                due_at=now + timedelta(days=1),
                status="pending",
                roadmap_node_id=node.id,
            )
            completed_entry = ScheduleEntry(
                user_id=user.id,
                task_id=active.id,
                starts_at=now,
                ends_at=now + timedelta(hours=1),
                status="completed",
                actual_minutes=60,
            )
            db.add_all([cancelled, active, window, completed_entry])
            db.commit()
            payload = today_plan(db, user, now.date(), now)
            assert payload.free_minutes == 60
            assert payload.total_minutes == 60
            assert len(payload.items) == 1
            assert payload.items[0].node_id == "n-642"
            assert payload.items[0].minutes == 60
    finally:
        engine.dispose()
