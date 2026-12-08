"""Batched queries for Program Map and Course Workspace (issue #322)."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select

from app.formative import (
    build_goal_program_blueprint,
    evaluate_diagnostic,
    generate_diagnostic_questions,
)
from app.llm import LLMClient
from app.planner.fsrs import compute_node_mastery
from app.roadmap import (
    compute_course_tiers,
    extract_program_curriculum,
    link,
    link_outcomes,
    node_spec,
    propose_course_prerequisites,
    propose_roadmap_personalization,
    resolve_week,
    tier_labels,
    week_topics,
)
from app.roadmap.program import _filter_cycle_free_edges

from .catalog_models import RoadmapEdge
from .gating_repository import compute_roadmap_stage_states
from .models import (
    Assessment,
    Course,
    CourseInfo,
    CoursePrereq,
    CourseTextbook,
    DiagnosticSession,
    LearningOutcome,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    RoadmapProposal,
    Syllabus,
    Task,
    User,
)
from .pointer_repository import mastery_cards
from .roadmap_repository import (
    CycleError,
    add_roadmap_edge,
    node_resolved_weeks,
    ordered_nodes,
    persist_generated_edges,
)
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


def _stage_mastery(fsrs_mastery: float, best_test_score: float | None) -> float:
    test_mastery = round((best_test_score or 0.0) / 100.0, 4)
    return max(fsrs_mastery, test_mastery)


def _course_progress_and_status(
    nodes: list[RoadmapNode],
    completed_tasks: set[str],
    in_progress_tasks: set[str],
    mastery_by_node: dict[str, float],
) -> tuple[float, str]:
    """Summarize one course's completion percentage and coarse status."""
    if not nodes:
        return 0.0, "available"
    verified = 0
    done = 0
    started = False
    for node in nodes:
        mastery = _stage_mastery(mastery_by_node.get(node.id, 0.0), node.best_test_score)
        if node.status == "verified_passed" or node.known == "tested" or mastery >= 0.7:
            verified += 1
            done += 1
            started = True
        elif node.status == "self_marked" or node.known is not None or node.id in completed_tasks:
            done += 1
            started = True
        elif (
            node.status in {"in_progress", "needs_review"}
            or node.id in in_progress_tasks
            or mastery > 0.0
        ):
            started = True
    progress_pct = round(100.0 * done / len(nodes), 1)
    if done == len(nodes):
        return progress_pct, ("verified_passed" if verified == len(nodes) else "self_marked")
    if started or done > 0:
        return progress_pct, "in_progress"
    return progress_pct, "available"


