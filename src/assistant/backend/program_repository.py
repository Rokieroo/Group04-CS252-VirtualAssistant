"""Batched queries for Program Map and Course Workspace (issue #322)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import select

from app.concepts.normalize import comparison_key
from app.language import detect_language, program_language, teaching_language
from app.llm import LLMClient, can_invoke_llm
from app.planner.fsrs import compute_node_mastery
from app.roadmap import (
    compute_course_tiers,
    extract_program_curriculum,
    link_outcomes,
    propose_course_prerequisites,
    resolve_week,
    tier_labels,
    week_topics,
)
from app.roadmap.program import _filter_cycle_free_edges
from app.syllabus.classifier import (
    extract_program_curriculum_fallback,
    strip_course_metadata,
)
from app.syllabus.synthetic_codes import (
    is_generated_course_code,
    legacy_arrow_course_code,
)

from .catalog_models import RoadmapEdge
from .gating_repository import canonical_progress_pct, compute_roadmap_stage_states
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
from .roadmap_repository import (
    CycleError,
    add_course_prereq,
    node_resolved_weeks,
    ordered_nodes,
)
from .syllabus_repository import _term_start, latest_syllabus


def batched_node_mastery(
    db, user_id: str, node_ids: list[str], now: datetime
) -> dict[str, float]:
    """Compute FSRS + pointer mastery for a set of nodes in constant SQL queries."""
    if not node_ids:
        return {}
    cards = list(
        db.scalars(
            select(ReviewCard)
            .where(
                ReviewCard.user_id == user_id,
                ReviewCard.node_id.in_(node_ids),
            )
            .execution_options(populate_existing=True)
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


_batched_node_mastery = batched_node_mastery


def _stage_mastery(fsrs_mastery: float, best_test_score: float | None) -> float:
    test_mastery = round((best_test_score or 0.0) / 100.0, 4)
    return max(fsrs_mastery, test_mastery)


_DONE = frozenset({"verified_passed", "self_marked"})


def _course_progress_and_status(statuses: dict[str, str]) -> tuple[float, str]:
    """One course's completion percentage and coarse status from its stage statuses."""
    if not statuses:
        return 0.0, "available"
    done = sum(status in _DONE for status in statuses.values())
    progress_pct = round(100.0 * done / len(statuses), 1)
    if done == len(statuses):
        verified = all(status == "verified_passed" for status in statuses.values())
        return progress_pct, ("verified_passed" if verified else "self_marked")
    if done or any(status in {"in_progress", "needs_review"} for status in statuses.values()):
        return progress_pct, "in_progress"
    return progress_pct, "available"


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
            "program": {
                "name": user.program_name,
                "source_file": user.program_source_file,
                "total_credits": None,
            },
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

    latest_roadmap_by_course: dict[str, Roadmap] = {}
    for roadmap in db.scalars(
        select(Roadmap)
        .where(Roadmap.course_id.in_(course_ids), Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc(), Roadmap.id)
    ):
        latest_roadmap_by_course.setdefault(roadmap.course_id, roadmap)

    course_info_by_course = {
        info.course_id: info
        for info in db.scalars(
            select(CourseInfo).where(CourseInfo.course_id.in_(course_ids))
        )
    }
    term_start_by_course = {
        course_id: info.term_start
        for course_id, info in course_info_by_course.items()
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

    task_status: dict[str, str] = {}
    strict_edges: dict[str, list[tuple[str, str]]] = defaultdict(list)
    if all_node_ids:
        task_status = dict(
            db.execute(
                select(Task.roadmap_node_id, Task.status).where(
                    Task.owner_id == user.id,
                    Task.roadmap_node_id.in_(all_node_ids),
                )
            ).all()
        )
        for edge in db.scalars(
            select(RoadmapEdge).where(
                RoadmapEdge.roadmap_id.in_(roadmap_ids), RoadmapEdge.kind == "strict"
            )
        ):
            strict_edges[edge.roadmap_id].append((edge.parent_id, edge.child_id))

    course_items: list[dict] = []
    course_nodes_for_pick: list[
        tuple[Course, Roadmap, list[RoadmapNode], int, str, dict[str, str]]
    ] = []
    for course in courses:
        roadmap = latest_roadmap_by_course.get(course.id)
        course_nodes = nodes_by_roadmap.get(roadmap.id, []) if roadmap is not None else []
        # The same stage statuses /roadmaps, /graph and /workspace show (#323).
        raw_status, _, stage_status = compute_roadmap_stage_states(
            course_nodes,
            strict_edges[roadmap.id] if roadmap is not None else [],
            task_statuses=task_status,
            gating_mode=course.gating_mode,
        )
        # A learner's own topics stay out of the canonical syllabus progress (pathly-v1).
        custom = {node.id for node in course_nodes if node.origin == "user_custom"}
        _, status = _course_progress_and_status(
            {node_id: st for node_id, st in stage_status.items() if node_id not in custom}
        )
        # Completion counts before the gate overlay, as the stage PATCH reports it.
        progress_pct = canonical_progress_pct(course_nodes, raw_status)
        tier = tiers.get(course.id, 1)
        info = course_info_by_course.get(course.id)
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
                "credits": info.credits if info is not None else None,
                "semester": info.semester if info is not None else None,
            }
        )
        if roadmap is not None and course_nodes:
            course_nodes_for_pick.append(
                (course, roadmap, course_nodes, tier, status, stage_status)
            )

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
    for course, roadmap, raw_nodes, tier, status, stage_status in course_nodes_for_pick:
        term_start = (
            term_start_by_course.get(course.id)
            or _schedule_term_start(db, user.id, raw_nodes)
            or roadmap.created_at
        )
        resolved = node_resolved_weeks(raw_nodes, term_start=term_start)
        sorted_nodes = ordered_nodes(raw_nodes, resolved)
        pending = [
            node
            for node in sorted_nodes
            if stage_status[node.id] not in _DONE and stage_status[node.id] != "locked"
        ]
        if not pending:
            continue
        chosen = next((n for n in pending if n.type != "milestone"), pending[0])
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
    credit_values = [
        float(item["credits"])
        for item in course_items
        if item["credits"] is not None
    ]
    total_credits = round(sum(credit_values), 2) if credit_values else None

    return {
        "track": track,
        "program": {
            "name": user.program_name,
            "source_file": user.program_source_file,
            "total_credits": total_credits,
        },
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


def _schedule_term_start(db, user_id: str, nodes: list[RoadmapNode]) -> datetime | None:
    """The moment the learner's task deadlines count from, when no syllabus term start
    is known: a better anchor than the roadmap's creation time (#408)."""
    node_ids = [node.id for node in nodes]
    if not node_ids:
        return None
    tasks = {
        task.roadmap_node_id: task
        for task in db.scalars(
            select(Task).where(Task.owner_id == user_id, Task.roadmap_node_id.in_(node_ids))
        )
        if task.roadmap_node_id
    }
    return _term_start(nodes, tasks) if tasks else None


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
    term_start = syllabus_term_start or (
        (_schedule_term_start(db, user.id, nodes) or roadmap.created_at)
        if roadmap is not None
        else None
    )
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
        if node.type == "milestone" and node.week is not None and node.due_at is None:
            # A dated assessment's stage follows its date from the current term start,
            # even if its stored week predates a term-start change (#408).
            matched = assessment_week_by_title.get(node.title.strip().lower())
            if matched is not None and matched[1] is not None and matched[0] is not None:
                resolved_weeks[node.id] = matched[0]
                matched_milestone_ids.add(node.id)
            continue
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
    mastery_by_node = batched_node_mastery(db, user.id, node_ids, now)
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

    strict_edges = [
        (edge["parent_node_id"], edge["child_node_id"])
        for edge in edges
        if edge["kind"] == "strict"
    ]
    _, gate_locks, effective_statuses = compute_roadmap_stage_states(
        sorted_nodes,
        strict_edges,
        task_statuses=task_status,
        gating_mode=course.gating_mode,
    )

    stages = [
        {
            "node_id": node.id,
            "week": node.week,
            "resolved_week": resolved_weeks.get(node.id),
            "title": node.title,
            "type": node.type,
            "origin": node.origin,
            "source_page": node.source_page,
            "known": node.known,
            "status": effective_statuses.get(node.id, node.status),
            "gate_locked": gate_locks.get(node.id, False),
            "mastery": _stage_mastery(
                mastery_by_node.get(node.id, 0.0), node.best_test_score
            ),
            "best_test_score": node.best_test_score,
            "est_minutes": (
                node.duration_minutes if node.duration_minutes is not None else 60
            ),
            "outcome_codes": [
                outcome_by_id[oid].code
                for oid in linked_outcomes.get(node.title, [])
                if oid in outcome_by_id
            ],
        }
        for node in sorted_nodes
    ]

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


def _existing_course_edges(db, course_ids: list[str]) -> list[tuple[str, str]]:
    if not course_ids:
        return []
    return list(
        db.execute(
            select(CoursePrereq.parent_course_id, CoursePrereq.child_course_id).where(
                CoursePrereq.parent_course_id.in_(course_ids),
                CoursePrereq.child_course_id.in_(course_ids),
            )
        ).all()
    )


def _save_course_edges(db, owner_id: str, edges: list[dict]) -> int:
    """Store edges through ``add_course_prereq``: it locks both courses and re-checks
    cycles, so concurrent imports cannot close a loop between proposal and write."""
    saved = 0
    for edge in edges:
        try:
            _, created = add_course_prereq(
                db,
                owner_id,
                edge["parent_course_id"],
                edge["child_course_id"],
                reason=edge["reason"],
                origin=edge["origin"],
                confidence=edge["confidence"],
            )
        except CycleError:
            continue  # another write since the proposal made this edge a cycle
        saved += created
    return saved


def propose_and_save_course_prereqs(
    db,
    user: User,
    *,
    llm: LLMClient | None = None,
    persist: bool = True,
) -> dict:
    """Infer cycle-free cross-course prerequisite edges and persist new ones."""
    courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at, Course.id)
        )
    )
    course_ids = [c.id for c in courses]
    existing_edges = _existing_course_edges(db, course_ids)
    course_dicts = [
        {"id": c.id, "code": c.code or "", "title": c.title} for c in courses
    ]
    proposed, provider, fallback_reason = propose_course_prerequisites(
        course_dicts,
        existing_edges=existing_edges,
        llm=llm,
    )
    created_count = len(proposed)
    if persist and proposed:
        created_count = _save_course_edges(db, user.id, proposed)
        db.commit()
    return {
        "created_count": created_count,
        "provider": provider,
        "fallback_reason": fallback_reason,
        "edges": [
            {
                "parent_course_id": edge["parent_course_id"],
                "child_course_id": edge["child_course_id"],
                "origin": edge["origin"],
                "reason": edge["reason"],
                "confidence": edge["confidence"],
            }
            for edge in proposed
        ],
    }


