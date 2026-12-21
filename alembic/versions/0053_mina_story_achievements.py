"""Add mina_story_choices and mina_achievements tables.

Revision ID: 0053_mina_story_achievements
Revises: 0052_course_title_backfill
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0053_mina_story_achievements"
down_revision: str | None = "0052_course_title_backfill"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mina_story_choices",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("route", sa.String(length=16), nullable=False),
        sa.Column("chapter_id", sa.String(length=40), nullable=False),
        sa.Column("beat_id", sa.String(length=64), nullable=False),
        sa.Column("choice_id", sa.String(length=64), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "user_id",
            "route",
            "beat_id",
            name="uq_mina_story_choices_user_route_beat",
        ),
    )
    op.create_index(
        "ix_mina_story_choices_user_route",
        "mina_story_choices",
        ["user_id", "route"],
    )

    op.create_table(
        "mina_achievements",
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("achievement_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "unlocked_at",
            sa.DateTime(),
            server_default=sa.func.current_timestamp(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("mina_achievements")
    op.drop_index("ix_mina_story_choices_user_route", table_name="mina_story_choices")
    op.drop_table("mina_story_choices")
