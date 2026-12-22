"""Syllabus preview with offline parsing and stricter grounding of the shared LLM result.

No HTTP, ORM or vendor dependency: pass page strings and an optional LLMClient.
Without a client, labelled line formats are extracted without network access.
Every result remains a draft; warnings must be resolved before confirmation.
"""

from __future__ import annotations

import json
import math
import unicodedata
from collections.abc import Callable

from app.ingest.pdf import GARBLED_MIN as _GARBLED_MIN
from app.ingest.pdf import garbled_char_count
from app.language import detect_language
from app.llm import LLMClient
from app.llm.telemetry import is_live_client
from app.syllabus.anchors import SYLLABUS_HEADING
from app.syllabus.classifier import (
    CURRICULUM_HEADING,
    GDPT_HEADING,
    INPUT_TYPES,
    classify_syllabus_pages,
    default_guidance_message,
    extract_program_courses,
)
from app.syllabus.extract import VALID_SYLLABUS_KINDS, NotASyllabus
from app.syllabus.extract import extract_syllabus as extract_with_llm
from app.syllabus.line_extract import (
    _chapter_lesson_scopes,
    _chapter_table_topics,
    _estimated_weeks,
    _extract_unit_entries,
    _goals_topics,
    _grading_rows,
    _line_extract,
    _schedule_table_weeks,
    source_drop_warnings,
)
from app.syllabus.preview_models import (
    _UNIT_LINE,
    PROMPT_VERSION,
    Anchor,
    InvalidSyllabusResponse,
    SyllabusPreview,
    SyllabusTooLong,
    Warning,
    _check_pages,
    _contains,
    _key,
    find_anchors,
    parse_date,
)
from app.syllabus.preview_validate import (
    _program_warnings,
    _validate,
    validate_syllabus,
)

__all__ = [
    "PROMPT_VERSION",
    "Anchor",
    "GarbledSyllabus",
    "InvalidSyllabusResponse",
    "SyllabusPreview",
    "SyllabusTooLong",
    "Warning",
    "_chapter_lesson_scopes",
    "_chapter_table_topics",
    "_contains",
    "_estimated_weeks",
    "_extract_unit_entries",
    "_goals_topics",
    "_grading_rows",
    "_key",
    "_line_extract",
    "_schedule_table_weeks",
    "_validate",
    "find_anchors",
    "parse_date",
    "preview_syllabus",
    "validate_syllabus",
]


class GarbledSyllabus(NotASyllabus):
    """A syllabus whose extracted text is too garbled (missing/broken font encoding) to read."""


class _CheckedClient(LLMClient):
    """Validate provider output before the shared extractor normalizes optional fields."""

    def __init__(
        self,
        client: LLMClient,
        *,
        recoverable_program_courses: int = 0,
        garbled: bool = False,
    ):
        self.client = client
        self.recoverable_program_courses = recoverable_program_courses
        self.garbled = garbled

    def complete(self, prompt: str, **kwargs):
        response = self.client.complete(prompt, **kwargs)
        try:
            data = json.loads(response.text)
        except (ValueError, TypeError):
            raise InvalidSyllabusResponse("Syllabus response is not valid JSON") from None
        if not isinstance(data, dict) or not {
            "course",
            "outcomes",
            "weeks",
            "assessments",
            "textbooks",
        } <= set(data):
            raise InvalidSyllabusResponse("Syllabus response must contain all five sections")
        kind = data.get("document_kind", "syllabus")
        is_program = kind == "program_curriculum" or data.get("input_type") == "program_curriculum"
        raw_courses = data.get("program_courses")
        raw_count = len(raw_courses) if isinstance(raw_courses, list) else 0
        has_courses = raw_count >= 2 or (
            is_program and (raw_count + self.recoverable_program_courses) >= 2
        )
        if kind in VALID_SYLLABUS_KINDS and not (
            any(data[part] for part in ("outcomes", "weeks", "assessments"))
            or (is_program and has_courses)
        ):
            if self.garbled:
                raise GarbledSyllabus(_GARBLED_UNREADABLE_MESSAGE)
            raise InvalidSyllabusResponse("No syllabus fields were extracted")
        rows = [data["course"]] + [
            row
            for name in ("outcomes", "weeks", "assessments", "textbooks", "program_courses")
            for row in (data.get(name) if isinstance(data.get(name), list) else [])
        ]
        for row in rows:
            if not isinstance(row, dict):
                raise InvalidSyllabusResponse("Syllabus rows must be objects")
            page = row.get("source_page")
            if page is not None and (type(page) is not int or page < 1):
                raise InvalidSyllabusResponse("Source pages must be positive integers")
            weight = row.get("weight")
            if weight is not None and (
                isinstance(weight, bool)
                or not isinstance(weight, int | float)
                or not math.isfinite(weight)
            ):
                raise InvalidSyllabusResponse("Assessment weight must be finite and numeric")
        return response


