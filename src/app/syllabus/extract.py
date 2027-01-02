"""Parse syllabus pages into Pathly parts with 3-type classification and cite-or-refuse (#59, #328).

Spec 9.2 + PTH-06 (#328): deterministic anchors come first, and an obviously non-syllabus document
with no week, percentage, CLO code, curriculum framework, or course units is refused before any
LLM call. The LLM classifies ``document_kind`` and ``input_type`` (``detailed_weekly``,
``outcomes_or_topics``, ``program_curriculum``) at temperature 0.1 and cites ``[Page N]`` for
every extracted value.
"""
from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.concepts import BLOOM_LEVELS
from app.language import detect_language
from app.llm import LLMClient
from app.llm.blocks import BLOCKS
from app.syllabus.anchors import (
    SYLLABUS_HEADING,
    dated_rows,
    distinct_units,
    find_anchors,
    has_objectives,
    is_one_lecture,
    looks_like_syllabus,
    parse_date,
    point_rows,
    point_scale,
    titled_syllabus,
)
from app.syllabus.checks import SyllabusWarning, check_syllabus
from app.syllabus.classifier import (
    CURRICULUM_HEADING,
    GDPT_HEADING,
    INPUT_TYPES,
    InputType,
    classify_syllabus_pages,
    default_guidance_message,
    extract_explicit_program_edges,
    extract_program_courses,
    fallback_course_code,
    grade_course_code,
    is_grade_title_grounded,
)
from app.syllabus.parse import integer, text
from app.syllabus.schema import MAX_WEEK
from app.syllabus.synthetic_codes import (
    next_suffixed_code,
    normalized_title_key,
    stable_synthetic_code,
)

log = logging.getLogger("app.syllabus")

PROMPT = Path(__file__).parent / "prompts" / "syllabus_v3.txt"
SYLLABUS_MAX_TOKENS = 32768
ASSESSMENT_KINDS = ("quiz", "midterm", "final", "project", "other")
DOCUMENT_KINDS = ("syllabus", "program_curriculum", "lecture_slides", "other")
VALID_SYLLABUS_KINDS = ("syllabus", "program_curriculum")
COURSE_FIELDS = ("code", "title", "credits", "term_start", "term_end", "language")
# A syllabus schedules many weeks or none (spec 9.3); exactly one is a lecture deck about
# its own week, whatever rubric or homework weights it shows, unless CLO codes are written
# in it or its title says syllabus. One weight alone is a row of an assignment's rubric,
# not a grading scheme.
LECTURE_WEEKS = 1
MIN_WEIGHTS = 2

_PAGE = {"type": ["integer", "null"]}
_TEXT = {"type": ["string", "null"]}
_NUMBER = {"type": ["number", "null"]}
_TEXTS = {"type": "array", "items": {"type": "string"}}


def _list_of(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "object", "properties": properties,
                                       "required": list(properties)}}


