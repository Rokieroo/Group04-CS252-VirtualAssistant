"""Add difficulty level and choice_explanations_json to formative_assessments (#632).

Revision ID: 0054_formative_difficulty_meta
Revises: 0053_mina_story_achievements
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0054_formative_difficulty_meta"
down_revision: str | None = "0053_mina_story_achievements"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("formative_assessments") as batch_op:
        batch_op.add_column(
            sa.Column(
                "level",
                sa.Text(),
                nullable=False,
                server_default="recall",
            )
        )
        batch_op.add_column(
            sa.Column(
                "choice_explanations_json",
                sa.Text(),
                nullable=False,
                server_default="[]",
            )
        )
        batch_op.create_check_constraint(
            "ck_formative_level",
            "level IN ('recall', 'apply', 'analyze')",
        )


def downgrade() -> None:
    with op.batch_alter_table("formative_assessments") as batch_op:
        batch_op.drop_constraint("ck_formative_level", type_="check")
        batch_op.drop_column("choice_explanations_json")
        batch_op.drop_column("level")
