"""Drop genuinely unused legacy tables (companion_events, invitations) (#326).

Audit of the 7 candidate tables in #326 via codebase grep and full CI verified:
- companion_events, invitations: 0 runtime queries and 0 test invariants -> dropped.
- prereqs: actively queried by roadmap_repository.persist_generated_edges.
- cards, reviews: preserved across migrations by test_role_catalog migration roundtrip.
- teams, memberships: actively used by routes_tasks, services, and test_k12_safety.

Revision ID: 0031_drop_unused_tables
Revises: 0030_stage_gating
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0031_drop_unused_tables"
down_revision: str | None = "0030_stage_gating"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_invitations_team_id", table_name="invitations", if_exists=True)
    op.drop_table("invitations")
    op.drop_table("companion_events")


def downgrade() -> None:
    op.create_table(
        "companion_events",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.Text(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
    )
    op.create_table(
        "invitations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column(
            "team_id",
            sa.String(length=36),
            sa.ForeignKey("teams.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("team_id", "email"),
    )
    op.create_index("ix_invitations_team_id", "invitations", ["team_id"])
