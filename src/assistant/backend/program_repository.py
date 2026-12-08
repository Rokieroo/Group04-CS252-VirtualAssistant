"""Batched queries for Program Map and Course Workspace (issue #322)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from sqlalchemy import func, select

from app.planner.fsrs import compute_node_mastery
from app.roadmap import (
    compute_course_tiers,
    link_outcomes,
    resolve_week,
    tier_labels,
    week_topics,
)

from .catalog_models import ExerciseAttempt, NodeExercise, RoadmapEdge
from .models import (
    Assessment,
    Course,
    CourseInfo,
    CoursePrereq,
    CourseTextbook,
    LearningOutcome,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    Syllabus,
    Task,
    User,
)
from .pointer_repository import mastery_cards
from .roadmap_repository import node_resolved_weeks, ordered_nodes
from .syllabus_repository import latest_syllabus


def _batched_node_mastery(
    db, user_id: str, node_ids: list[str], now: datetime
) -> dict[str, float]:
    """Compute FSRS + pointer mastery for a set of nodes in constant SQL queries."""
    if not node_ids:
        return {}
    cards = list(
        db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user_id,
                ReviewCard.node_id.in_(node_ids),
            )
        )
    )
    cards += mastery_cards(db, user_id, node_ids)
    by_node: dict[str, list] = defaultdict(list)
    for card in cards:
        by_node[card.node_id].append(card)
    return {
        node_id: compute_node_mastery(node_cards, now)
        for node_id, node_cards in by_node.items()
    }


def _batched_best_test_scores(
    db, user_id: str, node_ids: list[str]
) -> dict[str, float]:
    """Compute each node's highest recorded checkpoint/test score (0-100)."""
    if not node_ids:
        return {}
    checkpoint_pairs: set[tuple[str, str]] = set()
    checkpoint_ex_ids: set[str] = set()
    for ne_node_id, ne_exercise_id in db.execute(
        select(NodeExercise.node_id, NodeExercise.exercise_id).where(
            NodeExercise.node_id.in_(node_ids),
            NodeExercise.role == "checkpoint",
        )
    ):
        checkpoint_pairs.add((ne_node_id, ne_exercise_id))
        checkpoint_ex_ids.add(ne_exercise_id)

    if not checkpoint_pairs:
        return {}

    attempts = list(
        db.execute(
            select(
                ExerciseAttempt.node_id,
                ExerciseAttempt.exercise_id,
                ExerciseAttempt.correct,
            )
            .where(
                ExerciseAttempt.user_id == user_id,
                ExerciseAttempt.node_id.in_(node_ids),
                ExerciseAttempt.exercise_id.in_(checkpoint_ex_ids),
                ExerciseAttempt.correct.is_not(None),
            )
            .order_by(ExerciseAttempt.created_at.asc(), ExerciseAttempt.id.asc())
        ).all()
    )

    counts_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    rounds_by_node: dict[str, dict[int, list[bool]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for node_id, exercise_id, correct in attempts:
        if node_id is None or correct is None:
            continue
        pair = (node_id, exercise_id)
        if pair not in checkpoint_pairs:
            continue
        round_idx = counts_by_pair[pair]
        counts_by_pair[pair] = round_idx + 1
        rounds_by_node[node_id][round_idx].append(bool(correct))

    best_scores: dict[str, float] = {}
    for node_id, rounds in rounds_by_node.items():
        round_scores = [
            float(round(sum(1 for ok in marks if ok) * 100 / len(marks)))
            for marks in rounds.values()
            if marks
        ]
        if round_scores:
            best_scores[node_id] = max(round_scores)
    return best_scores


def _stage_status_from_signals(
    node: RoadmapNode,
    task_status: str | None,
    mastery: float,
    best_test_score: float | None = None,
) -> str:
    """Derive a stage's workspace status without N+1 queries."""
    if node.known == "tested" or (
        best_test_score is not None and best_test_score >= 70.0
    ):
        return "verified_passed"
    if node.known is not None or task_status == "completed":
        return "self_marked"
    if task_status == "in_progress" or mastery > 0.0:
        return "in_progress"
    return "available"


def _stage_gate_met(
    node: RoadmapNode,
    best_score_by_node: dict[str, float] | None = None,
) -> bool:
    """Whether a strict prerequisite stage is unlocked via placement or >=70% test."""
    best = (best_score_by_node or {}).get(node.id)
    return node.known in ("tested", "inferred") or (best is not None and best >= 70.0)


def _course_progress_and_status(
    nodes: list[RoadmapNode],
    completed_tasks: set[str],
    in_progress_tasks: set[str],
    mastery_by_node: dict[str, float],
    best_score_by_node: dict[str, float] | None = None,
) -> tuple[float, str]:
    """Summarize one course's completion percentage and coarse status."""
    canonical_nodes = [node for node in nodes if node.origin != "user_custom"]
    if not canonical_nodes:
        return 0.0, "available"
    verified = 0
    done = 0
    started = False
    for node in canonical_nodes:
        mastery = mastery_by_node.get(node.id, 0.0)
        best = (best_score_by_node or {}).get(node.id)
        if node.known == "tested" or (best is not None and best >= 70.0):
            verified += 1
            done += 1
            started = True
        elif node.known is not None or node.id in completed_tasks:
            done += 1
            started = True
        elif node.id in in_progress_tasks or mastery > 0.0:
            started = True
    progress_pct = round(100.0 * done / len(canonical_nodes), 1)
    if done == len(canonical_nodes):
        return (
            progress_pct,
            ("verified_passed" if verified == len(canonical_nodes) else "self_marked"),
        )
    if started or done > 0:
        return progress_pct, "in_progress"
    return progress_pct, "available"


def _is_node_done(
    node: RoadmapNode,
    completed_tasks: set[str],
    best_score_by_node: dict[str, float] | None = None,
) -> bool:
    return (
        _stage_gate_met(node, best_score_by_node)
        or node.known is not None
        or node.id in completed_tasks
    )


def build_program_map(db, user: User, now: datetime) -> dict:
    """Build the learner's tiered Program Map in O(1) batched SQL queries."""
    track = "k12_vn" if user.account_level == "k12" else "it_cs"
    courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at, Course.id)
        )
    )
    if not courses:
        return {
            "track": track,
            "up_next": None,
            "term_progress_pct": 0.0,
            "tiers": tier_labels(track, 3),
            "courses": [],
            "edges": [],
        }

    course_ids = [course.id for course in courses]
    prereqs = list(
        db.scalars(
            select(CoursePrereq)
            .where(
                CoursePrereq.parent_course_id.in_(course_ids),
                CoursePrereq.child_course_id.in_(course_ids),
            )
            .order_by(CoursePrereq.created_at, CoursePrereq.id)
        )
    )
    tiers = compute_course_tiers(
        course_ids,
        [(edge.parent_course_id, edge.child_course_id) for edge in prereqs],
    )
    max_tier = max(tiers.values(), default=3)
    tier_meta = tier_labels(track, max_tier)
    tier_label_map = {item["tier"]: str(item["label"]) for item in tier_meta}

    ranked_roadmaps = (
        select(
            Roadmap.id.label("rm_id"),
            func.row_number()
            .over(
                partition_by=Roadmap.course_id,
                order_by=(Roadmap.created_at.desc(), Roadmap.id.asc()),
            )
            .label("rn"),
        )
        .where(Roadmap.course_id.in_(course_ids), Roadmap.user_id == user.id)
        .subquery()
    )
    latest_roadmap_by_course: dict[str, Roadmap] = {
        roadmap.course_id: roadmap
        for roadmap in db.scalars(
            select(Roadmap)
            .join(ranked_roadmaps, Roadmap.id == ranked_roadmaps.c.rm_id)
            .where(ranked_roadmaps.c.rn == 1)
        )
    }

    term_start_by_course = {
        info.course_id: info.term_start
        for info in db.scalars(
            select(CourseInfo).where(CourseInfo.course_id.in_(course_ids))
        )
        if info.term_start
    }

    roadmap_ids = [rm.id for rm in latest_roadmap_by_course.values()]
    nodes_by_roadmap: dict[str, list[RoadmapNode]] = defaultdict(list)
    all_node_ids: list[str] = []
    if roadmap_ids:
        for node in db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id.in_(roadmap_ids))
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
        ):
            nodes_by_roadmap[node.roadmap_id].append(node)
            all_node_ids.append(node.id)

    completed_tasks: set[str] = set()
    in_progress_tasks: set[str] = set()
    if all_node_ids:
        for node_id, status in db.execute(
            select(Task.roadmap_node_id, Task.status).where(
                Task.owner_id == user.id,
                Task.roadmap_node_id.in_(all_node_ids),
            )
        ):
            if node_id is None:
                continue
            if status == "completed":
                completed_tasks.add(node_id)
            elif status == "in_progress":
                in_progress_tasks.add(node_id)

    mastery_by_node = _batched_node_mastery(db, user.id, all_node_ids, now)
    best_score_by_node = _batched_best_test_scores(db, user.id, all_node_ids)
    visible_node_ids = set(all_node_ids)
    strict_parents_by_node: dict[str, list[str]] = defaultdict(list)
    if roadmap_ids:
        for parent_id, child_id in db.execute(
            select(RoadmapEdge.parent_id, RoadmapEdge.child_id).where(
                RoadmapEdge.roadmap_id.in_(roadmap_ids),
                RoadmapEdge.kind == "strict",
            )
        ):
            if parent_id in visible_node_ids and child_id in visible_node_ids:
                strict_parents_by_node[child_id].append(parent_id)

    course_items: list[dict] = []
    course_nodes_for_pick: list[tuple[Course, Roadmap, list[RoadmapNode], int, str]] = []
    for course in courses:
        roadmap = latest_roadmap_by_course.get(course.id)
        course_nodes = nodes_by_roadmap.get(roadmap.id, []) if roadmap is not None else []
        progress_pct, status = _course_progress_and_status(
            course_nodes,
            completed_tasks,
            in_progress_tasks,
            mastery_by_node,
            best_score_by_node,
        )
        tier = tiers.get(course.id, 1)
        course_items.append(
            {
                "id": course.id,
                "roadmap_id": roadmap.id if roadmap is not None else None,
                "code": course.code or "",
                "title": course.title,
                "tier": tier,
                "status": status,
                "progress_pct": progress_pct,
                "origin": course.origin,
            }
        )
        if roadmap is not None and course_nodes:
            course_nodes_for_pick.append((course, roadmap, course_nodes, tier, status))

    up_next: dict | None = None
    # Active in-progress lower-tier courses take priority before unstarted courses.
    course_nodes_for_pick.sort(
        key=lambda row: (
            row[3],
            0 if row[4] == "in_progress" else 1,
            row[0].created_at,
            row[0].id,
        )
    )
    for course, roadmap, raw_nodes, tier, status in course_nodes_for_pick:
        term_start = term_start_by_course.get(course.id)
        resolved = node_resolved_weeks(raw_nodes, term_start=term_start)
        sorted_nodes = ordered_nodes(raw_nodes, resolved)
        node_by_id = {n.id: n for n in sorted_nodes}
        pending = [
            node
            for node in sorted_nodes
            if not _is_node_done(node, completed_tasks, best_score_by_node)
        ]
        if not pending:
            continue
        unlocked_pending = [
            node
            for node in pending
            if all(
                _stage_gate_met(node_by_id[pid], best_score_by_node)
                for pid in strict_parents_by_node.get(node.id, ())
                if pid in node_by_id
            )
        ]
        if not unlocked_pending:
            continue
        chosen = next(
            (n for n in unlocked_pending if n.type != "milestone"),
            unlocked_pending[0],
        )
        tier_name = tier_label_map.get(tier, f"Tier {tier}")
        reason = (
            f"Next unlocked stage in your active {tier_name} course."
            if track != "k12_vn"
            else f"Chặng học tiếp theo trong môn {tier_name} đang học."
        )
        up_next = {
            "course_id": course.id,
            "roadmap_id": roadmap.id,
            "course_title": course.title,
            "node_id": chosen.id,
            "week": resolved.get(chosen.id),
            "title": chosen.title,
            "reason": reason,
        }
        break

    term_progress_pct = round(
        sum(float(item["progress_pct"]) for item in course_items) / len(course_items), 1
    )

    return {
        "track": track,
        "up_next": up_next,
        "term_progress_pct": term_progress_pct,
        "tiers": tier_meta,
        "courses": course_items,
        "edges": [
            {
                "parent_course_id": edge.parent_course_id,
                "child_course_id": edge.child_course_id,
                "origin": edge.origin,
                "reason": edge.reason,
            }
            for edge in prereqs
        ],
    }


