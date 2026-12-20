"""Lightweight language cues for English and Vietnamese text."""

import json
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


def _unwrap_value(raw: object) -> str:
    if isinstance(raw, dict):
        raw = raw.get("value")
    return raw.strip() if isinstance(raw, str) else ""


def _syllabus_text_samples(doc: dict) -> tuple[str | None, str, str]:
    """Return ``(explicit_lang, primary_text, structured_text)`` from parsed syllabus JSON."""
    course = doc.get("course_info") if isinstance(doc.get("course_info"), dict) else doc.get("course")
    explicit: str | None = None
    parts: list[str] = []
    if isinstance(course, dict):
        lang = _unwrap_value(course.get("language")).lower()
        if lang in {"vi", "en"}:
            explicit = lang
        for key in ("title", "description"):
            val = _unwrap_value(course.get(key))
            if val:
                parts.append(val)

    primary = ""
    for key in ("original_text", "raw_text", "text"):
        val = doc.get(key)
        if isinstance(val, str) and val.strip():
            primary = val.strip()
            break
    if not primary:
        raw_pages = doc.get("source_pages")
        page_texts: list[str] = []
        if isinstance(raw_pages, dict):
            page_texts = [
                val.strip()
                for val in raw_pages.values()
                if isinstance(val, str) and val.strip()
            ]
        elif isinstance(raw_pages, list):
            page_texts = [
                val.strip()
                for val in raw_pages
                if isinstance(val, str) and val.strip()
            ]
        if page_texts:
            primary = "\n".join(page_texts)

    weeks = doc.get("weeks")
    if isinstance(weeks, list):
        for week in weeks:
            if not isinstance(week, dict):
                continue
            topics = week.get("topics")
            if isinstance(topics, list):
                for topic in topics:
                    if isinstance(topic, dict):
                        val = _unwrap_value(topic.get("title"))
                    elif isinstance(topic, str):
                        val = topic.strip()
                    else:
                        val = ""
                    if val:
                        parts.append(val)

    for key in ("learning_outcomes", "outcomes"):
        rows = doc.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict):
                val = _unwrap_value(row.get("description") or row.get("text") or row.get("title"))
            elif isinstance(row, str):
                val = row.strip()
            else:
                val = ""
            if val:
                parts.append(val)

    return explicit, primary, "\n".join(parts)


def infer_syllabus_language(raw_text: str | None) -> str | None:
    """Infer ``en`` or ``vi`` from plain syllabus text or parsed syllabus JSON (#558).

    Explicit course language and stated language of instruction (``teaching_language``)
    take precedence over letter-frequency detection (``detect_language``).
    """
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            explicit, primary, structured = _syllabus_text_samples(parsed)
            if explicit in {"vi", "en"}:
                return explicit
            for sample in (primary, structured):
                if sample:
                    stated = teaching_language(sample)
                    if stated in {"vi", "en"}:
                        return stated
            for sample in (primary, structured):
                if sample:
                    detected = document_language(sample)
                    if detected is not None:
                        return detected
            return None
    return document_language(text)
