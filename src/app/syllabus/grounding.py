"""Source-text grounding and piece extraction for AI-read syllabi.

Matches extracted values against source PDF/text pages while tolerating layout artifacts
(curly quotes, heading separators, and wrapped PDF table cells) without allowing invented
or reordered content to pass.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from app.syllabus.extract import _HEADING_SEPARATOR_RE

# The model writes straight quotes where the document has curly ones ("two’s"). Old
# Vietnamese fonts draw "ư" with the Latin letter "ƣ" (VNU INT2203 PDF, #556).
_FOLD = str.maketrans(
    {"’": "'", "‘": "'", "‛": "'", "´": "'", "`": "'", "“": '"', "”": '"', "„": '"',
     "ƣ": "ư", "Ƣ": "Ư"}
)
# A PDF table wraps a cell over several lines and the text extractor interleaves the
# other columns' cells: "…công cụ của Giải\nCLO1 | tích II. | PLO1" (HUST MI1122).
# A value of at least _MIN_WRAPPED_WORDS words still counts as written when its words
# appear in order, adjacent within a line or cell, and jumping only across a line
# break or a cell boundary, over at most _TABLE_GAP words of other cells.
_TABLE_GAP = 10  # a wrapped cell next to a long notes cell: 8 words in MI1122
_MIN_WRAPPED_WORDS = 3
_LAYOUT_BREAK = re.compile(r"[\n|]")
_TOKEN = re.compile(r"\w+")
# Real PDF text layers lose a few words of a value: a glyph the font cannot map ("phân
# t ch" for "phân tích"), a word split in two ("algori thms"). A value written with at
# least this share of its words, in order and laid out as above, is grounded (#556).
GROUNDED_SHARE = 0.85
# A value with this share of its words close together on the page is kept for the learner
# to check against that passage; below it the value is not on the page at all.
REVIEW_SHARE = 0.5
_SUBSTITUTE = 2  # page words that may stand for one missing word ("t ch" for "tích")

# Where the model joins a chapter with its sections into one topic: "Chương 1: Family Life
# - Bài 4: Speaking …", "Chủ đề 1. Dao động (Dao động điều hòa; …)", "Chương 0. Kiến thức
# chuẩn bị: Trường số phức, Đa thức" (14/12 test report, live Gemini on K-12 and HUS).
_PIECE_BREAK = re.compile(r"\s+[-–—]\s+|:\s+|;\s*|,\s+|\s*\(|\)\s*")
_PIECE_TRIM = " \t,;:-–—()."
_LESSON_LENGTH = re.compile(r"\d+\s*(?:tiết|t|periods?|hours?|giờ|h)", re.IGNORECASE)
_MAX_PIECE_SPANS = 16
_MAX_DFS_STEPS = 50_000


def _key(value: str) -> str:
    """Fold layout noise (quotes, pipes, heading separators, whitespace, case) for matching."""
    # A table's cell boundary (" | " in extracted PDF text) and heading separator
    # punctuation (":" vs "." vs "-") are layout, not content (#291, #442).
    folded = unicodedata.normalize("NFKC", value).translate(_FOLD).replace("|", " ").casefold()
    folded = _HEADING_SEPARATOR_RE.sub(" ", folded)
    return " ".join(folded.split())


def _tokens(value: str) -> list[str]:
    """The words of ``value`` without punctuation: "chẽ." and "(Midterm" match "chẽ", "midterm"."""
    return _TOKEN.findall(_key(value))


@dataclass(frozen=True)
class _Words:
    """A page's words in reading order, the line or cell each is in, and where each occurs."""

    words: tuple[str, ...]
    cells: tuple[int, ...]
    positions: dict[str, tuple[int, ...]]
    joined_ends: dict[str, tuple[int, ...]]  # two neighbours read as one word -> end index

    @classmethod
    def of(cls, parts: Sequence[str], split) -> _Words:
        words: list[str] = []
        cells: list[int] = []
        positions: dict[str, list[int]] = {}
        for cell, part in enumerate(parts):
            for word in split(part):
                positions.setdefault(word, []).append(len(words))
                words.append(word)
                cells.append(cell)
        joined_ends: dict[str, list[int]] = {}
        for i in range(len(words) - 1):
            joined_ends.setdefault(words[i] + words[i + 1], []).append(i + 1)
        return cls(
            tuple(words),
            tuple(cells),
            {w: tuple(p) for w, p in positions.items()},
            {w: tuple(p) for w, p in joined_ends.items()},
        )

    def has(self, word: str) -> bool:
        return word in self.positions or word in self.joined_ends


