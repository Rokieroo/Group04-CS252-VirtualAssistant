"""Schedule rows that are not a topic of their own: an exam, a review session, or a chapter heading.

Shared by the syllabus checks (a "Review" or chapter heading row may repeat across weeks),
schedule validation (isolated exam rows among estimated chapters do not cap assessment weeks),
and the roadmap (an exam row is its milestone, not a study stage, #483).

Keep vocabulary and rules aligned with ``ui/src/api/syllabusRows.ts``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

# Words a schedule row that only names an exam is made of; one of _EXAM_ANCHORS must be there.
_EXAM_WORDS = frozenset({
    "midterm", "midterms", "mid", "term", "final", "finals", "written", "in", "class",
    "exam", "exams", "examination", "test", "quiz", "milestone", "kiểm", "tra", "thi",
    "giữa", "cuối", "kì", "kỳ", "học", "năm", "đánh", "giá", "hk", "hk1", "hk2",
    "gk1", "gk2", "ck1", "ck2", "i", "ii", "1", "2", "3", "4", "the", "and",
})
_EXAM_ANCHORS = frozenset({
    "midterm", "midterms", "finals", "exam", "exams", "examination", "test", "quiz", "kiểm", "thi",
})
# A review row: "Review", "Ôn tập", "Ôn tập cuối kỳ", "Final review", "Revision".
_REVIEW_ANCHORS = frozenset({"review", "revision", "recap", "ôn"})
_REVIEW_WORDS = _EXAM_WORDS | _REVIEW_ANCHORS | {"tập", "and", "q", "a", "session", "course"}
_PARENTHESIZED = re.compile(r"\([^)]*\)")

# A chapter heading ("Chương 2. Ứng dụng…", "Chapter 3: Trees"): a chapter taught over
# several weeks heads each of them, with or without its sections ("2.1 …").
_CHAPTER = re.compile(
    r"(?:chương|chapter|unit|phần|part|module|chủ\s*đề|chuyên\s*đề)\s+(?:\d+[\w.-]*|[ivx]+)\b",
    re.IGNORECASE,
)
# A recurring activity row ("Case study", "Case studies", "Case study 1").
_RECURRING_ACTIVITY = re.compile(
    r"^\s*case\s+stud(?:y|ies)(?:\s+(?:\d+[\w.-]*|[ivx]+))?[.:;]?\s*$",
    re.IGNORECASE,
)


def _words(title: str) -> set[str]:
    normalized = unicodedata.normalize("NFC", title)
    return set(re.findall(r"\w+", _PARENTHESIZED.sub(" ", normalized).casefold()))


def _matches_row_vocab(words: set[str], allowed: frozenset[str], anchors: frozenset[str]) -> bool:
    return bool(words) and words <= allowed and bool(anchors & words)


def is_exam_title(title: str) -> bool:
    """True when a schedule row names only an exam ("Midterm Exam (SQL)", "Kiểm tra giữa
    kì I"), not a topic taught alongside it ("Recurrence Relations and Midterm Exam")."""
    return _matches_row_vocab(_words(title), _EXAM_WORDS, _EXAM_ANCHORS)


def is_review_title(title: str) -> bool:
    """True for a row that only reviews ("Review", "Ôn tập giữa kỳ"), never "Review of
    pointers", which names what it covers."""
    return _matches_row_vocab(_words(title), _REVIEW_WORDS, _REVIEW_ANCHORS)


def is_chapter_heading(title: str) -> bool:
    return _CHAPTER.match(unicodedata.normalize("NFC", title).strip()) is not None


def repeats_by_design(title: str) -> bool:
    """A row a schedule may hold in several weeks without being a duplicate topic."""
    if is_chapter_heading(title):
        return True
    stripped = _PARENTHESIZED.sub(" ", unicodedata.normalize("NFC", title)).strip()
    if _RECURRING_ACTIVITY.match(stripped):
        return True
    words = _words(title)
    return _matches_row_vocab(words, _EXAM_WORDS, _EXAM_ANCHORS) or _matches_row_vocab(
        words, _REVIEW_WORDS, _REVIEW_ANCHORS
    )


def is_exam_only_week(topics: Sequence[str]) -> bool:
    """True when a week has at least one non-empty topic and every topic only names an exam."""
    non_empty = [t for t in topics if t and t.strip()]
    return bool(non_empty) and all(is_exam_title(t) for t in non_empty)


def calendar_week_bound(weeks: Sequence[Mapping[str, Any]]) -> int | None:
    """Maximum calendar week for checking assessment due weeks, or ``None`` if unbounded.

    Estimated chapter weeks are study order, not calendar weeks. An isolated dated exam row
    among estimated chapters (e.g. "Tuần 9: Thi giữa kỳ" in HUST MI2010) does not turn a
    chapter list into a calendar schedule. Conversely, once a syllabus has at least one dated
    teaching week, all dated weeks — including a final/midterm exam week — bound the schedule.
    """
    dated = [w for w in weeks if not w.get("estimated")]
    has_dated_teaching = any(not is_exam_only_week(w.get("topics") or ()) for w in dated)
    if not has_dated_teaching:
        return None
    return max(w["week"] for w in dated)
