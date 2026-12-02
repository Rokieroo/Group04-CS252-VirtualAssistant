"""Keep companion conversations separate, preserving unclassified old messages."""

import sqlalchemy as sa

from alembic import op

revision = "0025_chat_mode"
down_revision = "0024_syllabus_updates"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "chat_messages",
        sa.Column("mode", sa.String(16), nullable=False, server_default="legacy"),
    )


def downgrade():
    op.drop_column("chat_messages", "mode")
