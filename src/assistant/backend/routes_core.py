"""Core loop endpoints: syllabus, roadmap generation and scheduling (issue #63, spec 8.1-8.4).

HTTP and storage only (ADR 003): parsing lives in app.syllabus, node rules in
app.roadmap, and scheduling goes through services.schedule_roadmap to the shared planner.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.concepts.normalize import slugify
from app.concepts.syllabus_concepts import extract_course_concepts
from app.llm import (
    can_invoke_llm,
    classify_llm_error,
    get_client,
    is_live_client,
    live_llm_configured,
    warn_live_fallback,
)
from app.planner import diff
from app.roadmap import (
    STRICT_CONFIDENCE,
    Edge,
    decode_covers,
    infer_prerequisites,
    link,
    node_spec,
    prerequisites,
    week_sort_key,
)
from app.roadmap.builder import propose_prerequisites_outcome
from app.roadmap.graph import would_create_cycle_adjacency
from app.syllabus import (
    extract_topic_pages,
)

from .catalog_models import RoadmapEdge
from .catalog_repository import refresh_node_sources
from .dependencies import DB, LLM, CurrentUser
from .gating_repository import compute_roadmap_stage_states, stage_task_statuses
from .llm_usage import track_llm_usage
from .material_repository import enqueue_mapping
from .models import (
    NODE_TASK_ORDER,
    Assessment,
    Course,
    CourseInfo,
    LearningOutcome,
    Notification,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    User,
)
from .personalize_repository import (
    accept_course_roadmap,
    get_course_proposal,
    propose_course_roadmap,
)
from .rate_limit import (
    ROADMAP_GENERATE_PER_DAY,
    ROADMAP_GENERATE_PER_MINUTE,
    enforce_rate_limit,
    rate_limit_response,
)
from .roadmap_repository import (
    fallback_task_week,
    node_resolved_weeks,
    ordered_nodes,
    persist_built_edges,
    persist_generated_edges,
    rebuild_week_order,
)
from .routes_courses import owned_course
from .schemas import (
    CustomTopicIn,
    PlanRequest,
    ProposedEntry,
    RoadmapAcceptIn,
    RoadmapAcceptOut,
    RoadmapGenerateIn,
    RoadmapOut,
    RoadmapProposeIn,
    RoadmapProposeOut,
    RoadmapReplanIn,
    RoadmapReplanOut,
    RoadmapScheduleIn,
    RoadmapScheduleOut,
    SyllabusChangesApplyIn,
    SyllabusChangesOut,
    WorkspaceStageOut,
)
from .services import (
    MAX_PLAN_HORIZON,
    REPLAN_DAILY_MINUTES,
    ROADMAP_SESSION_MINUTES,
    make_plan,
    serialize_schedule_changes,
    task_due_at,
)
from .services import schedule_roadmap as plan_roadmap
from .syllabus_repository import (
    StaleUndo,
    allocate_study_minutes,
    apply_changes,
    latest_syllabus,
    preview,
    proposed_changes,
    record_schedule,
    replan,
    syllabus_specs,
    sync_dated_milestone_weeks,
    undo,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Syllabus and roadmap"])



from .routes_syllabus import (
    _course_syllabus,
    _parsed_course_info,
    _refresh_sources_after_save,
    _save_syllabus,
    _syllabus_payload,
    _sync_parsed_rows,
    create_syllabus,
    get_syllabus,
    preview_syllabus,
    update_syllabus,
    update_syllabus_by_id,
)
from .routes_syllabus import router as syllabus_router

__all__ = [
    "_course_syllabus",
    "_owned_roadmap",
    "_parsed_course_info",
    "_refresh_sources_after_save",
    "_roadmap_nodes",
    "_roadmap_payload",
    "_save_syllabus",
    "_syllabus_payload",
    "_sync_parsed_rows",
    "accept_roadmap_changes",
    "add_custom_topic",
    "apply_syllabus_changes",
    "create_syllabus",
    "generate_roadmap",
    "get_client",
    "get_roadmap",
    "get_roadmap_proposal",
    "get_syllabus",
    "get_syllabus_changes",
    "list_course_roadmaps",
    "persist_built_edges",
    "preview_syllabus",
    "propose_roadmap_changes",
    "refresh_node_sources",
    "replan_roadmap",
    "router",
    "schedule_roadmap",
    "sync_dated_milestone_weeks",
    "undo_syllabus_changes",
    "update_syllabus",
    "update_syllabus_by_id",
]

router.include_router(syllabus_router)


# --- Roadmap -----------------------------------------------------------------


def _owned_roadmap(db, roadmap_id: str, user_id: str) -> Roadmap:
    roadmap = db.get(Roadmap, roadmap_id)
    course = roadmap and db.get(Course, roadmap.course_id)
    if (
        roadmap is None
        or roadmap.user_id != user_id
        or course is None
        or (course.owner_id != user_id)
    ):
        raise HTTPException(404, "Roadmap not found")
    return roadmap


def _roadmap_nodes(db, roadmap_id: str) -> list[RoadmapNode]:
    return list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap_id)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
        )
    )


def _roadmap_payload(
    roadmap: Roadmap,
    nodes: list[RoadmapNode],
    *,
    db=None,
    strict_edges: list[tuple[str, str]] | None = None,
    task_statuses: dict[str, str] | None = None,
    gating_mode: str = "strict",
    provider: str = "offline",
    fallback_reason: str | None = None,
) -> dict:
    resolved = node_resolved_weeks(nodes, term_start=roadmap.created_at)
    sorted_nodes = ordered_nodes(nodes, resolved)
    edges = strict_edges
    if edges is None and db is not None:
        edges = [
            (edge.parent_id, edge.child_id)
            for edge in db.scalars(
                select(RoadmapEdge).where(
                    RoadmapEdge.roadmap_id == roadmap.id,
                    RoadmapEdge.kind == "strict",
                )
            )
        ]
        course = db.get(Course, roadmap.course_id)
        if course is not None:
            gating_mode = course.gating_mode
    if task_statuses is None and db is not None:
        # Completing a task moves Task.status, not the node: the workspace and graph
        # count it, so roadmap responses must too.
        task_statuses = stage_task_statuses(db, roadmap.user_id, [n.id for n in nodes])
    _, gate_locks, effective_statuses = compute_roadmap_stage_states(
        sorted_nodes, edges or (), task_statuses=task_statuses, gating_mode=gating_mode
    )
    return {
        "id": roadmap.id,
        "roadmap_id": roadmap.id,
        "course_id": roadmap.course_id,
        "user_id": roadmap.user_id,
        "title": roadmap.title,
        "created_at": roadmap.created_at,
        "provider": provider,
        "fallback_reason": fallback_reason,
        "nodes": [
            {
                "id": node.id,
                "roadmap_id": node.roadmap_id,
                "type": node.type,
                "kind": node.type,
                "title": node.title,
                "week": node.week,
                "resolved_week": resolved.get(node.id),
                "origin": node.origin,
                "source_page": node.source_page,
                "duration_minutes": node.duration_minutes,
                "est_minutes": node.duration_minutes,
                "due_at": node.due_at,
                "covers": decode_covers(node.covers),
                "status": effective_statuses.get(node.id, node.status),
                "gate_locked": gate_locks.get(node.id, False),
                "best_test_score": node.best_test_score,
            }
            for node in sorted_nodes
        ],
    }


@router.post(
    "/courses/{course_id}/roadmap:generate",
    response_model=RoadmapOut,
    status_code=201,
    responses=rate_limit_response("Roadmap generation rate limit reached"),
)
def generate_roadmap(
    course_id: str,
    request: Request,
    response: Response,
    db: DB,
    user: CurrentUser,
    llm: LLM,
    data: RoadmapGenerateIn | None = None,
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", min_length=1, max_length=128
    ),
):
    """Nodes from the body, else derived from the syllabus (the given or latest one).

    With an ``Idempotency-Key`` header (#436), a retry of the same request returns the
    roadmap the first one made (200) instead of building a second copy.
    """
    if idempotency_key is None:
        course = owned_course(db, course_id, user.id)
        _limit_roadmap_generation(db, user, llm, request)
        return _generate_roadmap(course, request, db, user, llm, data, None)
    key = idempotency_key.strip()
    if not key:
        raise HTTPException(422, "Idempotency-Key must not be blank")
    course = owned_course(db, course_id, user.id)
    with _generate_lock(user.id, key):
        # A retry of a built roadmap, even one that waited for the first, is not charged.
        existing = _keyed_roadmap(db, user.id, key)
        if existing is not None:
            return _replay_generated(db, existing, course_id, response)
        # Before generating: the limiter commits, so run it before any advisory lock (#625).
        # The PostgreSQL advisory lock is acquired inside _build_roadmap only for the short
        # DB write transaction after live LLM calls finish (#704).
        _limit_roadmap_generation(db, user, llm, request)
        existing = _keyed_roadmap(db, user.id, key)
        if existing is not None:
            return _replay_generated(db, existing, course_id, response)
        try:
            payload, _ = _generate_roadmap(
                course, request, db, user, llm, data, key, response=response
            )
            return payload
        except IntegrityError:
            db.rollback()
            existing = _keyed_roadmap(db, user.id, key)
            if existing is None:
                raise
            return _replay_generated(db, existing, course_id, response)


def _limit_roadmap_generation(db, user, llm, request: Request) -> None:
    if can_invoke_llm(llm):
        enforce_rate_limit(
            db,
            user.id,
            "roadmap_generate",
            per_minute=ROADMAP_GENERATE_PER_MINUTE,
            per_day=ROADMAP_GENERATE_PER_DAY,
            detail="Roadmap generation rate limit reached",
            now=request.app.state.now(),
        )


_GENERATE_LOCK_STRIPES = 64
# One generation per (learner, key) in this process; PostgreSQL adds an advisory lock
# so replicas agree too, and the unique index is the last line of defence.
_GENERATE_LOCKS: tuple[threading.Lock, ...] = tuple(
    threading.Lock() for _ in range(_GENERATE_LOCK_STRIPES)
)


def _generate_lock(user_id: str, key: str) -> threading.Lock:
    return _GENERATE_LOCKS[hash((user_id, key)) % _GENERATE_LOCK_STRIPES]


def _keyed_roadmap(db, user_id: str, key: str) -> Roadmap | None:
    return db.scalar(
        select(Roadmap).where(Roadmap.user_id == user_id, Roadmap.idempotency_key == key)
    )


def _replay_generated(db, roadmap: Roadmap, course_id: str, response: Response) -> dict:
    if roadmap.course_id != course_id:
        raise HTTPException(409, "Idempotency-Key was already used for another course")
    response.status_code = 200
    return _roadmap_payload(roadmap, _roadmap_nodes(db, roadmap.id), db=db)


def _generate_roadmap(
    course: Course,
    request: Request,
    db,
    user,
    llm,
    data: RoadmapGenerateIn | None,
    idempotency_key: str | None,
    *,
    response: Response | None = None,
):
    with track_llm_usage(db, "roadmap_generate", request.app.state.now()):
        result = _build_roadmap(
            course, request, db, user, llm, data, idempotency_key, response=response
        )
    return result if response is not None else result[0]


def _build_roadmap(
    course: Course,
    request: Request,
    db,
    user,
    llm,
    data: RoadmapGenerateIn | None,
    idempotency_key: str | None,
    *,
    response: Response | None = None,
) -> tuple[dict, bool]:
    course_id = course.id
    user_id = user.id
    course_title = course.title
    effective_level = (
        "k12"
        if user.account_level == "k12" or course.level == "k12"
        else user.account_level
    )
    data = data or RoadmapGenerateIn()
    syllabus = (
        _course_syllabus(db, course_id, data.syllabus_id)
        if data.syllabus_id
        else latest_syllabus(db, course_id)
    )
    has_syllabus = syllabus is not None
    syllabus_raw_text = syllabus.raw_text if syllabus is not None else None
    if data.nodes:
        specs = [node_spec(node.model_dump()) for node in data.nodes]
        if any(s.kind != "milestone" and s.week is not None for s in specs):
            specs = [
                *[
                    s
                    for s in specs
                    if not (
                        s.kind == "milestone"
                        and s.week is None
                        and s.due_at is None
                        and s.covers is None
                    )
                ],
                *[
                    s
                    for s in specs
                    if s.kind == "milestone"
                    and s.week is None
                    and s.due_at is None
                    and s.covers is None
                ],
            ]
    elif syllabus is not None:
        specs = syllabus_specs(db, syllabus)
    else:
        specs = []

    now = request.app.state.now()
    topic_pages = extract_topic_pages(syllabus_raw_text) if syllabus_raw_text is not None else {}
    assessment_pages = (
        {
            row.name.casefold(): row.source_page
            for row in db.scalars(
                select(Assessment).where(Assessment.syllabus_id == syllabus.id)
            )
        }
        if syllabus is not None
        else {}
    )
    latest_created = db.scalar(
        select(Roadmap.created_at)
        .where(Roadmap.course_id == course_id, Roadmap.user_id == user_id)
        .order_by(Roadmap.created_at.desc())
        .limit(1)
    )
    created_at = now
    if latest_created is not None:
        comparable_latest = (
            latest_created.replace(tzinfo=now.tzinfo)
            if latest_created.tzinfo is None and now.tzinfo is not None
            else latest_created
        )
        if comparable_latest >= now:
            created_at = comparable_latest + timedelta(microseconds=1)
    explicit_duration_indices = {
        idx for idx, spec in enumerate(specs) if spec.duration_minutes is not None
    }
    linked_specs = link(specs)
    course_info = db.get(CourseInfo, course_id)
    outcomes = (
        list(
            db.scalars(
                select(LearningOutcome).where(LearningOutcome.syllabus_id == syllabus.id)
            )
        )
        if syllabus is not None
        else []
    )
    outcome_dicts = [
        {"code": o.code, "text": o.description, "source_page": o.source_page or 1}
        for o in outcomes
    ]
    has_duration_signal = bool(user.weekly_hours or (course_info and course_info.credits))
    # Allocate real weekly durations for all syllabus-derived roadmaps and whenever
    # learner weekly_hours or course credits exist; preserve caller-supplied bare
    # `data.nodes` fixtures when no duration signal is configured.
    if not data.nodes or has_duration_signal:
        allocated_specs = allocate_study_minutes(
            db, user, course_id, linked_specs, outcomes, created_at, explicit_duration_indices
        )
    else:
        allocated_specs = linked_specs

    # Build topic candidates and run live LLM prerequisite inference BEFORE acquiring
    # any write transaction or PostgreSQL advisory lock (#704).
    provider = "offline"
    fallback_reason: str | None = "not_configured"
    topic_specs = [spec for spec in allocated_specs if spec.kind == "topic"]
    slug_to_id: dict[str, str] = {}
    proposed_edges: list[Edge] = []
    if topic_specs:
        used_slugs: set[str] = set()
        topic_candidates: list[dict] = []
        for idx, spec in enumerate(topic_specs):
            base = slugify(spec.title) or f"topic-{idx + 1}"
            slug = base
            suffix = 2
            while slug in used_slugs:
                slug = f"{base}-{suffix}"
                suffix += 1
            used_slugs.add(slug)
            slug_to_id[slug] = spec.id
            topic_candidates.append(
                {"slug": slug, "title": spec.title, "week": spec.week}
            )

        if len(topic_candidates) < 2:
            if can_invoke_llm(llm):
                fallback_reason = "too_few_topics"
            elif live_llm_configured():
                warn_live_fallback("roadmap_generate", "not_configured")
        else:
            # Always project deterministic canonical prerequisite rules offline for
            # syllabus-derived roadmaps (#438), while preserving exact caller-supplied
            # node fixtures when `data.nodes` is provided explicitly.
            canonical_edges = (
                infer_prerequisites(
                    topic_candidates,
                    min_confidence=STRICT_CONFIDENCE,
                    reconcile_graph=False,
                    account_level=effective_level,
                )
                if not data.nodes and has_syllabus
                else []
            )
            llm_edges: list[Edge] = []
            if can_invoke_llm(llm):
                # Release the read transaction before live LLM call (#704).
                db.rollback()
                live = is_live_client(llm)
                try:
                    # Defer bidirectional tie-breaking and transitive reduction until we
                    # check candidates against existing/copied edges on this roadmap (#390).
                    llm_edges, failure = propose_prerequisites_outcome(
                        llm,
                        topic_candidates,
                        min_confidence=STRICT_CONFIDENCE,
                        reconcile_graph=False,
                    )
                    if failure is None:
                        provider = "llm" if live else "offline"
                        fallback_reason = None if live else "not_configured"
                    else:
                        fallback_reason = failure
                except Exception as exc:  # noqa: BLE001
                    fallback_reason = classify_llm_error(exc)
                    warn_live_fallback("roadmap_generate", fallback_reason)
            elif live_llm_configured():
                warn_live_fallback("roadmap_generate", "not_configured")

            combined_map: dict[tuple[str, str], Edge] = {}
            for edge in (*canonical_edges, *llm_edges):
                pair = (edge.parent, edge.child)
                prev = combined_map.get(pair)
                if prev is None or edge.confidence > prev.confidence:
                    combined_map[pair] = edge
            proposed_edges = list(combined_map.values())
    elif can_invoke_llm(llm):
        fallback_reason = "too_few_topics"  # no topics to link, so no call was made
    elif live_llm_configured():
        warn_live_fallback("roadmap_generate", "not_configured")

    if idempotency_key is not None and db.get_bind().dialect.name == "postgresql":
        db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(
                        f"roadmap_generate:{user_id}:{idempotency_key}", 0
                    )
                )
            )
        )
    if idempotency_key is not None:
        existing = _keyed_roadmap(db, user_id, idempotency_key)
        if existing is not None and response is not None:
            return _replay_generated(db, existing, course_id, response), True

    roadmap = Roadmap(
        course_id=course_id,
        user_id=user_id,
        title=data.title or f"{course_title} roadmap",
        created_at=created_at,
        idempotency_key=idempotency_key,
    )
    db.add(roadmap)
    db.flush()
    nodes = [
        RoadmapNode(
            id=spec.id,
            roadmap_id=roadmap.id,
            type=spec.kind,
            title=spec.title,
            week=spec.week,
            duration_minutes=spec.duration_minutes,
            due_at=spec.due_at,
            covers=None if spec.covers is None else json.dumps(spec.covers),
            origin=spec.origin,
            source_page=(
                assessment_pages.get(spec.title.casefold())
                if spec.kind == "milestone"
                else topic_pages.get((spec.week, spec.title.casefold()))
            ),
        )
        for spec in allocated_specs
    ]
    topic_nodes = [n for n in nodes if n.type == "topic"]
    db.add_all(nodes)
    db.flush()
    persist_generated_edges(db, roadmap, nodes)

    # A confirmed syllabus stores its parsed JSON, not the original pages; its topic
    # citations already came from that JSON, so only plain text is searched here.
    if (
        has_syllabus
        and syllabus_raw_text
        and not syllabus_raw_text.lstrip().startswith("{")
        and topic_nodes
    ):
        extracted = extract_course_concepts(
            {
                "weeks": [
                    {"week": n.week, "topics": [n.title], "source_page": n.source_page or 1}
                    for n in topic_nodes
                ],
                "outcomes": outcome_dicts,
            },
            syllabus_raw_text.split("\f") if "\f" in syllabus_raw_text else [syllabus_raw_text],
            llm=None,
        )
        page_by_title = {
            str(c.get("title") or "").casefold(): c.get("source_page")
            for c in extracted
            if c.get("source_page")
        }
        for node in topic_nodes:
            if node.source_page is None and node.title.casefold() in page_by_title:
                node.source_page = page_by_title[node.title.casefold()]

    if proposed_edges:
        db.flush()
        adjacency: dict[str, list[str]] = {n.id: [] for n in nodes}
        existing_strict: set[tuple[str, str]] = set()
        for parent_id, child_id, kind in db.execute(
            select(
                RoadmapEdge.parent_id,
                RoadmapEdge.child_id,
                RoadmapEdge.kind,
            ).where(RoadmapEdge.roadmap_id == roadmap.id)
        ):
            if parent_id in adjacency:
                adjacency[parent_id].append(child_id)
            if kind == "strict":
                existing_strict.add((parent_id, child_id))
        # The repository's cycle check also follows milestone coverage links.
        for milestone_id, covered_ids in prerequisites(nodes).items():
            for covered_id in covered_ids:
                adjacency.setdefault(covered_id, []).append(milestone_id)
        week_by_slug = {c["slug"]: c["week"] for c in topic_candidates}
        order_by_slug = {c["slug"]: idx for idx, c in enumerate(topic_candidates)}
        accepted: list[Edge] = []
        accepted_pairs: set[tuple[str, str]] = set()
        # Most confident (then earlier-week/earlier-listed) first, so of two
        # conflicting proposals the stronger feasible one becomes the gate.
        for e in sorted(
            proposed_edges,
            key=lambda edge: (
                -edge.confidence,
                week_sort_key(week_by_slug.get(edge.parent)),
                order_by_slug.get(edge.parent, 0),
                edge.parent,
                edge.child,
            ),
        ):
            parent_id, child_id = slug_to_id.get(e.parent), slug_to_id.get(e.child)
            if (
                parent_id is None
                or child_id is None
                or (parent_id, child_id) in accepted_pairs
                or would_create_cycle_adjacency(adjacency, parent_id, child_id)
            ):
                continue
            if child_id not in adjacency[parent_id]:  # a week-order pair is upgraded
                adjacency[parent_id].append(child_id)
            accepted_pairs.add((parent_id, child_id))
            accepted.append(
                Edge(
                    parent=parent_id,
                    child=child_id,
                    kind="strict",
                    confidence=e.confidence,
                    reason=e.reason,
                )
            )

        # Prune redundant newly proposed strict shortcuts against the full
        # reconciled strict DAG (existing + accepted), while keeping any direct
        # edge whose indirect path failed cycle validation above.
        strict_adj: dict[str, set[str]] = {}
        for p_id, c_id in existing_strict:
            strict_adj.setdefault(p_id, set()).add(c_id)
        for edge in accepted:
            strict_adj.setdefault(edge.parent, set()).add(edge.child)

        def _indirect_strict_path(start: str, target: str) -> bool:
            stack = [nxt for nxt in strict_adj.get(start, ()) if nxt != target]
            seen = set(stack)
            while stack:
                curr = stack.pop()
                if curr == target:
                    return True
                for nxt in strict_adj.get(curr, ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            return False

        kept = [
            edge
            for edge in accepted
            if (edge.parent, edge.child) in existing_strict
            or not _indirect_strict_path(edge.parent, edge.child)
        ]
        if kept:
            persist_built_edges(db, roadmap.id, kept, created_by=user_id)

    # Material uploaded before this roadmap existed is mapped onto it in the background.
    course_ref = db.get(Course, course_id)
    if course_ref is not None:
        enqueue_mapping(db, course_ref, now)
    roadmap_id = roadmap.id
    node_order = {spec.id: idx for idx, spec in enumerate(allocated_specs)}
    db.commit()
    # Refresh sources after committing so live taxonomy/embedding calls never hold
    # the roadmap generation transaction or advisory lock (#704, matching routes_syllabus.py).
    roadmap = db.get(Roadmap, roadmap_id)
    nodes = sorted(
        _roadmap_nodes(db, roadmap_id),
        key=lambda n: node_order.get(n.id, len(node_order)),
    )
    course_ref = db.get(Course, course_id)
    if roadmap is not None and course_ref is not None and nodes:
        refresh_node_sources(db, nodes, roadmap, course_ref, now)
        db.commit()
    return (
        _roadmap_payload(
            roadmap,
            nodes,
            db=db,
            provider=provider,
            fallback_reason=fallback_reason,
        ),
        False,
    )


@router.get("/courses/{course_id}/roadmaps", response_model=list[RoadmapOut])
def list_course_roadmaps(course_id: str, db: DB, user: CurrentUser):
    """Discover persisted roadmaps without requiring a bookmarked roadmap ID."""
    course = owned_course(db, course_id, user.id)
    roadmaps = db.scalars(
        select(Roadmap)
        .where(Roadmap.course_id == course_id, Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc(), Roadmap.id)
    ).all()
    roadmap_ids = [r.id for r in roadmaps]
    nodes = defaultdict(list)
    strict_edges = defaultdict(list)
    if roadmap_ids:
        for node in db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id.in_(roadmap_ids))
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
        ):
            nodes[node.roadmap_id].append(node)
        for edge in db.scalars(
            select(RoadmapEdge).where(
                RoadmapEdge.roadmap_id.in_(roadmap_ids),
                RoadmapEdge.kind == "strict",
            )
        ):
            strict_edges[edge.roadmap_id].append((edge.parent_id, edge.child_id))
    task_statuses = stage_task_statuses(
        db, user.id, [node.id for rm_nodes in nodes.values() for node in rm_nodes]
    )
    return [
        _roadmap_payload(
            roadmap,
            nodes[roadmap.id],
            strict_edges=strict_edges[roadmap.id],
            task_statuses=task_statuses,
            gating_mode=course.gating_mode,
        )
        for roadmap in roadmaps
    ]


@router.get("/roadmaps/{roadmap_id}", response_model=RoadmapOut)
def get_roadmap(roadmap_id: str, db: DB, user: CurrentUser):
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    return _roadmap_payload(roadmap, _roadmap_nodes(db, roadmap.id), db=db)


@router.post(
    "/roadmaps/{roadmap_id}/custom-topics",
    response_model=WorkspaceStageOut,
    status_code=201,
)
def add_custom_topic(
    roadmap_id: str, data: CustomTopicIn, request: Request, db: DB, user: CurrentUser
):
    """Append a learner-owned ``user_custom`` topic without mutating ``syllabus`` nodes (#321)."""
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    # Lock the roadmap before reading its nodes, so concurrent additions rebuild the
    # week order one after the other from committed topics.
    db.execute(update(Roadmap).where(Roadmap.id == roadmap.id).values(title=Roadmap.title))
    course = db.get(Course, roadmap.course_id)
    node = RoadmapNode(
        id=str(uuid4()),
        roadmap_id=roadmap.id,
        type="topic",
        title=data.title,
        week=data.week,
        duration_minutes=data.est_minutes,
        origin="user_custom",
        source_page=None,
    )
    db.add(node)
    db.flush()

    nodes = _roadmap_nodes(db, roadmap.id)
    if node.week is not None:
        rebuild_week_order(db, roadmap, nodes)
    node_id = node.id
    node_week = node.week
    node_title = node.title
    node_est = node.duration_minutes or 60
    resolved = node_resolved_weeks(nodes, term_start=roadmap.created_at)
    resolved_week = resolved.get(node_id)
    roadmap_id_val = roadmap.id
    course_id_val = course.id if course is not None else None
    db.commit()
    # Refresh sources after committing so live taxonomy/embedding calls never hold the
    # roadmap row lock (#704).
    if course_id_val is not None:
        refreshed_course = db.get(Course, course_id_val)
        refreshed_roadmap = db.get(Roadmap, roadmap_id_val)
        refreshed_node = db.get(RoadmapNode, node_id)
        if (
            refreshed_course is not None
            and refreshed_roadmap is not None
            and refreshed_node is not None
        ):
            refresh_node_sources(
                db, [refreshed_node], refreshed_roadmap, refreshed_course, request.app.state.now()
            )
            db.commit()
    return {
        "node_id": node_id,
        "week": node_week,
        "resolved_week": resolved_week,
        "title": node_title,
        "type": "topic",
        "origin": "user_custom",
        "source_page": None,
        "status": "available",
        "gate_locked": False,
        "mastery": 0.0,
        "best_test_score": None,
        "est_minutes": node_est,
        "outcome_codes": [],
    }


@router.post("/roadmaps/{roadmap_id}:schedule", response_model=RoadmapScheduleOut)
@serialize_schedule_changes
def schedule_roadmap(
    roadmap_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: RoadmapScheduleIn | None = None,
):
    """One task per node, then sessions from the shared planner; nodes that do not fit
    before their deadline come back in ``unscheduled`` and their weeks in
    ``overloaded_weeks``."""
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    nodes = _roadmap_nodes(db, roadmap.id)
    if not nodes:
        return {"roadmap_id": roadmap.id}
    data = data or RoadmapScheduleIn()
    tasks, sessions, plan = plan_roadmap(
        db,
        user,
        roadmap,
        nodes,
        data.max_daily_minutes,
        data.starts_at,
        request.app.state.now(),
        weekly_minutes=data.weekly_minutes,
    )
    return {
        "roadmap_id": roadmap.id,
        "tasks": tasks,
        "sessions": sessions,
        "entries": sessions,
        "unscheduled": plan.unscheduled,
        "overloaded_weeks": plan.overloaded_weeks,
    }


@router.post("/roadmaps/{roadmap_id}:replan", response_model=RoadmapReplanOut)
@serialize_schedule_changes
def replan_roadmap(
    roadmap_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: RoadmapReplanIn | None = None,
):
    """Propose or commit schedule changes for this roadmap (spec 8.4, 10.5).

    Only pending sessions in the future are replanned; completed sessions and completed
    tasks are never touched. Rate-limited to 1 proposal per day.
    """
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    nodes = _roadmap_nodes(db, roadmap.id)
    if not nodes:
        return {
            "roadmap_id": roadmap.id,
            "diff": {},
            "committed": False,
            "sessions": [],
        }

    now = request.app.state.now()
    should_commit = bool(data and (data.approve or data.commit))

    if not should_commit:
        # Serialize daily proposal checks on PostgreSQL (SQLite uses @serialize_schedule_changes).
        db.execute(select(User).where(User.id == user.id).with_for_update()).scalar_one()
        zone = ZoneInfo(user.timezone)
        user_today_start = datetime.combine(
            now.astimezone(zone).date(), time.min, zone
        ).astimezone(UTC)
        recent_proposal = db.scalar(
            select(Notification).where(
                Notification.user_id == user.id,
                Notification.roadmap_id == roadmap.id,
                Notification.message.like("Replan proposal for %"),
                Notification.created_at >= user_today_start,
            )
        )
        if recent_proposal is not None:
            raise HTTPException(
                429,
                "Only one replan proposal per day is allowed",
                headers={"Retry-After": "86400"},
            )

    # Preview rolls back synthesized tasks before committing only the proposal notification.
    preview_sp = db.begin_nested() if not should_commit else None
    existing = {
        task.roadmap_node_id: task
        for task in db.scalars(
            select(Task)
            .where(
                Task.owner_id == user.id,
                Task.roadmap_node_id.in_([node.id for node in nodes]),
            )
            .order_by(*NODE_TASK_ORDER)
        )
    }
    topic_weeks = [
        n.week
        for n in nodes
        if n.type != "milestone"
        and getattr(n, "origin", "syllabus") != "user_custom"
        and n.week is not None
    ]
    resolved = node_resolved_weeks(nodes, term_start=now)
    tasks = []
    for node in nodes:
        task = existing.get(node.id)
        if task is None:
            due = task_due_at(
                node.due_at,
                node.week,
                now,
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

    task_ids = {task.id for task in tasks}
    old_sessions = list(
        db.scalars(
            select(ScheduleEntry)
            .where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.task_id.in_(task_ids),
                ScheduleEntry.status == "planned",
                ScheduleEntry.starts_at >= now,
            )
            .order_by(ScheduleEntry.starts_at)
        ).all()
    )

    starts_at = data.starts_at if data else None
    start = max(starts_at or now, now)
    if start.second or start.microsecond:
        start = start.replace(second=0, microsecond=0) + timedelta(minutes=1)
    latest_due = max(task.due_at for task in tasks).replace(second=0, microsecond=0)
    shortest, longest = ROADMAP_SESSION_MINUTES
    max_daily = data.max_daily_minutes if (data and data.max_daily_minutes) else REPLAN_DAILY_MINUTES

    plan_request = PlanRequest(
        starts_at=start,
        ends_at=min(
            start + MAX_PLAN_HORIZON, max(latest_due, start + timedelta(days=1))
        ),
        min_session_minutes=shortest,
        max_session_minutes=longest,
        daily_limit_minutes=max_daily,
        commit=should_commit,
    )

    plan = make_plan(db, user, plan_request, now)
    new_sessions = [e for e in plan.entries if e.task_id in task_ids]
    plan_diff = diff(old_sessions, new_sessions)

    if should_commit:
        committed_sessions = list(
            db.scalars(
                select(ScheduleEntry)
                .where(
                    ScheduleEntry.user_id == user.id,
                    ScheduleEntry.task_id.in_(task_ids),
                    ScheduleEntry.status == "planned",
                )
                .order_by(ScheduleEntry.starts_at)
            ).all()
        )
        sessions = [
            ProposedEntry(task_id=s.task_id, starts_at=s.starts_at, ends_at=s.ends_at)
            for s in committed_sessions
        ]
    else:
        sessions = [
            ProposedEntry(task_id=s.task_id, starts_at=s.starts_at, ends_at=s.ends_at)
            for s in new_sessions
        ]
        # The learner reads it: the roadmap's title, never its id (#292).
        title = roadmap.title if len(roadmap.title) <= 200 else roadmap.title[:199] + "…"
        if preview_sp is not None:
            preview_sp.rollback()
        db.add(
            Notification(
                user_id=user.id,
                roadmap_id=roadmap.id,
                created_at=now,
                message=f"Replan proposal for “{title}” is ready.",
            )
        )
        db.commit()

    return {
        "roadmap_id": roadmap.id,
        "diff": {
            "moved": plan_diff.moved,
            "added": plan_diff.added,
            "dropped": plan_diff.dropped,
        },
        "committed": should_commit,
        "sessions": sessions,
    }


# --- Mid-term syllabus updates (#230) ------------------------------------------


@router.get(
    "/roadmaps/{roadmap_id}/syllabus-changes", response_model=SyllabusChangesOut
)
@serialize_schedule_changes
def get_syllabus_changes(roadmap_id: str, request: Request, db: DB, user: CurrentUser):
    """What the course's latest syllabus changes in this roadmap, matched by concept,
    and what accepting every change does to the schedule. Nothing is saved."""
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    roadmap_id = roadmap.id  # the preview rolls back, which expires ``roadmap``
    return {"roadmap_id": roadmap_id, **preview(db, user, roadmap, request.app.state.now())}


@router.post(
    "/roadmaps/{roadmap_id}/syllabus-changes:apply", response_model=RoadmapOut
)
@serialize_schedule_changes
def apply_syllabus_changes(
    roadmap_id: str,
    data: SyllabusChangesApplyIn,
    request: Request,
    db: DB,
    user: CurrentUser,
):
    """Apply the accepted changes (keys from the GET), map the course's material onto
    the new topics and plan the rest of the term again; the latest one can be undone.
    409 when the syllabus or roadmap changed since the proposal was read."""
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    changes = proposed_changes(db, roadmap)
    accepted = set(data.accept)
    if not accepted <= {change.key for change in changes}:
        raise HTTPException(409, "proposal_stale")
    chosen = [change for change in changes if change.key in accepted]
    if chosen:
        course = db.get(Course, roadmap.course_id)
        course_id_val = course.id if course is not None else None
        roadmap_id_val = roadmap.id
        now = request.app.state.now()
        rematch = apply_changes(db, user, roadmap, chosen, now)
        rematch_ids = [n.id for n in rematch]
        enqueue_mapping(db, course, now)
        replan(db, user, roadmap, now, commit=True)
        record_schedule(db, user, roadmap, now)
        db.commit()
        if rematch_ids and course_id_val is not None:
            refreshed_course = db.get(Course, course_id_val)
            refreshed_roadmap = db.get(Roadmap, roadmap_id_val)
            refreshed_nodes = list(
                db.scalars(select(RoadmapNode).where(RoadmapNode.id.in_(rematch_ids)))
            )
            if refreshed_course is not None and refreshed_roadmap is not None and refreshed_nodes:
                refresh_node_sources(db, refreshed_nodes, refreshed_roadmap, refreshed_course, now)
                db.commit()
            roadmap = refreshed_roadmap or roadmap
    return _roadmap_payload(roadmap, _roadmap_nodes(db, roadmap.id), db=db)


@router.post(
    "/roadmaps/{roadmap_id}/syllabus-changes:undo", response_model=RoadmapOut
)
@serialize_schedule_changes
def undo_syllabus_changes(roadmap_id: str, request: Request, db: DB, user: CurrentUser):
    """Put back the roadmap, graph and schedule from before the latest update. 409 once
    the learner's sessions have been planned again since, which undo would discard."""
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    # Lock the roadmap before undo reads its nodes, as add_custom_topic does.
    db.execute(update(Roadmap).where(Roadmap.id == roadmap.id).values(title=Roadmap.title))
    now = request.app.state.now()
    try:
        rematch = undo(db, user, roadmap, now)
    except StaleUndo:
        raise HTTPException(409, "undo_stale") from None
    if rematch is None:
        raise HTTPException(404, "nothing_to_undo")
    rematch_ids = [n.id for n in rematch]
    roadmap_id_val = roadmap.id
    course_id_val = roadmap.course_id
    db.commit()
    if rematch_ids:
        refreshed_course = db.get(Course, course_id_val)
        refreshed_roadmap = db.get(Roadmap, roadmap_id_val)
        refreshed_nodes = list(
            db.scalars(select(RoadmapNode).where(RoadmapNode.id.in_(rematch_ids)))
        )
        if refreshed_course is not None and refreshed_roadmap is not None and refreshed_nodes:
            refresh_node_sources(db, refreshed_nodes, refreshed_roadmap, refreshed_course, now)
            db.commit()
        roadmap = refreshed_roadmap or roadmap
    return _roadmap_payload(roadmap, _roadmap_nodes(db, roadmap.id), db=db)


@router.post(
    "/courses/{course_id}/roadmap:propose",
    response_model=RoadmapProposeOut,
    responses={
        429: {
            "description": "Roadmap proposal rate limit reached",
            "headers": {
                "Retry-After": {
                    "description": "Seconds to wait before retrying.",
                    "schema": {"type": "integer", "minimum": 1},
                }
            },
        }
    },
)
def propose_roadmap_changes(
    course_id: str,
    data: RoadmapProposeIn,
    db: DB,
    user: CurrentUser,
    request: Request,
):
    """Propose non-destructive weekly roadmap adjustments tailored to level, hours, and goal (#331)."""
    with track_llm_usage(db, "roadmap_propose", request.app.state.now()):
        return propose_course_roadmap(
            db,
            user,
            course_id,
            weekly_hours=data.weekly_hours,
            target_goal=data.target_goal,
            current_level=data.current_level,
            llm=get_client(),
            now_fn=request.app.state.now,
        )


@router.get(
    "/courses/{course_id}/roadmap:proposals/{proposal_id}",
    response_model=RoadmapProposeOut,
)
def get_roadmap_proposal(
    course_id: str, proposal_id: str, db: DB, user: CurrentUser, request: Request
):
    return get_course_proposal(db, user, course_id, proposal_id, now=request.app.state.now())


@router.post(
    "/courses/{course_id}/roadmap:accept",
    response_model=RoadmapAcceptOut,
    responses={
        409: {
            "description": "Proposal already applied, stale snapshot, or idempotency key mismatch"
        }
    },
)
def accept_roadmap_changes(
    course_id: str,
    data: RoadmapAcceptIn,
    db: DB,
    user: CurrentUser,
    request: Request,
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", min_length=1, max_length=128
    ),
):
    """Apply accepted roadmap personalization changes without deleting syllabus topics (#331)."""
    header_key = idempotency_key.strip() if idempotency_key is not None else None
    body_key = data.idempotency_key.strip() if data.idempotency_key is not None else None
    if header_key == "":
        raise HTTPException(422, "invalid_idempotency_key")
    if body_key == "":
        raise HTTPException(422, "invalid_idempotency_key")
    if header_key is not None and body_key is not None and header_key != body_key:
        raise HTTPException(422, "idempotency_key_conflict")
    resolved_key = header_key or body_key
    return accept_course_roadmap(
        db,
        user,
        course_id,
        proposal_id=data.proposal_id,
        accepted_change_indices=data.accepted_change_indices,
        idempotency_key=resolved_key,
        now_fn=request.app.state.now,
    )
