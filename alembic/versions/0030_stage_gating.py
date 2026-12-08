"""Stage gating, study timestamps, best test score, and status event log (#323).

Revision ID: 0030_stage_gating
Revises: 0029_formative_assessments
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0030_stage_gating"
down_revision: str | None = "0029_formative_assessments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "courses",
        sa.Column("gating_mode", sa.Text(), server_default="strict", nullable=False),
    )
    op.add_column(
        "roadmap_nodes",
        sa.Column("status", sa.Text(), server_default="available", nullable=False),
    )
    op.add_column(
        "roadmap_nodes",
        sa.Column("best_test_score", sa.Float(), nullable=True),
    )
    op.add_column(
        "roadmap_nodes",
        sa.Column("material_opened_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "node_status_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "node_id",
            sa.String(length=36),
            sa.ForeignKey("roadmap_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.Text(), nullable=True),
        sa.Column("to_status", sa.Text(), nullable=False),
        sa.Column("score_pct", sa.Float(), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("reason", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
    )
    op.create_index("ix_node_status_events_node_id", "node_status_events", ["node_id"])
    op.create_index("ix_node_status_events_user_id", "node_status_events", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_node_status_events_user_id", table_name="node_status_events")
    op.drop_index("ix_node_status_events_node_id", table_name="node_status_events")
    op.drop_table("node_status_events")
    op.drop_column("roadmap_nodes", "material_opened_at")
    op.drop_column("roadmap_nodes", "best_test_score")
    op.drop_column("roadmap_nodes", "status")
    op.drop_column("courses", "gating_mode")
