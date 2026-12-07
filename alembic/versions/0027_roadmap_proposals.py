"""Persist roadmap personalization proposals and node ordering."""
import sqlalchemy as sa

from alembic import op

revision = "0027_roadmap_proposals"
down_revision = "0026_today_and_query_indexes"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("roadmap_nodes", sa.Column("position", sa.Integer(), nullable=True))
    op.create_table(
        "roadmap_proposals",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("course_id", sa.Text(), nullable=False),
        sa.Column("proposal_id", sa.String(100), nullable=False),
        sa.Column("roadmap_id", sa.String(36), nullable=False),
        sa.Column("proposal", sa.Text(), nullable=False),
        sa.Column("snapshot_hash", sa.String(64), nullable=False),
        sa.Column("applied_indices", sa.Text(), server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["roadmap_id"], ["roadmaps.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "course_id", "proposal_id"),
    )


def downgrade():
    op.drop_table("roadmap_proposals")
    op.drop_column("roadmap_nodes", "position")
