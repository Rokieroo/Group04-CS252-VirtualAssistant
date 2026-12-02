"""Mid-term syllabus updates (#230): archived roadmap nodes and one undo per roadmap.

A topic dropped from the syllabus is archived, not deleted, so its reviews, notes,
pinned sources and exercises stay attached to it. ``roadmap_undo`` holds the roadmap,
graph and schedule as they were before the latest update.

Revision ID: 0024_syllabus_updates
Revises: 0023_catalog_version
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0024_syllabus_updates"
down_revision: str | None = "0023_catalog_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("roadmap_nodes", sa.Column("archived_at", sa.DateTime(), nullable=True))
    op.create_table(
        "roadmap_undo",
        sa.Column("roadmap_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("snapshot", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["roadmap_id"], ["roadmaps.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("roadmap_id"),
    )


def downgrade() -> None:
    op.drop_table("roadmap_undo")
    # Not batch mode: rebuilding the table on SQLite would turn its column REFERENCES
    # into table constraints, which older downgrades' DROP COLUMN cannot drop.
    op.drop_column("roadmap_nodes", "archived_at")
