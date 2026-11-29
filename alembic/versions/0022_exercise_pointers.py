"""exercise_pointers: where a source's own exercises are, and learners' self-assessments (#227).

A pointer has no prompt, choice or answer column, and is retired rather than deleted
so its reviews survive. ``pointer_reviews`` is the review log of those
self-assessments; each row carries the FSRS card it leaves.

Revision ID: 0022_exercise_pointers
Revises: 0021_exercise_quote_offsets
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0022_exercise_pointers"
down_revision: str | None = "0021_exercise_quote_offsets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "exercise_pointers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("exercises", sa.Text(), nullable=False),
        sa.Column("license", sa.Text(), nullable=False),
        sa.Column("no_ai_ingest", sa.Boolean(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(), nullable=True),
        sa.Column("failed_checks", sa.Integer(), nullable=False),
        sa.Column(
            "created_by",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("retired_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "exercise_pointer_subjects",
        sa.Column(
            "pointer_id",
            sa.String(36),
            sa.ForeignKey("exercise_pointers.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("subject_id", sa.Text(), sa.ForeignKey("subjects.id"), primary_key=True),
    )
    op.create_table(
        "pointer_reviews",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "pointer_id",
            sa.String(36),
            sa.ForeignKey("exercise_pointers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column(
            "node_id",
            sa.String(36),
            sa.ForeignKey("roadmap_nodes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(), nullable=False),
        sa.Column("due_at", sa.DateTime(), nullable=False),
        sa.Column("stability", sa.Float(), nullable=False),
        sa.Column("difficulty", sa.Float(), nullable=False),
        sa.Column("state", sa.Integer(), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.CheckConstraint("rating BETWEEN 1 AND 4", name="ck_pointer_review_rating"),
        sa.UniqueConstraint(
            "user_id", "pointer_id", "number", name="uq_pointer_review_number"
        ),
    )


def downgrade() -> None:
    op.drop_table("pointer_reviews")
    op.drop_table("exercise_pointer_subjects")
    op.drop_table("exercise_pointers")
