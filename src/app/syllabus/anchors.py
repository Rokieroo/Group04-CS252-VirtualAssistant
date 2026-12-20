"""Deterministic syllabus anchors: dates, "Tuần N"/"Week N", percentages, CLO codes (spec 9.2).

They are found before any LLM call: the prompt gets them as hints, and a document with no
week, percentage, CLO code or course-plan section at all is refused as ``not_a_syllabus``
for free.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.syllabus.classifier import (
    CURRICULUM_HEADING,
    GDPT_HEADING,
    extract_program_courses,
)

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
_UNIT_ANCHOR = re.compile(
    r"^\s*(?:[-•*]\s*)?(chương|chapter|chủ\s*đề|bài|lecture|session|unit)\s+"
    r"(\d{1,2}[a-z]?(?:-[a-z]+)?|[ivxlc]+)\s*[.:)\-–]\s*\S",
    re.IGNORECASE | re.MULTILINE,
)


def distinct_units(pages: Sequence[str]) -> int:
    """How many different units ("Chapter 2", "Bài 3") the pages head; a slide title
    repeated on every page of one lecture is one unit, not several."""
    return len({(re.sub(r"\s+", " ", kind.casefold()), number.casefold())
                for page in pages for kind, number in _UNIT_ANCHOR.findall(page)})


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
    framework, or a course-plan section such as "Course content"; dates alone (a slide's
    title page) or a single "Lecture 3:"/"Week 1" slide do not count (issue #59, #258, #328).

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
