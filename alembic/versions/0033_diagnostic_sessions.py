"""Durable onboarding diagnostic sessions; backfill stage best_test_score (#407).

Revision ID: 0033_diagnostic_sessions
Revises: 0032_rec_target_proficiency
Create Date: 2026-12-09
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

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
    if context.is_offline_mode():
        # ``--sql`` has no rows to read; 0034 repairs the scores (see its comment).
        op.execute(
            "-- Skipped roadmap_nodes.best_test_score data backfill in offline SQL mode"
        )
        return
    _backfill_best_test_score()


def _decode_covers(value: str | None) -> list[str]:
    """Match app.roadmap.nodes.decode_covers without importing app code in a migration."""
    raw = (value or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return [part.strip() for part in raw.split(",") if part.strip()]
    return [str(item) for item in parsed] if isinstance(parsed, list) else [str(parsed)]


def _backfill_best_test_score() -> None:
    """0030 added roadmap_nodes.best_test_score without reading the checkpoint
    attempts already recorded: score each stage from its highest completed checkpoint
    score (including milestone exercises inherited from covered topics), as
    sync_checkpoint_score now does."""
    bind = op.get_bind()
    candidates = bind.execute(
        sa.text(
            "SELECT DISTINCT n.id, n.roadmap_id, n.type, n.week, n.covers, r.user_id "
            "FROM roadmap_nodes n "
            "JOIN roadmaps r ON r.id = n.roadmap_id "
            "JOIN exercise_attempts a ON a.node_id = n.id AND a.user_id = r.user_id "
            "WHERE n.best_test_score IS NULL AND a.correct IS NOT NULL"
        )
    ).all()
    if not candidates:
        return

    milestone_roadmaps = sorted(
        {roadmap_id for _, roadmap_id, node_type, _, _, _ in candidates if node_type == "milestone"}
    )
    topics_by_roadmap: dict[str, list[tuple[str, int | None]]] = {}
    if milestone_roadmaps:
        topic_stmt = sa.text(
            "SELECT id, roadmap_id, week FROM roadmap_nodes "
            "WHERE type = 'topic' AND roadmap_id IN :roadmap_ids"
        ).bindparams(sa.bindparam("roadmap_ids", expanding=True))
        for topic_id, roadmap_id, week in bind.execute(
            topic_stmt, {"roadmap_ids": milestone_roadmaps}
        ).all():
            topics_by_roadmap.setdefault(roadmap_id, []).append((topic_id, week))

    pools_by_node: dict[str, set[str]] = {}
    all_pool_ids: set[str] = set()
    user_by_node: dict[str, str] = {}
    for node_id, roadmap_id, node_type, week, covers, user_id in candidates:
        user_by_node[node_id] = user_id
        pool = {node_id}
        if node_type == "milestone":
            covered = set(_decode_covers(covers))
            topics = topics_by_roadmap.get(roadmap_id, [])
            if covered:
                pool.update(tid for tid, _ in topics if tid in covered)
            else:
                pool.update(
                    tid for tid, tweek in topics
                    if week is None or (tweek is not None and tweek <= week)
                )
        pools_by_node[node_id] = pool
        all_pool_ids.update(pool)

    exercises_by_pool_node: dict[str, set[str]] = {}
    ex_stmt = sa.text(
        "SELECT node_id, exercise_id FROM node_exercises "
        "WHERE role = 'checkpoint' AND node_id IN :pool_ids"
    ).bindparams(sa.bindparam("pool_ids", expanding=True))
    for pnode_id, exercise_id in bind.execute(
        ex_stmt, {"pool_ids": sorted(all_pool_ids)}
    ).all():
        exercises_by_pool_node.setdefault(pnode_id, set()).add(exercise_id)

    checkpoint_ids_by_node: dict[str, set[str]] = {
        node_id: set().union(*(exercises_by_pool_node.get(pid, set()) for pid in pool))
        for node_id, pool in pools_by_node.items()
    }
    scored_node_ids = sorted(
        nid for nid, cids in checkpoint_ids_by_node.items() if cids
    )
    if not scored_node_ids:
        return

    attempt_stmt = sa.text(
        "SELECT node_id, user_id, exercise_id, correct FROM exercise_attempts "
        "WHERE node_id IN :node_ids AND correct IS NOT NULL "
        "ORDER BY created_at, id"
    ).bindparams(sa.bindparam("node_ids", expanding=True))
    answers_by_node: dict[str, dict[str, bool]] = {}
    best_by_node: dict[str, float] = {}
    for node_id, user_id, exercise_id, correct in bind.execute(
        attempt_stmt, {"node_ids": scored_node_ids}
    ).all():
        if user_id != user_by_node.get(node_id):
            continue
        if exercise_id not in checkpoint_ids_by_node[node_id]:
            continue
        answers = answers_by_node.setdefault(node_id, {})
        answers[exercise_id] = bool(correct)
        if len(answers) >= _CHECKPOINT_ANSWERS:
            score = round(100.0 * sum(answers.values()) / len(answers), 1)
            prev = best_by_node.get(node_id)
            best_by_node[node_id] = score if prev is None else max(prev, score)

    for node_id, score in best_by_node.items():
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
