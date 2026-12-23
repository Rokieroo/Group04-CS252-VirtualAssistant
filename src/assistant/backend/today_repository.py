"""GET /today (#158): loads one learner's day as plain values for app.planner.today
and attaches the recommender's top sources to each study item. The decisions live
in app.planner.today (ADR 003)."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.planner import (
    DueReview,
    LearnerDay,
    StudyNode,
    TodayItem,
    minutes,
    subtract,
    today,
)
from app.planner.today import REVIEW_MINUTES
from app.roadmap import Edge, lead_weeks, prerequisites, task_due_at, task_release_at
from app.roadmap.nodes import DEFAULT_MINUTES

from .catalog_models import RoadmapEdge
from .gating_repository import DONE_STATUSES
from .models import (
    NODE_TASK_ORDER,
    Availability,
    BusyBlock,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    User,
)
from .recommendations_repository import get_or_generate_nodes_recommendations
from .roadmap_repository import node_resolved_weeks
from .routes_reviews import visible_due_cards
from .schemas import TodayItemOut, TodayOut

SOURCES_PER_ITEM = 2
MAX_REVIEWS = 24 * 60 // REVIEW_MINUTES  # more cards than a whole day can hold never fit


def today_plan(db: Session, user: User, day: date, now: datetime) -> TodayOut:
    learner, nodes, roadmaps = _learner_day(db, user, day, now)
    plan = today(learner, now)
    study_nodes = [
        nodes[item.node_id]
        for item in plan.items
        if item.kind == "study" and item.node_id in nodes
    ]
    sources_by_node = get_or_generate_nodes_recommendations(
        db,
        study_nodes,
        user.id,
        now,
        limit=SOURCES_PER_ITEM,
        roadmaps=roadmaps,
        user=user,
    )
    return TodayOut(
        day=day,
        timezone=user.timezone,
        free_minutes=plan.free_minutes,
        total_minutes=plan.total_minutes,
        items=[
            _item_out(
                item,
                sources_by_node.get(item.node_id, ()) if item.kind == "study" else (),
            )
            for item in plan.items
        ],
        deferred=[_item_out(item) for item in plan.deferred],
    )


def _learner_day(
    db: Session, user: User, day: date, now: datetime
) -> tuple[LearnerDay, dict[str, RoadmapNode], dict[str, Roadmap]]:
    """The learner's current roadmaps, due reviews and free time on ``day``."""
    zone = ZoneInfo(user.timezone)
    starts = datetime.combine(day, time.min, zone)
    ends = datetime.combine(day + timedelta(days=1), time.min, zone)
    roadmaps = _current_roadmaps(db, user.id)
    nodes = (
        list(db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id.in_(roadmaps))))
        if roadmaps
        else []
    )
    node_ids = [node.id for node in nodes]
    tasks = (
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
        }
        if node_ids
        else {}
    )
    # Weeks run from local Monday, as in the planner.
    monday = day - timedelta(days=day.weekday())
    week_starts = datetime.combine(monday, time.min, zone)
    week_ends = datetime.combine(monday + timedelta(days=7), time.min, zone)
    week = list(
        db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.status.in_(("planned", "completed")),
                ScheduleEntry.starts_at < week_ends,
                ScheduleEntry.ends_at > week_starts,
            )
        )
    )
    planned = [entry for entry in week if entry.starts_at < ends and entry.ends_at > starts]
    study_tasks = {task.id for task in tasks.values()}
    planned_tasks: dict[str, int] = defaultdict(int)
    for entry in planned:
        if entry.status == "planned":
            planned_tasks[entry.task_id] += minutes(entry.starts_at, entry.ends_at)
    resolved_by_roadmap: dict[str, dict[str, int | None]] = {}
    nodes_by_roadmap: dict[str, list[RoadmapNode]] = defaultdict(list)
    for node in nodes:
        nodes_by_roadmap[node.roadmap_id].append(node)
    for rid, rnodes in nodes_by_roadmap.items():
        resolved_by_roadmap[rid] = node_resolved_weeks(
            rnodes, term_start=roadmaps[rid].created_at
        )

    learner = LearnerDay(
        starts_at=starts,
        ends_at=ends,
        nodes=[
            _study_node(
                node,
                tasks.get(node.id),
                roadmaps[node.roadmap_id],
                planned_tasks,
                resolved_by_roadmap[node.roadmap_id].get(node.id),
                user.weekly_hours,
            )
            for node in nodes
        ],
        edges=_prerequisite_edges(db, list(roadmaps), nodes),
        reviews=[
            DueReview(card.item_id, card.due_at, card.node_id)
            # The cards the Review page shows, so Today never announces hidden ones (#580).
            for card in db.scalars(
                visible_due_cards(select(ReviewCard), user.id, ends)
                .order_by(ReviewCard.due_at)
                .limit(MAX_REVIEWS)
            )
        ],
        # Sessions of other tasks are work the day already holds.
        free=subtract(
            _intervals(db, Availability, user.id, starts, ends),
            _intervals(db, BusyBlock, user.id, starts, ends)
            + [
                (entry.starts_at, entry.ends_at)
                for entry in planned
                if entry.status == "completed" or entry.task_id not in study_tasks
            ],
        ),
        limit=_study_limit(
            user,
            planned,
            # An earlier session nobody checked in counts as missed, as in the planner.
            [e for e in week if e.status == "completed" or e.ends_at > min(starts, now)],
            study_tasks,
        ),
    )
    return learner, {node.id: node for node in nodes}, roadmaps


