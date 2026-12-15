"""Add unknown_login_lockouts for cross-worker unknown-email lockouts (#488).

Revision ID: 0046_unknown_login_lockouts
Revises: 0045_notification_roadmap
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0046_unknown_login_lockouts"
down_revision: str | None = "0045_notification_roadmap"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "unknown_login_lockouts",
        sa.Column("email_hash", sa.String(length=64), primary_key=True),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
    )
    op.create_index(
        "ix_unknown_login_lockouts_updated_at",
        "unknown_login_lockouts",
        ["updated_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_unknown_login_lockouts_updated_at",
        table_name="unknown_login_lockouts",
    )
    op.drop_table("unknown_login_lockouts")