_GARBLED_MESSAGE = (
    "Some letters in this file could not be read, so names may be wrong. "
    "This often happens with a PDF whose font has no Vietnamese letters; "
    "upload the DOCX or TXT, or a PDF saved with embedded fonts."
)
_GARBLED_UNREADABLE_MESSAGE = (
    "No weeks, assessments, or CLOs could be read because this file has "
    "garbled text. This often happens with a PDF whose font has no Vietnamese "
    "letters; upload the DOCX or TXT, or a PDF saved with embedded fonts."
)


def _garbled_characters(pages: list[str]) -> int:
    return sum(garbled_char_count(page) for page in pages)


def _preview_contract(parsed: dict) -> dict:
    """The main extractor's row citations become per-field course citations in the preview.

    Keep the established extract_syllabus(llm, pages) and its five-part contract intact.
    """
    course = parsed["course"]
    return {
        "course": {
            key: {"value": value, "source_page": course["source_page"]}
            for key, value in course.items()
            if key != "source_page" and value is not None
        },
        "outcomes": [{**row, "code": row.get("code") or ""} for row in parsed["outcomes"]],
        "weeks": parsed["weeks"],
        "assessments": [
            {
                "title": row["title"],
                "kind": row["kind"],
                "weight": row["weight"],
                "due": row.get("due_date")
                or (f"week {row['due_week']}" if row.get("due_week") else None),
                "source_page": row["source_page"],
            }
            for row in parsed["assessments"]
        ],
        "textbooks": parsed["textbooks"],
    }


