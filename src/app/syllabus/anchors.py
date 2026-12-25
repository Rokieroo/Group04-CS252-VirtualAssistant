"""Deterministic syllabus anchors: dates, "Tuần N"/"Week N", percentages, CLO codes (spec 9.2).

They are found before any LLM call: the prompt gets them as hints, and a document with no
week, percentage, CLO code or course-plan section at all is refused as ``not_a_syllabus``
for free.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from app.syllabus.classifier import (
    CURRICULUM_HEADING,
    GDPT_HEADING,
    extract_program_courses,
)
from app.syllabus.headings import ASSESSMENT_HINT, LEADING_BULLET, UNIT_LINE

# Day first, as Vietnamese syllabi write it (07/09/2026, 7-9-2026, 07.09.2026), or ISO.
_DMY = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_WEEK = re.compile(r"\b(?:week|tuần)\s*(\d{1,2})\b", re.IGNORECASE)
_PERCENT = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s*%")
_CLO = re.compile(r"\b(?:(?i:CLO|CK)|CO|LO)\s*\d+(?:\.\d+)*\b|\bG\d+(?:\.\d+)+\b")
_TEXTBOOKS = re.compile(r"textbooks?|references|giáo trình|tài liệu tham khảo", re.IGNORECASE)
# Section names only a course plan uses. Real syllabi organised by chapter, topic or lecture
# carry no week number, weight or CLO code, yet name these sections (#258).
SYLLABUS_HEADING = re.compile(
    r"\bsyllabus\b|đề\s+cương|de\s+cuong|course\s+(?:content|outline|goals|objectives|description)"
    r"|learning\s+outcomes|chuẩn\s+đầu\s+ra|nội\s+dung\s+(?:môn\s+học|học\s+phần)"
    r"|mục\s+tiêu\s+(?:môn\s+học|học\s+phần)|kế\s+hoạch\s+(?:giảng\s+dạy|dạy\s+học|giáo\s+dục)"
    r"|hướng\s+dẫn\s+dạy\s+học|prior[-\s]?course\s*:",
    re.IGNORECASE,
)
# What the document calls itself, unlike a section any lecture deck may also have.
_SYLLABUS_TITLE = re.compile(
    r"\bsyllabus\b|đề\s+cương|de\s+cuong|course\s+outline", re.IGNORECASE
)
_OBJECTIVES_HEADING = re.compile(
    r"^\W*(?:\d+[.)]\s*)?(?:learning\s+(?:objectives|goals)|mục\s+tiêu)\b",
    re.IGNORECASE | re.MULTILINE,
)
_WEEK_HEADING = re.compile(r"^\s*(?:week|tuần)\s*(\d{1,2})\b", re.IGNORECASE | re.MULTILINE)
# "Midterm exam: 30 points", "Giữa kỳ | 3 điểm", "Lab 1: 2 điểm".
_POINT_ROW = re.compile(
    rf"^\s*{LEADING_BULLET}([^:|(]{{2,60}}?)\s*[:|(\-–]?\s*(?<![\d.,])(\d{{1,3}}(?:[.,]\d+)?)"
    r"\s*(?:points?|pts|điểm)\b",
    re.IGNORECASE,
)
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
# A schedule row starts with its class date: "Mon Sep 7: ...", "7 Sep ...", "07/09/2026 | ...".
_DATED_ROW = re.compile(
    rf"^\s*{LEADING_BULLET}(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?"
    rf"(?:{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?|(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH}"
    r"|(\d{1,2})/(\d{1,2})(?:/\d{4})?|\d{4}-(\d{2})-(\d{2}))"
    r"(?:,?\s+\d{4})?(?:\s*[:|\-–]\s*|\s+)([^\W\d_].+)$",
    re.IGNORECASE,
)
MIN_DATED_ROWS = 3


def distinct_units(pages: Sequence[str]) -> int:
    """How many different units ("Chapter 2", "Bài 3") the pages head; a slide title
    repeated on every page of one lecture is one unit, not several."""
    return len({(" ".join(unit[1].casefold().split()), unit[2].casefold())
                for page in pages for line in page.splitlines()
                if (unit := UNIT_LINE.match(line))})


def title_area(pages: Sequence[str]) -> list[str]:
    return [line for line in pages[0].splitlines() if line.strip()][:15] if pages else []


def titled_syllabus(pages: Sequence[str]) -> bool:
    """Whether the first page's title area calls the document a syllabus."""
    return any(_SYLLABUS_TITLE.search(line) for line in title_area(pages))


def point_rows(pages: Sequence[str]) -> list[tuple[int, str, float]]:
    """(page, title, points) of each assessment graded in points instead of percent.

    [] when only numbers tell the titles apart: "Bài tập 1 (3 điểm)", "Bài tập 2 (7 điểm)"
    are the questions of one problem sheet, not a grading scheme.
    """
    rows = [(number, row[1].strip(), float(row[2].replace(",", ".")))
            for number, page in enumerate(pages, start=1) for line in page.splitlines()
            if (row := _POINT_ROW.match(line)) and ASSESSMENT_HINT.search(row[1])]
    kinds = {re.sub(r"[\d\s]+", " ", title).strip().casefold() for _, title, _ in rows}
    return rows if len(kinds) >= 2 else []


def point_scale(rows: Sequence[tuple[int, str, float]]) -> int | None:
    """What turns the points of a whole grading scheme (they add up to 10 or 100) into percent."""
    total = round(sum(points for _, _, points in rows), 6)
    return {10: 10, 100: 1}.get(total)


