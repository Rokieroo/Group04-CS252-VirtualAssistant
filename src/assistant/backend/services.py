"""Database transactions and ownership rules shared by the API routes.

Each function loads rows, hands plain values to the pure parts in app/ and writes
the result back; the decisions themselves live in app/ (ADR 003).
"""

import logging
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from functools import wraps
from graphlib import CycleError as ScheduleCycleError
from inspect import signature
from typing import Any
from unicodedata import combining, normalize
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import delete, func, inspect, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from app.companion import (
    DAILY_CHAT_LIMIT_MINUTES,
    Companion,
    CompanionContext,
    NextSession,
    PendingTask,
    build_course_insight,
    companion_mode,
    compute_daily_chat_minutes,
    compute_triggers,
    compute_unlocks,
    girlfriend_access_state,
    girlfriend_mode_allowed,
)
from app.companion.chat import ProviderTimeout, ProviderUnavailable
from app.companion.mina import mina_language
from app.llm import get_client
from app.planner import WorkItem, build_plan, minutes
from app.roadmap import (
    MILESTONE_BUFFER_DAYS,
    prerequisites,
    task_due_at,
    task_release_at,
)
from app.safety import SAFE_REDACTION_MESSAGE, build_crisis_reply

from .catalog_models import ExerciseAttempt, NodeExercise, RoadmapEdge
from .models import (
    Availability,
    BusyBlock,
    ChatMessage,
    Course,
    Goal,
    Membership,
    NodeStatusEvent,
    Notification,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    Team,
    User,
)
from .roadmap_repository import fallback_task_week, node_resolved_weeks
from .schemas import (
    ChatOut,
    ChatRequest,
    CompanionStatusOut,
    CourseInsightsOut,
    PlanOut,
    PlanRequest,
    ReportOut,
)

REMINDER_LEAD = timedelta(minutes=15)
ROADMAP_SESSION_MINUTES = (25, 50)  # spec 10.3.4
REPLAN_DAILY_MINUTES = 120  # a replan's daily limit when the learner gives none
MAX_PLAN_HORIZON = timedelta(days=90)  # PlanRequest's limit


def serialize_schedule_changes(handler):
    """SQLite has no row locks; share the planner lock across related mutations."""
    parameters = signature(handler)

    @wraps(handler)
    def serialized(*args, **kwargs):
        arguments = parameters.bind(*args, **kwargs).arguments
        with arguments["request"].app.state.schedule_lock:
            try:
                return handler(*args, **kwargs)
            except Exception:
                arguments["db"].rollback()
                raise

    return serialized


def owned_goal(db: Session, goal_id: str, user_id: str):
    goal = db.get(Goal, goal_id)
    if goal is None or goal.owner_id != user_id:
        raise HTTPException(404, "Goal not found")
    return goal


def team_member(db: Session, team_id: str, user_id: str):
    team = db.get(Team, team_id)
    if team is None or db.get(Membership, (team_id, user_id)) is None:
        raise HTTPException(404, "Team not found")
    return team


def visible_task(db: Session, task_id: str, user_id: str, edit=False):
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    if task.team_id is not None:
        team = team_member(db, task.team_id, user_id)
        if edit and user_id not in {task.owner_id, task.assignee_id, team.owner_id}:
            raise HTTPException(
                403, "Only the creator, assignee or team owner can edit this task"
            )
    elif task.owner_id != user_id:
        raise HTTPException(404, "Task not found")
    return task


def lock_task_for_edit(db: Session, task_id: str, user_id: str, extra_assignees=()):
    task = visible_task(db, task_id, user_id, edit=True)
    original_assignee = task.assignee_id
    for assignee_id in sorted({original_assignee, *extra_assignees}):
        db.execute(
            select(User).where(User.id == assignee_id).with_for_update()
        ).scalar_one()
    current = db.scalar(
        select(Task).where(Task.id == task_id).execution_options(populate_existing=True)
    )
    if current is None:
        raise HTTPException(404, "Task not found")
    if current.assignee_id != original_assignee:
        raise HTTPException(409, "The task was reassigned; refresh and try again")
    return visible_task(db, task_id, user_id, edit=True)


def invalidate_future(
    db: Session, user_id: str, now: datetime, task_id: str | None = None
):
    query = delete(ScheduleEntry).where(
        ScheduleEntry.user_id == user_id,
        ScheduleEntry.status == "planned",
        ScheduleEntry.starts_at >= now,
    )
    if task_id is not None:
        query = query.where(ScheduleEntry.task_id == task_id)
    db.execute(query)