def preview_syllabus(
    pages: list[str],
    client: LLMClient | None = None,
    *,
    before_llm: Callable[[], None] | None = None,
) -> SyllabusPreview:
    """Extract syllabus/curriculum parts; uncited fields are removed and become warnings.

    A client is always explicit: offline extraction never silently invokes a provider.
    Provider errors propagate for the caller to retry; invalid JSON fails atomically.
    """
    _check_pages(pages)
    pages = [unicodedata.normalize("NFC", page) for page in pages]  # some PDFs split accents off
    anchors = find_anchors(pages)
    offline_courses, offline_edges = extract_program_courses(pages)
    fallback = _line_extract(pages) if client is None else None
    joined_pages = "\n".join(pages)
    # A lecture mentioning a week number in prose is not a weekly syllabus table.
    header = (
        SYLLABUS_HEADING.search(joined_pages)
        or CURRICULUM_HEADING.search(joined_pages)
        or GDPT_HEADING.search(joined_pages)
    )
    # A document whose title area says "syllabus" is one, even if nothing parses offline.
    title_area = [line for line in pages[0].splitlines() if line.strip()][:15]
    declared = any(
        SYLLABUS_HEADING.search(line)
        or CURRICULUM_HEADING.search(line)
        or GDPT_HEADING.search(line)
        for line in title_area
    )
    # Distinct units: one lecture's title repeated on every slide is one unit.
    unit_count = len(
        {
            (" ".join(m.group(1).casefold().split()), m.group(2).upper())
            for page in pages
            for line in page.splitlines()
            if (m := _UNIT_LINE.match(line))
        }
    )
    # The model classifies the document itself, so a course-plan heading anywhere lets it read
    # one that has no row the offline parser can find (#258, #328).
    signature = (
        any(a.kind == "clo" for a in anchors)
        or len({a.value for a in anchors if a.kind == "week"}) >= 2
        or declared
        or unit_count >= 2
        or len(offline_courses) >= 3
        or (bool(header) and client is not None)
    )
    if not signature:
        if fallback is None:
            fallback = _line_extract(pages)
        signature = bool(fallback["assessments"]) or (bool(header) and bool(fallback["weeks"]))
    garbled = _garbled_characters(pages) >= _GARBLED_MIN
    if not signature:
        if garbled:
            raise GarbledSyllabus(_GARBLED_UNREADABLE_MESSAGE)
        raise NotASyllabus(
            "No weeks, assessments, or CLOs found; attach this document to a stage instead."
        )
    if client is None:
        data = fallback
        prior_warnings = []
        classification = classify_syllabus_pages(pages, fallback["weeks"], offline_courses)
        input_type = classification.input_type
        confidence = classification.confidence
        guidance_message = classification.guidance_message
        classification_reason = classification.reason
        program_courses = offline_courses if input_type == "program_curriculum" else []
        program_edges = offline_edges if input_type == "program_curriculum" else []
    else:
        if before_llm is not None:
            before_llm()
        try:
            model_draft = extract_with_llm(
                _CheckedClient(
                    client,
                    recoverable_program_courses=len(offline_courses),
                    garbled=garbled,
                ),
                pages,
            )
        except GarbledSyllabus:
            raise
        except NotASyllabus:
            if garbled:
                raise GarbledSyllabus(_GARBLED_UNREADABLE_MESSAGE) from None
            raise
        except ValueError:
            raise InvalidSyllabusResponse("Syllabus response is not valid JSON") from None
        data = _preview_contract(model_draft.parsed)
        prior_warnings = [
            Warning(w.code, w.message, w.blocking or w.code == "missing_source")
            for w in model_draft.warnings
        ]
        input_type = model_draft.input_type
        confidence = model_draft.confidence
        guidance_message = model_draft.guidance_message or default_guidance_message(
            input_type, language=detect_language(joined_pages)
        )
        classification_reason = model_draft.classification_reason
        if input_type == "program_curriculum":
            program_courses = list(model_draft.program_courses) or list(offline_courses)
            program_edges = list(model_draft.program_edges) or list(offline_edges)
        else:
            program_courses = []
            program_edges = []
    # Every edge must join two of the courses shown, whichever source each came from.
    codes = {course["code"] for course in program_courses}
    program_edges = [
        edge
        for edge in program_edges
        if {edge["parent_course_code"], edge["child_course_code"]} <= codes
    ]
    parsed, warnings = _validate(data, pages)
    warnings = (
        prior_warnings
        + warnings
        + source_drop_warnings(pages, is_program_curriculum=(input_type == "program_curriculum"))
        + _program_warnings(program_courses, input_type=input_type)
    )
    if garbled:
        # Not blocking: the learner can still fix the fields by hand (#494).
        warnings.append(Warning("garbled_text", _GARBLED_MESSAGE, False, ""))
    if input_type == "program_curriculum" and program_courses:
        warnings = [w for w in warnings if w.code != "missing_assessments"]
    if not any(parsed[section] for section in ("weeks", "assessments", "outcomes")) and not (
        input_type == "program_curriculum" and program_courses
    ):
        if client is None:
            # Not a model failure: this layout has no line the offline parser can cite.
            warnings.append(
                Warning(
                    "offline_unreadable",
                    "No weeks, outcomes or assessments could be read without the AI parser; "
                    "parse with AI or enter them.",
                    True,
                    "weeks",
                )
            )
        elif not any(w.blocking for w in warnings):
            if garbled:
                raise GarbledSyllabus(_GARBLED_UNREADABLE_MESSAGE)
            raise InvalidSyllabusResponse("No syllabus fields were extracted")
        # Otherwise the model answered but grounded nothing; its warnings say why.
    live = is_live_client(client)
    provider = "llm" if live else "offline"
    fallback_reason = (
        None if live else ("not_configured" if client is None else "fake_provider")
    )
    return SyllabusPreview(
        parsed,
        warnings,
        len(pages),
        "llm" if client else "deterministic",
        PROMPT_VERSION if client else None,
        provider=provider,
        fallback_reason=fallback_reason,
        input_type=input_type if input_type in INPUT_TYPES else "outcomes_or_topics",
        confidence=confidence,
        guidance_message=guidance_message,
        classification_reason=classification_reason,
        program_courses=program_courses,
        program_edges=program_edges,
    )
