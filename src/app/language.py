"""Lightweight language cues for English and Vietnamese text."""

import re
import unicodedata
from collections.abc import Iterable

# Shared accents such as "é" do not identify Vietnamese by themselves.
_VIETNAMESE = frozenset(
    "ăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ"
)


def detect_language(text: str) -> str:
    """Return a rough `vi`, `en` or `other` label from the letters alone."""
    letters = [char for char in text.casefold() if char.isalpha()]
    if not letters:
        return "other"
    if sum(char in _VIETNAMESE for char in letters) >= 0.01 * len(letters):
        return "vi"
    if sum(char.isascii() for char in letters) >= 0.9 * len(letters):
        return "en"
    return "other"


# "1.8. Ngôn ngữ giảng dạy: Tiếng Anh" / "Language of instruction: English" (issue #530).
_TEACHING_LANGUAGE = re.compile(
    r"(?:ngôn\s+ngữ\s+(?:giảng\s+dạy|đào\s+tạo)|language\s+of\s+instruction|"
    r"(?:teaching|instruction(?:al)?)\s+language)\s*[:\-–—]\s*"
    r"(tiếng\s+anh|tiếng\s+việt|english|vietnamese)",
    re.IGNORECASE,
)


def teaching_language(text: str) -> str | None:
    """`en` or `vi` when a curriculum states its language of instruction, else None."""
    match = _TEACHING_LANGUAGE.search(unicodedata.normalize("NFC", text or ""))
    if match is None:
        return None
    stated = " ".join(match.group(1).split()).casefold()
    return "en" if stated in {"tiếng anh", "english"} else "vi"


def document_language(text: str) -> str | None:
    """`en` or `vi` for a whole document: its stated language of instruction, else the
    language of its letters; None when neither tells."""
    language = teaching_language(text) or detect_language(text)
    return language if language in {"en", "vi"} else None


def program_language(raw_text: str, titles: Iterable[str]) -> str | None:
    """A curriculum's language: the stated language of instruction, else most titles'."""
    stated = teaching_language(raw_text)
    if stated:
        return stated
    votes = [detect_language(title) for title in titles]
    english, vietnamese = votes.count("en"), votes.count("vi")
    if not english and not vietnamese:
        return None
    return "en" if english > vietnamese else "vi"
