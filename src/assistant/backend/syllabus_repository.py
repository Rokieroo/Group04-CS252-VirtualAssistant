"""Stored syllabi, and mid-term syllabus updates to a roadmap (#230).

``app.roadmap.update`` decides what changed; this module writes it. A matched node is
updated in place, so everything keyed by its id (FSRS cards and logs, mastery, notes,
pinned sources, exercises, material) stays. A dropped node is archived and its task
cancelled; an added node gets a task due in its week of the same term. Before writing,
the roadmap's nodes, edges, tasks and the learner's future sessions are saved, so the
latest update can be undone exactly. Once anything else replans those sessions, undoing
would wipe that work too, so the update can no longer be undone.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, or_, select, update

from app.planner import diff
from app.roadmap import (
    allocate_linked_durations,
    bloom_by_topic_title,
    decode_covers,
    derive_nodes,
    resolve_week,
)
from app.roadmap.nodes import DEFAULT_MINUTES, WEEK, NodeSpec
from app.roadmap.update import NodeChange, milestone_covers, propose

from .catalog_models import RoadmapEdge
from .models import (
    NODE_TASK_ORDER,
    Assessment,
    Course,
    CourseInfo,
    LearningOutcome,
    Roadmap,
    RoadmapNode,
    RoadmapUndo,
    ScheduleEntry,
    Syllabus,
    Task,
    User,
)
from .roadmap_repository import (
    persist_generated_edges,
    rebuild_week_order,
    task_week,
    undated_milestone,
)
from .schemas import PlanOut
from .services import (
    REPLAN_DAILY_MINUTES,
    add_reminders,
    invalidate_future,
    schedule_roadmap,
)

_NODE_FIELDS = (
    "title", "week", "duration_minutes", "due_at", "covers", "archived_at", "concept_id",
)
_TASK_FIELDS = ("title", "due_at", "status")
_EDGE_FIELDS = (
    "parent_id", "child_id", "kind", "origin", "confidence", "reason", "created_by",
    "created_at",
)
_SESSION_FIELDS = ("task_id", "starts_at", "ends_at")
_TIMES = frozenset({"due_at", "archived_at", "created_at", "starts_at", "ends_at"})


class StaleUndo(Exception):
    """The learner's sessions were planned again after the update; undoing it now would
    throw that plan away."""


# --- Syllabus ----------------------------------------------------------------


def latest_syllabus(db, course_id: str) -> Syllabus | None:
    return db.scalars(
        select(Syllabus)
        .where(Syllabus.course_id == course_id)
        .order_by(Syllabus.created_at.desc(), Syllabus.id.desc())
    ).first()


def sync_dated_milestone_weeks(
    db,
    course_id: str,
    term_start: str | None,
    now: datetime | None = None,
    *,
    source_refreshes: list[tuple[str, list[str]]] | None = None,
) -> list[RoadmapNode]:
    """Move each dated milestone stage to the week its assessment date now gives.

    A dated assessment's stage was placed from the term start of its time; when the
    term start changes the stage must follow, as its ``resolved_week`` does (#408).
    Only an unambiguous title match of a live syllabus milestone without its own
    deadline is moved; recomputes ``covers``, retimes milestone tasks whose deadline
    the planner still owns (``planned_due_at``) while preserving learner-edited ones,
    and replans the existing tasks of affected roadmaps inside the caller's transaction
    without committing early or recreating tasks the learner deleted.

    Source metadata for stages whose coverage changed is refreshed only when the
    caller passes no ``source_refreshes`` list. With one, ``(roadmap_id, node_ids)``
    pairs are appended so the caller can refresh them after committing, keeping live
    taxonomy and model calls out of this locked transaction.

    Locks follow the backend-wide order Roadmap -> User -> RoadmapNode. Stage writes
    from exercise submissions take the same Roadmap row first
    (``gating_repository._stage_write_lock``), so a save holding the User cannot wait
    on a milestone that a submission locked while that submission waits on the User.
    """
    syllabus = latest_syllabus(db, course_id)
    if syllabus is None or not term_start:
        return []
    weeks_by_title: dict[str, int | None] = {}
    counts: Counter[str] = Counter()
    for row in db.scalars(select(Assessment).where(Assessment.syllabus_id == syllabus.id)):
        key = (row.name or "").strip().casefold()
        counts[key] += 1
        if row.due_week is None and row.due_date:
            weeks_by_title[key] = resolve_week(None, due_date=row.due_date, term_start=term_start)
    target_roadmap_ids: set[str] = set()
    for roadmap_id, title, current_week in db.execute(
        select(RoadmapNode.roadmap_id, RoadmapNode.title, RoadmapNode.week)
        .join(Roadmap, Roadmap.id == RoadmapNode.roadmap_id)
        .where(
            Roadmap.course_id == course_id,
            RoadmapNode.type == "milestone",
            RoadmapNode.archived_at.is_(None),
            RoadmapNode.due_at.is_(None),
            RoadmapNode.origin != "user_custom",
        )
    ):
        key = (title or "").strip().casefold()
        week = weeks_by_title.get(key)
        if counts[key] == 1 and week is not None and current_week != week:
            target_roadmap_ids.add(roadmap_id)
    if not target_roadmap_ids:
        return []

    # Lock in the global order used across the backend: all target Roadmaps first
    # (in sorted id order), then all target Users (in sorted id order), before reading
    # mutable scheduling state or writing nodes, tasks, or schedule entries.
    roadmaps_by_id: dict[str, Roadmap] = {}
    for roadmap_id in sorted(target_roadmap_ids):
        db.execute(update(Roadmap).where(Roadmap.id == roadmap_id).values(title=Roadmap.title))
        roadmap = db.scalar(
            select(Roadmap)
            .where(Roadmap.id == roadmap_id)
            .execution_options(populate_existing=True)
        )
        if roadmap is not None:
            roadmaps_by_id[roadmap_id] = roadmap
    if not roadmaps_by_id:
        return []

    users_by_id: dict[str, User] = {}
    for user_id in sorted({roadmap.user_id for roadmap in roadmaps_by_id.values()}):
        user = db.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if user is not None:
            users_by_id[user_id] = user

    moved: list[RoadmapNode] = []
    roadmaps_to_replan: list[tuple[User, Roadmap]] = []
    replan_at = now or datetime.now(UTC)
    course: Course | None = None

    for roadmap in roadmaps_by_id.values():
        all_nodes = _all_nodes(db, roadmap.id, populate_existing=True)
        node_by_id = {n.id: n for n in all_nodes}
        moved_in_roadmap: list[RoadmapNode] = []
        new_weeks: dict[str, int] = {}
        for node in all_nodes:
            if (
                node.type != "milestone"
                or node.archived_at is not None
                or node.due_at is not None
                or node.origin == "user_custom"
            ):
                continue
            key = (node.title or "").strip().casefold()
            week = weeks_by_title.get(key)
            if counts[key] == 1 and week is not None and node.week != week:
                moved_in_roadmap.append(node)
                new_weeks[node.id] = week
        if not moved_in_roadmap:
            continue

        before = _matched_on(all_nodes)
        user = users_by_id.get(roadmap.user_id)
        tasks = (
            _tasks(db, user, list(node_by_id), populate_existing=True)
            if user is not None
            else {}
        )
        # The term is read from the deadlines the planner gave, so learner edits (even
        # the same shift on every task) cannot move it.
        term = _term_start(all_nodes, _planner_deadlines(tasks)) if tasks else None

        for node in moved_in_roadmap:
            node.week = new_weeks[node.id]
            moved.append(node)

        live = [n for n in all_nodes if n.archived_at is None]
        for milestone_id, topic_ids in milestone_covers(live).items():
            node_by_id[milestone_id].covers = json.dumps(topic_ids)

        db.flush()

        if rematch := _rematch(all_nodes, before):
            if source_refreshes is not None:
                source_refreshes.append((roadmap.id, [node.id for node in rematch]))
            else:
                if course is None:
                    course = db.get(Course, course_id)
                if course is not None:
                    from .catalog_repository import refresh_node_sources

                    refresh_node_sources(db, rematch, roadmap, course, replan_at)

        if tasks and user is not None:
            if term is not None:
                topic_weeks = _topic_weeks(live)
                for node in moved_in_roadmap:
                    task = tasks.get(node.id)
                    if task is None or not _planner_owns_deadline(task):
                        continue
                    new_due = term + WEEK * task_week(node, topic_weeks)
                    if task.due_at != new_due:
                        task.due_at = new_due
                        task.planned_due_at = new_due
                        invalidate_future(db, user.id, replan_at, task.id)
            db.flush()
            roadmaps_to_replan.append((user, roadmap))

    for user, roadmap in roadmaps_to_replan:
        replan(db, user, roadmap, replan_at, commit=False, persist=True, create_missing=False)
    return moved


@dataclass(frozen=True)
class _PlannerDeadline:
    due_at: datetime
    created_at: datetime | None


def _planner_deadlines(tasks: dict[str, Task]) -> dict[str, _PlannerDeadline]:
    """Each task's planner deadline where one is stored, else its current deadline."""
    return {
        node_id: _PlannerDeadline(task.planned_due_at or task.due_at, task.created_at)
        for node_id, task in tasks.items()
    }


def _planner_owns_deadline(task: Task) -> bool:
    """True when the task still has the deadline the planner gave it. Tasks from before
    ``planned_due_at`` existed have no such record, so their deadline is left alone."""
    return task.planned_due_at is not None and _as_utc(task.due_at) == _as_utc(
        task.planned_due_at
    )


def syllabus_children(db, syllabus_id: str):
    outcomes = db.scalars(
        select(LearningOutcome)
        .where(LearningOutcome.syllabus_id == syllabus_id)
        .order_by(LearningOutcome.code, LearningOutcome.id)
    ).all()
    assessments = db.scalars(
        select(Assessment)
        .where(Assessment.syllabus_id == syllabus_id)
        .order_by(Assessment.due_week.asc().nulls_last(), Assessment.name, Assessment.id)
    ).all()
    return outcomes, assessments


def syllabus_specs(db, syllabus: Syllabus) -> list[NodeSpec]:
    """The roadmap nodes a syllabus derives: its weekly topics and its assessments."""
    outcomes, assessments = syllabus_children(db, syllabus.id)
    info = db.get(CourseInfo, syllabus.course_id)
    term_start = info.term_start if info is not None else None
    # A dated assessment sits in the week its date gives from the current term start,
    # as GET .../syllabus shows it; an undated one stays undated (#320).
    return derive_nodes(
        [row.description or row.code for row in outcomes],
        [
            (
                row.name,
                row.due_week
                if row.due_week is not None
                else resolve_week(None, due_date=row.due_date, term_start=term_start),
            )
            for row in assessments
        ],
        syllabus.raw_text,
    )


def allocate_study_minutes(
    db,
    user: User,
    course_id: str,
    specs: list[NodeSpec],
    outcomes: list[LearningOutcome],
    now: datetime,
    explicit_indices: set[int] | frozenset[int] = frozenset(),
) -> list[NodeSpec]:
    """``specs`` with real study minutes, from the learner's weekly hours or the course's
    credits; the one rule for a new roadmap and for topics a syllabus update adds (#557)."""
    info = db.get(CourseInfo, course_id)
    return allocate_linked_durations(
        specs,
        explicit_indices=explicit_indices,
        weekly_hours=user.weekly_hours,
        credits=info.credits if info is not None else None,
        term_start=info.term_start if info is not None else now,
        outcome_bloom_by_title=bloom_by_topic_title(
            (spec.title for spec in specs if spec.kind == "topic"), outcomes
        ),
    )


# --- Updates -----------------------------------------------------------------


def proposed_changes(db, roadmap: Roadmap) -> list[NodeChange]:
    """What the course's latest syllabus changes in ``roadmap``; none without one."""
    syllabus = latest_syllabus(db, roadmap.course_id)
    if syllabus is None:
        return []
    # Only syllabus nodes are reconciled: a learner's own topic is never matched or dropped.
    nodes = [node for node in _all_nodes(db, roadmap.id) if node.origin != "user_custom"]
    return propose(
        [node for node in nodes if node.archived_at is None],
        [node for node in nodes if node.archived_at is not None],
        [spec for spec in syllabus_specs(db, syllabus) if spec.origin != "user_custom"],
    )


def preview(db, user: User, roadmap: Roadmap, now: datetime) -> dict:
    """The proposed changes and what accepting all of them does to the schedule.

    It applies them and plans, then rolls back: the preview is what apply would do.
    """
    changes = proposed_changes(db, roadmap)
    saved = db.get(RoadmapUndo, roadmap.id)
    result = {
        "changes": changes,
        "schedule": {"moved": [], "added": [], "dropped": []},
        "can_undo": saved is not None and _unchanged_since(db, user, saved, now),
    }
    if not changes:
        return result
    before = list(_roadmap_sessions(db, user, roadmap, now))
    apply_changes(db, user, roadmap, changes, now)
    plan = replan(db, user, roadmap, now, commit=False)
    if plan is not None:
        # Every node's task, archived and just-added ones too, for the titles.
        tasks = _tasks(db, user, [node.id for node in _all_nodes(db, roadmap.id)])
        titles = {task.id: task.title for task in tasks.values()}
        changed = diff(before, [entry for entry in plan.entries if entry.task_id in titles])
        result["schedule"] = {
            name: sorted({titles[task_id] for task_id in getattr(changed, name)})
            for name in ("moved", "added", "dropped")
        }
    db.rollback()
    return result


def apply_changes(
    db, user: User, roadmap: Roadmap, changes: list[NodeChange], now: datetime
) -> list[RoadmapNode]:
    """Write ``changes`` after saving the state they replace; returns the nodes whose
    sources must be selected again (``refresh_node_sources``).

    Planning and committing are the caller's: see ``replan``.
    """
    # Lock in the order roadmap:accept, undo and custom topics use: the roadmap, then the
    # learner's planner lock (``replan`` takes it next, in ``make_plan``), then nodes, so
    # no two of them can hold what the other waits for (#391).
    db.execute(update(Roadmap).where(Roadmap.id == roadmap.id).values(title=Roadmap.title))
    db.execute(select(User).where(User.id == user.id).with_for_update()).scalar_one()
    nodes = {node.id: node for node in _all_nodes(db, roadmap.id)}
    before = _matched_on(nodes.values())
    tasks = _tasks(db, user, list(nodes))
    _save_undo(db, user, roadmap, nodes, tasks, now)
    term = _term_start(nodes.values(), tasks)
    # The weeks each undated milestone's deadline may have been derived from, before the
    # changes move topics; deadlines written before personal topics stopped counting
    # (#360) may still carry their weeks.
    derived_before = {
        node.id: _derived_task_weeks(node, nodes.values(), legacy=_legacy_task(tasks[node.id]))
        for node in nodes.values()
        if undated_milestone(node) and node.id in tasks
    }
    retimed: list[RoadmapNode] = []
    added_topics: list[RoadmapNode] = []
    for change in changes:
        node = nodes.get(change.node_id or "")
        if node is not None and node.origin == "user_custom":
            continue
        if change.action == "drop":
            node.archived_at = now
            if (task := tasks.get(node.id)) and task.status == "pending":
                task.status = "cancelled"
                invalidate_future(db, user.id, now, task.id)
            continue
        if node is None:
            node = RoadmapNode(
                id=str(uuid4()),
                roadmap_id=roadmap.id,
                type=change.kind,
                duration_minutes=DEFAULT_MINUTES[change.kind],
            )
            db.add(node)
            nodes[node.id] = node
            if node.type == "topic":
                added_topics.append(node)
        node.title, node.week, node.archived_at = change.title, change.week, None
        if task := tasks.get(node.id):
            task.title = node.title
            if task.status == "cancelled":  # archived with its node, now back
                task.status = "pending"
            if term is not None and node.due_at is None and _planner_owns_deadline(task):
                retimed.append(node)
    db.flush()
    live = [node for node in nodes.values() if node.archived_at is None]
    if added_topics:
        syllabus = latest_syllabus(db, roadmap.course_id)
        specs = [
            NodeSpec(kind=node.type, title=node.title, week=node.week, due_at=node.due_at, id=node.id)
            for node in live
            if node.origin != "user_custom"
        ]
        outcomes = syllabus_children(db, syllabus.id)[0] if syllabus is not None else []
        # Only the new topics are timed: the learner may have planned the others already, so an
        # update can take a full course past its term total. A regenerated roadmap fits again.
        minutes = {
            spec.id: spec.duration_minutes
            for spec in allocate_study_minutes(db, user, roadmap.course_id, specs, outcomes, now)
        }
        for node in added_topics:
            node.duration_minutes = minutes[node.id]
    if term is not None:
        seen_retimed = {node.id for node in retimed}
        # An unchanged undated milestone follows the topics only while its deadline is still
        # the derived one; a deadline the learner set on its task stays.
        retimed += [
            node for node in live
            if node.id not in seen_retimed and undated_milestone(node) and node.id in tasks
            and any(
                tasks[node.id].due_at == term + WEEK * week
                for week in derived_before.get(node.id, ())
            )
        ]
        topic_weeks = _topic_weeks(live)
        for node in retimed:
            new_due = term + WEEK * task_week(node, topic_weeks)
            tasks[node.id].due_at = new_due
            tasks[node.id].planned_due_at = new_due
    for milestone_id, topic_ids in milestone_covers(live).items():
        nodes[milestone_id].covers = json.dumps(topic_ids)
    # Week order follows the new weeks; edges to archived nodes go with them.
    live_ids = [node.id for node in live]
    db.execute(
        delete(RoadmapEdge).where(
            RoadmapEdge.roadmap_id == roadmap.id,
            or_(
                RoadmapEdge.origin == "week_order",
                RoadmapEdge.parent_id.not_in(live_ids),
                RoadmapEdge.child_id.not_in(live_ids),
            ),
        )
    )
    persist_generated_edges(db, roadmap, live)
    return _rematch(nodes.values(), before)


def replan(
    db,
    user: User,
    roadmap: Roadmap,
    now: datetime,
    *,
    commit: bool,
    persist: bool | None = None,
    create_missing: bool = True,
) -> PlanOut | None:
    """Plan the rest of the term again from ``now`` (past sessions are never touched);
    None for a roadmap that was never scheduled. ``create_missing=False`` replans only
    the tasks that exist, so a task the learner deleted stays deleted.

    ``persist`` defaults to ``commit``: ``commit=True`` persists and commits,
    ``commit=False`` previews only, and ``persist=True, commit=False`` flushes the
    new sessions inside the caller's transaction without committing it."""
    nodes = list(db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap.id)))
    tasks = _tasks(db, user, [node.id for node in nodes])
    if not tasks:
        return None
    _, _, plan = schedule_roadmap(
        db, user, roadmap, nodes, REPLAN_DAILY_MINUTES, None, now,
        commit=commit, persist=persist, term_start=_term_start(nodes, tasks),
        create_missing=create_missing,
    )
    return plan