def _study_limit(
    user: User,
    day: list[ScheduleEntry],
    week: list[ScheduleEntry],
    study_tasks: set[str],
) -> int | None:
    """What the Settings limits leave for today, next to work already done or planned.
    Today's own study sessions are left out: today() places those itself."""
    own = {e.id for e in day if e.status == "planned" and e.task_id in study_tasks}

    def used(entries: list[ScheduleEntry]) -> int:
        return sum(
            e.actual_minutes if e.status == "completed" else minutes(e.starts_at, e.ends_at)
            for e in entries
            if e.id not in own
        )

    limits = []
    if user.max_daily_minutes is not None:
        limits.append(user.max_daily_minutes - used(day))
    if user.weekly_hours is not None:
        limits.append(user.weekly_hours * 60 - used(week))
    return min(limits, default=None)


def _current_roadmaps(db: Session, user_id: str) -> dict[str, Roadmap]:
    """The newest roadmap of each course; older ones were regenerated away."""
    latest: dict[str, Roadmap] = {}
    for roadmap in db.scalars(
        select(Roadmap)
        .where(Roadmap.user_id == user_id)
        .order_by(Roadmap.created_at.desc())
    ):
        latest.setdefault(roadmap.course_id, roadmap)
    return {roadmap.id: roadmap for roadmap in latest.values()}


def _study_node(
    node: RoadmapNode,
    task: Task | None,
    roadmap: Roadmap,
    planned_tasks: dict[str, int],
    resolved_week: int | None = None,
    weekly_hours: int | None = None,
) -> StudyNode:
    """Done means completed, passed, marked as studied or already known (#166, #580). A scheduled node keeps its task's
    deadline and remaining minutes; an unscheduled one counts its weeks from the
    roadmap's creation, as scheduling would, and keeps duration.py's estimate."""
    if task is not None:
        due = task.due_at
        left = task.duration_minutes - task.completed_minutes if task.status == "pending" else 0
    else:
        due = (
            task_due_at(node.due_at, node.week, roadmap.created_at, resolved_week=resolved_week)
            if (node.due_at or node.week or resolved_week)
            else None
        )
        left = node.duration_minutes or DEFAULT_MINUTES.get(node.type, DEFAULT_MINUTES["topic"])
    return StudyNode(
        id=node.id,
        title=node.title,
        kind=node.type,
        minutes=left,
        done=node.known is not None
        or node.status in DONE_STATUSES
        or (task is not None and task.status == "completed"),
        due_at=due,
        release_at=task_release_at(
            node.week,
            due,
            resolved_week=resolved_week,
            lead_weeks=lead_weeks(node, weekly_hours),
        ),
        planned_today=task is not None and task.id in planned_tasks,
        planned_minutes=planned_tasks.get(task.id, 0) if task is not None else 0,
    )


def _prerequisite_edges(
    db: Session, roadmap_ids: list[str], nodes: list[RoadmapNode]
) -> list[Edge]:
    """Stored strict edges plus each milestone's covered topics, as the graph API shows them."""
    edges = (
        [
            Edge(edge.parent_id, edge.child_id, edge.kind)
            for edge in db.scalars(
                select(RoadmapEdge).where(
                    RoadmapEdge.roadmap_id.in_(roadmap_ids), RoadmapEdge.kind == "strict"
                )
            )
        ]
        if roadmap_ids
        else []
    )
    return edges + [
        Edge(topic_id, milestone_id, "covers")
        for milestone_id, topic_ids in prerequisites(nodes).items()
        for topic_id in topic_ids
    ]


def _intervals(db: Session, model, user_id: str, starts: datetime, ends: datetime):
    """Availability or busy rows of ``user_id`` that overlap [starts, ends)."""
    return [
        (row.starts_at, row.ends_at)
        for row in db.scalars(
            select(model).where(
                model.user_id == user_id, model.starts_at < ends, model.ends_at > starts
            )
        )
    ]


def _item_out(item: TodayItem, sources=()) -> TodayItemOut:
    return TodayItemOut(
        kind=item.kind,
        title=item.title,
        minutes=item.minutes,
        reason=item.reason,
        node_id=item.node_id,
        review_item_ids=list(item.item_ids),
        sources=list(sources),
    )