def dated_rows(pages: Sequence[str]) -> list[tuple[date, str, int]]:
    """(day, topic, page) of a schedule whose rows start with a date; [] for fewer than three.

    Rows often leave the year out, so the days only tell how far apart the rows are.
    """
    found = [(number, row) for number, page in enumerate(pages, start=1)
             for line in page.splitlines() if (row := _DATED_ROW.match(line))]
    # 9/14 can only be month first, and one document writes all its dates the same way.
    month_first = any(int(row[6] or 0) > 12 for _, row in found)
    rows: list[tuple[date, str, int]] = []
    for number, row in found:
        name = row[1] or row[4]
        if name:
            month, day = _MONTHS.index(name[:3].lower()) + 1, int(row[2] or row[3])
        elif row[5]:
            first, second = int(row[5]), int(row[6])
            month, day = (first, second) if month_first else (second, first)
        else:
            month, day = int(row[7]), int(row[8])
        try:
            when = date(2000, month, day)
        except ValueError:
            continue
        if rows and rows[-1][0] - when > timedelta(days=180):  # December, then January
            when = date(2001, month, min(day, 28))
        rows.append((when, row[9].strip(), number))
    return rows if len({when for when, _, _ in rows}) >= MIN_DATED_ROWS else []


def has_objectives(pages: Sequence[str]) -> bool:
    return any(_OBJECTIVES_HEADING.search(page) or SYLLABUS_HEADING.search(page)
               for page in pages)


def is_one_lecture(pages: Sequence[str]) -> bool:
    """Whether the pages head exactly one unit or week, as one lecture's slides do."""
    weeks = {int(number) for page in pages for number in _WEEK_HEADING.findall(page)}
    return distinct_units(pages) == 1 or len(weeks) == 1


def outlines_a_course(pages: Sequence[str]) -> bool:
    """A course plan that writes no week, percentage or code: grading in points, a schedule
    by date, or learning objectives that are not one lecture's own (#691)."""
    return (bool(point_rows(pages)) or bool(dated_rows(pages))
            or (has_objectives(pages) and not is_one_lecture(pages)))


@dataclass(frozen=True)
class PageAnchors:
    """What one page (numbered from 1) holds, in reading order without repeats."""

    page: int
    dates: tuple[date, ...] = ()
    weeks: tuple[int, ...] = ()
    percents: tuple[float, ...] = ()
    clos: tuple[str, ...] = ()

    def describe(self) -> str:
        """One prompt line, e.g. ``[Page 3] weeks 1, 2 | 30%, 70% | CLO1 | 2026-09-07``."""
        parts = [
            "weeks " + ", ".join(map(str, self.weeks)) if self.weeks else "",
            ", ".join(f"{p:g}%" for p in self.percents),
            ", ".join(self.clos),
            ", ".join(d.isoformat() for d in self.dates),
        ]
        return f"[Page {self.page}] " + " | ".join(part for part in parts if part)


def find_anchors(pages: list[str]) -> list[PageAnchors]:
    """Anchors of every page that has any; pages without one are left out."""
    found = []
    for number, page in enumerate(pages, start=1):
        anchors = PageAnchors(
            page=number,
            dates=_unique(_dates(page)),
            weeks=_unique(int(m) for m in _WEEK.findall(page) if int(m) >= 1),
            percents=_unique(float(m.replace(",", ".")) for m in _PERCENT.findall(page)),
            clos=_unique(re.sub(r"\s+", "", m.group()).upper() for m in _CLO.finditer(page)),
        )
        if anchors.dates or anchors.weeks or anchors.percents or anchors.clos:
            found.append(anchors)
    return found


def looks_like_syllabus(anchors: list[PageAnchors], pages: Sequence[str] = ()) -> bool:
    """A syllabus names weeks, assessment weights, CLOs, multiple course units, a curriculum
    framework, a course-plan section such as "Course content", or outline a course another
    way (``outlines_a_course``); a date alone (a slide's title page) or a single "Lecture 3:"
    slide does not count (issue #59, #258, #328).

    This only turns away what is plainly not a course plan before paying for a model call.
    The model still classifies the document, so slides that pass end as not a syllabus.
    """
    if any(a.weeks or a.percents or a.clos for a in anchors):
        return True
    if any(
        SYLLABUS_HEADING.search(page)
        or CURRICULUM_HEADING.search(page)
        or GDPT_HEADING.search(page)
        for page in pages
    ):
        return True
    if pages:
        page_list = list(pages)
        if distinct_units(page_list) >= 2:
            return True
        if len(extract_program_courses(page_list)[0]) >= 3:
            return True
        return outlines_a_course(page_list)
    return False


def textbook_lines(text: str) -> list[str]:
    """The lines of the textbook/reference section, which ends at the first blank line.

    A heading may carry its first entry ("Textbooks: Introduction to Algorithms").
    """
    lines = text.splitlines()
    for start, line in enumerate(lines):
        heading, _, first = line.partition(":")
        if not _TEXTBOOKS.fullmatch(heading.strip()):
            continue
        section = [first.strip()] if first.strip() else []
        for entry in lines[start + 1:]:
            if not entry.strip():
                if section:
                    break
                continue
            section.append(entry.strip())
        return section
    return []


def parse_date(value: object) -> date | None:
    """A date from ISO ``2026-09-07`` or day-first ``07/09/2026``; None when there is none."""
    found = _dates(str(value or ""))
    return found[0] if found else None


def _dates(page: str) -> list[date]:
    matches = [(m.start(), (m[1], m[2], m[3])) for m in _ISO.finditer(page)]
    matches += [(m.start(), (m[3], m[2], m[1])) for m in _DMY.finditer(page)]
    dates = []
    for _, (year, month, day) in sorted(matches):
        try:
            dates.append(date(int(year), int(month), int(day)))
        except ValueError:  # 31/02/2026 or a version number such as 1.2.2026
            continue
    return dates


def _unique(values) -> tuple:
    return tuple(dict.fromkeys(values))