def record_schedule(db, user: User, roadmap: Roadmap, now: datetime) -> None:
    """Save the sessions an applied update planned, so undo can tell whether anything
    has planned them again since. Call after ``replan``."""
    saved = db.get(RoadmapUndo, roadmap.id)
    snapshot = json.loads(saved.snapshot)
    snapshot["after"] = [
        _fields(session, _SESSION_FIELDS)
        for session in db.scalars(select(ScheduleEntry).where(*_future(user, now)))
    ]
    saved.snapshot = _dumps(snapshot)


def undo(db, user: User, roadmap: Roadmap, now: datetime) -> list[RoadmapNode] | None:
    """Put back the nodes, edges, tasks and future sessions the latest update replaced;
    returns the nodes whose sources must be selected again, as ``apply_changes`` does.

    Nodes it added are archived, not deleted. Sessions that have started since stay, and
    so does a task finished since. None when there is nothing to undo; StaleUndo when
    the learner's sessions were planned again since the update.
    """
    saved = db.get(RoadmapUndo, roadmap.id)
    if saved is None:
        return None
    if not _unchanged_since(db, user, saved, now):
        raise StaleUndo
    snapshot = json.loads(saved.snapshot)
    nodes = _all_nodes(db, roadmap.id)
    matched = _matched_on(nodes)
    kept_custom: set[str] = set()
    for node in nodes:
        if before := snapshot["nodes"].get(node.id):
            _restore(node, before)
        elif node.origin == "user_custom":  # added by the learner since, not by the update
            if node.archived_at is None:
                kept_custom.add(node.id)
        else:
            node.archived_at = now
    for task in _tasks(db, user, [node.id for node in nodes]).values():
        if before := snapshot["tasks"].get(task.id):
            if task.status == "completed":  # finished since the update: that stays
                before = before | {"status": "completed"}
            _restore(task, before)
        elif task.status == "pending" and task.roadmap_node_id not in kept_custom:
            task.status = "cancelled"
    db.execute(delete(RoadmapEdge).where(RoadmapEdge.roadmap_id == roadmap.id))
    db.add_all(
        RoadmapEdge(roadmap_id=roadmap.id, **_parsed(edge)) for edge in snapshot["edges"]
    )
    if kept_custom:  # the snapshot's week order predates those topics
        db.flush()
        rebuild_week_order(db, roadmap, [node for node in nodes if node.archived_at is None])
    _restore_sessions(db, user, snapshot["sessions"], now)
    db.delete(saved)
    return _rematch(nodes, matched)


