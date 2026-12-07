"""five blocks: course_info, course_textbooks, course_prereqs, origin split, resource level (#321).

Revision ID: 0027_five_blocks
Revises: 0026_today_and_query_indexes
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0027_five_blocks"
down_revision: str | None = "0026_today_and_query_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("courses", sa.Column("code", sa.Text(), nullable=True))
    op.add_column(
        "courses",
        sa.Column("origin", sa.Text(), server_default="syllabus_import", nullable=False),
    )

    op.add_column("syllabi", sa.Column("input_type", sa.Text(), nullable=True))
    op.add_column("syllabi", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("syllabi", sa.Column("guidance_message", sa.Text(), nullable=True))

    op.add_column("learning_outcomes", sa.Column("source_page", sa.Integer(), nullable=True))

    op.add_column("assessments", sa.Column("kind", sa.Text(), nullable=True))
    op.add_column("assessments", sa.Column("due_date", sa.Text(), nullable=True))
    op.add_column("assessments", sa.Column("resolved_week", sa.Integer(), nullable=True))
    op.add_column("assessments", sa.Column("source_page", sa.Integer(), nullable=True))

    op.add_column(
        "roadmap_nodes",
        sa.Column("origin", sa.Text(), server_default="syllabus", nullable=False),
    )
    op.add_column("roadmap_nodes", sa.Column("source_page", sa.Integer(), nullable=True))

    op.add_column("resources", sa.Column("proficiency_level", sa.Text(), nullable=True))

    op.create_table(
        "course_info",
        sa.Column(
            "course_id",
            sa.Text(),
            sa.ForeignKey("courses.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "syllabus_id",
            sa.String(36),
            sa.ForeignKey("syllabi.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("code", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), server_default="", nullable=False),
        sa.Column("credits", sa.Float(), nullable=True),
        sa.Column("language", sa.Text(), server_default="vi", nullable=False),
        sa.Column("term_start", sa.Text(), nullable=True),
        sa.Column("term_end", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("source_page", sa.Integer(), nullable=True),
    )

    op.create_table(
        "course_textbooks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "course_id",
            sa.Text(),
            sa.ForeignKey("courses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "syllabus_id",
            sa.String(36),
            sa.ForeignKey("syllabi.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("authors", sa.Text(), server_default="", nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=True),
    )
    op.create_index("ix_course_textbooks_course_id", "course_textbooks", ["course_id"])
    op.create_index("ix_course_textbooks_syllabus_id", "course_textbooks", ["syllabus_id"])

    op.create_table(
        "course_prereqs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "parent_course_id",
            sa.Text(),
            sa.ForeignKey("courses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "child_course_id",
            sa.Text(),
            sa.ForeignKey("courses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), server_default="", nullable=False),
        sa.Column("origin", sa.Text(), server_default="user", nullable=False),
        sa.Column("confidence", sa.Float(), server_default="1.0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint("parent_course_id", "child_course_id", name="uq_course_prereqs_pair"),
        sa.CheckConstraint(
            "parent_course_id <> child_course_id", name="ck_course_prereqs_no_self_loop"
        ),
        sa.CheckConstraint(
            "origin IN ('curriculum_seed', 'llm_inferred', 'user', 'llm', 'curriculum')",
            name="ck_course_prereqs_origin",
        ),
    )
    op.create_index("ix_course_prereqs_parent_course_id", "course_prereqs", ["parent_course_id"])
    op.create_index("ix_course_prereqs_child_course_id", "course_prereqs", ["child_course_id"])


def downgrade() -> None:
    op.drop_index("ix_course_prereqs_child_course_id", table_name="course_prereqs")
    op.drop_index("ix_course_prereqs_parent_course_id", table_name="course_prereqs")
    op.drop_table("course_prereqs")

    op.drop_index("ix_course_textbooks_syllabus_id", table_name="course_textbooks")
    op.drop_index("ix_course_textbooks_course_id", table_name="course_textbooks")
    op.drop_table("course_textbooks")

    op.drop_table("course_info")

    op.drop_column("resources", "proficiency_level")
    op.drop_column("roadmap_nodes", "source_page")
    op.drop_column("roadmap_nodes", "origin")
    op.drop_column("assessments", "source_page")
    op.drop_column("assessments", "resolved_week")
    op.drop_column("assessments", "due_date")
    op.drop_column("assessments", "kind")
    op.drop_column("learning_outcomes", "source_page")
    op.drop_column("syllabi", "guidance_message")
    op.drop_column("syllabi", "confidence")
    op.drop_column("syllabi", "input_type")
    op.drop_column("courses", "origin")
    op.drop_column("courses", "code")
