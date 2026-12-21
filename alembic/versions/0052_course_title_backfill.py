"""Give courses named after their uploaded file the title read from the syllabus (#582).

Revision ID: 0052_course_title_backfill
Revises: 0051_course_language_backfill
"""

import re

import sqlalchemy as sa

from alembic import op

revision = "0052_course_title_backfill"
down_revision = "0051_course_language_backfill"
branch_labels = None
depends_on = None


def _title_from_file(file_name: str) -> str:
    """The name the upload screen gave a course (ui/src/night/screens/entry/pipeline.ts)."""
    base = re.sub(r"\.[^.]+$", "", file_name)
    base = re.sub(r"\s+", " ", re.sub(r"[_\-.]+", " ", base)).strip()
    return base[:118] + "…" if len(base) > 120 else base


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT DISTINCT c.id, c.title, ci.title, s.file_name
            FROM courses c
            INNER JOIN course_info ci ON ci.course_id = c.id
            INNER JOIN sources s ON s.course_id = c.id
            WHERE TRIM(ci.title) != '' AND ci.title != c.title
            """
        )
    ).all()
    # Only a title that still equals the file name: one the learner chose is never touched.
    titles = {
        course_id: parsed.strip()[:200]
        for course_id, current, parsed, file_name in rows
        if parsed and parsed.strip() and current == _title_from_file(file_name or "")
    }
    for course_id, title in titles.items():
        bind.execute(
            sa.text("UPDATE courses SET title = :title WHERE id = :id"),
            {"title": title, "id": course_id},
        )


def downgrade() -> None:
    # Data repair: the file-name titles are not kept.
    pass