# --- Helpers -----------------------------------------------------------------


def _matched_on(nodes) -> dict[str, tuple]:
    """Node id -> what ``refresh_node_sources`` tags it with: its title and, for a
    milestone, the titles of the topics it covers, so renaming one of those counts."""
    titles = {node.id: node.title for node in nodes}
    return {
        node.id: (node.title, *(titles.get(i) for i in decode_covers(node.covers)))
        for node in nodes
    }


def _rematch(nodes, before: dict[str, tuple]) -> list[RoadmapNode]:
    """Live nodes that are new or whose title or covers changed since ``before``."""
    after = _matched_on(nodes)
    return [
        node for node in nodes if node.archived_at is None and before.get(node.id) != after[node.id]
    ]


def _all_nodes(db, roadmap_id: str, *, populate_existing: bool = False) -> list[RoadmapNode]:
    """Archived nodes included: only an update or its undo touches them."""
    return list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap_id)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
            .execution_options(
                include_archived=True,
                populate_existing=populate_existing,
            )
        )
    )


def _tasks(
    db, user: User, node_ids: list[str], *, populate_existing: bool = False
) -> dict[str, Task]:
    """Node id -> the learner's task studying it."""
    return {
        task.roadmap_node_id: task
        for task in db.scalars(
            select(Task)
            .where(Task.owner_id == user.id, Task.roadmap_node_id.in_(node_ids))
            .order_by(*NODE_TASK_ORDER)
            .execution_options(populate_existing=populate_existing)
        )
    }


