"""Syllabus parsing preview, five-block persistence, and retrieval endpoints."""

from __future__ import annotations

import json
import logging
import re
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, select, update

from app.ingest import InvalidDocument, TextFormat
from app.language import infer_syllabus_language
from app.llm import (
    CachedLLM,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    get_client,
    is_live_client,
    live_llm_configured,
    warn_live_fallback,
)
from app.onboarding.frameworks import resolve_goal_language
from app.roadmap import resolve_week, week_topics
from app.syllabus import (
    GarbledSyllabus,
    InvalidSyllabusResponse,
    NotASyllabus,
    SyllabusTooLong,
    course_code_warning,
    merge_previous_syllabus_json,
    parse_five_blocks,
    parse_syllabus,
)
from app.syllabus import (
    preview_syllabus as parse_preview,
)
from app.syllabus.ai_draft import (
    GoalNotDraftable,
    draft_syllabus,
    has_k12_blocked_content,
    is_k12_blocked,
)
from app.syllabus.goals import goals_syllabus
from app.syllabus.preview import Warning

from .cache import cached_search, store_search
from .catalog_repository import refresh_node_sources
from .dependencies import DB, CurrentUser
from .llm_usage import track_llm_usage
from .models import (
    Assessment,
    Course,
    CourseInfo,
    CourseTextbook,
    LearningOutcome,
    Recommendation,
    Roadmap,
    RoadmapNode,
    Source,
    Syllabus,
)
from .provider_quota import QuotaConfigError
from .rate_limit import (
    SYLLABUS_PARSE_PER_DAY,
    SYLLABUS_PARSE_PER_MINUTE,
    enforce_rate_limit,
    rate_limit_response,
)
from .routes_courses import owned_course
from .schemas import (
    MAX_TITLE_CHARS,
    SyllabusDraftConfirmIn,
    SyllabusDraftConfirmOut,
    SyllabusDraftIn,
    SyllabusDraftOut,
    SyllabusIn,
    SyllabusOut,
    SyllabusParseIn,
)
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


@router.post(
    "/courses/{course_id}/syllabus:parse",
    responses=rate_limit_response("Syllabus parse rate limit reached"),
)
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
        pending_cache: list[tuple[str, str]] = []
        now = request.app.state.now()
        quota_error: QuotaConfigError | None = None

        def _check_limit():
            nonlocal quota_error
            try:
                return enforce_rate_limit(
                    db,
                    user.id,
                    "syllabus_parse",
                    per_minute=SYLLABUS_PARSE_PER_MINUTE,
                    per_day=SYLLABUS_PARSE_PER_DAY,
                    detail="Syllabus parse rate limit reached",
                    now_fn=request.app.state.now,
                )
            except QuotaConfigError as exc:
                quota_error = exc
                raise

        check_limit = _check_limit if can_invoke_llm(client) else None
        before_llm = check_limit
        if is_live_client(client):
            # The same file parsed again replays the stored answer: no quota spent (#556).
            client = CachedLLM(
                client,
                load=lambda key: cached_search(db, key, now),
                save=lambda key, text: pending_cache.append((key, text)),
                before_miss=check_limit,
            )
            before_llm = None
        with track_llm_usage(db, "syllabus_parse", now):
            draft = parse_preview(pages, client, before_llm=before_llm)
    except GarbledSyllabus:
        raise HTTPException(422, "garbled_syllabus") from None
    except NotASyllabus:
        raise HTTPException(422, "not_a_syllabus") from None
    except SyllabusTooLong:
        raise HTTPException(422, "syllabus_too_long") from None
    except InvalidSyllabusResponse:
        if quota_error is not None:
            # preview.py maps ValueError to InvalidSyllabusResponse; surface bad quota config.
            raise quota_error from None
        warn_live_fallback("syllabus_parse", "invalid_json")
        raise HTTPException(502, "invalid_llm_response") from None
    except (RetryableError, RuntimeError) as exc:
        warn_live_fallback("syllabus_parse", classify_llm_error(exc), error=type(exc).__name__)
        raise HTTPException(503, "llm_unavailable") from None
    except QuotaConfigError:
        # A malformed LLM_DAILY_QUOTA is the deploy's fault, not the file's (#553).
        raise
    except ValueError:
        raise HTTPException(422, "invalid_syllabus") from None
    if pending_cache:
        for key, text in pending_cache:
            store_search(db, key, text, now)
        db.commit()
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


