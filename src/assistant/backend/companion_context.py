"""Live study-to-test insights and context snapshots for Mina companion turns."""

import logging
import sys
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, inspect, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.companion import build_course_insight
from app.roadmap import PASS_THRESHOLD_PCT

from .catalog_models import ExerciseAttempt, NodeExercise
from .models import (
    NODE_TASK_ORDER,
    Course,
    NodeStatusEvent,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    User,
)
from .schemas import CourseInsightsOut

logger = logging.getLogger(__name__)


def _insight_facts_fn():
    facade = sys.modules.get("assistant.backend.services")
    return (
        getattr(facade, "_course_insight_facts", _course_insight_facts)
        if facade is not None
        else _course_insight_facts
    )


# Mirrors exercise_repository.REQUIRED["checkpoint"] (importing it here is circular).
CHECKPOINT_REQUIRED_ANSWERS = 10


def _stage_progress_rows(db: Session, node_ids: list[str]) -> dict[str, dict]:
    """Read optional node_stage_progress rows if that table exists in the DB."""
    if not node_ids:
        return {}
    conn = db.connection()
    if not inspect(conn).has_table("node_stage_progress"):
        return {}
    placeholders = ", ".join(f":id_{i}" for i in range(len(node_ids)))
    params = {f"id_{i}": nid for i, nid in enumerate(node_ids)}
    rows = db.execute(
        text(
            "SELECT node_id, status, best_test_score, material_opened_at "
            f"FROM node_stage_progress WHERE node_id IN ({placeholders})"
        ),
        params,
    ).mappings()
    return {row["node_id"]: dict(row) for row in rows}


def course_insights(
    db: Session, user: User, course_id: str, now: datetime
) -> CourseInsightsOut:
    """Compute real-time study-to-test behavioral insights for a learner's course."""
    return _insight_facts_fn()(db, user, course_id, now)[0]