def _reconcile_displaced_synthetic_courses(
    db,
    raw_courses: list[dict],
    by_code: dict[str, Course],
    by_title: dict[str, Course],
) -> None:
    """Migrate a stored synthetic course to its new synthetic code when another course claims its old code.

    Runs before the main upsert loop so incoming course order never matters and the displaced
    base code is freed before the claiming printed course is inserted.
    """
    incoming_titles_by_code: dict[str, set[str]] = defaultdict(set)
    for item in raw_courses:
        code_key = str(item.get("code") or "").strip().casefold()
        title_key = comparison_key(str(item.get("title") or "").strip())
        if code_key and title_key:
            incoming_titles_by_code[code_key].add(title_key)

    migrated = False
    for item in raw_courses:
        code = str(item.get("code") or "").strip()
        title = str(item.get("title") or "").strip()
        if not code or not title or code.casefold() in by_code:
            continue
        existing = by_title.get(title.casefold())
        if existing is None or not existing.code:
            continue
        old_code_key = existing.code.strip().casefold()
        if old_code_key == code.casefold() or by_code.get(old_code_key) is not existing:
            continue
        if not (
            is_generated_course_code(title, existing.code)
            and is_generated_course_code(title, code)
        ):
            continue
        title_key = comparison_key(title)
        claiming_titles = incoming_titles_by_code.get(old_code_key, ())
        if not title_key or not any(other != title_key for other in claiming_titles):
            continue
        existing.code = code
        info = db.get(CourseInfo, existing.id)
        if info is not None and (info.code or "").strip().casefold() == old_code_key:
            info.code = code
        by_code.pop(old_code_key, None)
        by_code[code.casefold()] = existing
        migrated = True

    if migrated:
        db.flush()