@router.post(
    "/syllabus:draft",
    response_model=SyllabusDraftOut,
    responses=rate_limit_response("Syllabus parse rate limit reached"),
)
def draft_goal_syllabus(data: SyllabusDraftIn, db: DB, user: CurrentUser, request: Request):
    """Draft an outline with the model for a goal no course covers (#588).

    Creates no course, syllabus, or source until the learner confirms the outline via
    ``POST /syllabus:draft/confirm``; stage checks may never quote it (ADR 004).
    """
    client = _core_attr("get_client", get_client)()
    if not can_invoke_llm(client):
        raise HTTPException(503, "llm_unavailable")
    k12 = user.account_level == "k12"
    if k12 and is_k12_blocked(data.goal_text):
        raise HTTPException(422, "goal_not_draftable")
    language = resolve_goal_language("k12_vn" if k12 else "it_cs", data.goal_text)
    enforce_rate_limit(
        db,
        user.id,
        "syllabus_parse",
        per_minute=SYLLABUS_PARSE_PER_MINUTE,
        per_day=SYLLABUS_PARSE_PER_DAY,
        detail="Syllabus parse rate limit reached",
        now_fn=request.app.state.now,
    )
    try:
        with track_llm_usage(db, "syllabus_draft", request.app.state.now()):
            outline = draft_syllabus(
                client,
                data.goal_text,
                level=data.self_level,
                weekly_hours=data.weekly_hours,
                language=language,
                k12=k12,
            )
    except GoalNotDraftable:
        raise HTTPException(422, "goal_not_draftable") from None
    except InvalidSyllabusResponse:
        warn_live_fallback("syllabus_draft", "invalid_json")
        raise HTTPException(502, "invalid_llm_response") from None
    except (RetryableError, RuntimeError) as exc:
        warn_live_fallback("syllabus_draft", classify_llm_error(exc), error=type(exc).__name__)
        raise HTTPException(503, "llm_unavailable") from None
    return {
        "title": outline["title"],
        "level": "k12" if k12 else "university",
        "language": language,
        "outcomes": [
            {"code": f"CLO{i}", "text": text} for i, text in enumerate(outline["outcomes"], 1)
        ],
        "weeks": outline["weeks"],
    }


@router.post(
    "/syllabus:draft/confirm",
    response_model=SyllabusDraftConfirmOut,
    status_code=201,
)
def confirm_draft_syllabus(
    data: SyllabusDraftConfirmIn, db: DB, user: CurrentUser, request: Request
):
    """Persist a confirmed AI-drafted outline, atomically creating its course and syllabus (#588).

    Marks the course ``origin = "ai_draft"`` with ``gating_mode = "soft"`` and stores no source,
    so stage checks may never quote the AI outline (ADR 004).
    """
    k12 = user.account_level == "k12"
    if k12 and has_k12_blocked_content({"title": data.title, "syllabus": data.syllabus.model_dump()}):
        raise HTTPException(422, "goal_not_draftable")
    course = Course(
        owner_id=user.id,
        title=data.title,
        origin="ai_draft",
        level="k12" if k12 else data.level,
        language=data.language,
        gating_mode="soft",
    )
    db.add(course)
    db.flush()
    syllabus = _save_syllabus(db, course.id, data.syllabus, now=request.app.state.now())
    return {"course": course, "syllabus": syllabus}


def _course_syllabus(db, course_id: str, syllabus_id: str) -> Syllabus:
    syllabus = db.get(Syllabus, syllabus_id)
    if syllabus is None or syllabus.course_id != course_id:
        raise HTTPException(404, "Syllabus not found")
    return syllabus


_RowT = TypeVar("_RowT")
_merge_previous_syllabus_json = merge_previous_syllabus_json
_CLEARABLE_COURSE_INFO_FIELDS = ("code", "credits", "term_start", "term_end", "source_page")


def _append_manual_rows(
    current: list[_RowT],
    previous: list[_RowT],
    *,
    key_fn: Callable[[_RowT], object],
    clone_fn: Callable[[_RowT], _RowT],
) -> None:
    """Carry forward user-entered rows (``source_page is None``) absent from the new revision."""
    seen = {key_fn(row) for row in current}
    for prev in previous:
        if getattr(prev, "source_page", None) is not None:
            continue
        key = key_fn(prev)
        if key not in seen:
            current.append(clone_fn(prev))
            seen.add(key)


def _named_after_file(course: Course, file_name: str) -> bool:
    """True while the course still has the name the UI made from its file.

    Same rule as courseNaming in ui/src/night/screens/entry/pipeline.ts; both are tested on
    tests/fixtures/course_naming.json.
    """
    base = re.sub(r"[\s_.-]+", " ", re.sub(r"\.[^.]+$", "", file_name)).strip() or "New course"
    name = base[:118] + "…" if len(base) > 120 else base
    return bool(file_name) and (
        unicodedata.normalize("NFC", course.title) == unicodedata.normalize("NFC", name)
    )


