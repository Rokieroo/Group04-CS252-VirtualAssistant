"""Add missing indexes for sources, concepts, review_cards, and pointer_reviews (#276).

Revision ID: 0026_today_and_query_indexes
Revises: 0025_chat_mode
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0026_today_and_query_indexes"
down_revision: str | None = "0025_chat_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_sources_course_id", "sources", ["course_id"], if_not_exists=True)
    op.create_index("ix_concepts_course_id", "concepts", ["course_id"], if_not_exists=True)
    op.create_index(
        "ix_review_cards_user_due", "review_cards", ["user_id", "due_at"], if_not_exists=True
    )
    op.create_index(
        "ix_pointer_reviews_user_reviewed_at",
        "pointer_reviews",
        ["user_id", "reviewed_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_pointer_reviews_node_id", "pointer_reviews", ["node_id"], if_not_exists=True
    )


def downgrade() -> None:
    op.drop_index("ix_pointer_reviews_node_id", table_name="pointer_reviews", if_exists=True)
    op.drop_index(
        "ix_pointer_reviews_user_reviewed_at", table_name="pointer_reviews", if_exists=True
    )
    op.drop_index("ix_review_cards_user_due", table_name="review_cards", if_exists=True)
    op.drop_index("ix_concepts_course_id", table_name="concepts", if_exists=True)
    op.drop_index("ix_sources_course_id", table_name="sources", if_exists=True)
