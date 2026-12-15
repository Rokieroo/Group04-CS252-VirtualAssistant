"""Core data models, anchor extraction, and text-matching helpers for syllabus previews."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime

from app.syllabus.classifier import InputType
from app.syllabus.extract import _HEADING_SEPARATOR_RE

PROMPT_VERSION = "syllabus_v3"
_MAX_CHARS = 120_000

_WEEK = re.compile(r"(?:week|tuần)\s*(\d{1,2})(?!\d)", re.IGNORECASE)
_DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})\b")
_PERCENT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
# CK ("chuẩn kiến thức") is how VNU-HUS syllabi number their course outcomes.
# "LO1" counts only in upper case, so the Vietnamese word "lo" is not a code.
_CLO = re.compile(r"\b(?:(?i:CLO|CK)|LO)\s*\d+\b")
_LEADING_BULLET = r"(?:[-−–—•*·▪◦●○\uf0b7\uf02d\uf0a7]\s*)?"
# Real syllabi without week numbers still list their units in teaching order.
_UNIT_LINE = re.compile(
    rf"^\s*{_LEADING_BULLET}(chương|chapter|chủ\s*đề|lecture|session|unit|bài)"
    r"\s+(\d{1,2}[a-z]?(?:-[a-z]+)?|[ivxlc]+)\s*[.:)\-–]\s*(.+)$",
    re.IGNORECASE,
)


class InvalidSyllabusResponse(ValueError):
    code = "invalid_llm_response"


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


# The model writes straight quotes where the document has curly ones ("two’s").
_QUOTES = str.maketrans({"’": "'", "‘": "'", "‛": "'", "´": "'", "`": "'", "“": '"', "”": '"', "„": '"'})
# A PDF table wraps a cell over several lines and the text extractor interleaves the
# other columns' cells: "…công cụ của Giải\nCLO1 | tích II. | PLO1" (HUST MI1122).
# A value of at least _MIN_WRAPPED_WORDS words still counts as written when its words
# appear in order, adjacent within a line or cell, and jumping only across a line
# break or a cell boundary, over at most _TABLE_GAP words of other cells.
_TABLE_GAP = 10  # a wrapped cell next to a long notes cell: 8 words in MI1122
_MIN_WRAPPED_WORDS = 3
_LAYOUT_BREAK = re.compile(r"[\n|]")


def _key(value: str) -> str:
    # A table's cell boundary (" | " in extracted PDF text) and heading separator
    # punctuation (":" vs "." vs "-") are layout, not content (#291, #442).
    folded = unicodedata.normalize("NFKC", value).translate(_QUOTES).replace("|", " ").casefold()
    folded = _HEADING_SEPARATOR_RE.sub(" ", folded)
    return " ".join(folded.split())


def _contains(value: str, page: str) -> bool:
    if not value.strip():
        return False
    return _key(value) in _key(page) or _wrapped_in(_key(value).split(), page)


def _wrapped_in(words: list[str], page: str) -> bool:
    """``words`` on ``page`` read across the cells a table layout put between them."""
    if len(words) < _MIN_WRAPPED_WORDS:
        return False
    page_words: list[str] = []
    cell: list[int] = []  # which line or cell each page word is in
    for index, part in enumerate(_LAYOUT_BREAK.split(page)):
        part_words = _key(part).split()
        page_words += part_words
        cell += [index] * len(part_words)
    failed: set[tuple[int, int]] = set()

    def from_here(k: int, at: int) -> bool:  # words[k] is at page_words[at]
        if k == len(words) - 1:
            return True
        if (k, at) in failed:
            return False
        stop = min(at + 2 + _TABLE_GAP, len(page_words))
        for j in range(at + 1, stop):
            # Next word, or a jump that leaves this line or cell: never mid-sentence.
            if (
                page_words[j] == words[k + 1]
                and (j == at + 1 or cell[j] != cell[at])
                and from_here(k + 1, j)
            ):
                return True
        failed.add((k, at))
        return False

    return any(word == words[0] and from_here(0, i) for i, word in enumerate(page_words))


# Where the model joins a chapter with its sections into one topic: "Chương 1: Family Life
# - Bài 4: Speaking …", "Chủ đề 1. Dao động (Dao động điều hòa; …)", "Chương 0. Kiến thức
# chuẩn bị: Trường số phức, Đa thức" (14/12 test report, live Gemini on K-12 and HUS).
_PIECE_BREAK = re.compile(r"\s+[-–—]\s+|:\s+|;\s*|,\s+|\s*\(|\)\s*")
_PIECE_TRIM = " \t,;:-–—()."
_LESSON_LENGTH = re.compile(r"\d+\s*(?:tiết|t|periods?|hours?|giờ|h)", re.IGNORECASE)


def grounded_pieces(value: str, pages: list[str]) -> list[str]:
    """The longest runs of ``value`` written on one of ``pages``, split where the model
    joined them; a lone count ("2 tiết") or one word is not a topic of its own."""
    cuts = [0, *(i for m in _PIECE_BREAK.finditer(value) for i in (m.start(), m.end())), len(value)]
    spans = [(cuts[i], cuts[i + 1]) for i in range(0, len(cuts), 2) if cuts[i] < cuts[i + 1]]
    pieces: list[str] = []
    i = 0
    while i < len(spans):
        for j in range(len(spans) - 1, i - 1, -1):
            piece = value[spans[i][0]:spans[j][1]].strip(_PIECE_TRIM)
            if piece.count("(") > piece.count(")"):  # "Bài 4: … (2 tiết" ends at its ")"
                piece += ")"
            if (
                len(piece.split()) >= 2
                and not _LESSON_LENGTH.fullmatch(piece)
                and any(_contains(piece, page) for page in pages)
            ):
                if piece not in pieces:
                    pieces.append(piece)
                i = j + 1
                break
        else:
            i += 1
    return pieces


def _check_pages(pages: list[str]) -> None:
    if not isinstance(pages, list) or not pages or not all(isinstance(page, str) for page in pages):
        raise ValueError("Provide a nonempty list of page strings")
    if sum(len(page) for page in pages) > _MAX_CHARS:
        raise ValueError("Syllabus exceeds the 120000-character parsing limit")
