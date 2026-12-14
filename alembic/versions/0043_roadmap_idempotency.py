"""Add idempotency_key to roadmaps (#436).

Revision ID: 0043_roadmap_idempotency
Revises: 0042_prepared_course_enroll
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0043_roadmap_idempotency"
down_revision: str | None = "0042_prepared_course_enroll"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "roadmaps",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "ux_roadmaps_user_idempotency",
        "roadmaps",
        ["user_id", "idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_roadmaps_user_idempotency", table_name="roadmaps")
    op.drop_column("roadmaps", "idempotency_key")