def make_plan(
    db: Session,
    user: User,
    data: PlanRequest,
    now: datetime,
    *,
    persist: bool | None = None,
    commit: bool | None = None,
):
    """Build a schedule proposal; optionally persist and commit it.

    By default ``data.commit`` controls both session persistence and transaction
    commit so existing callers keep their exact behavior. Callers that participate
    in a larger transaction can pass ``persist=True, commit=False`` to flush the
    new sessions and notifications without committing early.
    """
    # PostgreSQL serializes plans, check-ins and task edits on the same user row.
    db.execute(select(User).where(User.id == user.id).with_for_update()).scalar_one()
    windows = db.scalars(
        select(Availability).where(Availability.user_id == user.id)
    ).all()
    busy = db.scalars(select(BusyBlock).where(BusyBlock.user_id == user.id)).all()
    all_entries = db.scalars(
        select(ScheduleEntry).where(ScheduleEntry.user_id == user.id)
    ).all()
    expired_ids = {
        entry.id
        for entry in all_entries
        if entry.status == "planned" and entry.ends_at <= now
    }
    replaceable = [
        entry
        for entry in all_entries
        if (
            entry.status == "planned"
            and entry.starts_at >= data.starts_at
            and entry.ends_at <= data.ends_at
        )
    ]
    replaceable_ids = {entry.id for entry in replaceable}
    fixed = [
        entry
        for entry in all_entries
        if entry.id not in replaceable_ids | expired_ids and entry.status != "missed"
    ]
    planned_elsewhere: dict[str, int] = {}
    fixed_end: dict[str, datetime] = {}
    for entry in fixed:
        if entry.status == "planned":
            planned_elsewhere[entry.task_id] = planned_elsewhere.get(
                entry.task_id, 0
            ) + minutes(entry.starts_at, entry.ends_at)
            fixed_end[entry.task_id] = max(
                fixed_end.get(entry.task_id, entry.ends_at), entry.ends_at
            )
    tasks = db.scalars(_to_study(user.id)).all()
    rules = _roadmap_rules(db, tasks)
    work = [
        WorkItem(
            task.id,
            max(
                0,
                task.duration_minutes
                - task.completed_minutes
                - planned_elsewhere.get(task.id, 0),
            ),
            task.priority,
            task.due_at,
            scheduled_until=fixed_end.get(task.id),
            **rules.get(task.id, {}),
        )
        for task in tasks
    ]
    fixed_intervals = [(entry.starts_at, entry.ends_at) for entry in fixed]
    try:
        proposal = build_plan(
            work,
            [(window.starts_at, window.ends_at) for window in windows],
            [(block.starts_at, block.ends_at) for block in busy] + fixed_intervals,
            fixed_intervals,
            data,
            user.timezone,
        )
    except ScheduleCycleError as exc:
        node_of = {task.id: task.roadmap_node_id for task in tasks}
        raise HTTPException(
            409, {"code": "dependency_cycle", "path": [node_of[t] for t in exc.args[1]]}
        ) from None
    plan = PlanOut.model_validate(
        {
            "committed": False,
            "expired_sessions": len(expired_ids),
            "entries": proposal.entries,
            "unscheduled": proposal.unscheduled,
            "overloaded_weeks": proposal.overloaded_weeks,
        },
        from_attributes=True,
    )
    should_persist = data.commit if persist is None else persist
    should_commit = should_persist if commit is None else (should_persist and commit)
    if should_persist:
        if expired_ids:
            db.execute(
                update(ScheduleEntry)
                .where(ScheduleEntry.id.in_(expired_ids))
                .values(status="missed", actual_minutes=0)
            )
        if replaceable_ids:
            db.execute(
                delete(ScheduleEntry).where(ScheduleEntry.id.in_(replaceable_ids))
            )
        rows = [
            ScheduleEntry(
                user_id=user.id,
                task_id=entry.task_id,
                starts_at=entry.starts_at,
                ends_at=entry.ends_at,
            )
            for entry in plan.entries
        ]
        db.add_all(rows)
        db.flush()
        add_reminders(db, user, rows, {task.id: task.title for task in tasks})
        db.add(
            Notification(
                user_id=user.id,
                created_at=now,
                message="Your schedule has been updated. Review the new plan.",
            )
        )
        if should_commit:
            db.commit()
            plan.committed = True
        else:
            db.flush()
    return plan


def add_reminders(
    db: Session, user: User, rows: list[ScheduleEntry], titles: dict[str, str]
) -> None:
    """One reminder per flushed session, titled from ``titles`` (task id -> title).

    Reminders are written now and become visible (created_at) 15 minutes before
    the session, so reading notifications never writes. Deleting or replanning
    a session removes its reminder through the ON DELETE CASCADE foreign key.
    """
    zone = ZoneInfo(user.timezone)
    db.add_all(
        Notification(
            user_id=user.id,
            entry_id=row.id,
            created_at=row.starts_at - REMINDER_LEAD,
            message=f"{titles[row.task_id]} starts at "
            f"{row.starts_at.astimezone(zone):%H:%M} ({user.timezone}).",
        )
        for row in rows
    )


def _to_study(user_id: str):
    """Pending tasks, minus those of a concept the learner already knows (#166)."""
    return (
        select(Task)
        .outerjoin(RoadmapNode, RoadmapNode.id == Task.roadmap_node_id)
        .where(
            Task.assignee_id == user_id,
            Task.status == "pending",
            RoadmapNode.known.is_(None),
        )
    )


