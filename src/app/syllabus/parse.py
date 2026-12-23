"""Normalize a syllabus request (spec 8.1) into raw text, outcomes and assessments.

The API accepts the schema's column names and the spec's aliases (text/outcomes/title/
due "week 8"/parsed{...}); this module reduces them to one shape. No web or ORM types.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from app.language import document_language

_WEEK = re.compile(r"(?:week|tuần)\s*(\d+)", re.IGNORECASE)
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DMY_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")


@dataclass(frozen=True)
class Outcome:
    code: str
    description: str
    bloom_level: str = "understand"


@dataclass(frozen=True)
class AssessmentItem:
    name: str
    weight: float = 0.0
    due_week: int | None = None


@dataclass(frozen=True)
class SyllabusParts:
    """What a request sets; None means the request leaves that part as stored (PUT is partial)."""

    raw_text: str | None
    outcomes: list[Outcome] | None
    assessments: list[AssessmentItem] | None


_LIST_BLOCKS = ("outcomes", "learning_outcomes", "assessments", "textbooks")


def parse_syllabus(payload: dict[str, Any], fields: set[str]) -> SyllabusParts:
    """``payload`` is the request body as a dict, ``fields`` the keys the client actually sent.

    An explicit empty list clears outcomes or assessments; an omitted one keeps them.
    """
    parsed = payload.get("parsed") if isinstance(payload.get("parsed"), dict) else {}

    raw: str | None = None
    if "parsed" in fields and isinstance(parsed.get("weeks"), list):
        original = text(payload.get("raw_text") if "raw_text" in fields else payload.get("text"))
        if original is not None:
            parsed = {**parsed, "original_text": original}
        # A block in an unsupported shape is ignored, so it is not stored for the client
        # to restore from either.
        parsed = {
            key: value for key, value in parsed.items()
            if key not in _LIST_BLOCKS or value is None or isinstance(value, list)
        }
        raw = json.dumps(parsed, ensure_ascii=False)
    elif "raw_text" in fields:
        raw = text(payload.get("raw_text")) or ""
    elif "text" in fields:
        raw = text(payload.get("text")) or ""
    elif "parsed" in fields:
        raw = text(parsed.get("raw_text")) or text(parsed.get("text"))
        if raw is None:
            raw = json.dumps(parsed, ensure_ascii=False) if parsed else ""

    outcome_rows = _first_list(payload, fields, parsed, ("learning_outcomes", "outcomes"))
    assessment_rows = _first_list(payload, fields, parsed, ("assessments",))
    return SyllabusParts(
        raw_text=raw,
        outcomes=None if outcome_rows is None else _outcomes(outcome_rows),
        assessments=None if assessment_rows is None else _assessments(assessment_rows),
    )


def text(value: Any) -> str | None:
    if value is None:
        return None
    return value.strip() if isinstance(value, str) else str(value).strip()


def integer(value: Any) -> int | None:
    """An int from 3, 3.0 or "3 tuần"; None when there is no number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return int(value) if math.isfinite(value) else None  # json.loads accepts NaN, Infinity
    match = re.search(r"-?\d+", str(value))
    return int(match.group()) if match else None


def _number(value: Any) -> float:
    """A float from 30, "30%" or "12,5"; 0 when there is no number."""
    if value is None or isinstance(value, bool):
        return 0.0
    if isinstance(value, int | float):
        return float(value)
    match = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
    return float(match.group().replace(",", ".")) if match else 0.0


def _due_week(row: dict[str, Any]) -> int | None:
    value = integer(row.get("due_week"))
    if value is not None:
        return value
    for key in ("due", "week"):
        raw = text(row.get(key))
        if not raw:
            continue
        match = _WEEK.search(raw)
        if match:
            return int(match.group(1))
        if raw.isdigit():
            return int(raw)
    return None


def _first_list(payload, fields, parsed, keys) -> list | None:
    for key in keys:
        if key in fields:
            return _list_or_none(payload.get(key))
    for key in keys:
        if "parsed" in fields and key in parsed:
            return _list_or_none(parsed.get(key))
    return None


def _list_or_none(value: Any) -> list | None:
    """``None`` clears to ``[]``; any other non-list shape counts as omitted."""
    if value is None:
        return []
    return value if isinstance(value, list) else None


def _rows(items: list, key: str) -> list[tuple[int, dict]]:
    """Plain strings become ``{key: item}``; anything that is not a dict is skipped."""
    rows = []
    for index, item in enumerate(items, start=1):
        row = {key: item} if isinstance(item, str) else item
        if isinstance(row, dict):
            rows.append((index, row))
    return rows


