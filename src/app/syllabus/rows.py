"""Schedule rows that are not a topic of their own: an exam, or a review session.

Shared by the syllabus check (a "Review" row may repeat across weeks) and the roadmap
(an exam row is its milestone, not a study stage, #483).
"""
from __future__ import annotations

import re
import unicodedata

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


def _words(title: str) -> set[str]:
    normalized = unicodedata.normalize("NFC", title)
    return set(re.findall(r"\w+", _PARENTHESIZED.sub(" ", normalized).casefold()))


def is_exam_title(title: str) -> bool:
    """True when a schedule row names only an exam ("Midterm Exam (SQL)", "Kiểm tra giữa
    kì I"), not a topic taught alongside it ("Recurrence Relations and Midterm Exam")."""
    words = _words(title)
    return bool(words) and words <= _EXAM_WORDS and bool(_EXAM_ANCHORS & words)


def is_review_title(title: str) -> bool:
    """True for a row that only reviews ("Review", "Ôn tập giữa kỳ"), never "Review of
    pointers", which names what it covers."""
    words = _words(title)
    return bool(words) and words <= _REVIEW_WORDS and bool(_REVIEW_ANCHORS & words)


# A chapter heading ("Chương 2. Ứng dụng…", "Chapter 3: Trees"): a chapter taught over
# several weeks heads each of them, with or without its sections ("2.1 …").
_CHAPTER = re.compile(
    r"(?:chương|chapter|unit|phần|part|module|chủ\s*đề|chuyên\s*đề)\s+(?:\d+[\w.-]*|[ivx]+)\b",
    re.IGNORECASE,
)


def is_chapter_heading(title: str) -> bool:
    return _CHAPTER.match(unicodedata.normalize("NFC", title).strip()) is not None


def repeats_by_design(title: str) -> bool:
    """A row a schedule may hold in several weeks without being a duplicate topic."""
    return is_exam_title(title) or is_review_title(title) or is_chapter_heading(title)
