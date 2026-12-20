"""Source-text grounding and piece extraction for AI-read syllabi.

Matches extracted values against source PDF/text pages while tolerating layout artifacts
(curly quotes, heading separators, and wrapped PDF table cells) without allowing invented
or reordered content to pass.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from app.syllabus.extract import _HEADING_SEPARATOR_RE

# The model writes straight quotes where the document has curly ones ("two’s").
_QUOTES = str.maketrans(
    {"’": "'", "‘": "'", "‛": "'", "´": "'", "`": "'", "“": '"', "”": '"', "„": '"'}
)
# A PDF table wraps a cell over several lines and the text extractor interleaves the
# other columns' cells: "…công cụ của Giải\nCLO1 | tích II. | PLO1" (HUST MI1122).
# A value of at least _MIN_WRAPPED_WORDS words still counts as written when its words
# appear in order, adjacent within a line or cell, and jumping only across a line
# break or a cell boundary, over at most _TABLE_GAP words of other cells.
_TABLE_GAP = 10  # a wrapped cell next to a long notes cell: 8 words in MI1122
_MIN_WRAPPED_WORDS = 3
_LAYOUT_BREAK = re.compile(r"[\n|]")

# Where the model joins a chapter with its sections into one topic: "Chương 1: Family Life
# - Bài 4: Speaking …", "Chủ đề 1. Dao động (Dao động điều hòa; …)", "Chương 0. Kiến thức
# chuẩn bị: Trường số phức, Đa thức" (14/12 test report, live Gemini on K-12 and HUS).
_PIECE_BREAK = re.compile(r"\s+[-–—]\s+|:\s+|;\s*|,\s+|\s*\(|\)\s*")
_PIECE_TRIM = " \t,;:-–—()."
_LESSON_LENGTH = re.compile(r"\d+\s*(?:tiết|t|periods?|hours?|giờ|h)", re.IGNORECASE)
_MAX_PIECE_SPANS = 16


def _key(value: str) -> str:
    """Fold layout noise (quotes, pipes, heading separators, whitespace, case) for matching."""
    # A table's cell boundary (" | " in extracted PDF text) and heading separator
    # punctuation (":" vs "." vs "-") are layout, not content (#291, #442).
    folded = unicodedata.normalize("NFKC", value).translate(_QUOTES).replace("|", " ").casefold()
    folded = _HEADING_SEPARATOR_RE.sub(" ", folded)
    return " ".join(folded.split())


@dataclass(frozen=True)
class PageIndex:
    """Pre-normalized page representation for fast substring and wrapped-table grounding."""

    folded: str
    words: tuple[str, ...]
    cells: tuple[int, ...]
    positions: dict[str, tuple[int, ...]]

    @classmethod
    def from_text(cls, page: str) -> PageIndex:
        page_words: list[str] = []
        cells: list[int] = []
        pos_lists: dict[str, list[int]] = {}
        for cell_idx, part in enumerate(_LAYOUT_BREAK.split(page)):
            for word in _key(part).split():
                pos_lists.setdefault(word, []).append(len(page_words))
                page_words.append(word)
                cells.append(cell_idx)
        return cls(
            folded=_key(page),
            words=tuple(page_words),
            cells=tuple(cells),
            positions={word: tuple(idxs) for word, idxs in pos_lists.items()},
        )


def _ensure_index(page: str | PageIndex) -> PageIndex:
    return page if isinstance(page, PageIndex) else PageIndex.from_text(page)


def _wrapped_in(words: Sequence[str], page: str | PageIndex) -> bool:
    """``words`` on ``page`` read across the cells a table layout put between them."""
    if len(words) < _MIN_WRAPPED_WORDS:
        return False
    index = _ensure_index(page)
    if any(word not in index.positions for word in words):
        return False
    page_words = index.words
    cells = index.cells
    n_page = len(page_words)
    last_k = len(words) - 1
    visited: set[tuple[int, int]] = set()
    # Iterative DFS avoids RecursionError on long syllabus paragraphs/outcomes.
    stack: list[tuple[int, int]] = [(0, i) for i in reversed(index.positions[words[0]])]
    while stack:
        k, at = stack.pop()
        if (k, at) in visited:
            continue
        visited.add((k, at))
        if k == last_k:
            return True
        next_word = words[k + 1]
        stop = min(at + 2 + _TABLE_GAP, n_page)
        for j in range(at + 1, stop):
            # Next word, or a jump that leaves this line or cell: never mid-sentence.
            if page_words[j] == next_word and (j == at + 1 or cells[j] != cells[at]):
                if k + 1 == last_k:
                    return True
                if (k + 1, j) not in visited:
                    stack.append((k + 1, j))
    return False


def _contains(value: str, page: str | PageIndex) -> bool:
    """True when ``value`` appears verbatim (or wrapped across PDF table cells) on ``page``."""
    if not value.strip():
        return False
    needle = _key(value)
    if not needle:
        return False
    if isinstance(page, PageIndex):
        return needle in page.folded or _wrapped_in(needle.split(), page)
    return needle in _key(page) or _wrapped_in(needle.split(), page)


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