def _is_node_done(
    node: RoadmapNode,
    completed_tasks: set[str],
    mastery_by_node: dict[str, float],
) -> bool:
    return (
        node.status in {"verified_passed", "self_marked"}
        or node.known is not None
        or node.id in completed_tasks
        or _stage_mastery(mastery_by_node.get(node.id, 0.0), node.best_test_score) >= 0.7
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

    latest_roadmap_by_course: dict[str, Roadmap] = {}
    for roadmap in db.scalars(
        select(Roadmap)
        .where(Roadmap.course_id.in_(course_ids), Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc(), Roadmap.id)
    ):
        latest_roadmap_by_course.setdefault(roadmap.course_id, roadmap)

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

    course_items: list[dict] = []
    course_nodes_for_pick: list[tuple[Course, Roadmap, list[RoadmapNode], int, str]] = []
    for course in courses:
        roadmap = latest_roadmap_by_course.get(course.id)
        course_nodes = nodes_by_roadmap.get(roadmap.id, []) if roadmap is not None else []
        progress_pct, status = _course_progress_and_status(
            course_nodes, completed_tasks, in_progress_tasks, mastery_by_node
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
        term_start = term_start_by_course.get(course.id) or roadmap.created_at
        resolved = node_resolved_weeks(raw_nodes, term_start=term_start)
        sorted_nodes = ordered_nodes(raw_nodes, resolved)
        pending = [
            node
            for node in sorted_nodes
            if not _is_node_done(node, completed_tasks, mastery_by_node)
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
            "week": resolved.get(chosen.id) or chosen.week or 1,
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
    if not textbooks:
        textbooks = list(
            db.scalars(
                select(CourseTextbook)
                .where(CourseTextbook.course_id == course_id)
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

    topic_weeks = (
        [n.week for n in week_topics(syllabus.raw_text) if n.week is not None]
        if syllabus is not None
        else []
    )
    if not topic_weeks:
        topic_weeks = [
            n.week for n in nodes if n.type != "milestone" and n.week is not None
        ]

    term_start = (
        info.term_start
        if (info is not None and info.term_start)
        else (roadmap.created_at if roadmap is not None else None)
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
                term_start=term_start,
                topic_weeks=topic_weeks,
                is_milestone=True,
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
    sorted_nodes = ordered_nodes(nodes, resolved_weeks)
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
    mastery_by_node = _batched_node_mastery(db, user.id, node_ids, now)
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
                .where(RoadmapEdge.roadmap_id == roadmap.id)
                .order_by(RoadmapEdge.parent_id, RoadmapEdge.child_id)
            )
        ]
        if roadmap is not None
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
    if persist and proposed:
        for edge in proposed:
            db.add(
                CoursePrereq(
                    id=str(uuid4()),
                    parent_course_id=edge["parent_course_id"],
                    child_course_id=edge["child_course_id"],
                    origin=edge["origin"],
                    confidence=edge["confidence"],
                    reason=edge["reason"],
                )
            )
        db.commit()
    return {
        "created_count": len(proposed),
        "provider": provider,
        "fallback_reason": fallback_reason,
        "edges": [
            {
                "parent_course_id": edge["parent_course_id"],
                "child_course_id": edge["child_course_id"],
                "origin": edge["origin"],
                "reason": edge["reason"],
            }
            for edge in proposed
        ],
    }


def import_program_curriculum(
    db,
    user: User,
    payload: dict,
    now: datetime,
    *,
    llm: LLMClient | None = None,
) -> dict:
    """Persist multi-course curriculum courses & cycle-free prerequisites into Program Map."""
    raw_courses = list(payload.get("courses") or [])
    raw_edges = list(payload.get("edges") or [])
    if not raw_courses and payload.get("raw_text"):
        extracted_courses, extracted_edges = extract_program_curriculum(
            str(payload["raw_text"])
        )
        raw_courses = extracted_courses
        if not raw_edges:
            raw_edges = extracted_edges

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

    default_level = str(payload.get("level") or user.account_level or "university")
    if default_level not in {"university", "k12"}:
        default_level = "university"
    default_lang = str(payload.get("language") or "vi")

    imported_courses: list[Course] = []
    for item in raw_courses:
        code = str(item.get("code") or "").strip()
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        course = (
            by_code.get(code.casefold())
            if code
            else None
        ) or by_title.get(title.casefold())
        lang = str(item.get("language") or default_lang)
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
                    language=lang,
                    source_page=item.get("source_page"),
                )
            )
            if code:
                by_code[code.casefold()] = course
            by_title[title.casefold()] = course
        else:
            if code and not course.code:
                course.code = code
        imported_courses.append(course)

    all_user_courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at, Course.id)
        )
    )
    all_ids = [c.id for c in all_user_courses]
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
    for edge in accepted:
        db.add(
            CoursePrereq(
                id=str(uuid4()),
                parent_course_id=edge["parent_course_id"],
                child_course_id=edge["child_course_id"],
                origin=edge["origin"],
                confidence=edge["confidence"],
                reason=edge["reason"],
            )
        )
    db.flush()

    if payload.get("auto_link_prereqs", True) and len(all_user_courses) >= 2:
        current_pairs = _existing_course_edges(db, all_ids)
        inferred, _, _ = propose_course_prerequisites(
            [{"id": c.id, "code": c.code or "", "title": c.title} for c in all_user_courses],
            existing_edges=current_pairs,
            llm=llm,
        )
        for edge in inferred:
            db.add(
                CoursePrereq(
                    id=str(uuid4()),
                    parent_course_id=edge["parent_course_id"],
                    child_course_id=edge["child_course_id"],
                    origin=edge["origin"],
                    confidence=edge["confidence"],
                    reason=edge["reason"],
                )
            )
    db.commit()
    return build_program_map(db, user, now)


def _public_diagnostic_question(q: dict) -> dict:
    return {
        "id": q["id"],
        "course_code": q["course_code"],
        "topic": q["topic"],
        "prompt": q["prompt"],
        "choices": q["choices"],
        "origin": q.get("origin", "ai_formative"),
        "source_id": q.get("source_id") or f"catalog:{str(q.get('course_code') or '').lower()}",
        "location": q.get("location")
        or (f"page {q['source_page']}" if q.get("source_page") else q.get("source_ref", "")),
        "source_ref": q["source_ref"],
        "source_page": q.get("source_page"),
        "quote": q["quote"],
    }