def _roadmap_rules(db: Session, tasks: list[Task]) -> dict[str, dict]:
    """Apply release dates, strict prerequisites, and milestone review buffers."""
    task_of = {task.roadmap_node_id: task.id for task in tasks if task.roadmap_node_id}
    if not task_of:
        return {}
    node_ids = list(task_of)
    roadmap_ids = select(RoadmapNode.roadmap_id).where(RoadmapNode.id.in_(node_ids))
    nodes = db.scalars(
        select(RoadmapNode).where(RoadmapNode.roadmap_id.in_(roadmap_ids))
    ).all()
    roadmap_starts = dict(
        db.execute(
            select(Roadmap.id, Roadmap.created_at).where(Roadmap.id.in_(roadmap_ids))
        ).all()
    )
    weeks = {node.id: node.week for node in nodes}
    by_roadmap: dict[str, list[RoadmapNode]] = defaultdict(list)
    for node in nodes:
        by_roadmap[node.roadmap_id].append(node)
    resolved_weeks: dict[str, int | None] = {}
    for rid, rnodes in by_roadmap.items():
        resolved_weeks.update(
            node_resolved_weeks(rnodes, term_start=roadmap_starts.get(rid))
        )
    coverage = prerequisites(nodes)
    strict = defaultdict(list)
    for parent, child in db.execute(
        select(RoadmapEdge.parent_id, RoadmapEdge.child_id).where(
            RoadmapEdge.roadmap_id.in_(roadmap_ids), RoadmapEdge.kind == "strict"
        )
    ):
        if parent in task_of and child in task_of:
            strict[child].append(task_of[parent])
    rules = {}
    for task in tasks:
        node_id = task.roadmap_node_id
        if node_id not in weeks:
            continue
        # Topics already done have no pending task, so they never block.
        covered_tasks = tuple(task_of[t] for t in coverage.get(node_id, []) if t in task_of)
        rules[task.id] = {
            "release_at": task_release_at(
                weeks[node_id], task.due_at, resolved_week=resolved_weeks.get(node_id)
            ),
            "depends_on": tuple(dict.fromkeys((*covered_tasks, *strict[node_id]))),
            "buffer_days": MILESTONE_BUFFER_DAYS if covered_tasks else 0,
            "buffered_dependencies": covered_tasks,
        }
    return rules


def schedule_roadmap(
    db: Session,
    user: User,
    roadmap: Roadmap,
    nodes: list[RoadmapNode],
    max_daily_minutes: int,
    starts_at: datetime | None,
    now: datetime,
    weekly_minutes: int = 10080,
    *,
    commit: bool = True,
    persist: bool | None = None,
    term_start: datetime | None = None,
    create_missing: bool = True,
) -> tuple[list[Task], list[ScheduleEntry], PlanOut]:
    """Give each node one task (reused on later calls), then plan through make_plan so
    sessions fit availability minus busy blocks and existing sessions (spec 10.4).

    A new task is due at the end of its node's week counted from ``term_start``
    (default ``now``). ``persist`` defaults to ``commit``: with both False the plan is
    only proposed in ``plan.entries``; with ``persist=True, commit=False`` the sessions
    are flushed inside the caller's transaction without committing. With
    ``create_missing=False`` only nodes that already have a task are planned, so a
    task the learner deleted is not brought back."""
    existing = {
        task.roadmap_node_id: task
        for task in db.scalars(
            select(Task).where(
                Task.owner_id == user.id,
                Task.roadmap_node_id.in_([node.id for node in nodes]),
            )
        )
    }
    base_term = term_start or now
    topic_weeks = [
        n.week
        for n in nodes
        if n.type != "milestone"
        and getattr(n, "origin", "syllabus") != "user_custom"
        and n.week is not None
    ]
    resolved = node_resolved_weeks(nodes, term_start=base_term)
    tasks = []
    for node in nodes:
        task = existing.get(node.id)
        if task is None:
            if not create_missing:
                continue
            due = task_due_at(
                node.due_at,
                node.week,
                base_term,
                resolved_week=resolved.get(node.id),
                fallback_week=fallback_task_week(node, topic_weeks),
            )
            task = Task(
                owner_id=user.id,
                assignee_id=user.id,
                title=node.title,
                description=f"Roadmap: {roadmap.title}",
                duration_minutes=max(1, node.duration_minutes or 60),
                priority=2,
                due_at=due,
                planned_due_at=due,
                roadmap_node_id=node.id,
            )
            db.add(task)
        tasks.append(task)
    db.flush()

    start = max(starts_at or now, now)
    if start.second or start.microsecond:
        start = start.replace(second=0, microsecond=0) + timedelta(minutes=1)
    latest_due = max(task.due_at for task in tasks).replace(second=0, microsecond=0)
    shortest, longest = ROADMAP_SESSION_MINUTES
    should_persist = commit if persist is None else persist
    request = PlanRequest(
        starts_at=start,
        ends_at=min(
            start + MAX_PLAN_HORIZON, max(latest_due, start + timedelta(days=1))
        ),
        min_session_minutes=shortest,
        max_session_minutes=longest,
        daily_limit_minutes=max_daily_minutes,
        weekly_limit_minutes=weekly_minutes,
        commit=should_persist,
    )
    plan = make_plan(db, user, request, now, persist=should_persist, commit=commit)
    task_ids = {task.id for task in tasks}
    sessions = db.scalars(
        select(ScheduleEntry)
        .where(ScheduleEntry.task_id.in_(task_ids), ScheduleEntry.status == "planned")
        .order_by(ScheduleEntry.starts_at)
    ).all()
    # Overloaded weeks stay plan-wide: other work shares the same week's hours.
    plan.unscheduled = [i for i in plan.unscheduled if i.task_id in task_ids]
    return tasks, list(sessions), plan