def _roadmap_sessions(db, user: User, roadmap: Roadmap, now: datetime):
    """The roadmap's planned sessions from ``now`` on."""
    node_ids = [node.id for node in _all_nodes(db, roadmap.id)]
    return db.scalars(
        select(ScheduleEntry)
        .join(Task, Task.id == ScheduleEntry.task_id)
        .where(
            ScheduleEntry.user_id == user.id,
            ScheduleEntry.status == "planned",
            ScheduleEntry.starts_at >= now,
            Task.roadmap_node_id.in_(node_ids),
        )
    )


# When #360 (merged 2026-12-08 01:45 UTC) stopped counting personal topics toward an
# undated milestone's fallback week; only tasks written before it can carry the old week.
_PERSONAL_WEEKS_EXCLUDED = datetime(2026, 12, 8, 1, 45, tzinfo=UTC)


def _term_start(nodes, tasks: dict[str, Task]) -> datetime | None:
    """The moment the roadmap's week deadlines count from, read back from its tasks
    (``task_due_at``); the most common answer outvotes a deadline the learner moved."""
    nodes = list(nodes)
    # Every scheduled task votes, less the week it was given, so an undated milestone's
    # fallback week does not read back as a later term start.
    voters = [node for node in nodes if node.due_at is None and node.id in tasks]
    # Archived nodes vote only when no live node can, and then only with a week of their
    # own: an undated one's fallback week counted from topics that no longer count.
    voters = [node for node in voters if node.archived_at is None] or [
        node for node in voters if node.week is not None
    ]
    # Any milestone may have been scheduled under the rule before #360 (personal topics
    # counted), whenever its task was written: it may read two ways.
    readings = {
        node.id: list(
            dict.fromkeys(
                tasks[node.id].due_at - WEEK * week for week in _derived_task_weeks(node, nodes)
            )
        )
        for node in voters
    }
    # Deadlines with one reading are the evidence. A milestone with two backs its current
    # reading unless at least two of them, and a majority, agree on its old one: a legacy
    # deadline cannot shift the term, and one moved deadline cannot recruit milestones
    # to outvote the unedited ones.
    evidence_counts = Counter(r[0] for r in readings.values() if len(r) == 1)
    evidence = sum(evidence_counts.values())
    starts = Counter(evidence_counts)
    for current, *older in (r for r in readings.values() if len(r) > 1):
        backed = max(older, key=lambda start: evidence_counts[start])
        corroborated = evidence_counts[backed] >= 2 and 2 * evidence_counts[backed] > evidence
        starts[backed if corroborated else current] += 1
    if not starts:
        return None
    top = max(starts.values())
    tied = [start for start, count in starts.items() if count == top]
    if len(tied) == 1:
        return tied[0]
    # A tie is broken by immutable provenance, never by vote order: deadlines count
    # from the moment the roadmap was first scheduled, so the reading closest to the
    # earliest voter task's creation wins; without one, the earliest reading (#408).
    created = [_as_utc(tasks[n.id].created_at) for n in voters if tasks[n.id].created_at]
    origin = min(created) if created else None
    return min(tied, key=lambda start: (abs(start - origin) if origin else start - start, start))


