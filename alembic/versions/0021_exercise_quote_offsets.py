"""exercises.quote_start/quote_end: where a quote of the learner's material sits (#226).

Offsets point into the file's text as ``app.catalog.exercises.document_text`` joins
its pages, so a question that runs onto the next page is one span. Catalog rows and
quotes extracted before this revision keep NULL.

Revision ID: 0021_exercise_quote_offsets
Revises: 0020_recommendation_kinds
Create Date: 2026-11-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0021_exercise_quote_offsets"
down_revision: str | None = "0020_recommendation_kinds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("exercises") as batch:
        batch.add_column(sa.Column("quote_start", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("quote_end", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("exercises") as batch:
        batch.drop_column("quote_end")
        batch.drop_column("quote_start")