def _apply_course_info(
    db,
    course_id: str,
    syllabus: Syllabus,
    course: Course | None,
    info: CourseInfo | None,
    ci,
    *,
    preserve: bool,
) -> CourseInfo:
    """Apply parsed CourseInfo updates, either preserving confirmed metadata or honoring explicit clears."""
    if info is None:
        info = CourseInfo(course_id=course_id, syllabus_id=syllabus.id)
        db.add(info)
    else:
        info.syllabus_id = syllabus.id

    # A title longer than a course name may be is a misread line: ignore it, new or stored.
    stored_title = info.title if len(info.title or "") <= MAX_TITLE_CHARS else ""
    new_title = ci.title if len(ci.title) <= MAX_TITLE_CHARS else ""
    if preserve:
        info.code = info.code or ci.code
        info.title = stored_title or new_title or (course.title if course else "")
        info.credits = info.credits if info.credits is not None else ci.credits
        info.language = info.language or ci.language or (course.language if course else "vi")
        info.term_start = info.term_start or ci.term_start
        info.term_end = info.term_end or ci.term_end
        info.description = info.description or ci.description
        info.source_page = info.source_page if info.source_page is not None else ci.source_page
        if course is not None and not course.code and info.code:
            course.code = info.code
        return info

    for field in _CLEARABLE_COURSE_INFO_FIELDS:
        value = getattr(ci, field)
        if field in ci.present_fields or value is not None:
            setattr(info, field, value)
    if "description" in ci.present_fields or ci.description:
        info.description = ci.description
    if new_title:
        info.title = new_title
    elif not ci.title and "title" in ci.present_fields:
        info.title = course.title if course else ""
    else:
        info.title = stored_title or (course.title if course else "")
    if ci.language:
        info.language = ci.language
    elif "language" in ci.present_fields:
        info.language = course.language if course else "vi"
    else:
        info.language = info.language or (course.language if course else "vi")
    if course is not None:
        if ci.code:
            course.code = ci.code
        elif "code" in ci.present_fields:
            course.code = None
        if ci.language in {"vi", "en"}:
            course.language = ci.language
    return info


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
    blocks = parse_five_blocks(
        payload,
        data.model_fields_set,
        course_info_fields=set(data.course_info.model_fields_set)
        if data.course_info is not None
        else None,
    )
    previous_syllabus = latest_syllabus(db, course_id) if syllabus is None else None
    is_parsed_revision = (
        syllabus is None
        and previous_syllabus is not None
        and "parsed" in data.model_fields_set
    )
    prev_outcomes: list[LearningOutcome] = []
    prev_assessments: list[Assessment] = []
    prev_textbooks: list[CourseTextbook] = []
    if is_parsed_revision and previous_syllabus is not None:
        prev_outcomes, prev_assessments = syllabus_children(db, previous_syllabus.id)
        prev_textbooks = list(
            db.scalars(
                select(CourseTextbook).where(CourseTextbook.syllabus_id == previous_syllabus.id)
            )
        )
    if syllabus is None:
        merged_raw = (
            merge_previous_syllabus_json(previous_syllabus.raw_text, parts.raw_text)
            if is_parsed_revision and previous_syllabus is not None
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

    parsed_file = (
        str(data.parsed.get("file_name") or "").strip() if isinstance(data.parsed, dict) else ""
    )
    course = db.get(Course, course_id)
    previous_course_language = course.language if course is not None else None
    info = db.get(CourseInfo, course_id)
    had_existing_info = info is not None
    previous_term_start = info.term_start if info is not None else None
    # course_info is one row per course: only the course's latest syllabus may write it,
    # so saving an older syllabus cannot clobber newer metadata or term_start (#408).
    latest = latest_syllabus(db, course_id)
    writes_course_info = info is None or latest is None or latest.id == syllabus.id
    explicit_course_info_lang = (
        "course_info" in data.model_fields_set
        and data.course_info is not None
        and "language" in data.course_info.model_fields_set
    )
    preserve_course_info = (
        is_parsed_revision
        and had_existing_info
        and "course_info" not in data.model_fields_set
    )
    if blocks.course_info is not None and writes_course_info:
        file_named = course is not None and _named_after_file(course, parsed_file)
        info = _apply_course_info(
            db,
            course_id,
            syllabus,
            course,
            info,
            blocks.course_info,
            preserve=preserve_course_info,
        )
        # A name the learner chose stays; a file name gives way to the subject's name.
        if file_named:
            # An earlier save may have stored only the file's name, or a misread line too
            # long to be one; then this syllabus names the course.
            info.title = course.title = next(
                (
                    title
                    for title in (info.title, blocks.course_info.title)
                    if title and title != course.title and len(title) <= MAX_TITLE_CHARS
                ),
                course.title,
            )
    elif info is None and course is not None:
        info = CourseInfo(
            course_id=course_id,
            syllabus_id=syllabus.id,
            code=course.code,
            title=course.title,
            language=course.language,
        )
        db.add(info)

    # Infer course language from syllabus text when not explicitly set/cleared (#558).
    parsed_explicit_lang = (
        blocks.course_info is not None and blocks.course_info.language in {"vi", "en"}
    )
    if (
        writes_course_info
        and course is not None
        and parts.raw_text is not None
        and not preserve_course_info
        and not explicit_course_info_lang
        and not parsed_explicit_lang
    ):
        inferred_lang = infer_syllabus_language(syllabus.raw_text)
        if inferred_lang in {"vi", "en"}:
            course.language = inferred_lang
            if info is not None:
                info.language = inferred_lang

    outcome_rows: list[LearningOutcome] | None = None
    if parts.outcomes is not None or (
        is_parsed_revision and any(o.source_page is None for o in prev_outcomes)
    ):
        outcome_rows = []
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
        if is_parsed_revision:
            _append_manual_rows(
                outcome_rows,
                prev_outcomes,
                key_fn=lambda r: (
                    (r.code or "").strip().casefold(),
                    (r.description or "").strip().casefold(),
                ),
                clone_fn=lambda p: LearningOutcome(
                    syllabus_id=syllabus.id,
                    code=p.code,
                    description=p.description,
                    bloom_level=p.bloom_level,
                    source_page=None,
                ),
            )
        db.add_all(outcome_rows)

    assessment_rows: list[Assessment] | None = None
    if parts.assessments is not None or (
        is_parsed_revision and any(a.source_page is None for a in prev_assessments)
    ):
        topic_weeks = [node.week for node in week_topics(syllabus.raw_text) if node.week is not None]
        term_start = info.term_start if info is not None else None
        assessment_rows = []
        if parts.assessments is not None:
            db.execute(delete(Assessment).where(Assessment.syllabus_id == syllabus.id))
            metas = blocks.assessment_meta or []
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
        if is_parsed_revision:
            _append_manual_rows(
                assessment_rows,
                prev_assessments,
                key_fn=lambda r: (r.name or "").strip().casefold(),
                clone_fn=lambda p: Assessment(
                    syllabus_id=syllabus.id,
                    name=p.name,
                    weight=p.weight,
                    due_week=p.due_week,
                    kind=p.kind,
                    due_date=p.due_date,
                    resolved_week=resolve_week(
                        p.due_week,
                        due_date=p.due_date,
                        term_start=term_start,
                        topic_weeks=topic_weeks,
                        is_milestone=True,
                    ),
                    source_page=None,
                ),
            )
        db.add_all(assessment_rows)

    tb_rows: list[CourseTextbook] | None = None
    if blocks.textbooks is not None or (
        is_parsed_revision and any(tb.source_page is None for tb in prev_textbooks)
    ):
        tb_rows = []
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
        if is_parsed_revision:
            _append_manual_rows(
                tb_rows,
                prev_textbooks,
                key_fn=lambda tb: (tb.title or "").strip().casefold(),
                clone_fn=lambda p: CourseTextbook(
                    course_id=course_id,
                    syllabus_id=syllabus.id,
                    title=p.title,
                    authors=p.authors,
                    required=p.required,
                    url=p.url,
                    source_page=None,
                ),
            )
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
            info
            if had_existing_info and writes_course_info and "course_info" not in data.model_fields_set
            else None,
            tb_rows,
        )
    if course is not None and course.origin == "ai_draft" and "parsed" in data.model_fields_set:
        has_content = isinstance(data.parsed, dict) and bool(
            data.parsed.get("weeks") or data.parsed.get("outcomes")
        )
        if (
            parsed_file
            and has_content
            and db.scalar(
                select(Source.id)
                .where(
                    Source.course_id == course_id,
                    Source.file_name == parsed_file,
                    Source.kind == "syllabus",
                )
                .limit(1)
            )
        ):
            # Flip only once a real parsed syllabus backed by uploaded pages is confirmed (#588).
            course.origin = "syllabus_import"
            course.gating_mode = "strict"
    if course is not None and course.language != previous_course_language:
        node_ids_subq = (
            select(RoadmapNode.id)
            .join(Roadmap, Roadmap.id == RoadmapNode.roadmap_id)
            .where(Roadmap.course_id == course_id)
        )
        db.execute(
            update(Recommendation)
            .where(
                Recommendation.node_id.in_(node_ids_subq),
                Recommendation.dismissed_at.is_(None),
            )
            .values(dismissed_at=now or datetime.now(UTC))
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