def progress_report(db: Session, user: User, start_date):
    cache = db.info.get("report_cache")
    cache_key = (user.id, user.timezone, start_date)
    generation = cache.generation if cache is not None else None
    if cache is not None:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached
    zone = ZoneInfo(user.timezone)
    start = datetime.combine(start_date, time.min, zone)
    end = start + timedelta(days=7)
    tasks = db.scalars(
        select(Task).where(
            Task.assignee_id == user.id,
            Task.status != "cancelled",
            Task.due_at >= start,
            Task.due_at < end,
        )
    ).all()
    entries = db.scalars(
        select(ScheduleEntry).where(
            ScheduleEntry.user_id == user.id,
            ScheduleEntry.starts_at < end,
            ScheduleEntry.ends_at > start,
        )
    ).all()
    # Missed sessions are counted in missed_sessions; their replanned copies would
    # otherwise count the same work twice.
    planned = sum(
        minutes(max(entry.starts_at, start), min(entry.ends_at, end))
        for entry in entries
        if entry.status != "missed"
    )
    completed = sum(
        entry.actual_minutes
        for entry in entries
        if entry.status == "completed" and start <= entry.starts_at < end
    )
    total = len(tasks)
    done = sum(task.status == "completed" for task in tasks)
    report = ReportOut(
        start_date=start_date,
        end_date=start_date + timedelta(days=6),
        total_tasks=total,
        completed_tasks=done,
        planned_minutes=planned,
        completed_minutes=completed,
        missed_sessions=sum(entry.status == "missed" for entry in entries),
        completion_percent=round(done * 100 / total) if total else 0,
    )
    if cache is not None:
        cache.put(cache_key, report, generation)
    return report