@dataclass(frozen=True)
class PageIndex:
    """Pre-normalized page representation for fast substring and wrapped-table grounding:
    ``exact`` keeps each word's punctuation, ``loose`` only its letters and digits."""

    folded: str
    exact: _Words
    loose: _Words

    @classmethod
    def from_text(cls, page: str) -> PageIndex:
        keyed = [_key(part) for part in _LAYOUT_BREAK.split(page)]
        return cls(
            folded=" ".join(k for k in keyed if k),
            exact=_Words.of(keyed, str.split),
            loose=_Words.of(keyed, _TOKEN.findall),
        )


def _ensure_index(page: str | PageIndex) -> PageIndex:
    return page if isinstance(page, PageIndex) else PageIndex.from_text(page)


def _next_run_end(word: str, at: int, slack: int, page: _Words) -> list[int]:
    """Where ``word`` continues a run ending at page word ``at``: the next word, a jump
    across a line or cell, or, after a missing word, up to ``slack`` words that stood for
    it. A word the extractor split in two ("algori thms") counts as one."""
    words, cells = page.words, page.cells
    ends = []
    for j in range(at + 1, min(at + 2 + _TABLE_GAP, len(words))):
        # Never a jump mid-sentence: "(14 tiết)" left out of a line is not layout.
        if j == at + 1 or cells[j] != cells[at] or j - at - 1 <= slack:
            if words[j] == word:
                ends.append(j)
            elif j + 1 < len(words) and words[j] + words[j + 1] == word:
                ends.append(j + 1)
    return ends


def _run_in(words: Sequence[str], page: _Words, allowed: int) -> bool:
    """``words`` in order on ``page``, laid out as a table wraps them, with at most
    ``allowed`` of them missing."""
    if any(word.isdigit() and not page.has(word) for word in words):
        return False
    if sum(not page.has(word) for word in words) > allowed:
        return False
    last = len(words) - 1
    # State (k, at, missed, slack): words[k] ends a run at page word ``at``; ``slack``
    # page words may stand for the words missed just before. Iterative DFS avoids
    # RecursionError on long syllabus paragraphs/outcomes; a state reached before with
    # fewer misses and as much slack is not explored again.
    stack = [
        (k, at, k, 0)
        for k in range(min(allowed, last) + 1)
        if not any(word.isdigit() for word in words[:k])
        for at in reversed(
            (*page.positions.get(words[k], ()), *page.joined_ends.get(words[k], ()))
        )
    ]
    best: dict[tuple[int, int, int], int] = {}
    steps = 0
    while stack and steps < _MAX_DFS_STEPS:
        steps += 1
        k, at, missed, slack = stack.pop()
        state = (k, at, slack)
        if best.get(state, allowed + 1) <= missed:
            continue
        best[state] = missed
        if last - k <= allowed - missed and not any(w.isdigit() for w in words[k + 1 :]):
            return True
        # A lost glyph drops letters; a number ("1. Hệ điều hành", "Week 9") is content.
        if missed < allowed and not words[k + 1].isdigit():  # pushed first: matches go first
            stack.append((k + 1, at, missed + 1, slack + _SUBSTITUTE))
        stack.extend((k + 1, j, missed, 0) for j in _next_run_end(words[k + 1], at, slack, page))
    return False


def _wrapped_in(words: Sequence[str], page: str | PageIndex) -> bool:
    """``words`` on ``page`` read across the cells a table layout put between them."""
    return len(words) >= _MIN_WRAPPED_WORDS and _run_in(words, _ensure_index(page).exact, 0)


