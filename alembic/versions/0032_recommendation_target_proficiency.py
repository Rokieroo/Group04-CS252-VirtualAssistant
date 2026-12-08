"""Persist target_proficiency on cached recommendations for stale-target invalidation (#390).

Revision ID: 0032_recommendation_target_proficiency
Revises: 0031_drop_unused_tables
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0032_recommendation_target_proficiency"
down_revision: str | None = "0031_drop_unused_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "recommendations",
        sa.Column("target_proficiency", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("recommendations", "target_proficiency")
