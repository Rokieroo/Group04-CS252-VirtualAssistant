"""Persist stage assessment submission payloads on node_status_events (#504).

Revision ID: 0047_stage_submission_history
Revises: 0046_unknown_login_lockouts
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0047_stage_submission_history"
down_revision: str | None = "0046_unknown_login_lockouts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "node_status_events",
        sa.Column("result_json", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("node_status_events", "result_json")