def start_diagnostic_session(
    db,
    user: User,
    *,
    track: str | None,
    goal_text: str,
    self_level: str,
    weekly_hours: int,
    target_deadline: str | None,
    now: datetime,
    llm: LLMClient | None = None,
) -> dict:
    """Create and persist an onboarding diagnostic session without exposing answer keys."""
    resolved_track = track or ("k12_vn" if user.account_level == "k12" else "it_cs")
    questions, provider, fallback_reason = generate_diagnostic_questions(
        resolved_track,
        goal_text,
        self_level,
        llm=llm,
    )
    session = DiagnosticSession(
        id=str(uuid4()),
        user_id=user.id,
        track=resolved_track,
        goal_text=goal_text,
        self_level=self_level,
        weekly_hours=weekly_hours,
        target_deadline=target_deadline,
        questions_json=json.dumps(questions, ensure_ascii=False),
        provider=provider,
        fallback_reason=fallback_reason,
        created_at=now,
    )
    db.add(session)
    db.commit()
    return {
        "diagnostic_id": session.id,
        "track": resolved_track,
        "provider": provider,
        "fallback_reason": fallback_reason,
        "questions": [_public_diagnostic_question(q) for q in questions],
    }


def submit_diagnostic_session(
    db,
    user: User,
    diagnostic_id: str,
    answers: list[dict],
    now: datetime,
) -> dict | None:
    """Grade onboarding diagnostic, materialize personalized courses & prereqs, return map."""
    session = db.scalar(
        select(DiagnosticSession).where(
            DiagnosticSession.id == diagnostic_id,
            DiagnosticSession.user_id == user.id,
        )
    )
    if session is None:
        return None
    if session.completed_at is not None and session.summary_json:
        return {
            "diagnostic_summary": json.loads(session.summary_json),
            "program_map": build_program_map(db, user, now),
        }

    questions = json.loads(session.questions_json or "[]")
    result = evaluate_diagnostic(questions, answers, session.self_level)
    public_summary = {
        "score_pct": result["score_pct"],
        "assessed_level": result["assessed_level"],
        "weak_topics": result["weak_topics"],
        "skill_bands": result["skill_bands"],
    }

    courses_bp, edges_bp = build_goal_program_blueprint(
        session.track,
        session.goal_text,
        result["assessed_level"],
        session.weekly_hours,
        result["weak_topics"],
        result["mastered_topics"],
    )

    existing_courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at, Course.id)
        )
    )
    by_code: dict[str, Course] = {
        c.code.casefold(): c for c in existing_courses if c.code
    }
    by_title: dict[str, Course] = {
        c.title.casefold(): c for c in existing_courses if c.title
    }
    existing_roadmaps = set(
        db.scalars(
            select(Roadmap.course_id).where(Roadmap.user_id == user.id)
        )
    )
    default_level = "k12" if session.track == "k12_vn" else "university"

    for bp in courses_bp:
        code_key = bp["code"].casefold()
        course = by_code.get(code_key) or by_title.get(bp["title"].casefold())
        if course is None:
            course = Course(
                id=str(uuid4()),
                owner_id=user.id,
                title=bp["title"],
                code=bp["code"],
                origin="curriculum_seed",
                level=default_level,
                language=bp["language"],
            )
            db.add(course)
            db.flush()
            db.add(
                CourseInfo(
                    course_id=course.id,
                    code=bp["code"],
                    title=bp["title"],
                    credits=bp["credits"],
                    language=bp["language"],
                    description=bp["description"],
                    source_page=1,
                )
            )
            by_code[code_key] = course
            by_title[bp["title"].casefold()] = course

        if course.id not in existing_roadmaps and bp["topics"]:
            roadmap = Roadmap(
                id=str(uuid4()),
                course_id=course.id,
                user_id=user.id,
                title=f"{course.title} Roadmap",
                created_at=now,
            )
            db.add(roadmap)
            db.flush()
            known_by_title = {
                t["title"]: bool(t.get("known_tested")) for t in bp["topics"]
            }
            specs = link(
                [
                    node_spec(
                        {
                            "title": t["title"],
                            "kind": "topic",
                            "week": t["week"],
                            "duration_minutes": t["duration_minutes"],
                        }
                    )
                    for t in bp["topics"]
                ]
            )
            nodes = [
                RoadmapNode(
                    id=spec.id,
                    roadmap_id=roadmap.id,
                    type=spec.kind,
                    title=spec.title,
                    week=spec.week,
                    duration_minutes=spec.duration_minutes,
                    origin="syllabus",
                    known="tested" if known_by_title.get(spec.title) else None,
                    status="verified_passed" if known_by_title.get(spec.title) else "available",
                    best_test_score=100.0 if known_by_title.get(spec.title) else None,
                )
                for spec in specs
            ]
            db.add_all(nodes)
            db.flush()
            persist_generated_edges(db, roadmap, nodes)
            existing_roadmaps.add(course.id)

    all_user_courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at, Course.id)
        )
    )
    all_ids = [c.id for c in all_user_courses]
    existing_pairs = _existing_course_edges(db, all_ids)
    candidates: list[dict] = []
    for edge in edges_bp:
        p = by_code.get(edge["parent_course_code"].casefold())
        ch = by_code.get(edge["child_course_code"].casefold())
        if p is not None and ch is not None and p.id != ch.id:
            candidates.append(
                {
                    "parent_course_id": p.id,
                    "child_course_id": ch.id,
                    "origin": edge["origin"],
                    "confidence": 1.0,
                    "reason": edge["reason"][:300],
                }
            )
    for accepted in _filter_cycle_free_edges(all_ids, existing_pairs, candidates):
        db.add(
            CoursePrereq(
                id=str(uuid4()),
                parent_course_id=accepted["parent_course_id"],
                child_course_id=accepted["child_course_id"],
                origin=accepted["origin"],
                confidence=accepted["confidence"],
                reason=accepted["reason"],
            )
        )

    session.answers_json = json.dumps(answers, ensure_ascii=False)
    session.summary_json = json.dumps(public_summary, ensure_ascii=False)
    session.completed_at = now
    db.commit()
    return {
        "diagnostic_summary": public_summary,
        "program_map": build_program_map(db, user, now),
    }