def _course_info_payload(course: Course, info: CourseInfo | None) -> dict:
    if info is not None:
        return {
            "id": course.id,
            "code": info.code or course.code or "",
            "title": info.title or course.title,
            "credits": info.credits,
            "language": info.language or course.language,
            "term_start": info.term_start,
            "term_end": info.term_end,
            "description": info.description,
            "source_page": info.source_page,
        }
    return {
        "id": course.id,
        "code": course.code or "",
        "title": course.title,
        "credits": None,
        "language": course.language,
        "term_start": None,
        "term_end": None,
        "description": "",
        "source_page": None,
    }


def build_course_workspace(
    db, course: Course, user: User, now: datetime
) -> dict:
    """Build Level-2 Course Workspace payload (5 syllabus blocks + stages + edges)."""
    course_id = course.id
    info = db.get(CourseInfo, course_id)
    syllabus: Syllabus | None = latest_syllabus(db, course_id)
    roadmap = db.scalar(
        select(Roadmap)
        .where(Roadmap.course_id == course_id, Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc(), Roadmap.id)
        .limit(1)
    )

    outcomes: list[LearningOutcome] = []
    raw_assessments: list[Assessment] = []
    textbooks: list[CourseTextbook] = []
    if syllabus is not None:
        outcomes = list(
            db.scalars(
                select(LearningOutcome)
                .where(LearningOutcome.syllabus_id == syllabus.id)
                .order_by(LearningOutcome.code, LearningOutcome.id)
            )
        )
        raw_assessments = list(
            db.scalars(
                select(Assessment)
                .where(Assessment.syllabus_id == syllabus.id)
                .order_by(Assessment.due_week.asc().nulls_last(), Assessment.name, Assessment.id)
            )
        )
        textbooks = list(
            db.scalars(
                select(CourseTextbook)
                .where(CourseTextbook.syllabus_id == syllabus.id)
                .order_by(
                    CourseTextbook.required.desc(), CourseTextbook.title, CourseTextbook.id
                )
            )
        )

    nodes: list[RoadmapNode] = []
    if roadmap is not None:
        nodes = list(
            db.scalars(
                select(RoadmapNode)
                .where(RoadmapNode.roadmap_id == roadmap.id)
                .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
            )
        )

    # Assessments resolve as GET .../syllabus does: from the syllabus's own weeks and
    # term start only, so an undated syllabus never borrows weeks from a roadmap (#320).
    topic_weeks = (
        [n.week for n in week_topics(syllabus.raw_text) if n.week is not None]
        if syllabus is not None
        else []
    )
    syllabus_term_start = info.term_start if info is not None else None
    term_start = syllabus_term_start or (roadmap.created_at if roadmap is not None else None)
    assessment_items = [
        {
            "id": row.id,
            "title": row.name,
            "kind": row.kind or "other",
            "weight": row.weight,
            "due_week": row.due_week,
            "due_date": row.due_date,
            "resolved_week": resolve_week(
                row.due_week,
                due_date=row.due_date,
                term_start=syllabus_term_start,
                topic_weeks=topic_weeks,
                is_milestone=(row.due_date is None),
            ),
            "source_page": row.source_page,
        }
        for row in raw_assessments
    ]
    assessment_items.sort(
        key=lambda item: (
            item["resolved_week"] is None,
            item["resolved_week"] or 0,
            item["title"],
            item["id"],
        )
    )

    resolved_weeks = node_resolved_weeks(nodes, term_start=term_start)
    title_counts = Counter(
        item["title"].strip().lower() for item in assessment_items if item["title"]
    )
    assessment_week_by_title = {
        item["title"].strip().lower(): (item["resolved_week"], item["due_date"])
        for item in assessment_items
        if item["title"] and title_counts[item["title"].strip().lower()] == 1
    }
    matched_milestone_ids: set[str] = set()
    for node in nodes:
        if node.type == "milestone" and node.week is None and node.due_at is None:
            matched = assessment_week_by_title.get(node.title.strip().lower())
            if matched is not None:
                a_week, a_due_date = matched
                if a_week is not None or a_due_date is not None:
                    resolved_weeks[node.id] = a_week
                    if a_week is not None:
                        matched_milestone_ids.add(node.id)
    sorted_nodes = ordered_nodes(nodes, resolved_weeks, dated_node_ids=matched_milestone_ids)
    node_ids = [n.id for n in sorted_nodes]
    visible_node_ids = set(node_ids)

    task_status = (
        dict(
            db.execute(
                select(Task.roadmap_node_id, Task.status).where(
                    Task.owner_id == user.id,
                    Task.roadmap_node_id.in_(node_ids),
                )
            ).all()
        )
        if node_ids
        else {}
    )
    mastery_by_node = _batched_node_mastery(db, user.id, node_ids, now)
    best_score_by_node = _batched_best_test_scores(db, user.id, node_ids)
    outcome_by_id = {row.id: row for row in outcomes}
    linked_outcomes = link_outcomes(
        {n.title for n in sorted_nodes if n.type == "topic"},
        {row.id: row.description or row.code for row in outcomes},
    )

    edges = (
        [
            {
                "parent_node_id": edge.parent_id,
                "child_node_id": edge.child_id,
                "kind": edge.kind,
                "origin": edge.origin,
                "reason": edge.reason,
            }
            for edge in db.scalars(
                select(RoadmapEdge)
                .where(
                    RoadmapEdge.roadmap_id == roadmap.id,
                    RoadmapEdge.parent_id.in_(node_ids),
                    RoadmapEdge.child_id.in_(node_ids),
                )
                .order_by(RoadmapEdge.parent_id, RoadmapEdge.child_id)
            )
        ]
        if roadmap is not None and node_ids
        else []
    )

    strict_parents_by_child: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        if edge["kind"] == "strict" and edge["parent_node_id"] in visible_node_ids:
            strict_parents_by_child[edge["child_node_id"]].append(
                edge["parent_node_id"]
            )

    base_status_by_node = {
        node.id: _stage_status_from_signals(
            node,
            task_status.get(node.id),
            mastery_by_node.get(node.id, 0.0),
            best_score_by_node.get(node.id),
        )
        for node in sorted_nodes
    }
    gate_met_by_node = {
        node.id: (
            base_status_by_node[node.id] == "verified_passed"
            or node.known in ("tested", "inferred")
        )
        for node in sorted_nodes
    }

    stages = []
    for node in sorted_nodes:
        gate_locked = not gate_met_by_node[node.id] and any(
            not gate_met_by_node.get(pid, False)
            for pid in strict_parents_by_child.get(node.id, ())
        )
        stages.append(
            {
                "node_id": node.id,
                "week": node.week,
                "resolved_week": resolved_weeks.get(node.id),
                "title": node.title,
                "type": node.type,
                "origin": node.origin,
                "source_page": node.source_page,
                "known": node.known,
                "status": "locked" if gate_locked else base_status_by_node[node.id],
                "gate_locked": gate_locked,
                "mastery": mastery_by_node.get(node.id, 0.0),
                "best_test_score": best_score_by_node.get(node.id),
                "est_minutes": (
                    node.duration_minutes if node.duration_minutes is not None else 60
                ),
                "outcome_codes": [
                    outcome_by_id[oid].code
                    for oid in linked_outcomes.get(node.title, [])
                    if oid in outcome_by_id
                ],
            }
        )

    return {
        "roadmap_id": roadmap.id if roadmap is not None else None,
        "course_info": _course_info_payload(course, info),
        "outcomes": [
            {
                "code": row.code,
                "text": row.description,
                "bloom_level": row.bloom_level,
                "source_page": row.source_page,
            }
            for row in outcomes
        ],
        "textbooks": [
            {
                "id": row.id,
                "title": row.title,
                "authors": row.authors,
                "required": row.required,
                "url": row.url,
                "source_page": row.source_page,
            }
            for row in textbooks
        ],
        "assessments": assessment_items,
        "stages": stages,
        "edges": edges,
    }