def _contains(value: str, page: str | PageIndex) -> bool:
    """True when ``value`` appears verbatim (or wrapped across PDF table cells) on ``page``."""
    if not value.strip():
        return False
    needle = _key(value)
    if not needle:
        return False
    index = _ensure_index(page)
    return needle in index.folded or _wrapped_in(needle.split(), index)


def written(value: str, page: str | PageIndex) -> bool:
    """``value`` on ``page`` as ``_contains`` finds it, or with the few words a broken PDF
    text layer loses missing and its punctuation ignored (GROUNDED_SHARE, #556)."""
    if _contains(value, page):
        return True
    words = _tokens(value)
    allowed = len(words) - math.ceil(GROUNDED_SHARE * len(words) - 1e-9)
    return len(words) >= _MIN_WRAPPED_WORDS and _run_in(words, _ensure_index(page).loose, allowed)


def closest_passage(value: str, page: str | PageIndex) -> tuple[float, str]:
    """The page passage with most of ``value``'s words, and the share of them it has:
    what a learner checks a value against when it is not written as is."""
    wanted = set(_tokens(value))
    words = _ensure_index(page).loose.words
    if not wanted or not words:
        return 0.0, ""
    width = max(len(wanted) + _TABLE_GAP, 2 * len(wanted))
    counts: dict[str, int] = {}
    found = 0
    for i in range(min(width, len(words))):
        w = words[i]
        if w in wanted:
            prev = counts.get(w, 0)
            counts[w] = prev + 1
            if prev == 0:
                found += 1
    best, start = found, 0
    for i in range(1, max(1, len(words) - width + 1)):
        out_w = words[i - 1]
        if out_w in wanted:
            c = counts[out_w] - 1
            counts[out_w] = c
            if c == 0:
                found -= 1
        in_w = words[i + width - 1]
        if in_w in wanted:
            prev = counts.get(in_w, 0)
            counts[in_w] = prev + 1
            if prev == 0:
                found += 1
        if found > best:
            best, start = found, i
    hits = [i for i in range(start, min(start + width, len(words))) if words[i] in wanted]
    passage = " ".join(words[hits[0] : hits[-1] + 1]) if hits else ""
    return best / len(wanted), passage


def _contains_any(value: str, pages: Sequence[PageIndex]) -> bool:
    """True when ``value`` appears verbatim or wrapped across table cells on any page."""
    needle = _key(value)
    if not needle:
        return False
    if any(needle in page.folded for page in pages):
        return True
    words = needle.split()
    return any(_wrapped_in(words, page) for page in pages)


def grounded_pieces(value: str, pages: Sequence[str | PageIndex]) -> list[str]:
    """The longest runs of ``value`` written on one of ``pages``, split where the model
    joined them; a lone count ("2 tiết") or one word is not a topic of its own."""
    if not value or not pages:
        return []
    indexed = [_ensure_index(p) for p in pages]
    cuts = [0, *(i for m in _PIECE_BREAK.finditer(value) for i in (m.start(), m.end())), len(value)]
    spans = [(cuts[i], cuts[i + 1]) for i in range(0, len(cuts), 2) if cuts[i] < cuts[i + 1]]
    pieces: list[str] = []
    i = 0
    while i < len(spans):
        end = min(len(spans) - 1, i + _MAX_PIECE_SPANS - 1)
        for j in range(end, i - 1, -1):
            piece = value[spans[i][0] : spans[j][1]].strip(_PIECE_TRIM)
            if piece.count("(") > piece.count(")"):  # "Bài 4: … (2 tiết" ends at its ")"
                piece += ")"
            if (
                len(piece.split()) >= 2
                and not _LESSON_LENGTH.fullmatch(piece)
                and _contains_any(piece, indexed)
            ):
                if piece not in pieces:
                    pieces.append(piece)
                i = j + 1
                break
        else:
            i += 1
    return pieces