PROPOSE_PER_MINUTE = 5
PROPOSE_PER_DAY = 30


def check_propose_rate_limit(db, user_id: str, now: datetime) -> None:
    """Enforce per-user burst and daily quota before invoking roadmap:propose."""
    recent_minute = int(
        db.scalar(
            select(func.count())
            .select_from(RoadmapProposal)
            .where(
                RoadmapProposal.user_id == user_id,
                RoadmapProposal.created_at > now - timedelta(minutes=1),
            )
        )
        or 0
    )
    if recent_minute >= PROPOSE_PER_MINUTE:
        raise HTTPException(
            429,
            "Too many roadmap personalization requests. Please wait before trying again.",
            headers={"Retry-After": "60"},
        )
    recent_day = int(
        db.scalar(
            select(func.count())
            .select_from(RoadmapProposal)
            .where(
                RoadmapProposal.user_id == user_id,
                RoadmapProposal.created_at > now - timedelta(days=1),
            )
        )
        or 0
    )
    if recent_day >= PROPOSE_PER_DAY:
        raise HTTPException(
            429,
            "Daily roadmap personalization quota reached.",
            headers={"Retry-After": "3600"},
        )


def _roadmap_snapshot_hash(nodes: list[RoadmapNode]) -> str:
    """Deterministic digest of roadmap node state to detect concurrent edits (#375)."""
    canonical = sorted(
        (
            n.id,
            n.type,
            n.week,
            n.duration_minutes,
            n.known,
            n.status,
        )
        for n in nodes
    )
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def propose_course_roadmap(
    db,
    user: User,
    course: Course,
    *,
    weekly_hours: int,
    target_goal: str,
    current_level: str,
    now: datetime,
    llm: LLMClient | None = None,
) -> dict | None:
    """Create and persist a roadmap personalization proposal for ``course``."""
    roadmap = db.scalar(
        select(Roadmap)
        .where(Roadmap.course_id == course.id, Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc(), Roadmap.id.desc())
        .limit(1)
    )
    if roadmap is None:
        return None
    nodes = list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap.id)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
        )
    )
    resolved = node_resolved_weeks(nodes, term_start=roadmap.created_at)
    node_dicts = [
        {
            "id": n.id,
            "title": n.title,
            "type": n.type,
            "week": n.week,
            "resolved_week": resolved.get(n.id),
            "origin": n.origin,
            "duration_minutes": n.duration_minutes,
            "known": n.known,
            "status": n.status,
            "best_test_score": n.best_test_score,
        }
        for n in ordered_nodes(nodes, resolved)
    ]
    changes, summary, provider, fallback_reason = propose_roadmap_personalization(
        node_dicts,
        weekly_hours=weekly_hours,
        target_goal=target_goal,
        current_level=current_level,
        language=course.language or "en",
        llm=llm,
    )
    proposal = RoadmapProposal(
        id=str(uuid4()),
        roadmap_id=roadmap.id,
        course_id=course.id,
        user_id=user.id,
        weekly_hours=weekly_hours,
        target_goal=target_goal,
        current_level=current_level,
        summary=summary,
        changes_json=json.dumps(changes, ensure_ascii=False),
        snapshot_hash=_roadmap_snapshot_hash(nodes),
        provider=provider,
        fallback_reason=fallback_reason,
        created_at=now,
    )
    db.add(proposal)
    db.commit()
    return {
        "proposal_id": proposal.id,
        "provider": provider,
        "fallback_reason": fallback_reason,
        "summary": summary,
        "changes": changes,
    }


