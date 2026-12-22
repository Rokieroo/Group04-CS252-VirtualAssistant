"""Overview-page, meta-question, and MCQ quality filters for formative Stage Checks (#532, #607)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher
from typing import Protocol, TypeVar

from app.formative.text import (
    STOPWORDS,
    TOKEN_RE,
    TYPOGRAPHY_TRANS,
    WORD_RE,
    has_negation,
    tokens_match,
)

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


_CHOICE_PREFIX_RE = re.compile(r"^\s*(?:[A-Da-d][.)]\s+)")
_TRAILING_PROSE_PUNCT_RE = re.compile(r"(?<=[a-z\u00c0-\u1ef9]{2})[.,;:!?]+$")
_NON_WORD_RE = re.compile(r"[^\w\sÀ-ỹ]+")
_LEADING_ARTICLE_RE = re.compile(r"^(?:a|an|the|một|các|những)\s+", re.IGNORECASE)
_PROSE_HYPHEN_RE = re.compile(r"(?<=[A-Za-zÀ-ỹ]{2})-(?=[A-Za-zÀ-ỹ]{2})")
_OPERATOR_SYMBOL_RE = re.compile(r"[+\-*/=!<>\^&|~%\[\](){}'∩∪→↔]")
_LEADING_DOT_RE = re.compile(r"(?:^|\s)\.(?=\w)")

_POSITION_CHOICE_RE = re.compile(
    r"^\s*(?:"
    r"(?:all|none)\s+(?:of\s+)?(?:the\s+)?(?:above|these|choices|options|answers|statements)"
    r"(?:\s+(?:above\s+)?(?:(?:are|is)\s+(?:correct|true|incorrect|false|wrong|valid)|apply))?"
    r"|(?:all|none)\s+(?:are|is)\s+(?:correct|true|incorrect|false|valid)"
    r"|(?:both|neither)\s+of\s+(?:the\s+)?(?:above|these)"
    r"|both\s+\(?[a-d]\)?\s*(?:,|&|\band\b)\s*\(?[a-d]\)?(?:\s*(?:,|&|\band\b)\s*\(?[a-d]\)?)?"
    r"(?:\s+(?:are|is)\s+(?:correct|true|valid))?"
    r"|neither\s+\(?[a-d]\)?\s*(?:,|&|\bnor\b|\band\b)\s*\(?[a-d]\)?"
    r"(?:\s+(?:are|is)\s+(?:correct|true|valid))?"
    r"|\(?[a-d]\)?\s*(?:,|&|\band\b)\s*\(?[a-d]\)?(?:\s*(?:,|&|\band\b)\s*\(?[a-d]\)?)?\s+only"
    r"|tất\s+cả\s+(?:(?:các\s+|những\s+)?(?:đáp\s+án|phương\s+án|lựa\s+chọn|câu|ý|điều)\s+"
    r"(?:ở\s+)?(?:trên|này)(?:\s+đều\s+(?:đúng|sai|không\s+đúng))?|đều\s+(?:đúng|sai|không\s+đúng))"
    r"|tat\s+ca\s+(?:(?:cac\s+|nhung\s+)?(?:dap\s+an|phuong\s+an|lua\s+chon|cau|y|dieu)\s+"
    r"(?:o\s+)?(?:tren|nay)(?:\s+deu\s+(?:dung|sai|khong\s+dung))?|deu\s+(?:dung|sai|khong\s+dung))"
    r"|không\s+(?:có\s+)?(?:đáp\s+án|phương\s+án|lựa\s+chọn|câu|ý|cái)\s+nào"
    r"(?:\s+(?:ở\s+)?(?:đúng|trên|phù\s+hợp))?"
    r"|khong\s+(?:co\s+)?(?:dap\s+an|phuong\s+an|lua\s+chon|cau|y|cai)\s+nao"
    r"(?:\s+(?:o\s+)?(?:dung|tren|phu\s+hop))?"
    r"|cả\s+(?:\(?[a-d]\)?\s*(?:,|và|&)\s*\(?[a-d]\)?(?:\s*(?:,|và|&)\s*\(?[a-d]\)?)?"
    r"|(?:hai|ba|bốn|2|3|4)\s+(?:đáp\s+án|phương\s+án|lựa\s+chọn|câu|ý)(?:\s+(?:ở\s+)?trên)?)"
    r"(?:\s+đều\s+(?:đúng|sai))?"
    r"|ca\s+(?:\(?[a-d]\)?\s*(?:,|va|&)\s*\(?[a-d]\)?(?:\s*(?:,|va|&)\s*\(?[a-d]\)?)?"
    r"|(?:hai|ba|bon|2|3|4)\s+(?:dap\s+an|phuong\s+an|lua\s+chon|cau|y)(?:\s+(?:o\s+)?tren)?)"
    r"(?:\s+deu\s+(?:dung|sai))?"
    r")\s*[.!?]?\s*$",
    re.IGNORECASE,
)

_PLACEHOLDER_CHOICE_RE = re.compile(
    r"^\s*(?:"
    r"n/a|n\.a\.|not\s+applicable|tbd|todo"
    r"|option\s*[a-d1-4]|choice\s*[a-d1-4]|(?:an)?other\s+(?:option|choice|answer)"
    r"|đáp\s+án\s+(?:khác|[a-d1-4])|phương\s+án\s+(?:khác|[a-d1-4])"
    r"|(?:\.{2,}|-{2,}|_{2,}|\?{2,}|…+)"
    r")\s*[.!?]?\s*$",
    re.IGNORECASE,
)

# Minimum character length, margin over the longest distractor, and length ratio
# required to flag a multiple-choice answer as a length giveaway. Short formulas
# and terms (e.g. "Theta(n log n)" vs "O(n^2)") stay below these thresholds.
LENGTH_GIVEAWAY_MIN_CHARS = 24
LENGTH_GIVEAWAY_MIN_DIFF = 15
LENGTH_GIVEAWAY_MIN_RATIO = 1.6


def _choice_key(text: str) -> str:
    """Fold case, Unicode width, typography, whitespace, and trailing prose punctuation."""
    cleaned = unicodedata.normalize("NFKC", text or "").translate(TYPOGRAPHY_TRANS)
    cleaned = _CHOICE_PREFIX_RE.sub("", cleaned)
    collapsed = " ".join(cleaned.split()).casefold()
    if not collapsed:
        return ""
    stripped = _TRAILING_PROSE_PUNCT_RE.sub("", collapsed)
    return stripped or collapsed


def _canonical_choice_phrase(norm_text: str) -> str:
    collapsed = " ".join(_NON_WORD_RE.sub(" ", norm_text).split())
    return _LEADING_ARTICLE_RE.sub("", collapsed).strip()


def _has_operator_or_dot_difference(na: str, nb: str) -> bool:
    """True when collapsing non-word chars would erase math/code/logic operators or leading dots."""
    sa = _PROSE_HYPHEN_RE.sub("", na)
    sb = _PROSE_HYPHEN_RE.sub("", nb)
    if _OPERATOR_SYMBOL_RE.search(sa) or _OPERATOR_SYMBOL_RE.search(sb):
        return True
    return bool(_LEADING_DOT_RE.search(sa)) != bool(_LEADING_DOT_RE.search(sb))


def is_all_or_none_choice(choice: str) -> bool:
    """True when a choice is an English or Vietnamese position-dependent option."""
    cleaned = unicodedata.normalize("NFKC", choice or "").translate(TYPOGRAPHY_TRANS)
    cleaned = _CHOICE_PREFIX_RE.sub("", cleaned)
    return bool(cleaned.strip() and _POSITION_CHOICE_RE.match(cleaned))


def has_placeholder_choice(choices: Sequence[str]) -> bool:
    """True when any choice is a meaningless placeholder (e.g. N/A, TBD, Option A)."""
    return any(bool(_PLACEHOLDER_CHOICE_RE.match(unicodedata.normalize("NFKC", c or ""))) for c in choices)


def has_duplicate_choices(choices: Sequence[str]) -> bool:
    """True when two or more choices collide after normalization or any choice is blank."""
    keys = [_choice_key(choice) for choice in choices]
    return any(not key for key in keys) or len(set(keys)) != len(keys)


def has_position_dependent_choice(choices: Sequence[str]) -> bool:
    """True when any choice refers to option order (unsafe when choices are shuffled)."""
    return any(is_all_or_none_choice(c) for c in choices)


# Only real markup: "x < y or y > z" and "Map<String, Integer>" are part of the question.
_HTML_TAG_RE = re.compile(
    r"</?(?:a|b|br|code|div|em|h[1-6]|i|img|li|ol|p|pre|span|strong|sub|sup|u|ul)"
    r"(?:\s+[\w-]+\s*=[^<>]*)?\s*/?>",
    re.IGNORECASE,
)


def is_weak_prompt(prompt: str, *, min_words: int = 4) -> bool:
    """True when a prompt is too short or terse to assess real understanding."""
    cleaned = unicodedata.normalize("NFKC", prompt or "")
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) < 15:
        return True
    words = WORD_RE.findall(cleaned)
    return len(words) < min_words


def are_near_duplicate_choices(a: str, b: str) -> bool:
    """True when two choices are duplicates or prose near-duplicates (operator/symbol-safe)."""
    na, nb = _choice_key(a), _choice_key(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if _has_operator_or_dot_difference(na, nb):
        return False
    ca, cb = _canonical_choice_phrase(na), _canonical_choice_phrase(nb)
    if ca and ca == cb:
        return True
    if has_negation(a) != has_negation(b):
        return False
    words_a = ca.split()
    words_b = cb.split()
    if words_a and len(words_a) == len(words_b) and all(
        tokens_match(wa, wb) for wa, wb in zip(words_a, words_b, strict=True)
    ):
        return True
    if min(len(na), len(nb)) >= 12:
        char_ratio = SequenceMatcher(None, na, nb).ratio()
        if char_ratio >= 0.90:
            toks_a = [
                t for t in TOKEN_RE.findall(ca) if len(t) >= 2 and t not in STOPWORDS
            ]
            toks_b = [
                t for t in TOKEN_RE.findall(cb) if len(t) >= 2 and t not in STOPWORDS
            ]
            if toks_a and toks_b:
                matched_a = sum(
                    1 for ta in toks_a if any(tokens_match(ta, tb) for tb in toks_b)
                )
                matched_b = sum(
                    1 for tb in toks_b if any(tokens_match(tb, ta) for ta in toks_a)
                )
                union = len(toks_a) + len(toks_b) - min(matched_a, matched_b)
                jaccard = min(matched_a, matched_b) / max(1, union)
                if jaccard >= 0.80:
                    return True
    return False


def is_length_giveaway(choices: Sequence[str], correct_index: int) -> bool:
    """True when the correct choice is clearly longer than every distractor."""
    if len(choices) < 2 or correct_index < 0 or correct_index >= len(choices):
        return False
    lengths = [len(" ".join((c or "").split())) for c in choices]
    correct_len = lengths[correct_index]
    max_distractor = max(length for idx, length in enumerate(lengths) if idx != correct_index)
    return (
        correct_len >= LENGTH_GIVEAWAY_MIN_CHARS
        and (correct_len - max_distractor) >= LENGTH_GIVEAWAY_MIN_DIFF
        and correct_len >= max_distractor * LENGTH_GIVEAWAY_MIN_RATIO
    )


def mcq_quality_issue(
    choices: Sequence[str],
    correct_index: int | None,
    *,
    check_length: bool = True,
) -> str | None:
    """Return a deterministic quality-gate failure reason for an MCQ, or None when it passes."""
    if len(choices) < 2 or correct_index is None or not (0 <= correct_index < len(choices)):
        return "invalid_choices"
    if has_placeholder_choice(choices):
        return "placeholder_choice"
    if has_position_dependent_choice(choices):
        return "all_or_none_of_the_above"
    if has_duplicate_choices(choices):
        return "duplicate_choice"
    for idx in range(len(choices)):
        for other in range(idx + 1, len(choices)):
            if are_near_duplicate_choices(choices[idx], choices[other]):
                return "near_duplicate_choice"
    if check_length and is_length_giveaway(choices, correct_index):
        return "length_giveaway"
    return None


def passes_mcq_quality_gate(
    choices: Sequence[str],
    correct_index: int | None,
    *,
    check_length: bool = True,
) -> bool:
    """True when an MCQ passes all deterministic distractor and giveaway checks."""
    return mcq_quality_issue(choices, correct_index, check_length=check_length) is None


__all__ = [
    "LENGTH_GIVEAWAY_MIN_CHARS",
    "LENGTH_GIVEAWAY_MIN_DIFF",
    "LENGTH_GIVEAWAY_MIN_RATIO",
    "are_near_duplicate_choices",
    "content_first",
    "has_duplicate_choices",
    "has_placeholder_choice",
    "has_position_dependent_choice",
    "is_all_or_none_choice",
    "is_contents_line",
    "is_cover_page",
    "is_length_giveaway",
    "is_meta_question",
    "is_overview_page",
    "is_syllabus_trivia",
    "is_weak_prompt",
    "mcq_quality_issue",
    "passes_mcq_quality_gate",
]