def _outcomes(items: list) -> list[Outcome]:
    outcomes = []
    for index, row in _rows(items, "description"):
        raw_code = row.get("code")
        code = text(raw_code)
        explicit_empty = isinstance(raw_code, str) and not code
        description = text(row.get("description") or row.get("text") or row.get("title"))
        if code or description:
            outcomes.append(Outcome(
                code="" if explicit_empty else (code or f"CLO{index}"),
                description=description or code,
                bloom_level=text(row.get("bloom_level")) or "understand",
            ))
    return outcomes


def _assessments(items: list) -> list[AssessmentItem]:
    return [
        AssessmentItem(
            name=text(row.get("name") or row.get("title")) or f"Assessment {index}",
            weight=_number(row.get("weight")),
            due_week=_due_week(row),
        )
        for index, row in _rows(items, "name")
    ]


_COURSE_INFO_FIELDS = frozenset(
    {"code", "title", "credits", "language", "term_start", "term_end", "description", "source_page"}
)


@dataclass(frozen=True)
class CourseInfoBlock:
    code: str | None = None
    title: str = ""
    credits: float | None = None
    language: str | None = None  # None: keep the stored language
    term_start: str | None = None
    term_end: str | None = None
    description: str = ""
    source_page: int | None = None
    present_fields: frozenset[str] = frozenset()


@dataclass(frozen=True)
class TextbookBlock:
    title: str
    authors: str = ""
    required: bool = True
    url: str | None = None
    source_page: int | None = None


@dataclass(frozen=True)
class AssessmentMeta:
    kind: str | None = None
    due_date: str | None = None
    source_page: int | None = None


@dataclass(frozen=True)
class SyllabusBlocks:
    course_info: CourseInfoBlock | None = None
    outcome_pages: list[int | None] | None = None
    assessment_meta: list[AssessmentMeta] | None = None
    textbooks: list[TextbookBlock] | None = None
    input_type: str | None = None
    confidence: float | None = None
    guidance_message: str | None = None


def _page(value: Any) -> int | None:
    n = integer(value)
    return n if n is not None and n >= 1 else None


def _unwrap(raw: Any) -> tuple[Any, int | None]:
    if isinstance(raw, dict):
        return raw.get("value"), _page(raw.get("source_page"))
    return raw, None


def _iso_due_date(value: Any) -> str | None:
    raw = text(value)
    if not raw or _WEEK.search(raw):
        return None
    if _ISO_DATE.fullmatch(raw):
        try:
            date.fromisoformat(raw)
        except ValueError:
            return None
        return raw
    if match := _DMY_DATE.fullmatch(raw):
        day, month, year = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None
    return None


def _parse_course_info(
    raw: dict[str, Any],
    *,
    present_fields: set[str] | frozenset[str] | None = None,
) -> CourseInfoBlock:
    pages: list[int] = []
    explicit_page = _page(raw.get("source_page"))
    if explicit_page is not None:
        pages.append(explicit_page)

    def _val(key: str) -> Any:
        val, pg = _unwrap(raw.get(key))
        if pg is not None:
            pages.append(pg)
        return val

    credits_val = _val("credits")
    credits: float | None = None
    if credits_val is not None and str(credits_val).strip():
        parsed_num = _number(credits_val)
        # _number gives 0 for "abc" too; a zero counts only when a digit was written.
        zero = parsed_num == 0 and re.search(r"\d", str(credits_val)) is not None
        credits = parsed_num if parsed_num > 0 or zero else None

    lang = (text(_val("language")) or "").lower()
    if lang not in {"vi", "en"}:
        lang = None
    explicit = frozenset(raw.keys()) if present_fields is None else frozenset(present_fields)
    return CourseInfoBlock(
        code=text(_val("code")) or None,
        title=text(_val("title")) or "",
        credits=credits,
        language=lang,
        term_start=_iso_due_date(_val("term_start")) or text(_val("term_start")) or None,
        term_end=_iso_due_date(_val("term_end")) or text(_val("term_end")) or None,
        description=text(_val("description")) or "",
        source_page=pages[0] if pages else None,
        present_fields=explicit & _COURSE_INFO_FIELDS,
    )