def crisis_chat_reply(
    db: Session, user: User, now: datetime, mode: str, *, vietnamese: bool
) -> ChatOut:
    """Return local crisis support, persisting only within the chat history budget."""
    crisis_text = build_crisis_reply(vietnamese=vietnamese)
    # Crisis support is always delivered, but history writes must not bypass the
    # ordinary chat budget. Recent crisis turns are also treated as retries;
    # matching raw crisis text is intentionally never retained for deduplication.
    try:
        within_chat_budget = (
            companion_daily_minutes(db, user, now) < DAILY_CHAT_LIMIT_MINUTES
        )
        if within_chat_budget:
            recent_crisis_turn = db.scalar(
                select(ChatMessage.id)
                .where(
                    ChatMessage.user_id == user.id,
                    ChatMessage.mode == mode,
                    ChatMessage.role == "assistant",
                    ChatMessage.safety_flag == 1,
                    ChatMessage.created_at >= now - timedelta(minutes=2),
                )
                .limit(1)
            )
            if recent_crisis_turn is None:
                db.add(
                    ChatMessage(
                        user_id=user.id,
                        mode=mode,
                        role="user",
                        content=SAFE_REDACTION_MESSAGE,
                        safety_flag=1,
                        created_at=now,
                    )
                )
                db.add(
                    ChatMessage(
                        user_id=user.id,
                        mode=mode,
                        role="assistant",
                        content=crisis_text,
                        safety_flag=1,
                        created_at=now + timedelta(microseconds=1),
                    )
                )
                db.commit()
    except (SQLAlchemyError, TimeoutError, OSError, RuntimeError) as exc:
        try:
            db.rollback()
        except (SQLAlchemyError, TimeoutError, OSError, RuntimeError) as rollback_exc:
            logger.warning("Failed to roll back optional crisis history: %s", rollback_exc)
        logger.warning("Failed to persist optional crisis history: %s", exc)
    return ChatOut(
        reply=crisis_text,
        provider="offline",
        fallback_reason="crisis_intervention",
        safety_flag=True,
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
    return _course_insight_facts(db, user, course_id, now)[0]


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
                select(Task).where(
                    Task.assignee_id == user.id,
                    Task.roadmap_node_id.in_(node_ids),
                )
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
            or (node.best_test_score is not None and node.best_test_score >= 70)
            or (node_pct is not None and node_pct >= 70 and enough_answers)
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
                insight, titles = _course_insight_facts(db, user, resolved_course_id, now)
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


_QUOTED_SPAN_RE = re.compile(
    r"```[\s\S]*?```|`[^`]*`|\"[^\"]*\"|“[^”]*”|(?:^|(?<!\w))['‘][^'‘’\n]*['’](?!\w)"
)
_ROADMAP_EN_PHRASE_RE = re.compile(
    r"\b(?:personalize|personalise|adjust|change|customize|customise|rebalance|update)\s+"
    r"(?:(?:my|the|this|our)\s+)?roadmap\b"
)
_ROADMAP_VI_PHRASE_RE = re.compile(
    r"\b(?:ca nhan hoa|dieu chinh|sua|thay doi|cap nhat)\s+(?:lai\s+)?lo trinh\b"
)
_ROADMAP_EN_NEGATION_RE = re.compile(
    r"\b(?:don't|dont|do not|didn't|didnt|did not|won't|wont|will not|"
    r"wouldn't|wouldnt|would not|can't|cant|cannot|can not|couldn't|couldnt|"
    r"shouldn't|shouldnt|should not|not|never|stop|avoid|cancel|without|"
    r"neither|nor|rather than|instead of)\b"
    r"|^\s*no(?:\s*,|\s+(?:need|thanks|thank you|way|longer|more)\b)"
)
_ROADMAP_VI_NEGATION_RE = re.compile(
    r"\b(?:khong|ko|dung|chua|chang|bo qua|ngung|tranh)\b"
)
_ROADMAP_META_QUESTION_RE = re.compile(
    r"\b(?:what (?:is|are|does|do|means?)|meaning of|definition of|"
    r"how (?:does|do)|why (?:does|did)|explain (?:what|how|the)|"
    r"describe (?:what|how|the)|tell me (?:what|about)|"
    r"talked about|mentioned|read about|if i|suppose i|whether (?:i|to)|"
    r"la gi|nghia la|co nghia|hoat dong (?:nhu )?the nao|the nao|lam sao|"
    r"giai thich|noi ve|nhac den|neu minh|gia su)\b"
)
_ROADMAP_REQUEST_CUE_RE = re.compile(
    r"\b(?:please|help(?:\s+me)?|can you|could you|would you|will you|"
    r"want to|need to|like to|let us|lets|let s|propose|suggest|recommend|"
    r"hay|giup(?:\s+(?:minh|em|anh|toi))?|cho\s+(?:minh|em|anh|toi)|"
    r"muon|can|nho|lam on|vui long|co the|de xuat|goi y|giup voi)\b"
)
_ROADMAP_IMPERATIVE_START_RE = re.compile(
    r"^(?:(?:hi|hey|ok|okay|mina|chao)\s*(?:mina)?\s*[,:]?\s*)?"
    r"(?:personalize|personalise|adjust|change|customize|customise|rebalance|update|"
    r"ca nhan hoa|dieu chinh|sua|thay doi|cap nhat)\b"
)
_ACTION_LABELS_VI = {
    "adjust_minutes": "Điều chỉnh thời lượng",
    "skip_known": "Đánh dấu đã biết",
    "add_foundation": "Thêm buổi nền tảng",
    "split_week": "Chia nhỏ tuần học",
    "reorder_within_week": "Sắp xếp lại trong tuần",
}


def _fold_text(text: str) -> str:
    decomposed = normalize("NFKD", (text or "").casefold().replace("đ", "d"))
    unaccented = "".join(ch for ch in decomposed if not combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", unaccented).strip()


def _has_direct_roadmap_personalize_intent(message: str) -> bool:
    """Return True only for direct, non-negated, unquoted roadmap-personalization requests."""
    cleaned = _QUOTED_SPAN_RE.sub(" ", message or "").strip()
    if not cleaned:
        return False
    for sentence in re.split(r"[.!?;:\n]+", cleaned):
        sentence = sentence.strip()
        if not sentence:
            continue
        folded = _fold_text(sentence)
        if not folded:
            continue
        has_en_phrase = bool(_ROADMAP_EN_PHRASE_RE.search(folded))
        has_vi_phrase = bool(_ROADMAP_VI_PHRASE_RE.search(folded))
        if not (has_en_phrase or has_vi_phrase):
            continue
        norm_en = sentence.casefold().replace("’", "'")
        if _ROADMAP_EN_NEGATION_RE.search(norm_en):
            continue
        # Strip trailing polite Vietnamese question particles ("... được không ạ?") before negation check.
        folded_for_vi_neg = re.sub(
            r"\b(?:duoc|dc)?\s*khong(?:\s+(?:a|nhi|nhe|vay|the))?\s*$",
            "",
            folded,
        ).strip()
        if _ROADMAP_VI_NEGATION_RE.search(folded_for_vi_neg):
            continue
        if _ROADMAP_META_QUESTION_RE.search(folded):
            continue
        if _ROADMAP_REQUEST_CUE_RE.search(folded) or _ROADMAP_IMPERATIVE_START_RE.search(folded):
            return True
    return False


def _resolve_proposal_course(
    db: Session, user: User, data: ChatRequest
) -> tuple[Course | None, list[Course]]:
    """Resolve the learner's target course or return all owned courses if ambiguous."""
    owned_courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at.desc(), Course.id.asc())
        ).all()
    )
    if not owned_courses:
        return None, []

    by_id = {c.id: c for c in owned_courses}
    explicit_id = data.course_id
    if not explicit_id and isinstance(data.context_snapshot, dict):
        snap_id = data.context_snapshot.get("course_id")
        if isinstance(snap_id, str) and snap_id.strip():
            explicit_id = snap_id.strip()

    if explicit_id and explicit_id in by_id:
        return by_id[explicit_id], owned_courses

    if len(owned_courses) == 1:
        return owned_courses[0], owned_courses

    msg_lower = (data.message or "").casefold()
    id_matches = [
        c
        for c in owned_courses
        if c.id and re.search(rf"(?<!\w){re.escape(c.id.casefold())}(?!\w)", msg_lower)
    ]
    if len(id_matches) == 1:
        return id_matches[0], owned_courses

    msg_folded = _fold_text(data.message or "")
    title_matches: list[tuple[Course, str]] = []
    for c in owned_courses:
        title_folded = _fold_text(c.title)
        if len(title_folded) >= 2 and re.search(
            rf"(?<!\w){re.escape(title_folded)}(?!\w)", msg_folded
        ):
            title_matches.append((c, title_folded))

    if len(title_matches) > 1:
        specific = [
            (c, title_folded)
            for c, title_folded in title_matches
            if not any(
                title_folded != other_title and title_folded in other_title
                for _, other_title in title_matches
            )
        ]
        if specific:
            title_matches = specific

    if len(title_matches) == 1:
        return title_matches[0][0], owned_courses

    return None, owned_courses