def accept_course_roadmap_proposal(
    db,
    user: User,
    course: Course,
    *,
    proposal_id: str,
    accepted_change_indices: list[int] | None,
    now: datetime,
) -> dict | None:
    """Apply accepted roadmap proposal changes without deleting syllabus topics."""
    proposal = db.scalar(
        select(RoadmapProposal).where(
            RoadmapProposal.id == proposal_id,
            RoadmapProposal.course_id == course.id,
            RoadmapProposal.user_id == user.id,
        )
    )
    if proposal is None:
        return None
    changes: list[dict] = json.loads(proposal.changes_json or "[]")
    if accepted_change_indices is None:
        selected = list(range(len(changes)))
    else:
        seen_idx: set[int] = set()
        selected = []
        for idx in accepted_change_indices:
            if 0 <= idx < len(changes) and idx not in seen_idx:
                seen_idx.add(idx)
                selected.append(idx)

    # Idempotent retry recovery runs BEFORE snapshot staleness validation (#375).
    if proposal.accepted_at is not None and proposal.accepted_indices_json is not None:
        prev_indices = json.loads(proposal.accepted_indices_json)
        if prev_indices == selected:
            stored = json.loads(
                proposal.applied_result_json
                or '{"applied_count": 0, "updated_node_ids": []}'
            )
            return {
                "proposal_id": proposal.id,
                "roadmap_id": proposal.roadmap_id,
                "applied_count": int(stored.get("applied_count", 0)),
                "updated_node_ids": list(stored.get("updated_node_ids", [])),
            }
        raise HTTPException(409, "proposal_already_accepted_with_different_indices")

    nodes = {
        n.id: n
        for n in db.scalars(
            select(RoadmapNode).where(RoadmapNode.roadmap_id == proposal.roadmap_id)
        )
    }
    if proposal.snapshot_hash:
        current_hash = _roadmap_snapshot_hash(list(nodes.values()))
        if current_hash != proposal.snapshot_hash:
            raise HTTPException(409, "roadmap_modified_since_proposal")
    updated_ids: list[str] = []
    applied_count = 0

    for idx in selected:
        ch = changes[idx]
        anchor = nodes.get(str(ch.get("node_id") or ""))
        if anchor is None:
            continue
        action = str(ch.get("action") or "")
        to_val = ch.get("to_value")

        if action == "adjust_minutes" and to_val is not None:
            anchor.duration_minutes = max(15, min(240, int(to_val)))
            updated_ids.append(anchor.id)
            applied_count += 1
        elif action == "skip_known":
            anchor.known = anchor.known or "learner"
            if anchor.status != "verified_passed":
                anchor.status = "self_marked"
            updated_ids.append(anchor.id)
            applied_count += 1
        elif action == "split_week" and to_val is not None:
            anchor.week = max(1, int(to_val))
            updated_ids.append(anchor.id)
            applied_count += 1
        elif action == "add_foundation":
            foundation = RoadmapNode(
                id=str(uuid4()),
                roadmap_id=proposal.roadmap_id,
                type="topic",
                title=str(to_val or f"Foundation review: {anchor.title}")[:200],
                week=anchor.week,
                duration_minutes=45,
                origin="user_custom",
                status="available",
            )
            db.add(foundation)
            db.flush()
            try:
                add_roadmap_edge(
                    db,
                    proposal.roadmap_id,
                    foundation.id,
                    anchor.id,
                    kind="strict",
                    origin="user",
                    confidence=1.0,
                    reason=str(ch.get("reason") or "Foundation prep")[:240],
                    created_by=user.id,
                )
            except CycleError:
                pass
            updated_ids.append(foundation.id)
            applied_count += 1
        elif action == "reorder_within_week":
            if to_val is not None and isinstance(to_val, int):
                anchor.week = max(1, to_val)
            updated_ids.append(anchor.id)
            applied_count += 1

    dedup_updated = list(dict.fromkeys(updated_ids))
    proposal.accepted_indices_json = json.dumps(selected)
    proposal.applied_result_json = json.dumps(
        {"applied_count": applied_count, "updated_node_ids": dedup_updated}
    )
    proposal.accepted_at = now
    db.commit()
    return {
        "proposal_id": proposal.id,
        "roadmap_id": proposal.roadmap_id,
        "applied_count": applied_count,
        "updated_node_ids": dedup_updated,
    }

