"""Enrollment in Library prepared courses, kept per learner (#430).

Revision ID: 0042_prepared_course_enroll
Revises: 0041_review_idempotency
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0042_prepared_course_enroll"
down_revision: str | None = "0041_review_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "prepared_course_enrollments",
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("prepared_course_id", sa.String(length=100), nullable=False),
        sa.Column("enrolled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "prepared_course_id"),
    )


def downgrade() -> None:
    op.drop_table("prepared_course_enrollments")
