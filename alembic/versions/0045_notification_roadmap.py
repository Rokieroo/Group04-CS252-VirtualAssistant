"""Link notifications to the roadmap they are about, so they go with it (#490).

Replan nudges, test-score nudges and replan proposals name a roadmap but had no link
to it, so deleting the course (and its roadmaps) left them in the learner's list.
``roadmap_id`` cascades on delete. Old replan proposals named the roadmap by id in
their text; those are linked here when the roadmap still exists. Other old rows stay
unlinked, since their text names a title that may not be unique.

Revision ID: 0045_notification_roadmap
Revises: 0044_llm_usage
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0045_notification_roadmap"
down_revision: str | None = "0044_llm_usage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_PROPOSAL = "Replan proposal for roadmap "


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        op.execute(
            "ALTER TABLE notifications ADD COLUMN roadmap_id VARCHAR(36) "
            "REFERENCES roadmaps(id) ON DELETE CASCADE"
        )
    else:
        op.add_column(
            "notifications",
            sa.Column(
                "roadmap_id",
                sa.String(36),
                sa.ForeignKey(
                    "roadmaps.id", name="fk_notifications_roadmap_id", ondelete="CASCADE"
                ),
            ),
        )
    op.create_index("ix_notifications_roadmap_id", "notifications", ["roadmap_id"])

    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, message FROM notifications WHERE message LIKE :prefix"),
        {"prefix": _OLD_PROPOSAL + "%"},
    ).all()
    for notification_id, message in rows:
        roadmap_id = message[len(_OLD_PROPOSAL) :].split(" ", 1)[0]
        bind.execute(
            sa.text(
                "UPDATE notifications SET roadmap_id = :roadmap_id WHERE id = :id "
                "AND EXISTS ("
                "SELECT 1 FROM roadmaps "
                "WHERE roadmaps.id = :roadmap_id "
                "AND roadmaps.user_id = notifications.user_id"
                ")"
            ),
            {"roadmap_id": roadmap_id, "id": notification_id},
        )


def downgrade() -> None:
    op.drop_index("ix_notifications_roadmap_id", table_name="notifications")
    with op.batch_alter_table("notifications") as batch:
        batch.drop_column("roadmap_id")