SYLLABUS_SCHEMA = {
    "type": "object",
    "properties": {
        "document_kind": {"type": "string", "enum": list(DOCUMENT_KINDS)},
        "input_type": {"type": "string", "enum": list(INPUT_TYPES)},
        "confidence": {"type": "number"},
        "classification_reason": _TEXT,
        "guidance_message": _TEXT,
        "course": {"type": "object", "properties": {
            "code": _TEXT, "title": _TEXT, "credits": _NUMBER, "term_start": _TEXT,
            "term_end": _TEXT, "language": _TEXT, "source_page": _PAGE}},
        "outcomes": _list_of({"code": _TEXT, "text": {"type": "string"},
                              "bloom_level": {"type": "string", "enum": list(BLOOM_LEVELS)},
                              "source_page": _PAGE}),
        "weeks": _list_of({"week": {"type": "integer", "minimum": 1, "maximum": MAX_WEEK},
                           "topics": _TEXTS, "readings": _TEXTS,
                           "estimated": {"type": "boolean"}, "source_page": _PAGE}),
        "assessments": _list_of({"title": {"type": "string"},
                                 "kind": {"type": "string", "enum": list(ASSESSMENT_KINDS)},
                                 "weight": _NUMBER, "due_week": {"type": ["integer", "null"]},
                                 "due_date": _TEXT, "source_page": _PAGE}),
        "textbooks": _list_of({"title": {"type": "string"}, "authors": _TEXT,
                               "required": {"type": "boolean"}, "source_page": _PAGE}),
        "program_courses": _list_of({
            "code": _TEXT,
            "title": {"type": "string"},
            "credits": _NUMBER,
            "tier": {"type": "integer", "minimum": 1, "maximum": 3},
            "source_page": _PAGE,
        }),
        "program_edges": _list_of({
            "parent_course_code": {"type": "string"},
            "child_course_code": {"type": "string"},
            "origin": {"type": "string"},
            "reason": {"type": "string"},
        }),
    },
    "required": [
        "document_kind",
        "input_type",
        "confidence",
        "guidance_message",
        "course",
        "outcomes",
        "weeks",
        "assessments",
        "textbooks",
        "program_courses",
        "program_edges",
    ],
}


class NotASyllabus(ValueError):
    """The document has no weekly schedule, assessment or CLO (spec 9.3: ``422``)."""


@dataclass(frozen=True)
class SyllabusDraft:
    """A parsed syllabus waiting for the user to review and confirm it on S4."""

    parsed: dict[str, Any]
    warnings: list[SyllabusWarning] = field(default_factory=list)
    input_type: InputType = "outcomes_or_topics"
    confidence: float = 0.0
    guidance_message: str = ""
    classification_reason: str | None = None
    program_courses: list[dict[str, Any]] = field(default_factory=list)
    program_edges: list[dict[str, Any]] = field(default_factory=list)

    @property
    def blocking(self) -> bool:
        return any(w.blocking for w in self.warnings)


def _classification_from_parsed(parsed: dict[str, Any], pages: list[str]) -> tuple[
    InputType, float, str, str | None
]:
    fallback = classify_syllabus_pages(
        pages,
        parsed.get("weeks"),
        parsed.get("program_courses") or None,
    )
    raw_type = parsed.get("_input_type")
    head = "\n".join(pages[:2])
    if (
        raw_type == "program_curriculum"
        and len(parsed.get("program_courses") or []) < 2
        and SYLLABUS_HEADING.search(head)
        and not CURRICULUM_HEADING.search(head)
    ):
        # Guard against an LLM misclassifying a single-course syllabus (e.g. one that
        # mentions "Program LOs" or A11/A31 assessment codes) as a program curriculum.
        return (
            fallback.input_type,
            fallback.confidence,
            fallback.guidance_message,
            fallback.reason,
        )
    input_type: InputType = raw_type if raw_type in INPUT_TYPES else fallback.input_type
    raw_conf = parsed.get("_confidence")
    confidence = (
        max(0.0, min(1.0, float(raw_conf)))
        if (
            isinstance(raw_conf, int | float)
            and not isinstance(raw_conf, bool)
            and math.isfinite(raw_conf)
        )
        else fallback.confidence
    )
    doc_lang = "en" if detect_language("\n".join(pages)) == "en" else "vi"
    guidance = text(parsed.get("_guidance_message"))
    # The model sometimes answers in the other language: use our message in the document's.
    if not guidance or detect_language(guidance) == ("vi" if doc_lang == "en" else "en"):
        guidance = default_guidance_message(input_type, language=doc_lang)
    reason = text(parsed.get("_classification_reason")) or fallback.reason
    return input_type, confidence, guidance, reason


