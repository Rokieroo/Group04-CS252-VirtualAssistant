"""Store the learner's chosen language for the app and Mina on users.

NULL keeps the old behaviour: Vietnamese for K-12 accounts, English otherwise.

Revision ID: 0048_user_language
Revises: 0047_stage_submission_history
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0048_user_language"
down_revision: str | None = "0047_stage_submission_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("language", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "language")
