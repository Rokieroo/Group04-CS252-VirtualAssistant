"""Durable onboarding diagnostic sessions; backfill stage best_test_score (#407).

Revision ID: 0033_diagnostic_sessions
Revises: 0032_rec_target_proficiency
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0033_diagnostic_sessions"
down_revision: str | None = "0032_rec_target_proficiency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A full checkpoint (exercise_repository.REQUIRED["checkpoint"]).
_CHECKPOINT_ANSWERS = 10


def upgrade() -> None:
    op.create_table(
        "diagnostic_sessions",
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("diagnostic_id", sa.String(length=100), nullable=False),
        sa.Column("track", sa.Text(), nullable=False),
        sa.Column("session", sa.Text(), nullable=False),
        sa.Column("answers", sa.Text(), nullable=True),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("user_id", "diagnostic_id"),
    )
    op.create_index(
        "ix_diagnostic_sessions_expires_at", "diagnostic_sessions", ["expires_at"]
    )
    _backfill_best_test_score()


def _backfill_best_test_score() -> None:
    """0030 added roadmap_nodes.best_test_score without reading the checkpoint
    attempts already recorded: score each stage from its latest checkpoint answers,
    once a full checkpoint is in, as the attempt route now does."""
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT a.node_id, a.exercise_id, a.correct "
            "FROM exercise_attempts a "
            "JOIN node_exercises ne ON ne.node_id = a.node_id "
            "AND ne.exercise_id = a.exercise_id AND ne.role = 'checkpoint' "
            "JOIN roadmap_nodes n ON n.id = a.node_id "
            "JOIN roadmaps r ON r.id = n.roadmap_id AND r.user_id = a.user_id "
            "WHERE a.correct IS NOT NULL AND n.best_test_score IS NULL "
            "ORDER BY a.created_at, a.id"
        )
    ).all()
    latest: dict[str, dict[str, bool]] = {}
    for node_id, exercise_id, correct in rows:
        latest.setdefault(node_id, {})[exercise_id] = bool(correct)
    for node_id, answers in latest.items():
        if len(answers) < _CHECKPOINT_ANSWERS:
            continue
        score = round(100.0 * sum(answers.values()) / len(answers), 1)
        bind.execute(
            sa.text(
                "UPDATE roadmap_nodes SET best_test_score = :score "
                "WHERE id = :node_id AND best_test_score IS NULL"
            ),
            {"score": score, "node_id": node_id},
        )


def downgrade() -> None:
    op.drop_index("ix_diagnostic_sessions_expires_at", table_name="diagnostic_sessions")
    op.drop_table("diagnostic_sessions")
