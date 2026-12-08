"""Persisted roadmap personalization proposals (#331).

Revision ID: 0031_roadmap_proposals
Revises: 0030_diagnostic_sessions
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0031_roadmap_proposals"
down_revision: str | None = "0030_diagnostic_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "roadmap_proposals",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "roadmap_id",
            sa.String(length=36),
            sa.ForeignKey("roadmaps.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "course_id",
            sa.Text(),
            sa.ForeignKey("courses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("weekly_hours", sa.Integer(), server_default="6", nullable=False),
        sa.Column("target_goal", sa.Text(), server_default="", nullable=False),
        sa.Column("current_level", sa.Text(), server_default="basic", nullable=False),
        sa.Column("summary", sa.Text(), server_default="", nullable=False),
        sa.Column("changes_json", sa.Text(), server_default="[]", nullable=False),
        sa.Column("accepted_indices_json", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), server_default="offline", nullable=False),
        sa.Column("fallback_reason", sa.Text(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "current_level IN ('basic', 'intermediate', 'advanced')",
            name="ck_proposal_level",
        ),
    )
    op.create_index(
        "ix_roadmap_proposals_course_id",
        "roadmap_proposals",
        ["course_id"],
    )
    op.create_index(
        "ix_roadmap_proposals_user_id",
        "roadmap_proposals",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_roadmap_proposals_user_id", table_name="roadmap_proposals")
    op.drop_index("ix_roadmap_proposals_course_id", table_name="roadmap_proposals")
    op.drop_table("roadmap_proposals")
