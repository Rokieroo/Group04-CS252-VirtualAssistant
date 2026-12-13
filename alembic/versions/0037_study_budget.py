"""Add weekly_hours and max_daily_minutes to users (#428).

Revision ID: 0037_study_budget
Revises: 0036_program_map_meta
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0037_study_budget"
down_revision: str | None = "0036_program_map_meta"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("weekly_hours", sa.Integer(), nullable=True))
    op.add_column("users", sa.Column("max_daily_minutes", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "max_daily_minutes")
    op.drop_column("users", "weekly_hours")