def _legacy_task(task: Task) -> bool:
    """Scheduled before #360 stopped counting personal topics' weeks. Only retiming uses
    it, where a false match would overwrite a deadline the learner set; a task the old
    scheduler wrote just after the cutoff keeps its deadline instead of following."""
    return task.created_at is not None and _as_utc(task.created_at) < _PERSONAL_WEEKS_EXCLUDED


def _as_utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _derived_task_weeks(node: RoadmapNode, nodes, *, legacy: bool = True) -> list[int]:
    """The weeks ``node``'s task deadline may count from the term start: the current rule
    first, then, for a ``legacy`` task, the one deadlines written before #360 used
    (personal topics counted)."""
    nodes = list(nodes)
    weeks = [task_week(node, _topic_weeks(nodes))]
    if legacy:
        weeks.append(task_week(node, _topic_weeks(nodes, include_custom=True)))
    return list(dict.fromkeys(weeks))


def _topic_weeks(nodes, *, include_custom: bool = False) -> list[int]:
    return [
        n.week for n in nodes
        if n.archived_at is None
        and n.type != "milestone"
        and (include_custom or getattr(n, "origin", "syllabus") != "user_custom")
        and n.week is not None
    ]


def _future(user: User, now: datetime) -> tuple:
    """Where-clause: the learner's planned sessions from ``now`` on, in every course,
    since a replan plans all of them."""
    return (
        ScheduleEntry.user_id == user.id,
        ScheduleEntry.status == "planned",
        ScheduleEntry.starts_at >= now,
    )