def _course_insight_facts(
    db: Session, user: User, course_id: str, now: datetime
) -> tuple[CourseInsightsOut, dict[str, str | None]]:
    """The course insight plus the titles it was phrased from, for Mina's context."""
    course = db.get(Course, course_id)
    if course is None or course.owner_id != user.id:
        raise HTTPException(404, "Course not found")

    roadmap = db.scalar(
        select(Roadmap)
        .where(Roadmap.course_id == course_id, Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc())
        .limit(1)
    )
    if roadmap is None:
        return CourseInsightsOut.model_validate(
            build_course_insight(
                course_id=course_id,
                current_week=1,
                total_stages=0,
                verified_passed_count=0,
                self_marked_count=0,
                remaining_to_pass_stage=0,
                avg_study_to_test_hours=None,
                last_test_score_pct=None,
            )
        ), {"course_title": course.title, "active_stage_title": None, "last_test_stage_title": None}

    nodes = list(
        db.scalars(
            select(RoadmapNode)
            .where(
                RoadmapNode.roadmap_id == roadmap.id,
                RoadmapNode.archived_at.is_(None),
            )
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id.asc())
        ).all()
    )
    # A learner's own topics stay out of the canonical syllabus progress (pathly-v1).
    canonical = [n for n in nodes if n.origin != "user_custom"]
    stage_nodes = [n for n in canonical if n.type == "topic"] or canonical
    node_ids = [n.id for n in stage_nodes]
    # Test metrics also count milestone checkpoints (Midterm/Final), not only topics (#409).
    metric_node_ids = [n.id for n in canonical]
    progress_by_node = _stage_progress_rows(db, node_ids)

    tasks_by_node = (
        {
            task.roadmap_node_id: task
            for task in db.scalars(
                select(Task)
                .where(
                    Task.assignee_id == user.id,
                    Task.roadmap_node_id.in_(node_ids),
                )
                .order_by(*NODE_TASK_ORDER)
            )
            if task.roadmap_node_id
        }
        if node_ids
        else {}
    )

    # Practice attempts are dropped in SQL, before the row cap, so a burst of practice
    # cannot push the learner's checkpoint attempts out of the bounded window (#409).
    any_role = (
        select(NodeExercise.node_id)
        .where(
            NodeExercise.node_id == ExerciseAttempt.node_id,
            NodeExercise.exercise_id == ExerciseAttempt.exercise_id,
        )
        .exists()
    )
    checkpoint_role = (
        select(NodeExercise.node_id)
        .where(
            NodeExercise.node_id == ExerciseAttempt.node_id,
            NodeExercise.exercise_id == ExerciseAttempt.exercise_id,
            NodeExercise.role == "checkpoint",
        )
        .exists()
    )
    test_attempt_filter = (
        ExerciseAttempt.user_id == user.id,
        ExerciseAttempt.node_id.in_(metric_node_ids),
        or_(~any_role, checkpoint_role),
    )
    attempts = (
        list(
            reversed(
                db.execute(
                    select(
                        ExerciseAttempt.node_id,
                        ExerciseAttempt.exercise_id,
                        ExerciseAttempt.correct,
                        ExerciseAttempt.created_at,
                    )
                    .where(*test_attempt_filter)
                    .order_by(ExerciseAttempt.created_at.desc(), ExerciseAttempt.id.desc())
                    .limit(1000)
                ).all()
            )
        )
        if metric_node_ids
        else []
    )
    # The first test attempt per stage comes from its own aggregate, not the bounded slice.
    first_attempt_by_node: dict[str, datetime] = (
        {
            row.node_id: row.first_at
            for row in db.execute(
                select(
                    ExerciseAttempt.node_id,
                    func.min(ExerciseAttempt.created_at).label("first_at"),
                )
                .where(*test_attempt_filter)
                .group_by(ExerciseAttempt.node_id)
            )
        }
        if metric_node_ids
        else {}
    )
    attempts_by_node: dict[str, list] = defaultdict(list)
    for attempt in attempts:
        if attempt.node_id:
            attempts_by_node[attempt.node_id].append(attempt)

    verified_passed_count = 0
    self_marked_count = 0
    active_node: RoadmapNode | None = None
    study_to_test_hours: list[float] = []

    task_ids = [task.id for task in tasks_by_node.values()]
    earliest_study_by_task: dict[str, datetime] = {}
    if task_ids:
        for entry in db.scalars(
            select(ScheduleEntry)
            .where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.task_id.in_(task_ids),
                ScheduleEntry.status == "completed",
            )
            .order_by(ScheduleEntry.starts_at.asc())
        ):
            earliest_study_by_task.setdefault(entry.task_id, entry.starts_at)

    for node in stage_nodes:
        prog = progress_by_node.get(node.id)
        task = tasks_by_node.get(node.id)
        node_attempts = attempts_by_node.get(node.id, [])
        latest_node_attempts: dict[str, object] = {}
        for a in node_attempts:
            if a.correct is not None:
                latest_node_attempts[a.exercise_id] = a
        gradable = list(latest_node_attempts.values())
        node_pct = (
            round(sum(1 for a in gradable if a.correct) * 100 / len(gradable))
            if gradable
            else None
        )
        # A milestone checkpoint only counts once its full answer set is in (#409).
        enough_answers = node.type == "topic" or len(gradable) >= CHECKPOINT_REQUIRED_ANSWERS
        is_verified = (
            (prog is not None and prog.get("status") == "verified_passed")
            or node.status == "verified_passed"
            or node.known == "tested"
            or (node.best_test_score is not None and node.best_test_score >= PASS_THRESHOLD_PCT)
            or (node_pct is not None and node_pct >= PASS_THRESHOLD_PCT and enough_answers)
        )
        is_self_marked = (
            not is_verified
            and (
                (prog is not None and prog.get("status") == "self_marked")
                or node.status == "self_marked"
                or node.known == "learner"
                or (task is not None and task.status == "completed")
            )
        )
        if is_verified:
            verified_passed_count += 1
        else:
            if is_self_marked:
                self_marked_count += 1
            # A self-marked stage is not passed yet: the learner's active stage stays
            # on the first unverified one instead of skipping past it (#409).
            if active_node is None:
                active_node = node

        opened_at = prog.get("material_opened_at") if prog else None
        if isinstance(opened_at, str):
            try:
                opened_at = datetime.fromisoformat(opened_at)
            except ValueError:
                opened_at = None
        if opened_at is None:
            opened_at = node.material_opened_at
        if opened_at is not None and opened_at.tzinfo is None:
            opened_at = opened_at.replace(tzinfo=UTC)
        if opened_at is None and task is not None:
            opened_at = earliest_study_by_task.get(task.id)
            if opened_at is not None and opened_at.tzinfo is None:
                opened_at = opened_at.replace(tzinfo=UTC)
        first_attempt_at = first_attempt_by_node.get(node.id)
        if opened_at is not None and first_attempt_at is not None:
            if first_attempt_at.tzinfo is None:
                first_attempt_at = first_attempt_at.replace(tzinfo=UTC)
            delta_hours = (first_attempt_at - opened_at).total_seconds() / 3600.0
            if delta_hours >= 0:
                study_to_test_hours.append(delta_hours)

    if active_node is None and stage_nodes:
        active_node = stage_nodes[-1]
    current_week = active_node.week if active_node and active_node.week else 1

    node_titles = {n.id: n.title for n in canonical}
    last_test_score_pct: int | None = None
    last_test_stage_title: str | None = None
    exercise_at: datetime | None = None
    latest_gradable = next((a for a in reversed(attempts) if a.correct is not None), None)
    if latest_gradable is not None:
        latest_node_id = latest_gradable.node_id
        latest_by_exercise: dict[str, object] = {}
        for a in attempts_by_node.get(latest_node_id or "", []):
            if a.correct is not None:
                latest_by_exercise[a.exercise_id] = a
        latest_group = list(latest_by_exercise.values())
        if latest_group:
            last_test_score_pct = round(
                sum(1 for a in latest_group if a.correct) * 100 / len(latest_group)
            )
            last_test_stage_title = node_titles.get(latest_node_id or "")
            exercise_at = latest_gradable.created_at
            if exercise_at is not None:
                exercise_at = (
                    exercise_at.replace(tzinfo=UTC)
                    if exercise_at.tzinfo is None
                    else exercise_at.astimezone(UTC)
                )
    if metric_node_ids:
        event_filters = [
            NodeStatusEvent.user_id == user.id,
            NodeStatusEvent.node_id.in_(metric_node_ids),
            NodeStatusEvent.score_pct.is_not(None),
        ]
        if exercise_at is not None:
            # A checkpoint reconciliation re-scores exercise answers the comparison
            # above already reads; stamped with the time of whatever request
            # triggered it, it would pass for a newer test (#388). With no exercise
            # result to compare against, it stays the fallback score (#409).
            event_filters.append(NodeStatusEvent.reason != "checkpoint_attempts")
        latest_event = db.execute(
            select(
                NodeStatusEvent.node_id,
                NodeStatusEvent.score_pct,
                NodeStatusEvent.created_at,
            )
            .where(*event_filters)
            .order_by(NodeStatusEvent.created_at.desc(), NodeStatusEvent.id.desc())
            .limit(1)
        ).first()
        if latest_event is not None:
            event_at = latest_event.created_at
            if event_at is not None:
                event_at = (
                    event_at.replace(tzinfo=UTC)
                    if event_at.tzinfo is None
                    else event_at.astimezone(UTC)
                )
            if exercise_at is None or (event_at is not None and event_at > exercise_at):
                last_test_stage_title = node_titles.get(latest_event.node_id)
                last_test_score_pct = round(latest_event.score_pct)

    avg_hours = (
        round(sum(study_to_test_hours) / len(study_to_test_hours), 1)
        if study_to_test_hours
        else None
    )
    total_stages = len(stage_nodes)
    remaining_to_pass_stage = max(0, total_stages - verified_passed_count)
    active_stage_title = active_node.title if active_node else None
    insight = CourseInsightsOut.model_validate(
        build_course_insight(
            course_id=course_id,
            current_week=current_week,
            total_stages=total_stages,
            verified_passed_count=verified_passed_count,
            self_marked_count=self_marked_count,
            remaining_to_pass_stage=remaining_to_pass_stage,
            avg_study_to_test_hours=avg_hours,
            last_test_score_pct=last_test_score_pct,
            active_stage_title=active_stage_title,
            last_test_stage_title=last_test_stage_title,
        )
    )
    return insight, {
        "course_title": course.title,
        "active_stage_title": active_stage_title,
        "last_test_stage_title": last_test_stage_title,
    }


