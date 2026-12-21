"""Overview-page and meta-question filters for formative Stage Checks (#532)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Protocol, TypeVar

# Issue #532: a model shown a chapter's contents page or the course syllabus asked
# "which topic follows ..." and "section 3.5 is titled ...". Those pages go last, and
# questions about the document instead of the subject are dropped.
_META_QUESTION_RE = re.compile(
    r"table\s+of\s+contents|\bmục\s+lục\b"
    r"|\b(?:section|chapter|unit|part|lesson)\s+[\dIVX]+(?:\.\d+)*,?\s+"
    r"(?:is|was|are)\s+(?:titled|entitled|called|named)\b"
    r"|\b(?:title|heading)\s+of\s+(?:the\s+|this\s+)?(?:section|chapter|unit|part|lesson)\b"
    r"|\bname\s+of\s+(?:the\s+)?(?:section|chapter|unit|part|lesson)\s+[\dIVX]+(?:\.\d+)*\b"
    r"|\b(?:is|are)\s+(?:titled|entitled)\b"
    r"|\b(?:mục|chương|bài|phần)\s+(?:[\dIVX]+(?:\.\d+)*|này|trên|sau|trước),?\s+"
    r"có\s+(?:tiêu\s+đề|tên\s+là)\b"
    r"|\b(?:tiêu\s+đề|tên)\s+(?:của\s+)?(?:mục|chương|bài|phần)\s+[\dIVX]+(?:\.\d+)*\b"
    r"|\b(?:according\s+to|in|mentioned\s+in|listed\s+in)\s+the\s+(?:course\s+)?"
    r"(?:syllabus|outline|course\s+overview)\b"
    r"|\b(?:mentioned|listed)\s+in\s+the\s+(?:course\s+)?(?:syllabus|outline)\b"
    r"|\b(?:theo|trong)\s+(?:đề\s+cương|syllabus|chương\s+trình\s+môn\s+học)\b"
    r"|\bwhich\s+(?:topic|section|chapter|lesson|heading)\s+(?:immediately\s+)?"
    r"(?:follows|precedes|comes\s+(?:after|before)|is\s+listed)",
    re.IGNORECASE,
)
_CONTENTS_HEADING_RE = re.compile(
    r"^\s*(?:table\s+of\s+contents|contents?|mục\s+lục)\s*$", re.IGNORECASE | re.MULTILINE
)
_REFERENCES_HEADING_RE = re.compile(
    r"^\s*(?:(?:[\dIVX]+(?:\.\d+)*[.)]|[-•*])\s*)?"
    r"(?:references|bibliography|works\s+cited|tài\s+liệu\s+tham\s+khảo)\s*:?\s*$",
    re.IGNORECASE,
)
# "2.3 Derivatives and rates of change ........ 45" or "Chapter 3 Limits 112". A plain
# "1. Find f(2) when x = 4" exercise line is not one: it needs leaders, a chapter word
# or a two-level number, and no "=" or "?".
_CONTENTS_LINE_RE = re.compile(
    r"^\s*(?:"
    r"[^=?\n]*\S\s*(?:\.{3,}|…+)\s*\d{1,4}"
    r"|(?:chapter|chương|section|part|phần|unit)\s+[\dIVX]+[.:]?\s+[^=?\n]*\S\s+\d{1,4}"
    r"|\d+\.\d+(?:\.\d+)*\.?\s+[^=?\n]*[A-Za-zÀ-ỹ][^=?\n]*\s\d{1,4}"
    r")\s*$",
    re.IGNORECASE,
)
_OVERVIEW_MARKERS = (
    "course description",
    "course objectives",
    "course learning outcomes",
    "learning outcomes",
    "course outline",
    "course syllabus",
    "assessment plan",
    "textbooks",
    "grading policy",
    "mô tả học phần",
    "mục tiêu học phần",
    "chuẩn đầu ra",
    "đề cương",
    "kế hoạch giảng dạy",
    "phương pháp đánh giá",
    "grading rubric",
    "course schedule",
    "attendance policy",
    "lịch trình giảng dạy",
    "đánh giá học phần",
    "tài liệu học tập",
)
_SYLLABUS_NAME_RE = re.compile(r"syllabus|đề\s*cương|de[\s_-]*cuong|outline", re.IGNORECASE)
_COVER_PAGE_MARKERS = (
    "instructor:",
    "lecturer:",
    "giảng viên:",
    "faculty of ",
    "university of ",
    "khoa công nghệ",
    "trường đại học",
    "practical track",
    "team of ",
)
_METADATA_DOT_LINE_RE = re.compile(r"·[^·\n]+·")
_PROSE_SENTENCE_RE = re.compile(r"[A-Za-zÀ-ỹ][^.!?\n]{30,}[.!?]")


class _PassageLike(Protocol):
    text: str
    source_ref: str


_P = TypeVar("_P", bound=_PassageLike)


def is_contents_line(line: str) -> bool:
    """True when a single line looks like a table-of-contents entry."""
    return bool(_CONTENTS_LINE_RE.match(unicodedata.normalize("NFC", line or "")))


def is_cover_page(text: str) -> bool:
    """True for a slide deck or tutorial title/cover page rather than lesson prose."""
    body = unicodedata.normalize("NFC", text or "")
    if len(_PROSE_SENTENCE_RE.findall(body)) >= 2:
        return False
    lines = [line for line in body.splitlines() if line.strip()]
    lowered = body.casefold()
    marker_hits = sum(marker in lowered for marker in _COVER_PAGE_MARKERS)
    has_dot_meta = any(_METADATA_DOT_LINE_RE.search(line) for line in lines)
    return marker_hits >= 2 or (marker_hits >= 1 and has_dot_meta)


def is_overview_page(text: str, source_ref: str = "") -> bool:
    """True for a contents page, cover slide, or syllabus/overview page rather than course content."""
    ref = unicodedata.normalize("NFC", source_ref or "")
    if _SYLLABUS_NAME_RE.search(ref):
        return True
    body = unicodedata.normalize("NFC", text or "")
    if _CONTENTS_HEADING_RE.search(body) or is_cover_page(body):
        return True
    lines = [line for line in body.splitlines() if line.strip()]
    if any(_REFERENCES_HEADING_RE.match(line) for line in lines[:3]):
        return True
    entries = sum(1 for line in lines if _CONTENTS_LINE_RE.match(line))
    if entries >= 4 and entries * 2 >= len(lines):
        return True
    lowered = body.casefold()
    return sum(marker in lowered for marker in _OVERVIEW_MARKERS) >= 2


def is_meta_question(prompt: str) -> bool:
    """True when a question asks about the document (contents, headings, syllabus lists)."""
    return bool(_META_QUESTION_RE.search(unicodedata.normalize("NFC", prompt or "")))


# Facts of the course document itself. With only a syllabus to read, a model asked about these
# instead of the stage's subject (#579): "which week covers...", "the lab is worth __ percent".
_SYLLABUS_TRIVIA_RE = re.compile(
    r"\b(?:week|tuần)\s*\d+|\b(?:which|what)\s+week\b|\btuần\s+(?:nào|mấy|thứ)\b"
    r"|\b(?:CLO|PLO|LO)\s*\d+|\blearning\s+outcomes?\b|\bchuẩn\s+đầu\s+ra\b"
    r"|\bcourse\s+(?:outline|schedule|assessment|requires?|textbook|objectives?)\b"
    r"|\brequired\s+(?:course\s+)?textbook\b|\bgiáo\s+trình\b"
    r"|\b(?:midterm|final)\s+(?:exam|project)\b|\bthi\s+(?:giữa|cuối)\s+kỳ\b"
    r"|\b(?:syllabus|đề\s+cương|môn\s+học\s+này|this\s+course)\b"
    r"|\.(?:pdf|docx?|txt|pptx?)\b",
    re.IGNORECASE,
)


def is_syllabus_trivia(prompt: str) -> bool:
    """True when a question is about the course document (weeks, outcomes, grading, files)."""
    return bool(_SYLLABUS_TRIVIA_RE.search(unicodedata.normalize("NFC", prompt or "")))


def content_first(passages: Sequence[_P]) -> list[_P]:
    """Keep the given order, but move contents and overview pages behind the rest."""
    return sorted(passages, key=lambda p: is_overview_page(p.text, p.source_ref))


_WORD_RE = re.compile(r"[^\W_]+")

_POSITION_CHOICE_RE = re.compile(
    r"^\s*(?:"
    r"all\s+of\s+(?:the\s+above|these)(?:\s+(?:are|is)\s+(?:correct|true))?"
    r"|none\s+of\s+(?:the\s+above|these)(?:\s+(?:are|is)\s+(?:correct|true))?"
    r"|both\s+\(?[a-d]\)?\s+(?:and|&)\s+\(?[a-d]\)?(?:\s+(?:are|is)\s+(?:correct|true))?"
    r"|neither\s+\(?[a-d]\)?\s+nor\s+\(?[a-d]\)?(?:\s+(?:are|is)\s+(?:correct|true))?"
    r"|tất\s+cả\s+(?:(?:các\s+)?(?:đáp\s+án|phương\s+án|lựa\s+chọn|câu|ý)\s+trên"
    r"(?:\s+đều\s+(?:đúng|sai))?|đều\s+(?:đúng|sai))"
    r"|không\s+có\s+(?:đáp\s+án|phương\s+án|lựa\s+chọn|câu|ý)\s+nào\s+(?:đúng|trên)"
    r"|cả\s+(?:\(?[a-d]\)?\s+và\s+\(?[a-d]\)?"
    r"|(?:hai|2|3)\s+(?:đáp\s+án|phương\s+án|lựa\s+chọn|câu|ý)(?:\s+trên)?)"
    r"(?:\s+đều\s+(?:đúng|sai))?"
    r")\s*[.!?]?\s*$",
    re.IGNORECASE,
)


def _choice_key(text: str) -> str:
    """Fold case, Unicode width, whitespace, and trailing prose punctuation for choice dedupe."""
    normalized = unicodedata.normalize("NFKC", text or "").casefold()
    collapsed = " ".join(normalized.split())
    if not collapsed:
        return ""
    stripped = re.sub(r"(?<=[a-z\u00c0-\u1ef9]{2})[.,;:!?]+$", "", collapsed)
    return stripped or collapsed


_PLACEHOLDER_CHOICE_RE = re.compile(
    r"^\s*(?:"
    r"n/a|n\.a\.|not\s+applicable|tbd|todo|other"
    r"|option\s*[a-d1-4]|choice\s*[a-d1-4]"
    r"|đáp\s+án\s+(?:khác|[a-d1-4])|phương\s+án\s+(?:khác|[a-d1-4])"
    r"|(?:\.{2,}|-{2,}|_{2,}|\?{2,}|…+)"
    r")\s*[.!?]?\s*$",
    re.IGNORECASE,
)


def has_placeholder_choice(choices: Sequence[str]) -> bool:
    """True when any choice is a meaningless placeholder (e.g. N/A, TBD, Option A)."""
    return any(bool(_PLACEHOLDER_CHOICE_RE.match(unicodedata.normalize("NFKC", c or ""))) for c in choices)


def is_weak_prompt(prompt: str, *, min_words: int = 4) -> bool:
    """True when a prompt is too short or terse to assess real understanding."""
    cleaned = unicodedata.normalize("NFKC", prompt or "").strip()
    if len(cleaned) < 15:
        return True
    words = _WORD_RE.findall(cleaned)
    return len(words) < min_words


def has_duplicate_choices(choices: Sequence[str]) -> bool:
    """True when two or more choices collide after normalization."""
    keys = [_choice_key(choice) for choice in choices]
    return any(not key for key in keys) or len(set(keys)) != len(keys)


def has_position_dependent_choice(choices: Sequence[str]) -> bool:
    """True when any choice refers to option order (unsafe when choices are shuffled)."""
    return any(bool(_POSITION_CHOICE_RE.match(unicodedata.normalize("NFKC", c or ""))) for c in choices)


__all__ = [
    "content_first",
    "has_duplicate_choices",
    "has_placeholder_choice",
    "has_position_dependent_choice",
    "is_contents_line",
    "is_cover_page",
    "is_meta_question",
    "is_overview_page",
    "is_syllabus_trivia",
    "is_weak_prompt",
]
