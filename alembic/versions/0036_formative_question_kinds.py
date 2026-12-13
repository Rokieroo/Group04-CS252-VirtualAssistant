"""Support multiple formative question kinds and written answer keys.

Extends ``formative_assessments`` with ``kind`` (``multiple_choice``, ``true_false``,
``fill_blank``, ``short_answer``) and ``expected_answer``, and relaxes ``correct_index``
to nullable for non-choice kinds while preserving strict DB-level answer-key integrity.

Revision ID: 0036_formative_question_kinds
Revises: 0035_task_planned_due_at
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0036_formative_question_kinds"
down_revision: str | None = "0035_task_planned_due_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KIND_CHECK = "kind IN ('multiple_choice', 'true_false', 'fill_blank', 'short_answer')"
_ANSWER_KEY_CHECK = (
    "(kind IN ('multiple_choice', 'true_false') AND correct_index IS NOT NULL AND correct_index >= 0) "
    "OR (kind IN ('fill_blank', 'short_answer') AND correct_index IS NULL "
    "AND expected_answer IS NOT NULL AND expected_answer <> '')"
)


def upgrade() -> None:
    with op.batch_alter_table("formative_assessments") as batch:
        batch.drop_constraint("ck_formative_correct_index", type_="check")
        batch.add_column(
            sa.Column(
                "kind",
                sa.Text(),
                server_default="multiple_choice",
                nullable=False,
            )
        )
        batch.add_column(sa.Column("expected_answer", sa.Text(), nullable=True))
        batch.alter_column(
            "correct_index",
            existing_type=sa.Integer(),
            nullable=True,
        )
        batch.create_check_constraint("ck_formative_kind", _KIND_CHECK)
        batch.create_check_constraint("ck_formative_answer_key", _ANSWER_KEY_CHECK)


def downgrade() -> None:
    op.execute("DELETE FROM formative_assessments WHERE correct_index IS NULL")
    with op.batch_alter_table("formative_assessments") as batch:
        batch.drop_constraint("ck_formative_answer_key", type_="check")
        batch.drop_constraint("ck_formative_kind", type_="check")
        batch.alter_column(
            "correct_index",
            existing_type=sa.Integer(),
            nullable=False,
        )
        batch.drop_column("expected_answer")
        batch.drop_column("kind")
        batch.create_check_constraint("ck_formative_correct_index", "correct_index >= 0")