def _resolve_raw_courses(payload: dict) -> tuple[list[dict], list[dict]]:
    """Extract and filter non-empty course rows (and optional edges) from an import payload."""
    raw_courses = list(payload.get("courses") or [])
    raw_edges = list(payload.get("edges") or [])
    if not raw_courses and (payload.get("raw_text") or "").strip():
        raw_text = str(payload["raw_text"])
        extracted_courses, extracted_edges = extract_program_curriculum(raw_text)
        if not any(c.get("synthetic") for c in extracted_courses):
            seen_edges = {
                (
                    str(e.get("parent_course_code") or "").strip().upper(),
                    str(e.get("child_course_code") or "").strip().upper(),
                )
                for e in extracted_edges
            }
            by_code: dict[str, dict] = {}
            cleaned_courses: list[dict] = []
            for course in extracted_courses:
                code = str(course.get("code") or "").strip().upper()
                title, credits, row_prereqs = strip_course_metadata(
                    str(course.get("title") or "")
                )
                updated = {
                    **course,
                    "title": title or str(course.get("title") or "").strip(),
                    "credits": course.get("credits") if course.get("credits") is not None else credits,
                }
                if code:
                    by_code[code] = updated
                cleaned_courses.append(updated)
                for parent in row_prereqs:
                    if code and parent != code and (parent, code) not in seen_edges:
                        seen_edges.add((parent, code))
                        extracted_edges.append(
                            {
                                "parent_course_code": parent,
                                "child_course_code": code,
                                "origin": "curriculum_seed",
                                "reason": f"Curriculum specifies {parent} as prerequisite for {code}.",
                            }
                        )
            fb_courses, fb_edges = extract_program_curriculum_fallback(raw_text)
            for fb in fb_courses:
                code = str(fb.get("code") or "").strip().upper()
                if code and code in by_code:
                    if by_code[code].get("credits") is None and fb.get("credits") is not None:
                        by_code[code]["credits"] = fb["credits"]
                    if by_code[code].get("semester") is None and fb.get("semester") is not None:
                        by_code[code]["semester"] = fb["semester"]
                else:
                    if code:
                        by_code[code] = fb
                    cleaned_courses.append(fb)
            for edge in fb_edges:
                pair = (
                    str(edge.get("parent_course_code") or "").strip().upper(),
                    str(edge.get("child_course_code") or "").strip().upper(),
                )
                if pair not in seen_edges:
                    seen_edges.add(pair)
                    extracted_edges.append(edge)
            extracted_courses = cleaned_courses
        raw_courses = extracted_courses
        if not raw_edges:
            raw_edges = extracted_edges
    raw_courses = [
        item for item in raw_courses if str(item.get("title") or "").strip()
    ]
    return raw_courses, raw_edges