def _live_context_snapshot(
    db: Session,
    user: User,
    course_id: str | None,
    client_snapshot: dict | None,
    now: datetime,
) -> dict:
    """Build a fresh realtime learning snapshot from DB for every Mina chat turn."""
    resolved_course_id = course_id
    if resolved_course_id is None:
        resolved_course_id = db.scalar(
            select(Course.id)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at.desc())
            .limit(1)
        )
    else:
        owned = db.scalar(
            select(Course.id).where(Course.id == resolved_course_id, Course.owner_id == user.id)
        )
        if owned is None:
            resolved_course_id = None

    snapshot: dict = {}
    if resolved_course_id is not None:
        try:
            # A savepoint keeps a failed optional read from aborting the PostgreSQL
            # transaction that still has to store this chat turn (#409).
            with db.begin_nested():
                insight, titles = _insight_facts_fn()(db, user, resolved_course_id, now)
            snapshot.update(
                {
                    "course_id": insight.course_id,
                    "course_title": titles["course_title"],
                    "active_stage_title": titles["active_stage_title"],
                    "last_test_stage_title": titles["last_test_stage_title"],
                    "current_week": insight.current_week,
                    "total_stages": insight.total_stages,
                    "verified_passed_count": insight.verified_passed_count,
                    "self_marked_count": insight.self_marked_count,
                    "remaining_to_pass_stage": insight.remaining_to_pass_stage,
                    "avg_study_to_test_hours": insight.avg_study_to_test_hours,
                    "last_test_score_pct": insight.last_test_score_pct,
                    "insight_tone": insight.tone,
                    "insight_message_vi": insight.message_vi,
                }
            )
        except SQLAlchemyError as exc:
            logger.warning("Failed to build optional course insight snapshot: %s", exc)

    try:
        with db.begin_nested():
            today = _today_agenda(db, user, now)
        if today:
            snapshot["today"] = today
    except SQLAlchemyError as exc:
        logger.warning("Failed to build optional today agenda for Mina: %s", exc)

    # Only the page the learner has open comes from the client; it never replaces the
    # server's own progress facts above.
    if isinstance(client_snapshot, dict) and client_snapshot.get("active_node_title"):
        snapshot.setdefault("active_node_title", str(client_snapshot["active_node_title"])[:200])
    return snapshot