def parse_five_blocks(
    payload: dict[str, Any],
    fields: set[str],
    *,
    course_info_fields: set[str] | None = None,
) -> SyllabusBlocks:
    """Extract 5-block metadata (course_info, page citations, assessments, textbooks, input_type)."""
    parsed = payload.get("parsed") if isinstance(payload.get("parsed"), dict) else {}

    course_info: CourseInfoBlock | None = None
    if "course_info" in fields and isinstance(payload.get("course_info"), dict):
        course_info = _parse_course_info(payload["course_info"], present_fields=course_info_fields)
    elif "parsed" in fields:
        course_raw = parsed.get("course_info") or parsed.get("course")
        if isinstance(course_raw, dict):
            course_info = _parse_course_info(course_raw)
            if course_info.language is None:
                # The model named no language: the document's own, not the "vi" default (#556).
                pages = parsed.get("source_pages")
                document = text(parsed.get("original_text")) or (
                    "\n".join(map(str, pages.values())) if isinstance(pages, dict) else ""
                )
                lang = document_language(document)
                if lang is not None or course_raw:
                    course_info = replace(course_info, language=lang)
                else:
                    course_info = None

    outcome_rows = _first_list(payload, fields, parsed, ("learning_outcomes", "outcomes"))
    outcome_pages: list[int | None] | None = None
    if outcome_rows is not None:
        outcome_pages = [
            _page(row.get("source_page"))
            for _, row in _rows(outcome_rows, "description")
            if text(row.get("code")) or text(row.get("description") or row.get("text") or row.get("title"))
        ]

    assessment_rows = _first_list(payload, fields, parsed, ("assessments",))
    assessment_meta: list[AssessmentMeta] | None = None
    if assessment_rows is not None:
        assessment_meta = [
            AssessmentMeta(
                kind=text(row.get("kind")),
                due_date=_iso_due_date(row.get("due_date") or row.get("due")),
                source_page=_page(row.get("source_page")),
            )
            for _, row in _rows(assessment_rows, "name")
        ]

    textbook_rows = _first_list(payload, fields, parsed, ("textbooks",))
    textbooks: list[TextbookBlock] | None = None
    if textbook_rows is not None:
        textbooks = []
        for _, row in _rows(textbook_rows, "title"):
            title = text(row.get("title"))
            if not title:
                continue
            req = row.get("required")
            textbooks.append(
                TextbookBlock(
                    title=title,
                    authors=text(row.get("authors") or row.get("author")) or "",
                    required=True if req is None else bool(req),
                    url=text(row.get("url")),
                    source_page=_page(row.get("source_page")),
                )
            )

    input_type = text(payload.get("input_type") if "input_type" in fields else parsed.get("input_type"))
    if input_type not in {"detailed_weekly", "outcomes_or_topics", "program_curriculum"}:
        input_type = None
    raw_conf = payload.get("confidence") if "confidence" in fields else parsed.get("confidence")
    confidence = float(raw_conf) if isinstance(raw_conf, int | float) and not isinstance(raw_conf, bool) else None
    guidance = text(
        payload.get("guidance_message") if "guidance_message" in fields else parsed.get("guidance_message")
    )

    return SyllabusBlocks(
        course_info=course_info,
        outcome_pages=outcome_pages,
        assessment_meta=assessment_meta,
        textbooks=textbooks,
        input_type=input_type,
        confidence=confidence,
        guidance_message=guidance,
    )


def extract_topic_pages(raw_text: str | None) -> dict[tuple[int | None, str], int | None]:
    """Map (week, lowercased title) of the topics in parsed syllabus JSON to their
    ``source_page``; outcomes, which become topics of an unscheduled syllabus, use week None."""
    raw = (raw_text or "").strip()
    if not raw.startswith("{"):
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    mapping: dict[tuple[int | None, str], int | None] = {}
    weeks = parsed.get("weeks")
    for row in weeks if isinstance(weeks, list) else ():
        if not isinstance(row, dict):
            continue
        week = integer(row.get("week"))
        week_page = _page(row.get("source_page"))
        topics, details = row.get("topics"), row.get("topic_details")
        for index, topic in enumerate(topics if isinstance(topics, list) else ()):
            # topic_details[i] carries the citation of a plain-string topics[i].
            detail = details[index] if isinstance(details, list) and index < len(details) else None
            detail_page = _page(detail.get("source_page")) if isinstance(detail, dict) else None
            if isinstance(topic, dict):
                t = text(topic.get("title"))
                if t:
                    mapping[(week, t.casefold())] = (
                        _page(topic.get("source_page")) or detail_page or week_page
                    )
            else:
                t = text(topic)
                if t:
                    mapping[(week, t.casefold())] = detail_page or week_page
    # The same keys, in the same order, as the outcome rows parse_syllabus stores.
    outcomes = parsed.get("learning_outcomes")
    if not isinstance(outcomes, list):
        outcomes = parsed.get("outcomes")
    for outcome in outcomes if isinstance(outcomes, list) else ():
        if isinstance(outcome, dict):
            desc = text(outcome.get("description") or outcome.get("text"))
            if desc and (None, desc.casefold()) not in mapping:
                mapping[(None, desc.casefold())] = _page(outcome.get("source_page"))
    return mapping
