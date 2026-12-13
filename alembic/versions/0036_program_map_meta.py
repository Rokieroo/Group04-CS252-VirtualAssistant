"""Add program metadata to users and semester to course_info (#426).

Revision ID: 0036_program_map_meta
Revises: 0035_task_planned_due_at
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0036_program_map_meta"
down_revision: str | None = "0035_task_planned_due_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("program_name", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("program_source_file", sa.Text(), nullable=True))
    op.add_column("course_info", sa.Column("semester", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("course_info") as batch:
        batch.drop_column("semester")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("program_source_file")
        batch.drop_column("program_name")