def extract_syllabus(llm: LLMClient, pages: list[str]) -> SyllabusDraft:
    """Parse ``pages`` (one string per page, from ``app.ingest.extract_pages``).

    Raises NotASyllabus, ValueError when the answer is not usable JSON, and lets
    RetryableError through when the LLM stays unavailable after its retries.
    """
    anchors = find_anchors(pages)
    if not looks_like_syllabus(anchors, pages):
        raise NotASyllabus("no week, percentage, CLO code or course-plan section in the document")
    document = "\n".join(f"[Page {n}] {page}" for n, page in enumerate(pages, start=1))
    prompt = (BLOCKS.wrap("syllabus_anchors", "\n".join(a.describe() for a in anchors)) + "\n"
              + BLOCKS.wrap("document_text", document))
    answer = llm.complete(prompt, system=PROMPT.read_text(encoding="utf-8"),
                          json_schema=SYLLABUS_SCHEMA, max_tokens=SYLLABUS_MAX_TOKENS,
                          temperature=0.1).text  # thinking counts against max_tokens
    parsed, dropped = parse_answer(answer, pages)
    if parsed.get("_input_type") == "program_curriculum" and len(parsed["program_courses"]) < 2:
        offline_courses, offline_edges = extract_program_courses(pages)
        merged_courses = list(parsed["program_courses"])
        existing_by_code = {c["code"]: c for c in merged_courses}
        reserved_codes = set(existing_by_code) | {c["code"] for c in offline_courses}
        existing_by_title = {_title_match_key(c["title"]): c for c in merged_courses}
        offline_aliases: dict[str, str] = {}
        offline_edge_codes: set[str] = set()
        for course in offline_courses:
            same_title = existing_by_title.get(_title_match_key(course["title"]))
            if same_title is not None and same_title["code"] != course["code"]:
                # The model gave this exact title a stable synthetic code (TOAN-10-1A2B3C)
                # where the offline pass derived TOAN-10: one course, under the model's code.
                offline_aliases[course["code"]] = same_title["code"]
                offline_edge_codes.add(same_title["code"])
                continue
            if existing := existing_by_code.get(course["code"]):
                same_course = (
                    _compact(existing["title"]) == _compact(course["title"])
                    or _written(existing["code"], pages[existing["source_page"] - 1])
                    or (
                        grade_course_code(existing["title"], pages) == course["code"]
                        and not _written(course["code"], pages[course["source_page"] - 1])
                    )
                )
                if same_course:
                    offline_edge_codes.add(course["code"])
                    continue
                old_code = existing["code"]
                new_code = next_suffixed_code(old_code, reserved_codes)
                existing["code"] = new_code
                reserved_codes.add(new_code)
                existing_by_code[new_code] = existing
                for edge in parsed["program_edges"]:
                    if edge["parent_course_code"] == old_code:
                        edge["parent_course_code"] = new_code
                    if edge["child_course_code"] == old_code:
                        edge["child_course_code"] = new_code
            existing_by_code[course["code"]] = course
            merged_courses.append(course)
            offline_edge_codes.add(course["code"])
        if len(merged_courses) >= 2:
            parsed["program_courses"] = merged_courses
            seen_edges = {
                (e["parent_course_code"], e["child_course_code"])
                for e in parsed["program_edges"]
            }
            for edge in offline_edges:
                pair = (
                    offline_aliases.get(edge["parent_course_code"], edge["parent_course_code"]),
                    offline_aliases.get(edge["child_course_code"], edge["child_course_code"]),
                )
                if pair[0] == pair[1]:
                    continue
                if pair not in seen_edges and {pair[0], pair[1]} <= offline_edge_codes:
                    seen_edges.add(pair)
                    parsed["program_edges"].append(
                        {**edge, "parent_course_code": pair[0], "child_course_code": pair[1]}
                    )
    if not _has_syllabus_evidence(parsed, pages):
        raise NotASyllabus("the model found no schedule, weighted assessment or CLO code")
    input_type, confidence, guidance, reason = _classification_from_parsed(parsed, pages)
    program_courses = list(parsed.pop("program_courses", []))
    program_edges = list(parsed.pop("program_edges", []))
    if input_type != "program_curriculum":
        program_courses = []
        program_edges = []
    else:
        kept_codes = {c["code"] for c in program_courses}
        explicit_doc_edges = [
            e
            for e in extract_explicit_program_edges(pages)
            if {e["parent_course_code"], e["child_course_code"]} <= kept_codes
        ]
        if explicit_doc_edges:
            program_edges = explicit_doc_edges
    for meta_key in ("_input_type", "_confidence", "_guidance_message", "_classification_reason"):
        parsed.pop(meta_key, None)
    warnings = (
        check_syllabus(parsed)
        if input_type != "program_curriculum"
        else []
    )
    if dropped:
        warnings.insert(0, SyllabusWarning(
            "missing_source", f"Dropped {dropped} value(s) not found on the cited source page"))
    return SyllabusDraft(
        parsed,
        warnings,
        input_type=input_type,
        confidence=confidence,
        guidance_message=guidance,
        classification_reason=reason,
        program_courses=program_courses,
        program_edges=program_edges,
    )


