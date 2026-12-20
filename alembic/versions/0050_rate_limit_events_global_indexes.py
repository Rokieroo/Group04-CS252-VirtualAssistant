"""Index rate_limit_events for shared-quota counts and pruning (#553).

The per-user index from 0049 starts with user_id, so the LLM_DAILY_QUOTA
queries (one bucket for everyone, or every bucket) and the 24 h prune had to
scan the table.

Revision ID: 0050_rate_limit_global_idx
Revises: 0049_rate_limit_events
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0050_rate_limit_global_idx"
down_revision: str | None = "0049_rate_limit_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_rate_limit_events_bucket_created",
        "rate_limit_events",
        ["bucket", "created_at"],
    )
    op.create_index(
        "ix_rate_limit_events_created",
        "rate_limit_events",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_rate_limit_events_created", table_name="rate_limit_events")
    op.drop_index(
        "ix_rate_limit_events_bucket_created", table_name="rate_limit_events"
    )
