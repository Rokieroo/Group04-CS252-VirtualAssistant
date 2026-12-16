"""Syllabus parsing preview, five-block persistence, and retrieval endpoints."""

from __future__ import annotations

import json
import logging
import sys
from dataclasses import asdict
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, select

from app.ingest import InvalidDocument, TextFormat
from app.llm import (
    RetryableError,
    classify_llm_error,
    get_client,
    live_llm_configured,
    warn_live_fallback,
)
from app.roadmap import resolve_week, week_topics
from app.syllabus import (
    GarbledSyllabus,
    InvalidSyllabusResponse,
    NotASyllabus,
    course_code_warning,
    parse_five_blocks,
    parse_syllabus,
)
from app.syllabus import (
    preview_syllabus as parse_preview,
)
from app.syllabus.goals import goals_syllabus
from app.syllabus.preview import Warning

from .catalog_repository import refresh_node_sources
from .dependencies import DB, CurrentUser
from .llm_usage import track_llm_usage
from .models import (
    Assessment,
    Course,
    CourseInfo,
    CourseTextbook,
    LearningOutcome,
    Roadmap,
    RoadmapNode,
    Source,
    Syllabus,
)
from .routes_courses import owned_course
from .schemas import SyllabusIn, SyllabusOut, SyllabusParseIn
from .syllabus_repository import (
    latest_syllabus,
    syllabus_children,
    sync_dated_milestone_weeks,
)

logger = logging.getLogger(__name__)

# Included into routes_core.router, which applies the "Syllabus and roadmap" tag.
router = APIRouter()


def _core_attr(name: str, default):
    core = sys.modules.get("assistant.backend.routes_core")
    return getattr(core, name, default) if core is not None else default


# --- Syllabus ----------------------------------------------------------------


@router.post("/courses/{course_id}/syllabus:parse")
def preview_syllabus(
    course_id: str, data: SyllabusParseIn, db: DB, user: CurrentUser, request: Request
):
    """#59 parsing preview: no persistence or confirmation of model output.

    Upload PDF/DOCX/text through /sources with kind=syllabus, then pass file_name;
    pasted text can be parsed directly. Page numbers are local to that one file.
    """
    course = owned_course(db, course_id, user.id)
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
            client = _core_attr('get_client', get_client)()
        else:
            client = _core_attr('get_client', get_client)() if live_llm_configured() else None
        with track_llm_usage(db, "syllabus_parse", request.app.state.now()):
            draft = parse_preview(pages, client)
    except GarbledSyllabus:
        raise HTTPException(422, "garbled_syllabus") from None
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
    mismatch = course_code_warning(result["parsed"], course.code)
    if mismatch is not None:
        result["warnings"].append(asdict(mismatch))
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