def _unchanged_since(db, user: User, saved: RoadmapUndo, now: datetime) -> bool:
    """Whether the learner's future sessions are still the ones the update planned."""
    after = json.loads(saved.snapshot).get("after")
    if after is None:  # the update never recorded its plan
        return False
    planned = {_session(values) for values in map(_parsed, after) if values["starts_at"] >= now}
    current = db.scalars(select(ScheduleEntry).where(*_future(user, now)))
    return planned == {_session(_fields(row, _SESSION_FIELDS)) for row in current}


def _session(values: dict) -> tuple:
    return tuple(values[name] for name in _SESSION_FIELDS)


def _save_undo(db, user, roadmap, nodes, tasks, now) -> None:
    edges = db.scalars(select(RoadmapEdge).where(RoadmapEdge.roadmap_id == roadmap.id))
    sessions = db.scalars(select(ScheduleEntry).where(*_future(user, now)))
    snapshot = {
        "nodes": {node_id: _fields(node, _NODE_FIELDS) for node_id, node in nodes.items()},
        "tasks": {task.id: _fields(task, _TASK_FIELDS) for task in tasks.values()},
        "edges": [_fields(edge, _EDGE_FIELDS) for edge in edges],
        "sessions": [_fields(session, _SESSION_FIELDS) for session in sessions],
    }
    db.merge(RoadmapUndo(roadmap_id=roadmap.id, created_at=now, snapshot=_dumps(snapshot)))