def _proposal_reply_language(
    message: str, user: User, course: Course | None = None
) -> str:
    """Choose Vietnamese or English for roadmap proposal formatting."""
    if mina_language(message) == "vi":
        return "vi"
    folded = _fold_text(message)
    if _ROADMAP_VI_PHRASE_RE.search(folded) or re.search(
        r"\b(?:lo trinh|khoa hoc|mon hoc|giua ky|cuoi ky|on thi|giup minh)\b",
        folded,
    ):
        return "vi"
    msg_lower = (message or "").casefold()
    if _ROADMAP_EN_PHRASE_RE.search(folded) or re.search(
        r"\b(?:roadmap|course|midterm|final|exam|please|adjust|personalize)\b",
        msg_lower,
    ):
        return "en"
    if user.account_level == "k12" or (course is not None and course.language == "vi"):
        return "vi"
    return "en"


def _localize_proposal_summary(
    raw_summary: str, course_title: str, change_count: int, lang: str
) -> str:
    summary = (raw_summary or "").strip()
    if lang != "vi":
        return summary or (
            f"Prepared {change_count} personalized adjustment(s) for {course_title}."
        )
    match = re.match(
        r"^Prepared\s+(\d+)\s+personalized adjustment\(s\)\s+for\s+(.+?)\s*(?:\(([^)]+)\))?\.?$",
        summary,
    )
    if match:
        count_str = match.group(1)
        meta = match.group(3)
        if meta:
            meta = (
                meta.replace("basic level", "trình độ cơ bản")
                .replace("intermediate level", "trình độ trung cấp")
                .replace("advanced level", "trình độ nâng cao")
                .replace("h/week", " giờ/tuần")
            )
            return (
                f"Đã chuẩn bị {count_str} điều chỉnh lộ trình cá nhân hóa cho "
                f"khóa học {course_title} ({meta})."
            )
        return (
            f"Đã chuẩn bị {count_str} điều chỉnh lộ trình cá nhân hóa cho "
            f"khóa học {course_title}."
        )
    summary_without_title = summary.replace(course_title, "").strip()
    if summary and summary_without_title and mina_language(summary_without_title) == "vi":
        return summary
    if summary:
        return (
            f"Đã chuẩn bị {change_count} điều chỉnh lộ trình cá nhân hóa cho "
            f"khóa học {course_title}: {summary}"
        )
    return (
        f"Đã chuẩn bị {change_count} điều chỉnh lộ trình cá nhân hóa cho "
        f"khóa học {course_title}."
    )


def _format_change_value(value: Any) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{k}={v}" for k, v in value.items())
    return str(value)


def _format_roadmap_proposal_reply(
    db: Session, course: Course, proposal: dict[str, Any], lang: str
) -> str:
    proposal_id = str(proposal.get("proposal_id") or "")
    changes = list(proposal.get("changes") or [])
    node_ids = [str(c.get("node_id") or "") for c in changes if c.get("node_id")]
    node_titles: dict[str, str] = {}
    if node_ids:
        for node in db.scalars(
            select(RoadmapNode).where(RoadmapNode.id.in_(node_ids))
        ):
            node_titles[node.id] = node.title

    summary_text = _localize_proposal_summary(
        str(proposal.get("summary") or ""),
        course.title,
        len(changes),
        lang,
    )
    change_lines: list[str] = []
    for idx, change in enumerate(changes):
        node_id = str(change.get("node_id") or "")
        node_title = node_titles.get(node_id)
        node_label = f"{node_title} (`{node_id}`)" if node_title else f"`{node_id}`"
        action = str(change.get("action") or "")
        from_val = change.get("from_value")
        to_val = change.get("to_value")
        value_text = (
            _format_change_value(to_val)
            if from_val is None
            else f"{_format_change_value(from_val)} -> {_format_change_value(to_val)}"
        )
        reason = str(change.get("reason") or "").strip()
        if lang == "vi":
            action_label = _ACTION_LABELS_VI.get(action, action)
            change_lines.append(
                f"[{idx}] {action_label} (`{action}`) cho {node_label}: {value_text} — {reason}"
            )
        else:
            change_lines.append(
                f"[{idx}] `{action}` on {node_label}: {value_text} — {reason}"
            )

    details = "\n".join(change_lines)
    if lang == "vi":
        return (
            f"Đề xuất lộ trình `{proposal_id}` cho khóa học {course.title} (`{course.id}`) "
            f"đã sẵn sàng: {summary_text}\n"
            f"{details}\n"
            f"Hãy xem lại từng thay đổi theo chỉ số ở trên và xác nhận qua `roadmap:accept` "
            f"(khóa học `{course.id}`, mã đề xuất `{proposal_id}`) trước khi lưu."
        )
    return (
        f"Roadmap proposal `{proposal_id}` for {course.title} (`{course.id}`) "
        f"ready: {summary_text}\n"
        f"{details}\n"
        f"Review the indexed changes above and confirm via `roadmap:accept` "
        f"(course `{course.id}`, proposal `{proposal_id}`) before saving."
    )


