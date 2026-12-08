"""Drop 5 verified unused legacy tables (companion_events, cards, reviews, prereqs, invitations) (#326).

Teams and memberships remain active (referenced by tasks.team_id FK, routes_tasks.py,
services.py, and K-12/account deletion safety invariants).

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
    op.drop_index("idx_reviews_user", table_name="reviews", if_exists=True)
    op.drop_index("idx_cards_user_due", table_name="cards", if_exists=True)
    op.drop_table("invitations")
    op.drop_table("reviews")
    op.drop_table("cards")
    op.drop_table("prereqs")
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
        "prereqs",
        sa.Column(
            "parent_id",
            sa.Text(),
            sa.ForeignKey("concepts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "child_id",
            sa.Text(),
            sa.ForeignKey("concepts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), server_default="strict", nullable=False),
        sa.Column("confidence", sa.Float(), server_default="1.0", nullable=False),
        sa.PrimaryKeyConstraint("parent_id", "child_id"),
    )
    op.create_table(
        "cards",
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "item_id",
            sa.Text(),
            sa.ForeignKey("items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("fsrs_state", sa.Text(), nullable=False),
        sa.Column("due_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "item_id"),
    )
    op.create_index("idx_cards_user_due", "cards", ["user_id", "due_at"])
    op.create_table(
        "reviews",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "item_id",
            sa.Text(),
            sa.ForeignKey("items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("answer_text", sa.Text(), nullable=True),
        sa.Column("hints_used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column(
            "reviewed_at",
            sa.Text(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("rating BETWEEN 1 AND 4"),
    )
    op.create_index("idx_reviews_user", "reviews", ["user_id", "reviewed_at"])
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
