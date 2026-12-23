"""Core data models, anchor extraction, and text-matching helpers for syllabus previews."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime

from app.syllabus.classifier import InputType
from app.syllabus.grounding import (
    PageIndex,
    _contains,
    _key,
    _wrapped_in,
    grounded_pieces,
)

__all__ = [
    "PROMPT_VERSION",
    "_DATE",
    "_LEADING_BULLET",
    "_PERCENT",
    "_UNIT_LINE",
    "_WEEK",
    "Anchor",
    "InvalidSyllabusResponse",
    "PageIndex",
    "SyllabusPreview",
    "SyllabusTooLong",
    "Warning",
    "_checked_pages",
    "_contains",
    "_key",
    "_wrapped_in",
    "find_anchors",
    "grounded_pieces",
    "parse_date",
]

PROMPT_VERSION = "syllabus_v3"
_MAX_CHARS = 120_000

_WEEK = re.compile(r"(?:week|tuần)\s*(\d{1,2})(?!\d)", re.IGNORECASE)
_DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})\b")
_PERCENT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
# CK ("chuẩn kiến thức") is how VNU-HUS syllabi number their course outcomes.
# "LO1" counts only in upper case, so the Vietnamese word "lo" is not a code.
_CLO = re.compile(r"\b(?:(?i:CLO|CK)|CO|LO)\s*\d+(?:\.\d+)*\b|\bG\d+(?:\.\d+)+\b")
_LEADING_BULLET = r"(?:[-−–—•*·▪◦●○\uf0b7\uf02d\uf0a7]\s*)?"
# Real syllabi without week numbers still list their units in teaching order.
_UNIT_LINE = re.compile(
    rf"^\s*{_LEADING_BULLET}(chương|chapter|chủ\s*đề|lecture|session|unit|bài)"
    r"\s+(\d{1,2}[a-z]?(?:-[a-z]+)?|[ivxlc]+)\s*[.:)\-–]\s*(.+)$",
    re.IGNORECASE,
)


class InvalidSyllabusResponse(ValueError):
    code = "invalid_llm_response"


class SyllabusTooLong(ValueError):
    """Raised when the syllabus text exceeds the 120,000-character parsing limit."""

    code = "syllabus_too_long"


@dataclass(frozen=True)
class Anchor:
    kind: str
    value: str | int | float
    source_page: int
    raw: str


@dataclass(frozen=True)
class Warning:
    code: str
    message: str
    blocking: bool = False
    path: str = ""


@dataclass(frozen=True)
class SyllabusPreview:
    parsed: dict
    warnings: list[Warning]
    pages: int
    method: str
    prompt_version: str | None = None
    status: str = "draft"
    provider: str = "offline"
    fallback_reason: str | None = None
    input_type: InputType = "outcomes_or_topics"
    confidence: float = 0.0
    guidance_message: str = ""
    classification_reason: str | None = None
    program_courses: list[dict] = dataclass_field(default_factory=list)
    program_edges: list[dict] = dataclass_field(default_factory=list)

    @property
    def can_confirm(self) -> bool:
        return not any(warning.blocking for warning in self.warnings)

    def to_dict(self) -> dict:
        return {**asdict(self), "can_confirm": self.can_confirm}


def parse_date(value: str) -> date | None:
    """Unambiguous ISO or Vietnamese day-first numeric date, without guessing a year."""
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value.strip(), pattern).date()
        except ValueError:
            pass
    return None


def find_anchors(pages: list[str]) -> list[Anchor]:
    anchors = []
    for page, content in enumerate(pages, 1):
        for kind, pattern in (
            ("week", _WEEK),
            ("date", _DATE),
            ("percent", _PERCENT),
            ("clo", _CLO),
        ):
            for match in pattern.finditer(content):
                if kind == "week":
                    value: str | int | float = int(match.group(1))
                elif kind == "date":
                    parsed = parse_date(match.group())
                    if parsed is None:
                        continue
                    value = parsed.isoformat()
                elif kind == "percent":
                    value = float(match.group(1).replace(",", "."))
                else:
                    value = re.sub(r"\s+", "", match.group()).upper()
                anchors.append(Anchor(kind, value, page, match.group()))
    return anchors


def _checked_pages(pages: list[str]) -> list[str]:
    """``pages`` in NFC, as some PDFs split accents off, once they are few enough to parse."""
    if not isinstance(pages, list) or not pages or not all(isinstance(page, str) for page in pages):
        raise ValueError("Provide a nonempty list of page strings")
    # Split accents are not counted; the raw ceiling bounds the normalizing itself.
    if sum(map(len, pages)) <= 2 * _MAX_CHARS:
        pages = [unicodedata.normalize("NFC", page) for page in pages]
    if sum(map(len, pages)) > _MAX_CHARS:
        raise SyllabusTooLong("Syllabus exceeds the 120000-character parsing limit")
    return pages