def _merge_previous_syllabus_json(prev_raw: str | None, new_raw: str | None) -> str | None:
    """Preserve confirmed course metadata, custom topics, hidden flags, and reviewed warnings
    when a new syllabus revision is uploaded for an existing course."""
    if not prev_raw or not new_raw:
        return new_raw
    try:
        prev_doc = json.loads(prev_raw)
        new_doc = json.loads(new_raw)
    except ValueError:
        return new_raw
    if not isinstance(prev_doc, dict) or not isinstance(new_doc, dict):
        return new_raw

    prev_course = prev_doc.get("course") if isinstance(prev_doc.get("course"), dict) else {}
    new_course = new_doc.get("course") if isinstance(new_doc.get("course"), dict) else {}
    if prev_course:
        merged_course = dict(new_course)
        for key, prev_val in prev_course.items():
            inner = prev_val.get("value") if isinstance(prev_val, dict) else prev_val
            if inner not in (None, ""):
                merged_course[key] = prev_val
        new_doc["course"] = merged_course

    prev_warnings = prev_doc.get("reviewed_warnings")
    if isinstance(prev_warnings, list) and prev_warnings:
        cur_warnings = new_doc.get("reviewed_warnings")
        merged_warnings = list(cur_warnings) if isinstance(cur_warnings, list) else []
        for w in prev_warnings:
            if w not in merged_warnings:
                merged_warnings.append(w)
        new_doc["reviewed_warnings"] = merged_warnings

    prev_weeks = prev_doc.get("weeks")
    new_weeks = new_doc.get("weeks")
    if isinstance(prev_weeks, list) and isinstance(new_weeks, list):
        hidden_keys: set[tuple[int | None, str]] = set()
        custom_by_week: dict[int | None, list[tuple[str, dict]]] = {}
        for row in prev_weeks:
            if not isinstance(row, dict):
                continue
            wk = row.get("week")
            topics = row.get("topics") or []
            details = row.get("topic_details") or []
            for idx, raw_topic in enumerate(topics):
                title = raw_topic.get("title") if isinstance(raw_topic, dict) else raw_topic
                if not isinstance(title, str) or not title.strip():
                    continue
                detail = details[idx] if idx < len(details) and isinstance(details[idx], dict) else {}
                norm_title = title.strip().casefold()
                if detail.get("hidden"):
                    hidden_keys.add((wk, norm_title))
                if detail.get("origin") == "user_custom":
                    custom_by_week.setdefault(wk, []).append((title, dict(detail)))

        weeks_by_num: dict[int | None, dict] = {}
        for row in new_weeks:
            if not isinstance(row, dict):
                continue
            wk = row.get("week")
            weeks_by_num[wk] = row
            topics = list(row.get("topics") or [])
            details = list(row.get("topic_details") or [])
            while len(details) < len(topics):
                details.append({"origin": "syllabus"})
            for idx, raw_topic in enumerate(topics):
                title = raw_topic.get("title") if isinstance(raw_topic, dict) else raw_topic
                if isinstance(title, str) and (wk, title.strip().casefold()) in hidden_keys:
                    details[idx] = {**(details[idx] if isinstance(details[idx], dict) else {}), "hidden": True}
            row["topics"] = topics
            row["topic_details"] = details

        for wk, extras in custom_by_week.items():
            target = weeks_by_num.get(wk)
            if target is None:
                target = {"week": wk, "topics": [], "topic_details": []}
                new_weeks.append(target)
                weeks_by_num[wk] = target
            existing_titles = {
                (t.get("title") if isinstance(t, dict) else t).strip().casefold()
                for t in target["topics"]
                if isinstance(t.get("title") if isinstance(t, dict) else t, str)
            }
            for title, detail in extras:
                if title.strip().casefold() not in existing_titles:
                    target["topics"].append(title)
                    target["topic_details"].append(detail)
                    existing_titles.add(title.strip().casefold())

        new_weeks.sort(key=lambda r: (r.get("week") is None, r.get("week") or 0) if isinstance(r, dict) else (True, 0))

    return json.dumps(new_doc, ensure_ascii=False)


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
    previous_syllabus = latest_syllabus(db, course_id) if syllabus is None else None
    is_new_revision = syllabus is None and previous_syllabus is not None
    is_parsed_revision = is_new_revision and "parsed" in data.model_fields_set
    prev_outcomes: list[LearningOutcome] = []
    prev_assessments: list[Assessment] = []
    prev_textbooks: list[CourseTextbook] = []
    if is_parsed_revision:
        prev_outcomes, prev_assessments = syllabus_children(db, previous_syllabus.id)
        prev_textbooks = list(
            db.scalars(
                select(CourseTextbook).where(CourseTextbook.syllabus_id == previous_syllabus.id)
            )
        )
    if syllabus is None:
        merged_raw = (
            _merge_previous_syllabus_json(previous_syllabus.raw_text, parts.raw_text)
            if is_parsed_revision
            else parts.raw_text
        )
        syllabus = Syllabus(course_id=course_id, raw_text=merged_raw or "")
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
    had_existing_info = info is not None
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
        if is_parsed_revision and had_existing_info and "course_info" not in data.model_fields_set:
            info.code = info.code or ci.code
            info.title = info.title or ci.title or (course.title if course else "")
            info.credits = info.credits if info.credits is not None else ci.credits
            info.language = info.language or ci.language or (course.language if course else "vi")
            info.term_start = info.term_start or ci.term_start
            info.term_end = info.term_end or ci.term_end
            info.description = info.description or ci.description
            info.source_page = info.source_page if info.source_page is not None else ci.source_page
            if course is not None and not course.code and info.code:
                course.code = info.code
        else:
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

    outcome_rows: list[LearningOutcome] | None = None
    if parts.outcomes is not None or (is_parsed_revision and any(o.source_page is None for o in prev_outcomes)):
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
        else:
            outcome_rows = []
        if is_parsed_revision:
            seen_outcomes = {
                ((r.code or "").strip().casefold(), (r.description or "").strip().casefold())
                for r in outcome_rows
            }
            for prev_out in prev_outcomes:
                key = (
                    (prev_out.code or "").strip().casefold(),
                    (prev_out.description or "").strip().casefold(),
                )
                if prev_out.source_page is None and key not in seen_outcomes:
                    outcome_rows.append(
                        LearningOutcome(
                            syllabus_id=syllabus.id,
                            code=prev_out.code,
                            description=prev_out.description,
                            bloom_level=prev_out.bloom_level,
                            source_page=None,
                        )
                    )
                    seen_outcomes.add(key)
        db.add_all(outcome_rows)

    assessment_rows: list[Assessment] | None = None
    if parts.assessments is not None or (is_parsed_revision and any(a.source_page is None for a in prev_assessments)):
        topic_weeks = [node.week for node in week_topics(syllabus.raw_text) if node.week is not None]
        term_start = info.term_start if info is not None else None
        if parts.assessments is not None:
            db.execute(delete(Assessment).where(Assessment.syllabus_id == syllabus.id))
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
        else:
            assessment_rows = []
        if is_parsed_revision:
            seen_assessments = {(r.name or "").strip().casefold() for r in assessment_rows}
            for prev_as in prev_assessments:
                key = (prev_as.name or "").strip().casefold()
                if prev_as.source_page is None and key not in seen_assessments:
                    assessment_rows.append(
                        Assessment(
                            syllabus_id=syllabus.id,
                            name=prev_as.name,
                            weight=prev_as.weight,
                            due_week=prev_as.due_week,
                            kind=prev_as.kind,
                            due_date=prev_as.due_date,
                            resolved_week=resolve_week(
                                prev_as.due_week,
                                due_date=prev_as.due_date,
                                term_start=term_start,
                                topic_weeks=topic_weeks,
                                is_milestone=True,
                            ),
                            source_page=None,
                        )
                    )
                    seen_assessments.add(key)
        db.add_all(assessment_rows)

    tb_rows: list[CourseTextbook] | None = None
    if blocks.textbooks is not None or (is_parsed_revision and any(tb.source_page is None for tb in prev_textbooks)):
        if blocks.textbooks is not None:
            db.execute(
                delete(CourseTextbook).where(CourseTextbook.syllabus_id == syllabus.id)
            )
            tb_rows = [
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
            ]
        else:
            tb_rows = []
        if is_parsed_revision:
            seen_books = {(tb.title or "").strip().casefold() for tb in tb_rows}
            for prev_tb in prev_textbooks:
                key = (prev_tb.title or "").strip().casefold()
                if prev_tb.source_page is None and key not in seen_books:
                    tb_rows.append(
                        CourseTextbook(
                            course_id=course_id,
                            syllabus_id=syllabus.id,
                            title=prev_tb.title,
                            authors=prev_tb.authors,
                            required=prev_tb.required,
                            url=prev_tb.url,
                            source_page=None,
                        )
                    )
                    seen_books.add(key)
        db.add_all(tb_rows)
    if info is not None and writes_course_info and info.term_start != previous_term_start:
        db.flush()
        _core_attr("sync_dated_milestone_weeks", sync_dated_milestone_weeks)(
            db, course_id, info.term_start, now=now, source_refreshes=source_refreshes
        )
    if "parsed" not in data.model_fields_set:
        submitted_ci_fields = (
            data.course_info.model_fields_set if data.course_info is not None else None
        )
        _core_attr('_sync_parsed_rows', _sync_parsed_rows)(
            syllabus,
            outcome_rows if parts.outcomes is not None else None,
            assessment_rows if parts.assessments is not None else None,
            _parsed_course_info(
                info, blocks.course_info, writes_course_info, submitted_ci_fields
            ),
            blocks.textbooks,
        )
    elif is_parsed_revision:
        # Ensure carried-forward user-entered items and preserved CourseInfo reflect in parsed JSON.
        _sync_parsed_rows(
            syllabus,
            outcome_rows,
            assessment_rows,
            info if had_existing_info and writes_course_info and "course_info" not in data.model_fields_set else None,
            tb_rows,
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
            _core_attr('refresh_node_sources', refresh_node_sources)(db, nodes, roadmap, course, at)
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