def _match_course_entry(
    item: dict,
    by_code: dict,
    by_title: dict,
    by_norm_title: dict,
):
    code = str(item.get("code") or "").strip()
    title = str(item.get("title") or "").strip()
    course = by_code.get(code.casefold()) if code else None
    if course is not None:
        return course
    same_title = by_title.get(title.casefold())
    if same_title is not None:
        if not (
            code and same_title.code and same_title.code.casefold() != code.casefold()
        ):
            return same_title
        if is_generated_course_code(title, code) and is_generated_course_code(
            title, same_title.code
        ):
            return same_title
        if item.get("synthetic"):
            legacy_code = legacy_arrow_course_code(title)
            if legacy_code and same_title.code.strip().casefold() == legacy_code.casefold():
                return same_title
    elif item.get("synthetic"):
        norm_key = comparison_key(title)
        candidates = by_norm_title.get(norm_key, []) if norm_key else []
        if len(candidates) == 1:
            cand = candidates[0]
            legacy_code = legacy_arrow_course_code(title)
            cand_code = (cand.code or "").strip()
            if not cand_code or (
                legacy_code and cand_code.casefold() == legacy_code.casefold()
            ):
                return cand
    return None


def will_invoke_program_import_llm(
    db,
    user: User,
    payload: dict,
    llm: LLMClient | None,
) -> bool:
    """Return True iff importing ``payload`` will invoke ``llm`` for prerequisite linking."""
    if not payload.get("auto_link_prereqs", True) or not can_invoke_llm(llm):
        return False
    raw_courses, raw_edges = _resolve_raw_courses(payload)
    if not raw_courses or raw_edges:
        return False
    existing_courses = list(
        db.scalars(select(Course).where(Course.owner_id == user.id))
    )
    if len(existing_courses) >= 2:
        return True

    by_code = {
        (c.code or "").strip().casefold(): SimpleNamespace(code=c.code or "", title=c.title)
        for c in existing_courses
        if (c.code or "").strip()
    }
    by_title = {
        c.title.strip().casefold(): SimpleNamespace(code=c.code or "", title=c.title)
        for c in existing_courses
        if c.title
    }
    by_norm_title: dict[str, list] = defaultdict(list)
    for c in existing_courses:
        if c.title:
            norm_key = comparison_key(c.title)
            if norm_key:
                by_norm_title[norm_key].append(
                    SimpleNamespace(code=c.code or "", title=c.title)
                )
    total = len(existing_courses)
    for item in raw_courses:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        code = str(item.get("code") or "").strip()
        matched = _match_course_entry(item, by_code, by_title, by_norm_title)
        if matched is None:
            total += 1
            if total >= 2:
                return True
            stub = SimpleNamespace(code=code, title=title)
            if code:
                by_code[code.casefold()] = stub
            by_title[title.casefold()] = stub
            norm_key = comparison_key(title)
            if norm_key:
                by_norm_title[norm_key].append(stub)
        elif code:
            # Same bookkeeping as import_program_curriculum: a row matched by title
            # (or a generated / legacy code) also owns its new code, so a later row
            # with that code is the same course, not a new one (#553).
            if not matched.code:
                matched.code = code
            by_code.setdefault(code.casefold(), matched)
    return total >= 2


