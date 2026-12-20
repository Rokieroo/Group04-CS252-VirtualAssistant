"""Grounding and structural validation for extracted syllabus previews."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from pydantic import ValidationError

from app.language import detect_language
from app.syllabus.extract import NotASyllabus
from app.syllabus.grounding import (
    REVIEW_SHARE,
    PageIndex,
    _contains,
    _key,
    closest_passage,
    grounded_pieces,
    written,
)
from app.syllabus.line_extract import (
    _chapter_lesson_scopes,
    _grading_rows,
    _plain_schedule_weeks,
    _schedule_table_weeks,
)
from app.syllabus.preview_models import (
    _DATE,
    _PERCENT,
    _WEEK,
    InvalidSyllabusResponse,
    SyllabusPreview,
    Warning,
    _check_pages,
    find_anchors,
    parse_date,
)
from app.syllabus.rows import calendar_week_bound, is_chapter_heading, repeats_by_design
from app.syllabus.schema import MAX_WEEK, ParsedSyllabus

_BLOOM = frozenset({"remember", "understand", "apply", "analyze", "evaluate", "create"})
_VALID_INPUT_TYPES = frozenset({"detailed_weekly", "outcomes_or_topics", "program_curriculum"})
_KINDS = frozenset({"quiz", "midterm", "final", "project", "homework", "other"})
_SECTIONS = ("outcomes", "weeks", "assessments", "textbooks")
# "2%/bài x 5 bài": a component worth 10% in all (HCMUS CTT101, #556).
_PERCENT_EACH = re.compile(
    r"(\d+(?:[.,]\d+)?)[ \t]*%[ \t]*(?:/[ \t]*\w+[ \t]*)?[x×*]\s*(\d+)", re.IGNORECASE
)
_TOPIC_WARNING_PATH = re.compile(r"weeks\.(\d+)\.topics\.(\d+)")


def _number(text: str) -> float:
    return float(text.replace(",", "."))


@dataclass
class _ValidationContext:
    """Shared pre-indexed page state and warning sink for one syllabus validation pass."""

    pages: list[str]
    page_indexes: list[PageIndex]
    graded_by_page: dict[int, list[tuple[str, float]]]
    schedule_table_weeks: dict[int, set[int]]
    numbered_weeks: bool
    warnings: list[Warning] = field(default_factory=list)
    spread_indexes: dict[int, PageIndex] = field(default_factory=dict)

    @classmethod
    def build(cls, pages: list[str]) -> _ValidationContext:
        graded_by_page: dict[int, list[tuple[str, float]]] = defaultdict(list)
        for page_num, title, weight, _ in _grading_rows(pages):
            title_key = _key(title)
            if title_key:
                graded_by_page[page_num].append((title_key, _number(weight)))

        table_weeks: dict[int, set[int]] = defaultdict(set)
        for row in _schedule_table_weeks(pages):
            table_weeks[row["source_page"]].add(row["week"])
        for page, numbers in _plain_schedule_weeks(pages).items():
            table_weeks[page] |= numbers

        numbered_weeks = bool(table_weeks) or any(_WEEK.search(p) for p in pages)
        return cls(
            pages=pages,
            page_indexes=[PageIndex.from_text(p) for p in pages],
            graded_by_page=graded_by_page,
            schedule_table_weeks=table_weeks,
            numbered_weeks=numbered_weeks,
        )

    def warn(self, code: str, message: str, path: str, blocking: bool = True) -> None:
        self.warnings.append(Warning(code, message, blocking, path))

    def warn_unverified(self, page_num: int, path: str, passage: str) -> None:
        self.warn(
            "unverified_field",
            f'Not written word for word on page {page_num}; the closest text there is '
            f'"{passage}". Keep it or remove it.',
            path,
        )

    def keep_unverified(self, value: str, page_num: int, path: str) -> bool:
        """Keep a value most of whose words are close together on the page, for the
        learner to keep or remove against that passage; a deleted value cannot be
        confirmed back (#556). A value not on the page at all is still dropped."""
        share, passage = closest_passage(value, self.spread_index(page_num))
        if share < REVIEW_SHARE:
            return False
        self.warn_unverified(page_num, path, passage)
        return True

    def cited_page_num(self, row: dict, path: str) -> int | None:
        page = row.get("source_page")
        if page is None or page < 1 or page > len(self.pages) or not self.pages[page - 1].strip():
            self.warn(
                "missing_source",
                "Source page could not be verified; please re-enter this field.",
                path,
            )
            return None
        return page

    def page_text(self, page_num: int) -> str:
        return self.pages[page_num - 1]

    def page_index(self, page_num: int) -> PageIndex:
        return self.page_indexes[page_num - 1]

    def nearby_pages(self, page_num: int) -> list[int]:
        # A row a PDF page break cuts in two keeps one page for the whole row: "2.1 …" of
        # week 4 sits on page 4, its chapter heading on page 3; "Thi cuối kỳ | 50" on page 2,
        # "(Final Examination)" on page 3 (HUST MI2010, #556).
        return [n for n in (page_num, page_num - 1, page_num + 1) if 1 <= n <= len(self.pages)]

    def nearby_indexes(self, page_num: int) -> list[PageIndex]:
        return [self.page_index(n) for n in self.nearby_pages(page_num)]

    def spread_text(self, page_num: int) -> str:
        return "\n".join(self.page_text(n) for n in sorted(self.nearby_pages(page_num)))

    def spread_index(self, page_num: int) -> PageIndex:
        """The cited page read on into its neighbours, for a value a page break cuts."""
        if page_num not in self.spread_indexes:
            self.spread_indexes[page_num] = PageIndex.from_text(self.spread_text(page_num))
        return self.spread_indexes[page_num]


_LANGUAGE_ALIASES = {
    "vi": "vi",
    "vietnamese": "vi",
    "tiếng việt": "vi",
    "tieng viet": "vi",
    "en": "en",
    "english": "en",
    "tiếng anh": "en",
    "tieng anh": "en",
}


_LANGUAGE_LABEL_RE = re.compile(
    r"(?:language(?:\s+of\s+instruction)?|ngôn\s*ngữ(?:\s+(?:giảng\s*dạy|đào\s*tạo))?)\s*[:\-–—]\s*"
    r"(vi|en|vietnamese|english|tiếng\s*việt|tiếng\s*anh)\b",
    re.IGNORECASE,
)


def _language_printed_on_page(raw_lang: str, page_text: str) -> bool:
    if not raw_lang or not page_text.strip():
        return False
    if len(raw_lang) > 2:
        return bool(re.search(rf"(?<!\w){re.escape(raw_lang)}(?!\w)", page_text, re.IGNORECASE))
    target = _LANGUAGE_ALIASES.get(raw_lang.casefold())
    return any(
        _LANGUAGE_ALIASES.get(" ".join(m.group(1).split()).casefold()) == target
        for m in _LANGUAGE_LABEL_RE.finditer(page_text)
    )


def _ground_course_fields(ctx: _ValidationContext, course: dict) -> None:
    # Course metadata has a separate page for every field (it can span several pages).
    for field_name, row in list(course.items()):
        path = f"course.{field_name}"
        if field_name == "language":
            # Inferred metadata: never block on it; verify printed value or fall back to detected language.
            raw_lang = str(row["value"]).strip()
            page = row.get("source_page")
            printed = (
                page is not None
                and 1 <= page <= len(ctx.pages)
                and _language_printed_on_page(raw_lang, ctx.page_text(page))
            )
            if not printed:
                detected = detect_language("\n".join(ctx.pages))
                normalized = _LANGUAGE_ALIASES.get(raw_lang.casefold())
                if normalized is not None and normalized == detected:
                    row["value"] = normalized
                elif detected in {"vi", "en"}:
                    row["value"] = detected
                else:
                    del course[field_name]
            continue
        page_num = ctx.cited_page_num(row, path)
        if page_num is None:
            del course[field_name]
            continue
        raw = row["value"]
        # The schema reads credits as a float: 4.0 must match the "4" on the page.
        value = f"{raw:g}" if isinstance(raw, float) else str(raw)
        if field_name in {"term_start", "term_end"}:
            target = parse_date(value)
            page = ctx.page_text(page_num)
            valid = target is not None and target in [
                parse_date(match.group()) for match in _DATE.finditer(page)
            ]
            if valid:
                row["value"] = target.isoformat()
        else:
            valid = written(value, ctx.page_index(page_num))
        if not valid:
            ctx.warn("ungrounded_field", "Field was not found on the source page.", path)
            del course[field_name]


def _outcome_code_on_page(compact: str, page: str) -> bool:
    """True when a compact alphanumeric outcome code (e.g. G1, G1.1, CO1, SO1) is printed on page."""
    match = re.fullmatch(r"([A-Za-z]{1,6})(\d+(?:\.\d+)*)", compact)
    if not match:
        return False
    prefix, number = match.groups()
    pattern = rf"(?<!\w){re.escape(prefix)}\s*{re.escape(number)}(?!\w|\.\d)"
    return bool(re.search(pattern, page, re.IGNORECASE))


def _code_on_page(code: str, index: PageIndex) -> bool:
    """A code as the page writes it: "CLO 1", or "8.1", "1.3.1", "CĐR1.1" (#556)."""
    key = _key(code)
    return (
        bool(key)
        and re.search(rf"(?<![\w.]){re.escape(key)}(?![\w]|\.\d)", index.folded) is not None
    )


def _ground_outcome(ctx: _ValidationContext, row: dict, page_num: int, path: str) -> bool:
    code = (row.get("code") or "").strip()
    if code:
        page = ctx.page_text(page_num)
        compact = re.sub(r"\s+", "", code)
        codes = {a.value for a in find_anchors([page]) if a.kind == "clo"}
        if (
            compact.upper() not in codes
            and not _outcome_code_on_page(compact, page)
            and not _code_on_page(code, ctx.spread_index(page_num))
        ):
            ctx.warn("ungrounded_field", "CLO code was not found on the source page.", path)
            return False
        row["code"] = code
    else:
        row["code"] = ""
    if row["bloom_level"] not in _BLOOM:
        row["bloom_level"] = "understand"
    return True


def _ground_week(ctx: _ValidationContext, row: dict, page_num: int, path: str) -> bool:
    page = ctx.page_text(page_num)
    numbers = {int(m.group(1)) for m in _WEEK.finditer(page)} | ctx.schedule_table_weeks.get(
        page_num, set()
    )
    if not row["estimated"] and row["week"] not in numbers:
        if ctx.numbered_weeks:  # the document numbers its weeks: this one is invented
            ctx.warn("ungrounded_field", "Week number was not found on the source page.", path)
            return False
        # No week number anywhere, only "Lecture 1..19" (MIT 6.7220): the model
        # grouped lectures into weeks. Keep them as estimates, not lose them all.
        ctx.warn(
            "ungrounded_field",
            "Week number was not found on the source page; it is kept as an estimate.",
            path,
        )
        row["estimated"] = True

    around = ctx.nearby_indexes(page_num)
    for field_name in ("topics", "readings"):
        grounded: list[str] = []
        lost = False
        for value in row[field_name]:
            if any(_contains(value, idx) for idx in around):
                grounded.append(value)
                continue
            # Pieces first: a topic the model joined with its chapter is two topics.
            raw_pieces = grounded_pieces(value, around)
            if not raw_pieces:
                if written(value, ctx.spread_index(page_num)) or ctx.keep_unverified(
                    value, page_num, f"{path}.{field_name}.{len(grounded)}"
                ):
                    grounded.append(value)
                else:
                    lost = True
                continue
            for piece in raw_pieces:
                if piece not in grounded:
                    grounded.append(piece)
        if lost:
            ctx.warn(
                "ungrounded_field",
                "Topic or reading was not found on the source page.",
                f"{path}.{field_name}",
            )
        row[field_name] = grounded

    if row["estimated"]:
        ctx.warn("estimated_week", "Week number was estimated; please verify.", path, False)
    return True


def _ground_assessment(ctx: _ValidationContext, row: dict, page_num: int, path: str) -> bool:
    # Read on into the neighbours like in_table and due: "2%/bài x" | page break | "5 bài".
    page = ctx.spread_text(page_num)
    # A grading table puts "%" in its header: "Thi giữa kỳ | 30 | …" (#291);
    # only a number in its weight column grounds a weight, never another table's.
    name = _key(row.get("title", ""))
    in_table = [
        weight
        for near in ctx.nearby_pages(page_num)
        for title_key, weight in ctx.graded_by_page.get(near, ())
        # The model joins a bilingual row's two lines: "Thi giữa kỳ
        # (Midterm Examination)" for the row "Thi giữa kỳ | 30".
        if name == title_key or name.startswith(title_key + " (")
    ]
    if "weight" in row and not any(
        math.isclose(row["weight"], value)
        for value in [
            *(_number(m.group(1)) for m in _PERCENT.finditer(page)),
            *(_number(m.group(1)) * int(m.group(2)) for m in _PERCENT_EACH.finditer(page)),
            *in_table,
        ]
    ):
        row.pop("weight")
        ctx.warn("ungrounded_field", "Weight was not found on the source page.", f"{path}.weight")
    if row.get("kind") not in _KINDS:
        row["kind"] = "other"
    if row.get("due"):
        week, day = _WEEK.fullmatch(row["due"]), parse_date(row["due"])
        anchors = find_anchors([ctx.page_text(n) for n in ctx.nearby_pages(page_num)])
        valid = (
            week and int(week.group(1)) in {a.value for a in anchors if a.kind == "week"}
        ) or (
            day and day.isoformat() in {a.value for a in anchors if a.kind == "date"}
        )
        if not valid:
            row.pop("due")
            ctx.warn(
                "ungrounded_field",
                "Due date or week was not found on the source page.",
                f"{path}.due",
            )
    return True


def _ground_textbook(ctx: _ValidationContext, row: dict, page_num: int, path: str) -> bool:
    if row.get("authors") and not written(row["authors"], ctx.page_index(page_num)):
        row.pop("authors")
        ctx.warn(
            "ungrounded_field",
            "Authors were not found on the source page.",
            f"{path}.authors",
        )
    return True


_SECTION_GROUNDERS = {
    "outcomes": _ground_outcome,
    "weeks": _ground_week,
    "assessments": _ground_assessment,
    "textbooks": _ground_textbook,
}


def _ground_sections(ctx: _ValidationContext, parsed: dict) -> None:
    for section in _SECTIONS:
        ground_row = _SECTION_GROUNDERS[section]
        kept = []
        for index, row in enumerate(parsed[section]):
            raw_path = f"{section}.{index}"
            page_num = ctx.cited_page_num(row, raw_path)
            if page_num is None:
                continue
            kept_path = f"{section}.{len(kept)}"
            primary = row.get("text") if section == "outcomes" else row.get("title")
            pending_passage: str | None = None
            if primary is not None and not written(primary, ctx.spread_index(page_num)):
                share, passage = closest_passage(primary, ctx.spread_index(page_num))
                if share < REVIEW_SHARE:
                    ctx.warn("ungrounded_field", "Content was not found on the source page.", raw_path)
                    continue
                pending_passage = passage
            before = len(ctx.warnings)
            if ground_row(ctx, row, page_num, kept_path):
                if pending_passage is not None:
                    ctx.warn_unverified(page_num, kept_path, pending_passage)
                kept.append(row)
            else:
                for wi in range(before, len(ctx.warnings)):
                    w = ctx.warnings[wi]
                    if w.path == kept_path:
                        ctx.warnings[wi] = Warning(w.code, w.message, w.blocking, raw_path)
                    elif w.path.startswith(f"{kept_path}."):
                        ctx.warnings[wi] = Warning(
                            w.code,
                            w.message,
                            w.blocking,
                            f"{raw_path}{w.path.removeprefix(kept_path)}",
                        )
        parsed[section] = kept


def _validate_assessments_summary(ctx: _ValidationContext, assessments: list[dict]) -> None:
    if not assessments:
        ctx.warn(
            "missing_assessments",
            "No assessments extracted; please check the syllabus.",
            "assessments",
            False,
        )
        return
    if not any(a.get("weight") is not None for a in assessments):
        ctx.warn(
            "missing_weights",
            "No assessment weights are specified; add them if the course uses weighted grading.",
            "assessments",
            False,
        )
        return
    total = sum(a.get("weight", 0) for a in assessments)
    if any(a.get("weight") is None for a in assessments) or abs(total - 100) > 1 + 1e-9:
        ctx.warn("weights_sum", f"Total weight is {total:g}%; must be 100% ± 1.", "assessments")


def _deduplicate_chapter_headings(weeks: list[dict], warnings: list[Warning] | None = None) -> None:
    """Keep a repeated chapter heading in its chapter's first week only.

    Otherwise the roadmap turns "Chương 1. …" into a repeated study concept on every week.
    """
    headings: set[str] = set()
    remaps: dict[int, dict[int, int]] = {}
    for week_idx, week in enumerate(weeks):
        topics = week["topics"]
        drop: set[int] = set()
        for topic_idx, topic in enumerate(topics):
            if is_chapter_heading(topic):
                key = _key(topic)
                if key in headings and len(topics) - len(drop) > 1:
                    drop.add(topic_idx)
                headings.add(key)
        if drop:
            mapping: dict[int, int] = {}
            kept: list[str] = []
            for topic_idx, topic in enumerate(topics):
                if topic_idx not in drop:
                    mapping[topic_idx] = len(kept)
                    kept.append(topic)
            week["topics"] = kept
            remaps[week_idx] = mapping
    if warnings and remaps:
        updated: list[Warning] = []
        for w in warnings:
            match = _TOPIC_WARNING_PATH.fullmatch(w.path)
            if match:
                wi, ti = int(match.group(1)), int(match.group(2))
                if wi in remaps:
                    if ti not in remaps[wi]:
                        continue
                    w = Warning(w.code, w.message, w.blocking, f"weeks.{wi}.topics.{remaps[wi][ti]}")
            updated.append(w)
        warnings[:] = updated


def _validate_weeks_structure(ctx: _ValidationContext, weeks: list[dict]) -> None:
    numbers = [w["week"] for w in weeks]
    if numbers != sorted(set(numbers)):
        ctx.warn("week_order", "Weeks must increase without duplicates.", "weeks")
    if numbers and set(range(1, max(numbers) + 1)) - set(numbers):
        ctx.warn("missing_weeks", "There are missing weeks in the schedule.", "weeks", False)

    available_scopes = {k: list(v) for k, v in _chapter_lesson_scopes(ctx.pages).items()}
    last_scope: dict[tuple[int, str], str] = {}
    seen_topics: dict[str | tuple[str, str, str], int] = {}
    for index, week in enumerate(weeks):
        if not week["topics"]:
            ctx.warn("empty_week", "Week has no topics yet.", f"weeks.{index}", False)
        for topic in week["topics"]:
            key = _key(topic)
            lookup = (week["source_page"], key)
            if available_scopes.get(lookup):
                chapter = available_scopes[lookup].pop(0)
                last_scope[lookup] = chapter
                dedup_key: str | tuple[str, str, str] = ("ch", chapter, key)
            elif lookup in last_scope:
                dedup_key = ("ch", last_scope[lookup], key)
            else:
                dedup_key = key
            if (
                dedup_key in seen_topics
                and seen_topics[dedup_key] != week["week"]
                and not repeats_by_design(topic)  # "Review" in weeks 5 and 10 (CS201)
            ):
                ctx.warn("duplicate_topic", "A topic appears in multiple weeks.", f"weeks.{index}")
            seen_topics[dedup_key] = week["week"]


def _validate_term_and_due_dates(
    ctx: _ValidationContext,
    course: dict,
    weeks: list[dict],
    assessments: list[dict],
) -> None:
    start = parse_date(str(course.get("term_start", {}).get("value", "")))
    end = parse_date(str(course.get("term_end", {}).get("value", "")))
    if start and end and start > end:
        ctx.warn("term_order", "Term start date is after term end date.", "course")

    term_weeks = math.ceil(((end - start).days + 1) / 7) if start and end and start <= end else None
    for index, week in enumerate(weeks):
        if term_weeks and not week["estimated"] and week["week"] > term_weeks:
            ctx.warn(
                "week_outside_term",
                f"Week {week['week']} is after the term ends (week {term_weeks}).",
                f"weeks.{index}",
                False,
            )
        if week["estimated"] and (not term_weeks or week["week"] > term_weeks):
            # #328: non-blocking warning so learners can review & confirm estimated schedules.
            ctx.warn(
                "unverified_estimate",
                "Term dates are incomplete to verify estimated weeks.",
                f"weeks.{index}",
                False,
            )

    max_calendar_week = calendar_week_bound(weeks)
    for index, assessment in enumerate(assessments):
        due = assessment.get("due", "")
        path = f"assessments.{index}.due"
        if not due:
            ctx.warn("missing_due", "Assessment needs a due week or date.", path)
        elif day := parse_date(due):
            if (start and day < start) or (end and day > end):
                ctx.warn("date_outside_term", "Assessment date is outside the term.", path)
            if not start or not end:
                ctx.warn(
                    "unknown_term",
                    "Term dates are incomplete to validate the due date.",
                    path,
                    False,
                )
        elif match := _WEEK.fullmatch(due):
            week_num = int(match.group(1))
            if (
                week_num < 1
                or week_num > MAX_WEEK
                or (max_calendar_week is not None and week_num > max_calendar_week)
            ):
                ctx.warn(
                    "due_outside_weeks",
                    "Assessment week is outside the course schedule.",
                    path,
                )
    ctx.warnings.extend(_assessment_order(assessments, start))


def _validate(data: dict, pages: list[str]) -> tuple[dict, list[Warning]]:
    try:
        parsed = ParsedSyllabus.model_validate(data).model_dump(exclude_none=True)
    except ValidationError:
        # Provider output can contain document text or secrets; never echo it.
        raise InvalidSyllabusResponse("Syllabus JSON does not match the schema") from None

    ctx = _ValidationContext.build(pages)
    _ground_course_fields(ctx, parsed["course"])
    _ground_sections(ctx, parsed)
    _validate_assessments_summary(ctx, parsed["assessments"])
    _deduplicate_chapter_headings(parsed["weeks"], ctx.warnings)
    _validate_weeks_structure(ctx, parsed["weeks"])
    _validate_term_and_due_dates(ctx, parsed["course"], parsed["weeks"], parsed["assessments"])
    return parsed, ctx.warnings


DuePosition = tuple[Literal["week"], int] | tuple[Literal["date"], date]


def _due_position(due: str) -> DuePosition | None:
    """A due value as ("week", n) or ("date", day)."""
    if match := _WEEK.fullmatch(due or ""):
        return ("week", int(match.group(1)))
    if day := parse_date(due or ""):
        return ("date", day)
    return None


def _week_of(pos: DuePosition, term_start: date) -> int | None:
    if pos[0] == "week":
        return pos[1]
    delta = (pos[1] - term_start).days
    return (delta // 7) + 1 if delta >= 0 else None


def _due_is_before(
    earlier: DuePosition, later: DuePosition, term_start: date | None
) -> bool:
    """True when ``earlier`` falls strictly before ``later`` (using ``term_start`` for mixed kinds)."""
    if earlier[0] == "week" and later[0] == "week":
        return earlier[1] < later[1]
    if earlier[0] == "date" and later[0] == "date":
        return earlier[1] < later[1]
    if term_start is None:
        return False
    earlier_week, later_week = _week_of(earlier, term_start), _week_of(later, term_start)
    return earlier_week is not None and later_week is not None and earlier_week < later_week


def _assessment_order(assessments: list[dict], term_start: date | None = None) -> list[Warning]:
    """A final exam due before a midterm is usually a typo in one of the two due values."""
    midterms = [
        pos
        for a in assessments
        if a.get("kind") == "midterm" and (pos := _due_position(a.get("due", ""))) is not None
    ]
    warnings: list[Warning] = []
    for index, row in enumerate(assessments):
        final = _due_position(row.get("due", "")) if row.get("kind") == "final" else None
        if final and any(_due_is_before(final, m, term_start) for m in midterms):
            warnings.append(
                Warning(
                    "assessment_order",
                    "The final is due before the midterm; check both due values.",
                    False,
                    f"assessments.{index}.due",
                )
            )
    return warnings


def _program_warnings(
    program_courses: list[dict],
    *,
    input_type: str | None = None,
) -> list[Warning]:
    """Confirming stores one course's syllabus; a curriculum's courses and links would be
    dropped silently, so a draft that has them cannot be confirmed until #329 saves them."""
    if not program_courses and input_type != "program_curriculum":
        return []
    return [
        Warning(
            "program_not_saved",
            "This document looks like a multi-course curriculum rather than a single-course "
            "syllabus; import it as Whole curriculum or confirm each course's own syllabus instead.",
            True,
            "program_courses",
        )
    ]


def validate_syllabus(data: dict, pages: list[str]) -> SyllabusPreview:
    """Revalidate an edited draft against its original pages before confirmation."""
    _check_pages(pages)
    syllabus_data = {
        k: v
        for k, v in data.items()
        if k not in {"input_type", "program_courses", "program_edges"}
    }
    parsed, warnings = _validate(syllabus_data, pages)
    program_courses = [c for c in data.get("program_courses") or [] if isinstance(c, dict)]
    if not any(parsed[name] for name in ("weeks", "assessments", "outcomes")) and not program_courses:
        raise NotASyllabus(
            "No weeks, assessments, or CLOs found; attach this document to a stage instead."
        )
    raw_input_type = data.get("input_type")
    input_type = raw_input_type if raw_input_type in _VALID_INPUT_TYPES else "outcomes_or_topics"
    return SyllabusPreview(
        parsed,
        warnings + _program_warnings(program_courses, input_type=raw_input_type),
        len(pages),
        "edited",
        input_type=input_type,
        program_courses=program_courses,
        program_edges=[e for e in data.get("program_edges") or [] if isinstance(e, dict)],
    )


def _code_key(code: object) -> str:
    return re.sub(r"[\s\-–—_.]", "", str(code or "")).casefold()


def course_code_warning(parsed: dict, course_code: str | None) -> Warning | None:
    """A warning when the syllabus names another course than the one it is saved to.

    Saving copies the syllabus's code onto the course, so a CS102 syllabus saved to a
    CS201 course silently renames it and mixes two subjects' pages (Q&A, roadmap).
    """
    found = (parsed.get("course") or {}).get("code")
    found = found.get("value") if isinstance(found, dict) else found
    found_key, course_key = _code_key(found), _code_key(course_code)
    if not found_key or not course_key or found_key == course_key:
        return None
    found_label = str(found).strip()
    course_label = str(course_code).strip()
    return Warning(
        "course_code_mismatch",
        f"This syllabus is for {found_label}, but this course is "
        f"{course_label}. Saving it changes the course code to "
        f"{found_label}; add it to its own course if it is another subject.",
        False,
        "course.code",
    )