def _today_agenda(db: Session, user: User, now: datetime, limit: int = 5) -> list[dict]:
    """Today's study sessions (the learner's local day), read live for each Mina turn."""
    zone = ZoneInfo(user.timezone)
    local_date = now.astimezone(zone).date()
    day_start = datetime.combine(local_date, time.min, zone).astimezone(UTC)
    day_end = datetime.combine(local_date + timedelta(days=1), time.min, zone).astimezone(UTC)
    rows = db.execute(
        select(ScheduleEntry.starts_at, ScheduleEntry.ends_at, ScheduleEntry.status, Task.title)
        .join(Task, Task.id == ScheduleEntry.task_id)
        .where(
            ScheduleEntry.user_id == user.id,
            ScheduleEntry.status.in_(("planned", "completed")),
            ScheduleEntry.starts_at >= day_start,
            ScheduleEntry.starts_at < day_end,
        )
        .order_by(ScheduleEntry.starts_at, ScheduleEntry.id)
        .limit(limit)
    ).all()
    agenda = []
    for starts_at, ends_at, status, title in rows:
        if starts_at.tzinfo is None:
            starts_at = starts_at.replace(tzinfo=UTC)
        if ends_at.tzinfo is None:
            ends_at = ends_at.replace(tzinfo=UTC)
        agenda.append(
            {
                "title": title[:200],
                "local_time": starts_at.astimezone(zone).strftime("%H:%M"),
                "minutes": max(0, round((ends_at - starts_at).total_seconds() / 60)),
                "status": status,
            }
        )
    return agenda
