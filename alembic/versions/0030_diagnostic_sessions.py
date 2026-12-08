"""Diagnostic onboarding sessions for Goal -> Level -> Program Map (#330).

Revision ID: 0030_diagnostic_sessions
Revises: 0029_stage_gating
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0030_diagnostic_sessions"
down_revision: str | None = "0029_stage_gating"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "diagnostic_sessions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("track", sa.Text(), server_default="it_cs", nullable=False),
        sa.Column("goal_text", sa.Text(), nullable=False),
        sa.Column("self_level", sa.Text(), server_default="basic", nullable=False),
        sa.Column("weekly_hours", sa.Integer(), server_default="6", nullable=False),
        sa.Column("target_deadline", sa.Text(), nullable=True),
        sa.Column("questions_json", sa.Text(), server_default="[]", nullable=False),
        sa.Column("answers_json", sa.Text(), nullable=True),
        sa.Column("summary_json", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), server_default="offline", nullable=False),
        sa.Column("fallback_reason", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("track IN ('it_cs', 'k12_vn')", name="ck_diagnostic_track"),
        sa.CheckConstraint(
            "self_level IN ('basic', 'intermediate', 'advanced')",
            name="ck_diagnostic_self_level",
        ),
    )
    op.create_index(
        "ix_diagnostic_sessions_user_id",
        "diagnostic_sessions",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_diagnostic_sessions_user_id", table_name="diagnostic_sessions")
    op.drop_table("diagnostic_sessions")