def companion_reply(
    db: Session,
    user: User,
    data: ChatRequest,
    companion: Companion,
    now: datetime,
    mode: str,
    now_fn: Callable[[], datetime] | None = None,
) -> ChatOut:
    """One chat turn: gather read-only facts, ask the companion, store both messages."""
    local_date = now.astimezone(ZoneInfo(user.timezone)).date()
    report = progress_report(
        db, user, local_date - timedelta(days=local_date.weekday())
    )
    tasks = db.scalars(
        _to_study(user.id).order_by(Task.priority, Task.due_at, Task.id).limit(5)
    ).all()
    next_entry = db.scalar(
        select(ScheduleEntry)
        .where(
            ScheduleEntry.user_id == user.id,
            ScheduleEntry.status == "planned",
            ScheduleEntry.ends_at > now,
        )
        .order_by(ScheduleEntry.starts_at)
        .limit(1)
    )
    history = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == user.id, ChatMessage.mode == mode)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(10)
    ).all()
    snapshot = _live_context_snapshot(db, user, data.course_id, data.context_snapshot, now)
    context = CompanionContext(
        name=user.name,
        timezone=user.timezone,
        mood=data.mood,
        mode=mode,
        personality=user.personality,
        weekly_progress=report.model_dump(mode="json"),
        pending_tasks=[
            PendingTask(
                task.title, task.due_at, task.duration_minutes - task.completed_minutes
            )
            for task in tasks
        ],
        next_session=NextSession(
            db.get(Task, next_entry.task_id).title, next_entry.starts_at
        )
        if next_entry
        else None,
        history=[(row.role, row.content) for row in reversed(history)],
        account_level=user.account_level,
        context_snapshot=snapshot,
    )
    try:
        reply = companion.reply(context, data.message, require_live=data.require_live)
    except ProviderTimeout as exc:
        raise HTTPException(504, "The chat model took too long. Please try sending your message again.") from exc
    except ProviderUnavailable as exc:
        raise HTTPException(503, "Pathly could not reach the chat model. Your message was not sent. Please try again.") from exc
    reply_text = reply.text
    if mode != "girlfriend" and _has_direct_roadmap_personalize_intent(data.message or ""):
        target_course, owned_courses = _resolve_proposal_course(db, user, data)
        if target_course is None:
            if len(owned_courses) > 1:
                lang = _proposal_reply_language(data.message, user, None)
                course_list = ", ".join(f"{c.title} (`{c.id}`)" for c in owned_courses)
                choose_note = (
                    f"B\u1ea1n c\u00f3 nhi\u1ec1u kh\u00f3a h\u1ecdc ({course_list}). "
                    "Vui l\u00f2ng nh\u1eafc l\u1ea1i y\u00eau c\u1ea7u ch\u1ec9nh s\u1eeda l\u1ed9 tr\u00ecnh \u0111\u1ea7y \u0111\u1ee7 v\u00e0 ghi r\u00f5 t\u00ean kh\u00f3a h\u1ecdc; "
                    "m\u00ecnh s\u1ebd t\u1ea1o \u0111\u1ec1 xu\u1ea5t \u0111\u1ec3 b\u1ea1n xem x\u00e9t."
                    if lang == "vi"
                    else f"You have multiple courses ({course_list}). "
                    "Which course would you like to update? "
                    "Please repeat your full roadmap request and include the course name, "
                    "so I can prepare a proposal for you to review."
                )
                reply_text = f"{reply_text}\n\n{choose_note}"
        else:
            tool = globals().get("propose_roadmap_change_tool")
            if tool is None:
                from .personalize_repository import propose_roadmap_change_tool as tool

            params = signature(tool).parameters
            # The clock lets the proposal quota be judged at admission, after its lock.
            kwargs = {
                key: value for key, value in (("now", now), ("now_fn", now_fn)) if key in params
            }
            proposal = tool(
                db, user, target_course.id, data.message, get_client(), **kwargs
            )
            if proposal and proposal.get("rate_limited"):
                lang = _proposal_reply_language(data.message, user, target_course)
                wait_seconds = int(proposal.get("retry_after") or 60)
                limit_note = (
                    f"Mình tạm thời chưa thể tạo đề xuất điều chỉnh lộ trình mới vì bạn đã chạm giới hạn tần suất. Vui lòng thử lại sau khoảng {wait_seconds} giây."
                    if lang == "vi"
                    else f"I couldn't generate a new roadmap proposal right now because your proposal rate limit was reached. Please try again in about {wait_seconds} seconds."
                )
                reply_text = f"{reply_text}\n\n{limit_note}"
            elif proposal and proposal.get("changes"):
                lang = _proposal_reply_language(data.message, user, target_course)
                proposal_note = _format_roadmap_proposal_reply(
                    db, target_course, proposal, lang
                )
                reply_text = f"{reply_text}\n\n{proposal_note}"
    db.add(
        ChatMessage(user_id=user.id, mode=mode, role="user", content=data.message, created_at=now)
    )
    db.add(
        ChatMessage(
            user_id=user.id,
            mode=mode,
            role="assistant",
            content=reply_text,
            created_at=now + timedelta(microseconds=1),
        )
    )
    db.commit()
    return ChatOut(
        reply=reply_text,
        provider=reply.provider,
        fallback_reason=reply.fallback_reason,
    )


