"""Core loop endpoints: syllabus, roadmap generation and scheduling (issue #63, spec 8.1-8.4).

HTTP and storage only (ADR 003): parsing lives in app.syllabus, node rules in
app.roadmap, and scheduling goes through services.schedule_roadmap to the shared planner.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Request
from sqlalchemy import delete, select, update

from app.concepts.normalize import slugify
from app.concepts.syllabus_concepts import extract_course_concepts
from app.ingest import InvalidDocument, TextFormat
from app.llm import (
    RetryableError,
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
    resolve_week,
    week_topics,
)
from app.roadmap.builder import propose_prerequisites_outcome
from app.roadmap.graph import would_create_cycle_adjacency
from app.syllabus import (
    InvalidSyllabusResponse,
    NotASyllabus,
    extract_topic_pages,
    parse_five_blocks,
    parse_syllabus,
)
from app.syllabus import (
    preview_syllabus as parse_preview,
)
from app.syllabus.goals import goals_syllabus
from app.syllabus.preview import Warning

from .catalog_models import RoadmapEdge
from .catalog_repository import refresh_node_sources
from .dependencies import DB, LLM, CurrentUser
from .gating_repository import compute_roadmap_stage_states, stage_task_statuses
from .material_repository import enqueue_mapping
from .models import (
    Assessment,
    Course,
    CourseInfo,
    CourseTextbook,
    LearningOutcome,
    Notification,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Source,
    Syllabus,
    Task,
)
from .personalize_repository import (
    accept_course_roadmap,
    get_course_proposal,
    propose_course_roadmap,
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
    SyllabusIn,
    SyllabusOut,
    SyllabusParseIn,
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
    apply_changes,
    latest_syllabus,
    preview,
    proposed_changes,
    record_schedule,
    replan,
    syllabus_children,
    syllabus_specs,
    sync_dated_milestone_weeks,
    undo,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Syllabus and roadmap"])


# --- Syllabus ----------------------------------------------------------------


@router.post("/courses/{course_id}/syllabus:parse")
def preview_syllabus(course_id: str, data: SyllabusParseIn, db: DB, user: CurrentUser):
    """#59 parsing preview: no persistence or confirmation of model output.

    Upload PDF/DOCX/text through /sources with kind=syllabus, then pass file_name;
    pasted text can be parsed directly. Page numbers are local to that one file.
    """
    owned_course(db, course_id, user.id)
    if (data.text is None) == (data.file_name is None):
        raise HTTPException(422, "provide_text_or_file_name")
    if data.kind == "goals" and data.text is None:
        raise HTTPException(422, "goals_need_text")
    if data.text is not None:
        try:
            text = goals_syllabus(data.text) if data.kind == "goals" else data.text
            pages = TextFormat().read(text.encode("utf-8"))
        except (InvalidDocument, NotASyllabus):
            raise HTTPException(422, "not_a_syllabus") from None
    else:
        sources = db.scalars(
            select(Source)
            .where(
                Source.course_id == course_id,
                Source.file_name == data.file_name,
                Source.kind == "syllabus",
            )
            .order_by(Source.page)
        ).all()
        if not sources:
            raise HTTPException(404, "no_syllabus_sources")
        if [s.page for s in sources] != list(range(1, len(sources) + 1)):
            raise HTTPException(409, "invalid_source_pages")
        pages = [s.text for s in sources]
    override_reason: str | None = None
    try:
        if data.use_llm is False:
            client = None
            if live_llm_configured():
                warn_live_fallback("syllabus_parse", "opt_in_disabled")
                override_reason = "opt_in_disabled"
            else:
                override_reason = "not_configured"
        elif data.use_llm is True:
            client = get_client()
        else:
            client = get_client() if live_llm_configured() else None
        draft = parse_preview(pages, client)
    except NotASyllabus:
        raise HTTPException(422, "not_a_syllabus") from None
    except InvalidSyllabusResponse:
        warn_live_fallback("syllabus_parse", "invalid_json")
        raise HTTPException(502, "invalid_llm_response") from None
    except (RetryableError, RuntimeError) as exc:
        warn_live_fallback("syllabus_parse", classify_llm_error(exc), error=type(exc).__name__)
        raise HTTPException(503, "llm_unavailable") from None
    except ValueError:
        raise HTTPException(422, "invalid_syllabus") from None
    result = draft.to_dict()
    if override_reason is not None and result.get("provider") == "offline":
        result["fallback_reason"] = override_reason
    if data.kind == "goals":
        result["warnings"].append(
            asdict(
                Warning(
                    "estimated_schedule",
                    "Weekly schedule was split evenly from your goals; adjust it to match your pace.",
                )
            )
        )
    return {
        **result,
        "file_name": data.file_name,
        "source_pages": {number: text for number, text in enumerate(pages, 1)},
    }


def _course_syllabus(db, course_id: str, syllabus_id: str) -> Syllabus:
    syllabus = db.get(Syllabus, syllabus_id)
    if syllabus is None or syllabus.course_id != course_id:
        raise HTTPException(404, "Syllabus not found")
    return syllabus


def _save_syllabus(
    db,
    course_id: str,
    data: SyllabusIn | None,
    syllabus: Syllabus | None = None,
    *,
    now: datetime | None = None,
) -> dict:
    """Create or partially update a syllabus; omitted parts keep what is stored."""
    data = data or SyllabusIn()
    source_refreshes: list[tuple[str, list[str]]] = []
    payload = data.model_dump()
    parts = parse_syllabus(payload, data.model_fields_set)
    blocks = parse_five_blocks(payload, data.model_fields_set)
    if syllabus is None:
        syllabus = Syllabus(course_id=course_id, raw_text=parts.raw_text or "")
        db.add(syllabus)
        db.flush()
    elif parts.raw_text is not None:
        syllabus.raw_text = parts.raw_text
    if blocks.input_type is not None:
        syllabus.input_type = blocks.input_type
    if blocks.confidence is not None:
        syllabus.confidence = blocks.confidence
    if blocks.guidance_message is not None:
        syllabus.guidance_message = blocks.guidance_message

    course = db.get(Course, course_id)
    info = db.get(CourseInfo, course_id)
    previous_term_start = info.term_start if info is not None else None
    # course_info is one row per course: only the course's latest syllabus may write it,
    # so saving an older syllabus cannot clobber newer metadata or term_start (#408).
    latest = latest_syllabus(db, course_id)
    writes_course_info = info is None or latest is None or latest.id == syllabus.id
    if blocks.course_info is not None and writes_course_info:
        ci = blocks.course_info
        if info is None:
            info = CourseInfo(course_id=course_id, syllabus_id=syllabus.id)
            db.add(info)
        else:
            info.syllabus_id = syllabus.id
        info.code = ci.code if ci.code is not None else info.code
        info.title = ci.title or info.title or (course.title if course else "")
        info.credits = ci.credits if ci.credits is not None else info.credits
        info.language = ci.language or info.language or (course.language if course else "vi")
        info.term_start = ci.term_start if ci.term_start is not None else info.term_start
        info.term_end = ci.term_end if ci.term_end is not None else info.term_end
        info.description = ci.description or info.description
        info.source_page = ci.source_page if ci.source_page is not None else info.source_page
        if course is not None and ci.code:
            course.code = ci.code
    elif info is None and course is not None:
        info = CourseInfo(
            course_id=course_id,
            syllabus_id=syllabus.id,
            code=course.code,
            title=course.title,
            language=course.language,
        )
        db.add(info)

    if parts.outcomes is not None:
        db.execute(
            delete(LearningOutcome).where(LearningOutcome.syllabus_id == syllabus.id)
        )
        pages = blocks.outcome_pages or []
        outcome_rows = [
            LearningOutcome(
                syllabus_id=syllabus.id,
                source_page=pages[idx] if idx < len(pages) else None,
                **asdict(row),
            )
            for idx, row in enumerate(parts.outcomes)
        ]
        db.add_all(outcome_rows)
    if parts.assessments is not None:
        db.execute(delete(Assessment).where(Assessment.syllabus_id == syllabus.id))
        topic_weeks = [node.week for node in week_topics(syllabus.raw_text) if node.week is not None]
        term_start = info.term_start if info is not None else None
        metas = blocks.assessment_meta or []
        assessment_rows = []
        for idx, row in enumerate(parts.assessments):
            meta = metas[idx] if idx < len(metas) else None
            due_date = meta.due_date if meta is not None else None
            assessment_rows.append(
                Assessment(
                    syllabus_id=syllabus.id,
                    kind=meta.kind if meta is not None else None,
                    due_date=due_date,
                    resolved_week=resolve_week(
                        row.due_week,
                        due_date=due_date,
                        term_start=term_start,
                        topic_weeks=topic_weeks,
                        is_milestone=True,
                    ),
                    source_page=meta.source_page if meta is not None else None,
                    **asdict(row),
                )
            )
        db.add_all(assessment_rows)
    if blocks.textbooks is not None:
        db.execute(
            delete(CourseTextbook).where(CourseTextbook.syllabus_id == syllabus.id)
        )
        db.add_all(
            CourseTextbook(
                course_id=course_id,
                syllabus_id=syllabus.id,
                title=tb.title,
                authors=tb.authors,
                required=tb.required,
                url=tb.url,
                source_page=tb.source_page,
            )
            for tb in blocks.textbooks
        )
    if info is not None and writes_course_info and info.term_start != previous_term_start:
        db.flush()
        sync_dated_milestone_weeks(
            db, course_id, info.term_start, now=now, source_refreshes=source_refreshes
        )
    if "parsed" not in data.model_fields_set:
        submitted_ci_fields = (
            data.course_info.model_fields_set if data.course_info is not None else None
        )
        _sync_parsed_rows(
            syllabus,
            outcome_rows if parts.outcomes is not None else None,
            assessment_rows if parts.assessments is not None else None,
            _parsed_course_info(
                info, blocks.course_info, writes_course_info, submitted_ci_fields
            ),
            blocks.textbooks,
        )
    db.commit()
    _refresh_sources_after_save(db, course_id, source_refreshes, now)
    return _syllabus_payload(db, syllabus)


def _refresh_sources_after_save(
    db, course_id: str, refreshes: list[tuple[str, list[str]]], now: datetime | None
) -> None:
    """Re-select sources for stages whose coverage a committed syllabus save changed.

    This runs after the save commits so live taxonomy and model calls never hold the
    save's locks. Each stage is read again, so the refresh uses the coverage that is
    stored now; a failure leaves the saved syllabus as it is and the stage's sources
    are picked up again on its next refresh.
    """
    if not refreshes:
        return
    course = db.get(Course, course_id)
    if course is None:
        return
    at = now or datetime.now(UTC)
    for roadmap_id, node_ids in refreshes:
        roadmap = db.get(Roadmap, roadmap_id)
        nodes = list(
            db.scalars(
                select(RoadmapNode).where(
                    RoadmapNode.roadmap_id == roadmap_id,
                    RoadmapNode.id.in_(node_ids),
                    RoadmapNode.archived_at.is_(None),
                )
            )
        )
        if roadmap is None or not nodes:
            continue
        try:
            refresh_node_sources(db, nodes, roadmap, course, at)
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Source refresh after syllabus save failed for roadmap %s", roadmap_id)


def _parsed_course_info(
    info,
    ci,
    writes_course_info: bool,
    submitted_fields: set[str] | None = None,
):
    """The course block to keep in the syllabus's parsed copy: the stored row, or for an
    older syllabus (which may not write course_info) only its own submitted fields."""
    if ci is None:
        return None
    if writes_course_info:
        return info
    fields = submitted_fields or set()
    return {
        key: getattr(ci, key, None)
        for key in ("code", "title", "credits", "language", "term_start", "term_end", "description")
        if key in fields
    }


def _sync_parsed_rows(syllabus: Syllabus, outcomes, assessments, info, textbooks) -> None:
    """A save without ``parsed`` also rewrites the stored parsed copy of the blocks it
    replaced, so a value it changed or cleared stays that way when the syllabus is
    reopened (the client restores the review from that copy)."""
    try:
        doc = json.loads(syllabus.raw_text or "")
    except ValueError:
        return
    if not isinstance(doc, dict) or not isinstance(doc.get("weeks"), list):
        return
    if outcomes is not None:
        doc["outcomes"] = [
            {"code": row.code, "description": row.description,
             "bloom_level": row.bloom_level, "source_page": row.source_page}
            for row in outcomes
        ]
    if assessments is not None:
        doc["assessments"] = [
            {"name": row.name, "kind": row.kind, "weight": row.weight, "due_week": row.due_week,
             "due_date": row.due_date, "source_page": row.source_page}
            for row in assessments
        ]
    if info is not None:
        course = doc.get("course") if isinstance(doc.get("course"), dict) else {}
        for key in ("code", "title", "credits", "language", "term_start", "term_end", "description"):
            if isinstance(info, dict):
                if key not in info:
                    continue
                value = info[key]
            else:
                value = getattr(info, key)
            old = course.get(key)
            if value is None or value == "":
                course.pop(key, None)
            else:
                course[key] = {**(old if isinstance(old, dict) else {}), "value": value}
        doc["course"] = course
    if textbooks is not None:
        doc["textbooks"] = [
            {"title": tb.title, "authors": tb.authors, "required": tb.required,
             "url": tb.url, "source_page": tb.source_page}
            for tb in textbooks
        ]
    syllabus.raw_text = json.dumps(doc, ensure_ascii=False)


def _syllabus_payload(db, syllabus: Syllabus) -> dict:
    outcomes, assessments = syllabus_children(db, syllabus.id)
    course = db.get(Course, syllabus.course_id)
    info = db.get(CourseInfo, syllabus.course_id)
    # The syllabus's own weeks only: an undated syllabus stays unresolved (pathly-v1).
    topic_weeks = [node.week for node in week_topics(syllabus.raw_text) if node.week is not None]
    term_start = info.term_start if info is not None else None
    resolved_assessments = [
        {
            "id": row.id,
            "syllabus_id": row.syllabus_id,
            "name": row.name,
            "kind": row.kind,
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
        for row in assessments
    ]
    resolved_assessments.sort(
        key=lambda item: (
            item["resolved_week"] is None,
            item["resolved_week"] or 0,
            item["name"],
            item["id"],
        )
    )
    textbooks = list(
        db.scalars(
            select(CourseTextbook)
            .where(CourseTextbook.syllabus_id == syllabus.id)
            .order_by(CourseTextbook.required.desc(), CourseTextbook.title, CourseTextbook.id)
        )
    )
    course_info = (
        {
            "id": syllabus.course_id,
            "code": info.code or (course.code if course else None) or "",
            "title": info.title or (course.title if course else ""),
            "credits": info.credits,
            "language": info.language or (course.language if course else "vi"),
            "term_start": info.term_start,
            "term_end": info.term_end,
            "description": info.description,
            "source_page": info.source_page,
        }
        if info is not None
        else (
            {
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
            if course is not None
            else None
        )
    )
    return {
        "id": syllabus.id,
        "syllabus_id": syllabus.id,
        "course_id": syllabus.course_id,
        "raw_text": syllabus.raw_text,
        "created_at": syllabus.created_at,
        "input_type": syllabus.input_type,
        "confidence": syllabus.confidence,
        "guidance_message": syllabus.guidance_message,
        "course_info": course_info,
        "learning_outcomes": [
            {
                "id": row.id,
                "syllabus_id": row.syllabus_id,
                "code": row.code,
                "description": row.description,
                "bloom_level": row.bloom_level,
                "source_page": row.source_page,
            }
            for row in outcomes
        ],
        "assessments": resolved_assessments,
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
    }


@router.get("/courses/{course_id}/syllabus", response_model=SyllabusOut)
def get_syllabus(course_id: str, db: DB, user: CurrentUser):
    owned_course(db, course_id, user.id)
    syllabus = latest_syllabus(db, course_id)
    if syllabus is None:
        raise HTTPException(404, "Syllabus not found")
    return _syllabus_payload(db, syllabus)


@router.post(
    "/courses/{course_id}/syllabus", response_model=SyllabusOut, status_code=201
)
def create_syllabus(
    course_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: SyllabusIn | None = None,
):
    owned_course(db, course_id, user.id)
    return _save_syllabus(db, course_id, data, now=request.app.state.now())


@router.put("/courses/{course_id}/syllabus", response_model=SyllabusOut)
def update_syllabus(
    course_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: SyllabusIn | None = None,
):
    """Updates ``syllabus_id`` from the body, else the latest syllabus (or creates one)."""
    owned_course(db, course_id, user.id)
    if data is not None and data.syllabus_id:
        syllabus = _course_syllabus(db, course_id, data.syllabus_id)
    else:
        syllabus = latest_syllabus(db, course_id)
    return _save_syllabus(db, course_id, data, syllabus, now=request.app.state.now())


@router.put("/courses/{course_id}/syllabus/{syllabus_id}", response_model=SyllabusOut)
def update_syllabus_by_id(
    course_id: str,
    syllabus_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    data: SyllabusIn | None = None,
):
    """Spec 8.2's path; the course-scoped PUT above does the same for the latest one."""
    owned_course(db, course_id, user.id)
    syllabus = _course_syllabus(db, course_id, syllabus_id)
    return _save_syllabus(db, course_id, data, syllabus, now=request.app.state.now())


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
)
def generate_roadmap(
    course_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: LLM,
    data: RoadmapGenerateIn | None = None,
):
    """Nodes from the body, else derived from the syllabus (the given or latest one)."""
    course = owned_course(db, course_id, user.id)
    data = data or RoadmapGenerateIn()
    syllabus = (
        _course_syllabus(db, course_id, data.syllabus_id)
        if data.syllabus_id
        else latest_syllabus(db, course_id)
    )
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
    topic_pages = extract_topic_pages(syllabus.raw_text) if syllabus is not None else {}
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
        .where(Roadmap.course_id == course_id, Roadmap.user_id == user.id)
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
    roadmap = Roadmap(
        course_id=course_id,
        user_id=user.id,
        title=data.title or f"{course.title} roadmap",
        created_at=created_at,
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
        for spec in link(specs)
    ]
    db.add_all(nodes)
    db.flush()
    persist_generated_edges(db, roadmap, nodes)

    # Wire concept extraction (source_page enrichment only, keeping 100% original titles)
    # and app.roadmap.builder strict prerequisite edge extraction (#329).
    provider = "offline"
    fallback_reason: str | None = "not_configured"
    topic_nodes = [n for n in nodes if n.type == "topic"]
    # A confirmed syllabus stores its parsed JSON, not the original pages; its topic
    # citations already came from that JSON, so only plain text is searched here.
    if (
        syllabus is not None
        and syllabus.raw_text
        and not syllabus.raw_text.lstrip().startswith("{")
        and topic_nodes
    ):
        outcomes = list(
            db.scalars(
                select(LearningOutcome).where(LearningOutcome.syllabus_id == syllabus.id)
            )
        )
        extracted = extract_course_concepts(
            {
                "weeks": [
                    {"week": n.week, "topics": [n.title], "source_page": n.source_page or 1}
                    for n in topic_nodes
                ],
                "outcomes": [
                    {"code": o.code, "text": o.description, "source_page": o.source_page or 1}
                    for o in outcomes
                ],
            },
            syllabus.raw_text.split("\f") if "\f" in syllabus.raw_text else [syllabus.raw_text],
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

    if topic_nodes:
        used_slugs: set[str] = set()
        slug_to_id: dict[str, str] = {}
        topic_candidates: list[dict] = []
        for idx, node in enumerate(topic_nodes):
            base = slugify(node.title) or f"topic-{idx + 1}"
            slug = base
            suffix = 2
            while slug in used_slugs:
                slug = f"{base}-{suffix}"
                suffix += 1
            used_slugs.add(slug)
            slug_to_id[slug] = node.id
            topic_candidates.append(
                {"slug": slug, "title": node.title, "week": node.week or 1}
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
            effective_level = (
                "k12"
                if user.account_level == "k12" or course.level == "k12"
                else user.account_level
            )
            canonical_edges = (
                infer_prerequisites(
                    topic_candidates,
                    min_confidence=STRICT_CONFIDENCE,
                    reconcile_graph=False,
                    account_level=effective_level,
                )
                if not data.nodes and syllabus is not None
                else []
            )
            llm_edges: list[Edge] = []
            if can_invoke_llm(llm):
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
                        week_by_slug.get(edge.parent, 0),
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
                    persist_built_edges(db, roadmap.id, kept, created_by=user.id)
    elif can_invoke_llm(llm):
        fallback_reason = "too_few_topics"  # no topics to link, so no call was made
    elif live_llm_configured():
        warn_live_fallback("roadmap_generate", "not_configured")

    refresh_node_sources(db, nodes, roadmap, course, now)
    # Material uploaded before this roadmap existed is mapped onto it in the background.
    enqueue_mapping(db, course, now)
    db.commit()
    return _roadmap_payload(
        roadmap,
        nodes,
        db=db,
        provider=provider,
        fallback_reason=fallback_reason,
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
    if course is not None:
        refresh_node_sources(db, [node], roadmap, course, request.app.state.now())
    db.commit()
    resolved = node_resolved_weeks(nodes, term_start=roadmap.created_at)
    return {
        "node_id": node.id,
        "week": node.week,
        "resolved_week": resolved.get(node.id),
        "title": node.title,
        "type": "topic",
        "origin": "user_custom",
        "source_page": None,
        "status": "available",
        "gate_locked": False,
        "mastery": 0.0,
        "best_test_score": None,
        "est_minutes": node.duration_minutes or 60,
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
        zone = ZoneInfo(user.timezone)
        user_today_start = now.astimezone(zone).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        recent_proposal = db.scalar(
            select(Notification).where(
                Notification.user_id == user.id,
                Notification.message.like(f"Replan proposal for roadmap {roadmap.id}%"),
                Notification.created_at >= user_today_start,
            )
        )
        if recent_proposal is not None:
            raise HTTPException(
                429,
                "Only one replan proposal per day is allowed",
                headers={"Retry-After": "86400"},
            )

    existing = {
        task.roadmap_node_id: task
        for task in db.scalars(
            select(Task).where(
                Task.owner_id == user.id,
                Task.roadmap_node_id.in_([node.id for node in nodes]),
            )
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
        db.add(
            Notification(
                user_id=user.id,
                created_at=now,
                message=f"Replan proposal for roadmap {roadmap.id} generated.",
            )
        )
        db.commit()
        sessions = [
            ProposedEntry(task_id=s.task_id, starts_at=s.starts_at, ends_at=s.ends_at)
            for s in new_sessions
        ]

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
        now = request.app.state.now()
        if rematch := apply_changes(db, user, roadmap, chosen, now):
            refresh_node_sources(db, rematch, roadmap, course, now)
        enqueue_mapping(db, course, now)
        replan(db, user, roadmap, now, commit=True)
        record_schedule(db, user, roadmap, now)
        db.commit()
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
    if rematch:
        refresh_node_sources(db, rematch, roadmap, db.get(Course, roadmap.course_id), now)
    db.commit()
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
