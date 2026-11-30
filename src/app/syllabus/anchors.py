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

# Day first, as Vietnamese syllabi write it (07/09/2026, 7-9-2026, 07.09.2026), or ISO.
_DMY = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_WEEK = re.compile(r"\b(?:week|tuần)\s*(\d{1,2})\b", re.IGNORECASE)
_PERCENT = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s*%")
_CLO = re.compile(r"\bCLO\s*(\d{1,2})\b", re.IGNORECASE)
_TEXTBOOKS = re.compile(r"textbooks?|references|giáo trình|tài liệu tham khảo", re.IGNORECASE)
# Section names only a course plan uses. Real syllabi organised by chapter, topic or lecture
# carry no week number, weight or CLO code, yet name these sections (#258).
SYLLABUS_HEADING = re.compile(
    r"\bsyllabus\b|đề\s+cương|course\s+(?:content|outline|goals|objectives)|learning\s+outcomes"
    r"|chuẩn\s+đầu\s+ra|nội\s+dung\s+(?:môn\s+học|học\s+phần)|mục\s+tiêu\s+(?:môn\s+học|học\s+phần)"
    r"|kế\s+hoạch\s+(?:giảng\s+dạy|dạy\s+học|giáo\s+dục)|hướng\s+dẫn\s+dạy\s+học",
    re.IGNORECASE)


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
            clos=_unique(f"CLO{int(m)}" for m in _CLO.findall(page)),
        )
        if anchors.dates or anchors.weeks or anchors.percents or anchors.clos:
            found.append(anchors)
    return found


def looks_like_syllabus(anchors: list[PageAnchors], pages: Sequence[str] = ()) -> bool:
    """A syllabus names weeks, assessment weights or CLOs, or a course-plan section such as
    "Course content"; dates alone (a slide's title page) do not count (issue #59 step 4).

    This only turns away what is plainly not a course plan before paying for a model call.
    The model still classifies the document, so slides that pass end as not a syllabus.
    """
    return (any(a.weeks or a.percents or a.clos for a in anchors)
            or any(SYLLABUS_HEADING.search(page) for page in pages))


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