def parse_answer(answer: str, pages: list[str]) -> tuple[dict[str, Any], int]:
    """The cleaned parts and how many values were dropped: no valid page, no content,
    or a CLO code or weight that is not written on its page.
    Raises ValueError when the answer is not a JSON object, and NotASyllabus when the
    model classifies the document as something else."""
    data = json.loads(answer)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")  # noqa: TRY004
    kind = data.get("document_kind", "syllabus")
    if kind not in VALID_SYLLABUS_KINDS:
        raise NotASyllabus(f"the model classified the document as {kind}")
    numbers = range(1, len(pages) + 1)
    parsed: dict[str, Any] = {"course": _course(data.get("course"), numbers)}
    dropped = int(parsed["course"]["source_page"] is None and _has_course_values(data))
    for part, clean in (("outcomes", _outcome), ("weeks", _week),
                        ("assessments", _assessment), ("textbooks", _textbook)):
        rows = data.get(part) if isinstance(data.get(part), list) else []
        kept = [item for raw in rows if (item := _cited(raw, clean, numbers)) is not None]
        dropped += len(rows) - len(kept)
        parsed[part] = kept

    raw_courses = data.get("program_courses") if isinstance(data.get("program_courses"), list) else []
    validated_courses: list[tuple[dict[str, Any], str | None, str, str | None]] = []
    printed_codes: set[str] = set()
    for raw in raw_courses:
        item = _cited(raw, _program_course, numbers)
        if not item:
            continue
        page = pages[item["source_page"] - 1]
        # A printed code and the title must both be written on the cited page,
        # except K-12 grade units ("Toán lớp 10") where the subject heading appears on early pages.
        title_written = _written(item["title"], page)
        grade_grounded = not title_written and is_grade_title_grounded(item["title"], page, pages)
        if not title_written and not grade_grounded:
            continue
        raw_code = item["code"]
        if raw_code and not _written(raw_code, page):
            if grade_course_code(item["title"], pages):
                item["code"] = None
                dropped += 1
            else:
                continue
        if item["credits"] is not None:
            written_nums = {float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", page)}
            if float(item["credits"]) not in written_nums:
                item["credits"] = None
        norm_title = normalized_title_key(item["title"])
        base_code: str | None = None
        if item["code"] is None:
            base_code = fallback_course_code(item["title"], pages)
            if not base_code:
                continue
        else:
            printed_codes.add(item["code"])
        validated_courses.append((item, raw_code, norm_title, base_code))

    kept_courses = []
    seen_codes: set[str] = set()
    reserved_codes: set[str] = set(printed_codes)
    seen_titles: set[str] = set()
    alias_targets: dict[str, set[str]] = {}
    for item, raw_code, norm_title, base_code in validated_courses:
        if item["code"] is None:
            if norm_title in seen_titles or not base_code:
                continue
            code = stable_synthetic_code(
                item["title"],
                base_code=base_code,
                is_grade_code=bool(grade_course_code(item["title"], pages)),
                reserved_codes=reserved_codes,
            )
            item["code"] = code
            if raw_code:
                alias_targets.setdefault(raw_code, set()).add(code)
        elif item["code"] in seen_codes:
            continue
        seen_codes.add(item["code"])
        reserved_codes.add(item["code"])
        seen_titles.add(norm_title)
        kept_courses.append(item)
    dropped += len(raw_courses) - len(kept_courses)
    parsed["program_courses"] = kept_courses

    codes = {course["code"] for course in kept_courses}
    code_aliases = {
        alias: next(iter(targets))
        for alias, targets in alias_targets.items()
        if len(targets) == 1 and alias not in codes
    }
    raw_edges = data.get("program_edges") if isinstance(data.get("program_edges"), list) else []
    remapped_edges: list[dict[str, Any]] = []
    for raw in raw_edges:
        edge = _program_edge(raw)
        if edge is None:
            continue
        parent = code_aliases.get(edge["parent_course_code"], edge["parent_course_code"])
        child = code_aliases.get(edge["child_course_code"], edge["child_course_code"])
        if parent == child or not ({parent, child} <= codes):
            continue
        remapped_edges.append({
            **edge,
            "parent_course_code": parent,
            "child_course_code": child,
        })
    parsed["program_edges"] = remapped_edges

    if kind == "program_curriculum" and data.get("input_type") not in INPUT_TYPES:
        parsed["_input_type"] = "program_curriculum"
    elif data.get("input_type") in INPUT_TYPES:
        parsed["_input_type"] = data["input_type"]
    if isinstance(data.get("confidence"), int | float) and not isinstance(data.get("confidence"), bool):
        parsed["_confidence"] = float(data["confidence"])
    if guide := text(data.get("guidance_message")):
        parsed["_guidance_message"] = guide
    if reason := text(data.get("classification_reason")):
        parsed["_classification_reason"] = reason

    dropped += _drop_unwritten(parsed, pages)
    if dropped:
        log.info("syllabus: dropped %d uncited, empty or unwritten values", dropped)
    return parsed, dropped


def _drop_unwritten(parsed: dict[str, Any], pages: list[str]) -> int:
    """Empty each CLO code or weight its cited page does not contain: from lecture slides
    the model invents them ("Learning objectives" → CLO1, a deliverable → 100%)."""
    count = 0
    for outcome in parsed["outcomes"]:
        page = re.sub(r"\s+", "", pages[outcome["source_page"] - 1]).casefold()
        if outcome["code"] and outcome["code"].casefold() not in page:
            outcome["code"] = None
            count += 1
    percents = {anchor.page: anchor.percents for anchor in find_anchors(pages)}
    rows = point_rows(pages)
    out_of_ten = point_scale(rows) == 10  # "Giữa kỳ: 3 điểm" is 30% of the grade
    for item in parsed["assessments"]:
        page = pages[item["source_page"] - 1]
        titles = {
            " ".join(unicodedata.normalize("NFKC", title).casefold().split())
            for number, title, points in rows
            if (number, points) == (item["source_page"], item["weight"])
        }
        item_key = " ".join(unicodedata.normalize("NFKC", item["title"]).casefold().split())
        title_matches = any(
            item_key == title_key or item_key.startswith(title_key + " (")
            for title_key in titles
            if title_key
        )
        # A weight the page also writes as "2%" is in points only on the row that says so.
        if out_of_ten and titles and (
                title_matches
                or item["weight"] not in percents.get(item["source_page"], ())):
            item["weight"] *= 10
        written = {float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", page)}
        if out_of_ten:
            written |= {number * 10 for number in written}
        if item["weight"] is not None and item["weight"] not in written:
            item["weight"] = None
            count += 1
    return count


def _has_syllabus_evidence(parsed: dict[str, Any], pages: list[str]) -> bool:
    """A schedule, a grading scheme, stated outcomes, or >= 2 curriculum courses
    (#59, #258, #328, #691)."""
    if len(parsed.get("program_courses") or []) >= 2:
        return True
    # The same outline rule looks_like_syllabus admits before the call: >= 2 distinct units.
    has_gdpt_plan = any(GDPT_HEADING.search(page) for page in pages)
    planned = (has_gdpt_plan or any(SYLLABUS_HEADING.search(page) for page in pages)
               or distinct_units(pages) >= 2 or bool(dated_rows(pages)))
    weeks = sum(not week["estimated"] or planned for week in parsed["weeks"])
    has_codes = any(o["code"] for o in parsed["outcomes"])
    is_multi_unit_or_gdpt = has_gdpt_plan or distinct_units(pages) >= 2
    grounded_outcomes = sum(
        _written(o["text"], pages[o["source_page"] - 1])
        for o in parsed["outcomes"]
    )
    grounded_assessments = sum(
        _written(a["title"], pages[a["source_page"] - 1])
        for a in parsed["assessments"]
    )
    titled = titled_syllabus(pages)
    weights = [a["weight"] for a in parsed["assessments"] if a["weight"] is not None]
    has_grading = (
        len(weights) >= MIN_WEIGHTS
        or (titled and 100 in weights)  # one final exam is the whole grade
        or (grounded_assessments >= MIN_WEIGHTS and len(point_rows(pages)) >= MIN_WEIGHTS)
    )
    has_gdpt_content = is_multi_unit_or_gdpt and (
        grounded_outcomes >= 2
        or grounded_assessments >= MIN_WEIGHTS
        or (weeks >= 1 and (grounded_outcomes >= 1 or grounded_assessments >= 1))
    )
    if weeks == LECTURE_WEEKS:
        return has_codes or has_gdpt_content or (titled and (has_grading or grounded_outcomes >= 2))
    has_outcomes = grounded_outcomes >= 2 and has_objectives(pages) and not is_one_lecture(pages)
    return weeks > LECTURE_WEEKS or has_grading or has_codes or has_gdpt_content or has_outcomes


def _cited(raw: Any, clean, pages: range) -> dict[str, Any] | None:
    """The cleaned item with its ``source_page``, or None when it cites no shown page."""
    if not isinstance(raw, dict) or integer(raw.get("source_page")) not in pages:
        return None
    item = clean(raw)
    return None if item is None else {**item, "source_page": integer(raw["source_page"])}


def _course(raw: Any, pages: range) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    page = integer(raw.get("source_page"))
    if page not in pages:
        return dict.fromkeys((*COURSE_FIELDS, "source_page"))  # left for the user to fill
    return {
        "code": text(raw.get("code")) or None,
        "title": text(raw.get("title")) or None,
        "credits": _number(raw.get("credits")),
        "term_start": _iso_date(raw.get("term_start")),
        "term_end": _iso_date(raw.get("term_end")),
        "language": text(raw.get("language")) or None,
        "source_page": page,
    }


def _has_course_values(data: dict) -> bool:
    course = data.get("course")
    return isinstance(course, dict) and any(course.get(key) for key in COURSE_FIELDS)


def _outcome(raw: dict) -> dict[str, Any] | None:
    description = text(raw.get("text"))
    if not description:
        return None
    bloom = text(raw.get("bloom_level"))
    code = (text(raw.get("code")) or "").replace(" ", "").upper()
    return {"code": code or None, "text": description,
            "bloom_level": bloom if bloom in BLOOM_LEVELS else "understand"}


def _whole_topics(topics: list[str]) -> list[str]:
    """Rejoin a topic the model split inside parentheses: "Sorts (Merge", "Quick)" -> one.

    Pieces are joined only when a later piece closes the parenthesis; an unclosed one
    ("Introduction (optional", "Stacks") keeps its own entry and the rest are rechecked.
    """
    whole: list[str] = []
    pending: list[str] = []
    for topic in topics:
        pending.append(topic)
        joined = ", ".join(pending)
        if joined.count("(") <= joined.count(")"):
            whole.append(joined)
            pending = []
    return whole + (pending[:1] + _whole_topics(pending[1:]) if pending else [])


def _week(raw: dict) -> dict[str, Any] | None:
    week, topics = integer(raw.get("week")), _whole_topics(_texts(raw.get("topics")))
    if week is None or not 1 <= week <= MAX_WEEK or not topics:
        return None
    # A unit numbered by teaching order, not by the page: the review screen asks to verify it.
    return {"week": week, "topics": topics, "readings": _texts(raw.get("readings")),
            "estimated": raw.get("estimated") is True}


def _assessment(raw: dict) -> dict[str, Any] | None:
    title = text(raw.get("title"))
    if not title:
        return None
    kind = text(raw.get("kind"))
    weight, due_week = _number(raw.get("weight")), integer(raw.get("due_week"))
    return {
        "title": title,
        "kind": kind if kind in ASSESSMENT_KINDS else "other",
        "weight": weight if weight is not None and 0 <= weight <= 100 else None,
        "due_week": due_week if due_week is not None and due_week >= 1 else None,
        "due_date": _iso_date(raw.get("due_date")),
    }


def _textbook(raw: dict) -> dict[str, Any] | None:
    title = text(raw.get("title"))
    if not title:
        return None
    return {"title": title, "authors": text(raw.get("authors")) or None,
            "required": raw.get("required") is True}


def _program_course(raw: dict) -> dict[str, Any] | None:
    """A course row; its code is None when the document prints none (a grade unit)."""
    code = text(raw.get("code"))
    title = text(raw.get("title"))
    if not title:
        return None
    tier = integer(raw.get("tier"))
    return {
        "code": code.upper() if code else None,
        "title": title,
        "credits": _number(raw.get("credits")),
        "tier": tier if tier in (1, 2, 3) else 2,
    }


def _program_edge(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    parent = text(raw.get("parent_course_code"))
    child = text(raw.get("child_course_code"))
    if not parent or not child or parent.upper() == child.upper():
        return None
    # The model's word cannot vouch for curriculum or learner provenance.
    return {
        "parent_course_code": parent.upper(),
        "child_course_code": child.upper(),
        "origin": "llm_inferred",
        "reason": text(raw.get("reason")) or f"{parent.upper()} precedes {child.upper()}.",
    }


def _title_match_key(title: str) -> str:
    """Compact title without the list bullet the offline extractor keeps ("- Toán lớp 10")."""
    return _compact(re.sub(r"^[\s\-–—•*·]+", "", title))


# Ignore harmless heading/bullet separator differences (":" vs "." vs "-"),
# while preserving decimal points between digits ("15.5", "18.06") and
# hyphens/dashes adjacent to digits ("10-12", "CS-101", "-5").
_HEADING_SEPARATOR_RE = re.compile(
    r":+|(?<![\d–—-])[–—-]+(?![\d–—-])|(?<!\d)\.|(?<=\d)\.(?!\d)"
)


def _compact(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold()
    folded = _HEADING_SEPARATOR_RE.sub("", folded)
    return re.sub(r"[\s|]+", "", folded)


def _written(value: str, page: str) -> bool:
    """Whether ``value`` is on ``page``, ignoring case, accents normalization, pipes, and line wrapping."""
    needle = _compact(value)
    return bool(needle) and needle in _compact(page)


def _iso_date(value: Any) -> str | None:
    found = parse_date(value)
    return found.isoformat() if found else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _texts(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [t for item in value if isinstance(item, str) and (t := item.strip())]
