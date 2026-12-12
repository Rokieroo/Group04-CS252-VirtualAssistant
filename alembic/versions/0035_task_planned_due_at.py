"""Remember the deadline the planner gave each task (#388).

A learner can move a task's deadline with ``PATCH /tasks/{id}``. Syllabus saves that
move a dated milestone must only retime deadlines the planner still owns, and the
task's own ``due_at`` cannot tell the two apart. ``planned_due_at`` is written only by
the planner, so a task whose ``due_at`` still equals it was not edited. Existing rows
stay NULL: their history is unknown, so their deadlines are left as they are.

Revision ID: 0035_task_planned_due_at
Revises: 0034_checkpoint_score_backfill
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0035_task_planned_due_at"
down_revision: str | None = "0034_checkpoint_score_backfill"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("planned_due_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_column("planned_due_at")
