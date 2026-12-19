"""Add rate_limit_events table for per-user heavy LLM rate limiting (#550).

Revision ID: 0049_rate_limit_events
Revises: 0048_user_language
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0049_rate_limit_events"
down_revision: str | None = "0048_user_language"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("bucket", sa.String(length=40), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_rate_limit_events_user_bucket_created",
        "rate_limit_events",
        ["user_id", "bucket", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_rate_limit_events_user_bucket_created", table_name="rate_limit_events"
    )
    op.drop_table("rate_limit_events")