def _restore_sessions(db, user: User, sessions: list[dict], now: datetime) -> None:
    """The saved future sessions replace the planned ones from ``now`` on, except any
    that would overlap a session already under way."""
    db.execute(delete(ScheduleEntry).where(*_future(user, now)))
    under_way = db.execute(
        select(ScheduleEntry.starts_at, ScheduleEntry.ends_at).where(
            ScheduleEntry.user_id == user.id, ScheduleEntry.ends_at > now
        )
    ).all()
    saved = [_parsed(session) for session in sessions]
    titles = dict(
        db.execute(
            select(Task.id, Task.title).where(Task.id.in_({s["task_id"] for s in saved}))
        ).all()
    )
    rows = [
        ScheduleEntry(user_id=user.id, **session)
        for session in saved
        if session["starts_at"] >= now
        and session["task_id"] in titles
        and not any(
            start < session["ends_at"] and session["starts_at"] < end for start, end in under_way
        )
    ]
    db.add_all(rows)
    db.flush()
    add_reminders(db, user, rows, titles)


def _fields(row, names) -> dict:
    return {name: getattr(row, name) for name in names}


def _dumps(snapshot: dict) -> str:
    return json.dumps(snapshot, default=datetime.isoformat)


def _parsed(values: dict) -> dict:
    return {
        name: datetime.fromisoformat(value) if name in _TIMES and value else value
        for name, value in values.items()
    }


def _restore(row, values: dict) -> None:
    for name, value in _parsed(values).items():
        setattr(row, name, value)