def import_program_curriculum(
    db,
    user: User,
    payload: dict,
    now: datetime,
    *,
    llm: LLMClient | None = None,
) -> dict:
    """Persist multi-course curriculum courses & cycle-free prerequisites into Program Map."""
    raw_courses, raw_edges = _resolve_raw_courses(payload)
    if not raw_courses:
        raise ValueError("no_courses")

    existing_courses = list(
        db.scalars(select(Course).where(Course.owner_id == user.id))
    )
    by_code: dict[str, Course] = {
        (c.code or "").strip().casefold(): c
        for c in existing_courses
        if (c.code or "").strip()
    }
    by_title: dict[str, Course] = {
        c.title.strip().casefold(): c for c in existing_courses if c.title
    }
    alias_owners: dict[str, set[str]] = defaultdict(set)
    by_norm_title: dict[str, list[Course]] = defaultdict(list)
    for c in existing_courses:
        if c.title:
            norm_key = comparison_key(c.title)
            if norm_key:
                by_norm_title[norm_key].append(c)

    default_level = str(payload.get("level") or user.account_level or "university")
    if default_level not in {"university", "k12"}:
        default_level = "university"
    # Course language (#530): the course's own field, then a language the client set,
    # then the curriculum's stated language of instruction, then the title's own
    # language, then the language most titles are in.
    raw_text = str(payload.get("raw_text") or "")
    stated_lang = payload.get("language") if payload.get("language") in {"vi", "en"} else None
    taught_lang = stated_lang or teaching_language(raw_text)
    fallback_lang = (
        taught_lang
        or program_language("", (str(item.get("title") or "") for item in raw_courses))
        or "vi"
    )

    _reconcile_displaced_synthetic_courses(db, raw_courses, by_code, by_title)

    if payload.get("program_name") is not None:
        user.program_name = str(payload["program_name"]).strip() or None
    if payload.get("source_file") is not None:
        user.program_source_file = str(payload["source_file"]).strip() or None

    imported_courses: list[Course] = []
    for item in raw_courses:
        code = str(item.get("code") or "").strip()
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        course = by_code.get(code.casefold()) if code else None
        if course is None:
            same_title = by_title.get(title.casefold())
            # A title match is the same course only if the codes do not disagree,
            # or if the existing code is the legacy synthetic arrow-chain code for this title.
            if same_title is not None:
                if not (
                    code and same_title.code and same_title.code.casefold() != code.casefold()
                ):
                    course = same_title
                elif is_generated_course_code(title, code) and is_generated_course_code(
                    title, same_title.code
                ):
                    # Both codes were derived from this title by the syllabus extractor
                    # (the readable base, a truncated base, a title hash or a -2 suffix), so
                    # a re-import under a newer code scheme keeps the existing course.
                    course = same_title
                    by_code[code.casefold()] = same_title
                elif item.get("synthetic"):
                    # Only a generated arrow-chain code may take over an older generated
                    # code; an explicit curriculum code (CS402) never claims another course.
                    legacy_code = legacy_arrow_course_code(title)
                    if legacy_code and same_title.code.strip().casefold() == legacy_code.casefold():
                        course = same_title
                        by_code[code.casefold()] = same_title
            elif item.get("synthetic"):
                # Accent-folded legacy synthetic match (e.g. "Tin học 10" stored as TINHOC10).
                norm_key = comparison_key(title)
                candidates = by_norm_title.get(norm_key, []) if norm_key else []
                if len(candidates) == 1:
                    cand = candidates[0]
                    legacy_code = legacy_arrow_course_code(title)
                    cand_code = (cand.code or "").strip()
                    if not cand_code or (
                        legacy_code and cand_code.casefold() == legacy_code.casefold()
                    ):
                        course = cand
                        if code:
                            by_code[code.casefold()] = cand
        item_lang = item.get("language") if item.get("language") in {"vi", "en"} else None
        title_lang = detect_language(title)
        lang = item_lang or taught_lang or (title_lang if title_lang in {"vi", "en"} else fallback_lang)
        if course is None:
            course = Course(
                owner_id=user.id,
                title=title,
                code=code or None,
                origin="curriculum_seed",
                level=default_level,
                language=lang,
            )
            db.add(course)
            db.flush()
            db.add(
                CourseInfo(
                    course_id=course.id,
                    code=code or None,
                    title=title,
                    credits=item.get("credits"),
                    semester=item.get("semester"),
                    language=lang,
                    source_page=item.get("source_page"),
                )
            )
            if code:
                by_code[code.casefold()] = course
            by_title[title.casefold()] = course
            norm_key = comparison_key(title)
            if norm_key:
                by_norm_title[norm_key].append(course)
        else:
            if code and not course.code:
                course.code = code
                by_code[code.casefold()] = course
            if (
                item.get("credits") is not None
                or item.get("semester") is not None
                or item.get("source_page") is not None
            ):
                info = db.get(CourseInfo, course.id)
                if info is None:
                    db.add(
                        CourseInfo(
                            course_id=course.id,
                            code=course.code,
                            title=course.title,
                            credits=item.get("credits"),
                            semester=item.get("semester"),
                            language=course.language,
                            source_page=item.get("source_page"),
                        )
                    )
                else:
                    if item.get("credits") is not None:
                        info.credits = item.get("credits")
                    if item.get("semester") is not None:
                        info.semester = item.get("semester")
                    if item.get("source_page") is not None:
                        info.source_page = item.get("source_page")
            if item.get("synthetic"):
                alias_key = title.casefold()
                alias_owners[alias_key].add(course.id)
                by_title.setdefault(alias_key, course)
        imported_courses.append(course)

    all_user_courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at, Course.id)
        )
    )
    all_ids = [c.id for c in all_user_courses]
    # A title or imported alias shared by several courses names none of them: such an edge
    # endpoint is skipped rather than bound to whichever row the title index kept.
    title_owners: dict[str, set[str]] = defaultdict(set)
    for c in all_user_courses:
        if c.title:
            title_owners[c.title.strip().casefold()].add(c.id)
    for alias_key, owners in alias_owners.items():
        title_owners[alias_key].update(owners)
    by_title = {
        key: course for key, course in by_title.items() if len(title_owners[key]) <= 1
    }
    existing_pairs = _existing_course_edges(db, all_ids)

    explicit_candidates: list[dict] = []
    for edge in raw_edges:
        p_code = str(edge.get("parent_course_code") or "").strip().casefold()
        c_code = str(edge.get("child_course_code") or "").strip().casefold()
        parent = by_code.get(p_code) or by_title.get(p_code)
        child = by_code.get(c_code) or by_title.get(c_code)
        if parent is not None and child is not None and parent.id != child.id:
            explicit_candidates.append(
                {
                    "parent_course_id": parent.id,
                    "child_course_id": child.id,
                    "origin": str(edge.get("origin") or "curriculum_seed"),
                    "confidence": 1.0,
                    "reason": str(edge.get("reason") or "Curriculum prerequisite.")[:300],
                }
            )

    accepted = _filter_cycle_free_edges(all_ids, existing_pairs, explicit_candidates)
    _save_course_edges(db, user.id, accepted)

    imported_ids = {c.id for c in imported_courses}
    if (
        payload.get("auto_link_prereqs", True)
        and not raw_edges
        and imported_ids
        and len(all_user_courses) >= 2
    ):
        current_pairs = _existing_course_edges(db, all_ids)
        inferred, _, _ = propose_course_prerequisites(
            [{"id": c.id, "code": c.code or "", "title": c.title} for c in all_user_courses],
            existing_edges=current_pairs,
            scoped_course_ids=imported_ids,
            llm=llm,
        )
        _save_course_edges(db, user.id, inferred)
    db.commit()
    return build_program_map(db, user, now)

