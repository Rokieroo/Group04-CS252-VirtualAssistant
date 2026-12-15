"""Grounding and structural validation for extracted syllabus previews."""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Literal

from pydantic import ValidationError

from app.syllabus.extract import NotASyllabus
from app.syllabus.line_extract import (
    _chapter_lesson_scopes,
    _grading_rows,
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
    _contains,
    _key,
    find_anchors,
    grounded_pieces,
    parse_date,
)
from app.syllabus.rows import is_chapter_heading, is_exam_title, repeats_by_design
from app.syllabus.schema import MAX_WEEK, ParsedSyllabus

_BLOOM = {"remember", "understand", "apply", "analyze", "evaluate", "create"}
_KINDS = {"quiz", "midterm", "final", "project", "homework", "other"}


def _validate(data: dict, pages: list[str]) -> tuple[dict, list[Warning]]:
    try:
        parsed = ParsedSyllabus.model_validate(data).model_dump(exclude_none=True)
    except ValidationError:
        # Provider output can contain document text or secrets; never echo it.
        raise InvalidSyllabusResponse("Syllabus JSON does not match the schema") from None
    warnings: list[Warning] = []
    graded = _grading_rows(pages)
    schedule_table_weeks = {
        (row["source_page"], row["week"]) for row in _schedule_table_weeks(pages)
    }
    numbered_weeks = bool(schedule_table_weeks) or any(_WEEK.search(p) for p in pages)

    def warn(code: str, message: str, path: str, blocking: bool = True) -> None:
        warnings.append(Warning(code, message, blocking, path))

    def cited(row: dict, path: str) -> str | None:
        page = row.get("source_page")
        if page is None or page > len(pages) or not pages[page - 1].strip():
            warn(
                "missing_source",
                "Source page could not be verified; please re-enter this field.",
                path,
            )
            return None
        return pages[page - 1]

    # Course metadata has a separate page for every field (it can span several pages).
    for field, row in list(parsed["course"].items()):
        path = f"course.{field}"
        page = cited(row, path)
        raw = row["value"]
        # The schema reads credits as a float: 4.0 must match the "4" on the page.
        value = f"{raw:g}" if isinstance(raw, float) else str(raw)
        valid = page is not None and _contains(value, page)
        if field in {"term_start", "term_end"} and page is not None:
            target = parse_date(value)
            valid = target is not None and target in [
                parse_date(match.group()) for match in _DATE.finditer(page)
            ]
            if valid:
                row["value"] = target.isoformat()
        if not valid:
            if page is not None:
                warn("ungrounded_field", "Field was not found on the source page.", path)
            del parsed["course"][field]

    for section in ("outcomes", "weeks", "assessments", "textbooks"):
        kept = []
        for index, row in enumerate(parsed[section]):
            path = f"{section}.{index}"
            page = cited(row, path)
            if page is None:
                continue
            primary = row.get("text") if section == "outcomes" else row.get("title")
            if primary is not None and not _contains(primary, page):
                warn("ungrounded_field", "Content was not found on the source page.", path)
                continue
            if section == "outcomes":
                code = (row.get("code") or "").strip()
                if code:
                    codes = {a.value for a in find_anchors([page]) if a.kind == "clo"}
                    if re.sub(r"\s+", "", code).upper() not in codes:
                        warn("ungrounded_field", "CLO code was not found on the source page.", path)
                        continue
                    row["code"] = code
                else:
                    row["code"] = ""
                if row["bloom_level"] not in _BLOOM:
                    row["bloom_level"] = "understand"
            elif section == "weeks":
                numbers = {int(m.group(1)) for m in _WEEK.finditer(page)} | {
                    wk for sp, wk in schedule_table_weeks if sp == row["source_page"]
                }
                if not row["estimated"] and row["week"] not in numbers:
                    if numbered_weeks:  # the document numbers its weeks: this one is invented
                        warn("ungrounded_field", "Week number was not found on the source page.", path)
                        continue
                    # No week number anywhere, only "Lecture 1..19" (MIT 6.7220): the model
                    # grouped lectures into weeks. Keep them as estimates, not lose them all.
                    warn(
                        "ungrounded_field",
                        "Week number was not found on the source page; it is kept as an estimate.",
                        path,
                    )
                    row["estimated"] = True
                # A week row a PDF page break cuts in two keeps one page for the whole
                # row: "2.1 …" of week 4 sits on page 4, its chapter heading on page 3.
                at = row["source_page"]
                around = [page, *(pages[n - 1] for n in (at - 1, at + 1) if 1 <= n <= len(pages))]
                for field in ("topics", "readings"):
                    grounded: list[str] = []
                    lost = False
                    for value in row[field]:
                        if any(_contains(value, p) for p in around):
                            grounded.append(value)
                            continue
                        pieces = [p for p in grounded_pieces(value, around) if p not in grounded]
                        grounded += pieces
                        lost = lost or not pieces
                    if lost:
                        warn(
                            "ungrounded_field",
                            "Topic or reading was not found on the source page.",
                            f"{path}.{field}",
                        )
                    row[field] = grounded
                if row["estimated"]:
                    warn("estimated_week", "Week number was estimated; please verify.", path, False)
            elif section == "assessments":
                # A grading table puts "%" in its header: "Thi giữa kỳ | 30 | …" (#291);
                # only a number in its weight column grounds a weight, never another table's.
                name = _key(row.get("title", ""))
                in_table = [
                    float(weight.replace(",", "."))
                    for at, title, weight, _ in graded
                    # The model joins a bilingual row's two lines: "Thi giữa kỳ
                    # (Midterm Examination)" for the row "Thi giữa kỳ | 30".
                    if at == row["source_page"]
                    and (name == _key(title) or name.startswith(_key(title) + " ("))
                ]
                if "weight" in row and not any(
                    math.isclose(row["weight"], value)
                    for value in [
                        *(float(m.group(1).replace(",", ".")) for m in _PERCENT.finditer(page)),
                        *in_table,
                    ]
                ):
                    row.pop("weight")
                    warn(
                        "ungrounded_field",
                        "Weight was not found on the source page.",
                        f"{path}.weight",
                    )
                if row.get("kind") not in _KINDS:
                    row["kind"] = "other"
                if row.get("due"):
                    week, day = _WEEK.fullmatch(row["due"]), parse_date(row["due"])
                    anchors = find_anchors([page])
                    valid = (
                        week and int(week.group(1)) in {a.value for a in anchors if a.kind == "week"}
                    ) or (
                        day and day.isoformat() in {a.value for a in anchors if a.kind == "date"}
                    )
                    if not valid:
                        row.pop("due")
                        warn(
                            "ungrounded_field",
                            "Due date or week was not found on the source page.",
                            f"{path}.due",
                        )
            elif row.get("authors") and not _contains(row["authors"], page):
                row.pop("authors")
                warn(
                    "ungrounded_field",
                    "Authors were not found on the source page.",
                    f"{path}.authors",
                )
            kept.append(row)
        parsed[section] = kept

    assessments = parsed["assessments"]
    if assessments:
        total = sum(a.get("weight", 0) for a in assessments)
        if any("weight" not in a for a in assessments) or abs(total - 100) > 1 + 1e-9:
            warn("weights_sum", f"Total weight is {total:g}%; must be 100% ± 1.", "assessments")
    else:
        warn(
            "missing_assessments",
            "No assessments extracted; please check the syllabus.",
            "assessments",
            False,
        )
    weeks = parsed["weeks"]
    # The model heads every week of a chapter with its heading; keep it in the chapter's
    # first week, or the roadmap holds "Chương 1. …" once per week as a concept to study.
    headings: set[str] = set()
    for week in weeks:
        for topic in list(week["topics"]):
            if is_chapter_heading(topic):
                if _key(topic) in headings and len(week["topics"]) > 1:
                    week["topics"].remove(topic)
                headings.add(_key(topic))
    numbers = [w["week"] for w in weeks]
    if numbers != sorted(set(numbers)):
        warn("week_order", "Weeks must increase without duplicates.", "weeks")
    if numbers and set(range(1, max(numbers) + 1)) - set(numbers):
        warn("missing_weeks", "There are missing weeks in the schedule.", "weeks", False)
    available_scopes = {k: list(v) for k, v in _chapter_lesson_scopes(pages).items()}
    last_scope: dict[tuple[int, str], str] = {}
    seen_topics: dict[str | tuple[str, str, str], int] = {}
    for index, week in enumerate(weeks):
        if not week["topics"]:
            warn("empty_week", "Week has no topics yet.", f"weeks.{index}", False)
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
                warn("duplicate_topic", "A topic appears in multiple weeks.", f"weeks.{index}")
            seen_topics[dedup_key] = week["week"]
    course = parsed["course"]
    start = parse_date(str(course.get("term_start", {}).get("value", "")))
    end = parse_date(str(course.get("term_end", {}).get("value", "")))
    if start and end and start > end:
        warn("term_order", "Term start date is after term end date.", "course")
    term_weeks = math.ceil(((end - start).days + 1) / 7) if start and end and start <= end else None
    for index, week in enumerate(weeks):
        if term_weeks and not week["estimated"] and week["week"] > term_weeks:
            warn(
                "week_outside_term",
                f"Week {week['week']} is after the term ends (week {term_weeks}).",
                f"weeks.{index}",
                False,
            )
        if week["estimated"] and (not term_weeks or week["week"] > term_weeks):
            # #328: non-blocking warning so learners can review & confirm estimated schedules.
            warn(
                "unverified_estimate",
                "Term dates are incomplete to verify estimated weeks.",
                f"weeks.{index}",
                False,
            )
    # A dated exam row among chapter weeks ("Thi giữa kỳ" in week 9, HUST MI2010) is not
    # a calendar schedule that a final in week 17 falls outside of.
    dated = [
        w["week"]
        for w in weeks
        if not w["estimated"] and not all(is_exam_title(t) for t in w["topics"])
    ]
    for index, assessment in enumerate(assessments):
        due = assessment.get("due", "")
        path = f"assessments.{index}.due"
        if not due:
            warn("missing_due", "Assessment needs a due week or date.", path)
        elif day := parse_date(due):
            if (start and day < start) or (end and day > end):
                warn("date_outside_term", "Assessment date is outside the term.", path)
            if not start or not end:
                warn(
                    "unknown_term",
                    "Term dates are incomplete to validate the due date.",
                    path,
                    False,
                )
        elif match := _WEEK.fullmatch(due):
            week = int(match.group(1))
            # Estimated weeks are chapters in study order, not the calendar: a final in
            # week 17 after four chapters is not outside the schedule (HUST MI1122).
            if week < 1 or week > MAX_WEEK or (dated and week > max(dated)):
                warn(
                    "due_outside_weeks",
                    "Assessment week is outside the course schedule.",
                    path,
                )
    warnings.extend(_assessment_order(assessments, start))
    return parsed, warnings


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


def _program_warnings(program_courses: list[dict]) -> list[Warning]:
    """Confirming stores one course's syllabus; a curriculum's courses and links would be
    dropped silently, so a draft that has them cannot be confirmed until #329 saves them."""
    if not program_courses:
        return []
    return [
        Warning(
            "program_not_saved",
            "Program courses and prerequisite links cannot be saved "
            "yet; confirm each course's own syllabus instead.",
            True,
            "program_courses",
        )
    ]


def validate_syllabus(data: dict, pages: list[str]) -> SyllabusPreview:
    """Revalidate an edited draft against its original pages before confirmation."""
    _check_pages(pages)
    parsed, warnings = _validate(data, pages)
    program_courses = [c for c in data.get("program_courses") or [] if isinstance(c, dict)]
    if not any(parsed[name] for name in ("weeks", "assessments", "outcomes")) and not program_courses:
        raise NotASyllabus(
            "No weeks, assessments, or CLOs found; attach this document to a stage instead."
        )
    return SyllabusPreview(
        parsed,
        warnings + _program_warnings(program_courses),
        len(pages),
        "edited",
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
