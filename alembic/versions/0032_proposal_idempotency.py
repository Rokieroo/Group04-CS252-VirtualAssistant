"""Add snapshot_hash and applied_result_json to roadmap_proposals (#375).

Revision ID: 0032_proposal_idempotency
Revises: 0031_roadmap_proposals
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0032_proposal_idempotency"
down_revision: str | None = "0031_roadmap_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "roadmap_proposals",
        sa.Column("snapshot_hash", sa.Text(), nullable=True),
    )
    op.add_column(
        "roadmap_proposals",
        sa.Column("applied_result_json", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("roadmap_proposals", "applied_result_json")
    op.drop_column("roadmap_proposals", "snapshot_hash")
