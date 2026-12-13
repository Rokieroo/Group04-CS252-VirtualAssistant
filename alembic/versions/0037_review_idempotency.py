"""Add idempotency_key and result_json to review_logs (#431).

Revision ID: 0037_review_idempotency
Revises: 0036_program_map_meta
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0037_review_idempotency"
down_revision: str | None = "0036_program_map_meta"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "review_logs",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "review_logs",
        sa.Column("result_json", sa.Text(), nullable=True),
    )
    op.create_index(
        "ux_review_logs_user_idempotency",
        "review_logs",
        ["user_id", "idempotency_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_review_logs_user_idempotency", table_name="review_logs")
    op.drop_column("review_logs", "result_json")
    op.drop_column("review_logs", "idempotency_key")
