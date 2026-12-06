"""Dedicated ai_formative stage assessment question bank table (#332).

Revision ID: 0028_formative_assessments
Revises: 0027_five_blocks
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0028_formative_assessments"
down_revision: str | None = "0027_five_blocks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "formative_assessments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "node_id",
            sa.String(length=36),
            sa.ForeignKey("roadmap_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("choices_json", sa.Text(), nullable=False),
        sa.Column("correct_index", sa.Integer(), nullable=False),
        sa.Column(
            "origin",
            sa.Text(),
            server_default="ai_formative",
            nullable=False,
        ),
        sa.Column("source_ref", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "source_id",
            sa.Text(),
            sa.ForeignKey("sources.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), server_default="", nullable=False),
        sa.Column("provider", sa.Text(), server_default="offline", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
        sa.CheckConstraint("correct_index >= 0", name="ck_formative_correct_index"),
        sa.CheckConstraint(
            "origin IN ('catalog', 'user_material', 'ai_formative')",
            name="ck_formative_origin",
        ),
        sa.CheckConstraint(
            "source_page IS NULL OR source_page >= 1",
            name="ck_formative_source_page",
        ),
        sa.CheckConstraint(
            "quote <> '' AND source_ref <> ''",
            name="ck_formative_citation",
        ),
    )
    op.create_index(
        "ix_formative_assessments_node_id", "formative_assessments", ["node_id"]
    )
    op.create_index(
        "ix_formative_assessments_user_id", "formative_assessments", ["user_id"]
    )
    op.create_index(
        "ix_formative_assessments_node_user",
        "formative_assessments",
        ["node_id", "user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_formative_assessments_node_user", table_name="formative_assessments")
    op.drop_index("ix_formative_assessments_user_id", table_name="formative_assessments")
    op.drop_index("ix_formative_assessments_node_id", table_name="formative_assessments")
    op.drop_table("formative_assessments")
