"""Add material_kind and created_at to sources (#429).

Revision ID: 0037_source_material_kind
Revises: 0036_program_map_meta
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0037_source_material_kind"
down_revision: str | None = "0036_program_map_meta"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("material_kind", sa.Text(), nullable=True))
    op.add_column("sources", sa.Column("created_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("sources", "created_at")
    op.drop_column("sources", "material_kind")