def companion_daily_minutes(db: Session, user: User, now: datetime) -> float:
    """Compute active companion chat minutes for the user's current local day."""
    zone = ZoneInfo(user.timezone)
    local_date = now.astimezone(zone).date()
    day_start_utc = datetime.combine(local_date, time.min, zone).astimezone(UTC)
    day_end_utc = day_start_utc + timedelta(days=1)
    timestamps = list(
        db.scalars(
            select(ChatMessage.created_at)
            .where(
                ChatMessage.user_id == user.id,
                ChatMessage.role == "user",
                ChatMessage.safety_flag == 0,
                ChatMessage.created_at >= day_start_utc,
                ChatMessage.created_at < day_end_utc,
            )
            .order_by(ChatMessage.created_at.asc())
        ).all()
    )
    return compute_daily_chat_minutes(timestamps)


def companion_status(
    db: Session, user: User, now: datetime, girlfriend_enabled: bool
) -> CompanionStatusOut:
    """Return Mina's current mode, daily wellbeing cap, study triggers, and scene unlocks."""
    zone = ZoneInfo(user.timezone)
    local_date = now.astimezone(zone).date()
    day_start_utc = datetime.combine(local_date, time.min, zone).astimezone(UTC)
    day_end_utc = day_start_utc + timedelta(days=1)

    mode = companion_mode(user, local_date, girlfriend_enabled)
    access = girlfriend_access_state(user, local_date, girlfriend_enabled)
    daily_minutes_used = companion_daily_minutes(db, user, now)

    today_entries = list(
        db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.starts_at >= day_start_utc,
                ScheduleEntry.starts_at < day_end_utc,
            )
        ).all()
    )
    planned_today = sum(
        minutes(entry.starts_at, entry.ends_at)
        for entry in today_entries
        if entry.status != "missed"
    )
    completed_today = sum(
        entry.actual_minutes
        for entry in today_entries
        if entry.status == "completed"
    )
    daily_goal_met = (
        planned_today > 0 and completed_today >= planned_today
    ) or completed_today >= 60

    lookback_start = day_start_utc - timedelta(days=60)
    completed_starts = list(
        db.scalars(
            select(ScheduleEntry.starts_at).where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.status == "completed",
                ScheduleEntry.starts_at >= lookback_start,
                ScheduleEntry.starts_at < day_end_utc,
            )
        ).all()
    )
    completed_dates = {ts.astimezone(zone).date() for ts in completed_starts}
    streak_days = 0
    cursor = (
        local_date
        if local_date in completed_dates
        else (local_date - timedelta(days=1))
        if (local_date - timedelta(days=1)) in completed_dates
        else None
    )
    while cursor is not None and cursor in completed_dates:
        streak_days += 1
        cursor -= timedelta(days=1)

    missed_sessions_7d = len(
        list(
            db.scalars(
                select(ScheduleEntry.id).where(
                    ScheduleEntry.user_id == user.id,
                    ScheduleEntry.status == "missed",
                    ScheduleEntry.starts_at >= day_start_utc - timedelta(days=7),
                    ScheduleEntry.starts_at < day_end_utc,
                )
            ).all()
        )
    )

    latest_roadmaps: dict[str, str] = {}
    for roadmap in db.scalars(
        select(Roadmap)
        .where(Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc())
    ):
        latest_roadmaps.setdefault(roadmap.course_id, roadmap.id)
    roadmap_ids = list(latest_roadmaps.values())

    done_nodes = 0
    done_milestones = 0
    recent_milestone_title: str | None = None
    if roadmap_ids:
        nodes = list(
            db.scalars(
                select(RoadmapNode)
                .where(RoadmapNode.roadmap_id.in_(roadmap_ids))
                .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id.asc())
            ).all()
        )
        node_ids = [node.id for node in nodes]
        tasks_by_node = (
            {
                task.roadmap_node_id: task
                for task in db.scalars(
                    select(Task).where(
                        Task.assignee_id == user.id,
                        Task.roadmap_node_id.in_(node_ids),
                    )
                )
                if task.roadmap_node_id
            }
            if node_ids
            else {}
        )
        for node in nodes:
            task = tasks_by_node.get(node.id)
            is_done = node.known is not None or (
                task is not None and task.status == "completed"
            )
            if is_done:
                done_nodes += 1
                if node.type == "milestone":
                    done_milestones += 1
                    recent_milestone_title = node.title

    triggers = compute_triggers(
        done_nodes_recent=done_nodes,
        recent_milestone_title=recent_milestone_title,
        streak_days=streak_days,
        missed_sessions_7d=missed_sessions_7d,
        daily_goal_met=daily_goal_met,
    )
    unlocks = compute_unlocks(done_nodes, done_milestones, mode)
    return CompanionStatusOut(
        mode=mode,
        personality=user.personality,
        girlfriend_access=access,
        girlfriend_mode_allowed=bool(
            girlfriend_enabled and girlfriend_mode_allowed(user, local_date)
        ),
        daily_minutes_used=daily_minutes_used,
        daily_limit_minutes=DAILY_CHAT_LIMIT_MINUTES,
        daily_limit_reached=daily_minutes_used >= DAILY_CHAT_LIMIT_MINUTES,
        daily_goal_met=daily_goal_met,
        streak_days=streak_days,
        triggers=triggers,
        unlocks=unlocks,
    )
