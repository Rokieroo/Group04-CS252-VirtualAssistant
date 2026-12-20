"""Backfill courses.language from syllabi.raw_text (#558).

Existing courses created without an explicit language defaulted to ``vi`` even when
their syllabus is written or taught in English. This data repair inspects each
course's latest syllabus (plain text or parsed JSON) using the same stated-language
and letter-frequency rules as ``app.language.infer_syllabus_language`` and aligns
``courses.language`` (and matching ``course_info.language`` rows) on both SQLite
and PostgreSQL.

Revision ID: 0051_course_language_backfill
Revises: 0050_rate_limit_global_idx
Create Date: 2026-12-20
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "0051_course_language_backfill"
down_revision: str | None = "0050_rate_limit_global_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirrors app.language without importing application code in a migration.
_VIETNAMESE = frozenset(
    "ăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ"
)
_TEACHING_LANGUAGE = re.compile(
    r"(?:ngôn\s+ngữ\s+(?:giảng\s+dạy|đào\s+tạo)|language\s+of\s+instruction|"
    r"(?:teaching|instruction(?:al)?)\s+language)\s*[:\-–—]\s*"
    r"(tiếng\s+anh|tiếng\s+việt|english|vietnamese)",
    re.IGNORECASE,
)


def _detect_language(text: str) -> str:
    letters = [char for char in text.casefold() if char.isalpha()]
    if not letters:
        return "other"
    if sum(char in _VIETNAMESE for char in letters) >= 0.01 * len(letters):
        return "vi"
    if sum(char.isascii() for char in letters) >= 0.9 * len(letters):
        return "en"
    return "other"


def _teaching_language(text: str) -> str | None:
    match = _TEACHING_LANGUAGE.search(unicodedata.normalize("NFC", text or ""))
    if match is None:
        return None
    stated = " ".join(match.group(1).split()).casefold()
    return "en" if stated in {"tiếng anh", "english"} else "vi"


def _unwrap_value(raw: object) -> str:
    if isinstance(raw, dict):
        raw = raw.get("value")
    return raw.strip() if isinstance(raw, str) else ""


def _infer_syllabus_language(raw_text: str | None) -> str | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            course = (
                parsed.get("course_info")
                if isinstance(parsed.get("course_info"), dict)
                else parsed.get("course")
            )
            parts: list[str] = []
            if isinstance(course, dict):
                lang = _unwrap_value(course.get("language")).lower()
                if lang in {"vi", "en"}:
                    return lang
                for key in ("title", "description"):
                    val = _unwrap_value(course.get(key))
                    if val:
                        parts.append(val)

            primary = ""
            for key in ("original_text", "raw_text", "text"):
                val = parsed.get(key)
                if isinstance(val, str) and val.strip():
                    primary = val.strip()
                    break

            weeks = parsed.get("weeks")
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
                rows = parsed.get(key)
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if isinstance(row, dict):
                        val = _unwrap_value(
                            row.get("description") or row.get("text") or row.get("title")
                        )
                    elif isinstance(row, str):
                        val = row.strip()
                    else:
                        val = ""
                    if val:
                        parts.append(val)

            structured = "\n".join(parts)
            for sample in (primary, structured):
                if sample:
                    stated = _teaching_language(sample)
                    if stated in {"vi", "en"}:
                        return stated
            for sample in (primary, structured):
                if sample:
                    detected = _detect_language(sample)
                    if detected in {"vi", "en"}:
                        return detected
            return None

    stated = _teaching_language(text)
    if stated in {"vi", "en"}:
        return stated
    detected = _detect_language(text)
    return detected if detected in {"vi", "en"} else None


_BATCH_SIZE = 500


def _flush_batch(bind: sa.Connection, course_ids: list[str]) -> None:
    if not course_ids:
        return
    params = [{"lang": "en", "cid": cid} for cid in course_ids]
    bind.execute(
        sa.text(
            "UPDATE courses SET language = :lang "
            "WHERE id = :cid AND (language IS NULL OR language = 'vi')"
        ),
        params,
    )
    bind.execute(
        sa.text(
            "UPDATE course_info SET language = :lang "
            "WHERE course_id = :cid AND (language IS NULL OR language = 'vi')"
        ),
        params,
    )
    course_ids.clear()


def _backfill_course_languages(bind: sa.Connection | None = None) -> None:
    if bind is None:
        if context.is_offline_mode() or op.get_context().as_sql:
            op.execute(
                "-- Skipped courses.language backfill (0051) in offline SQL mode. "
                "Run `alembic upgrade head` online, or call "
                "_backfill_course_languages(connection) inside a transaction."
            )
            return
        bind = op.get_bind()

    query = sa.text(
        """
        WITH ranked_syllabi AS (
            SELECT
                s.course_id,
                s.raw_text,
                ROW_NUMBER() OVER (
                    PARTITION BY s.course_id
                    ORDER BY s.created_at DESC, s.id DESC
                ) AS rn
            FROM syllabi s
            INNER JOIN courses c ON c.id = s.course_id
            WHERE (c.language IS NULL OR c.language = 'vi')
              AND s.raw_text IS NOT NULL
              AND TRIM(s.raw_text) != ''
        )
        SELECT course_id, raw_text
        FROM ranked_syllabi
        WHERE rn = 1
        """
    )

    to_update: list[str] = []
    with bind.execute(query) as result:
        while rows := result.fetchmany(_BATCH_SIZE):
            for course_id, raw_text in rows:
                if _infer_syllabus_language(raw_text) == "en":
                    to_update.append(course_id)

    batch: list[str] = []
    for course_id in to_update:
        batch.append(course_id)
        if len(batch) >= _BATCH_SIZE:
            _flush_batch(bind, batch)
    _flush_batch(bind, batch)


def upgrade() -> None:
    _backfill_course_languages()


def downgrade() -> None:
    # Data repair migration; original defaulted languages cannot be distinguished from explicit ones.
    pass
