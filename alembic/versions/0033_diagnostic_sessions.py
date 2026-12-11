"""Durable onboarding diagnostic sessions; backfill stage best_test_score (#407).

Revision ID: 0033_diagnostic_sessions
Revises: 0032_rec_target_proficiency
Create Date: 2026-12-09
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "0033_diagnostic_sessions"
down_revision: str | None = "0032_rec_target_proficiency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A full checkpoint (exercise_repository.REQUIRED["checkpoint"]).
_CHECKPOINT_ANSWERS = 10
# Stay well under SQLite's ~999 bind-parameter cap for expanding IN clauses.
_IN_CHUNK_SIZE = 500
# Mirrors app.materials.REVIEW and NodeSubject match threshold in exercise_repository.
_MIN_MATCH_CONFIDENCE = 0.6
# Mirrors app.catalog.grading.gradable without importing app code in a migration.
_SHORT_KEY_WORDS = 4
_NEVER_MARKED = frozenset({"proof", "code"})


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


def _chunks(items: Sequence[str], size: int = _IN_CHUNK_SIZE) -> Iterator[list[str]]:
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


def _is_gradable(kind: str | None, answer: str | None) -> bool:
    if not answer or not answer.strip() or kind in _NEVER_MARKED:
        return False
    return kind in {"mcq", "numeric"} or len(answer.split()) <= _SHORT_KEY_WORDS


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


def _backfill_best_test_score(bind: sa.Connection | None = None) -> None:
    """0030 added roadmap_nodes.best_test_score without reading the checkpoint
    attempts already recorded: score each stage from its highest completed checkpoint
    score (including inherited milestone topic links, subject matches, and attached
    material quotes, excluding practice-only/ineligible exercises), raising NULL or
    lower stored scores without ever lowering a higher existing score.

    In offline SQL mode (``alembic upgrade head --sql``), the Python backfill is
    skipped with an emitted SQL comment; run online or call this helper with a
    live SQLAlchemy connection after applying the DDL.
    """
    if bind is None:
        if context.is_offline_mode() or op.get_context().as_sql:
            op.execute(
                "-- Skipped roadmap_nodes.best_test_score data backfill in offline SQL mode: "
                "run `alembic upgrade 0033_diagnostic_sessions` online (without --sql) or invoke "
                "_backfill_best_test_score(conn) from alembic/versions/0033_diagnostic_sessions.py "
                "against the target database after applying DDL"
            )
            return
        bind = op.get_bind()

    candidates = bind.execute(
        sa.text(
            "SELECT DISTINCT n.id, n.roadmap_id, n.type, n.week, n.covers, "
            "n.best_test_score, r.user_id "
            "FROM roadmap_nodes n "
            "JOIN roadmaps r ON r.id = n.roadmap_id "
            "JOIN exercise_attempts a ON a.node_id = n.id AND a.user_id = r.user_id "
            "WHERE a.correct IS NOT NULL"
        )
    ).all()
    if not candidates:
        return

    milestone_roadmaps = sorted(
        {
            roadmap_id
            for _, roadmap_id, node_type, _, _, _, _ in candidates
            if node_type == "milestone"
        }
    )
    topics_by_roadmap: dict[str, list[tuple[str, int | None]]] = {}
    if milestone_roadmaps:
        topic_stmt = sa.text(
            "SELECT id, roadmap_id, week FROM roadmap_nodes "
            "WHERE type = 'topic' AND archived_at IS NULL AND roadmap_id IN :roadmap_ids"
        ).bindparams(sa.bindparam("roadmap_ids", expanding=True))
        for chunk in _chunks(milestone_roadmaps):
            for topic_id, roadmap_id, week in bind.execute(
                topic_stmt, {"roadmap_ids": chunk}
            ).all():
                topics_by_roadmap.setdefault(roadmap_id, []).append((topic_id, week))

    pools_by_node: dict[str, set[str]] = {}
    all_pool_ids: set[str] = set()
    user_by_node: dict[str, str] = {}
    existing_score_by_node: dict[str, float | None] = {}
    for node_id, roadmap_id, node_type, week, covers, best_score, user_id in candidates:
        user_by_node[node_id] = user_id
        existing_score_by_node[node_id] = best_score
        pool = {node_id}
        if node_type == "milestone":
            covered = set(_decode_covers(covers))
            topics = topics_by_roadmap.get(roadmap_id, [])
            if covered:
                pool.update(tid for tid, _ in topics if tid in covered)
            else:
                pool.update(
                    tid
                    for tid, tweek in topics
                    if week is None or (tweek is not None and tweek <= week)
                )
        pools_by_node[node_id] = pool
        all_pool_ids.update(pool)

    sorted_pool_ids = sorted(all_pool_ids)

    checkpoint_links_by_pool: dict[str, set[str]] = {}
    practice_links_by_pool: dict[str, set[str]] = {}
    ex_stmt = sa.text(
        "SELECT node_id, exercise_id, role FROM node_exercises "
        "WHERE node_id IN :pool_ids"
    ).bindparams(sa.bindparam("pool_ids", expanding=True))
    for chunk in _chunks(sorted_pool_ids):
        for pnode_id, exercise_id, role in bind.execute(
            ex_stmt, {"pool_ids": chunk}
        ).all():
            if role == "checkpoint":
                checkpoint_links_by_pool.setdefault(pnode_id, set()).add(exercise_id)
            elif role == "practice":
                practice_links_by_pool.setdefault(pnode_id, set()).add(exercise_id)

    subject_ex_by_pool: dict[str, set[str]] = {}
    subj_stmt = sa.text(
        "SELECT ns.node_id, es.exercise_id "
        "FROM node_subjects ns "
        "JOIN exercise_subjects es ON es.subject_id = ns.subject_id "
        "WHERE ns.confidence >= :min_conf AND ns.node_id IN :pool_ids"
    ).bindparams(sa.bindparam("pool_ids", expanding=True))
    for chunk in _chunks(sorted_pool_ids):
        for pnode_id, exercise_id in bind.execute(
            subj_stmt, {"min_conf": _MIN_MATCH_CONFIDENCE, "pool_ids": chunk}
        ).all():
            subject_ex_by_pool.setdefault(pnode_id, set()).add(exercise_id)

    material_ex_by_pool: dict[str, set[str]] = {}
    mat_stmt = sa.text(
        "SELECT nm.node_id, e.id "
        "FROM node_materials nm "
        "JOIN exercises e ON e.source_id = nm.source_id "
        "WHERE nm.confidence >= :min_conf AND nm.node_id IN :pool_ids"
    ).bindparams(sa.bindparam("pool_ids", expanding=True))
    for chunk in _chunks(sorted_pool_ids):
        for pnode_id, exercise_id in bind.execute(
            mat_stmt, {"min_conf": _MIN_MATCH_CONFIDENCE, "pool_ids": chunk}
        ).all():
            material_ex_by_pool.setdefault(pnode_id, set()).add(exercise_id)

    raw_candidates_by_node: dict[str, set[str]] = {}
    all_candidate_ex_ids: set[str] = set()
    for node_id, pool in pools_by_node.items():
        explicit_checkpoint = set().union(
            *(checkpoint_links_by_pool.get(pid, set()) for pid in pool)
        )
        explicit_practice = set().union(
            *(practice_links_by_pool.get(pid, set()) for pid in pool)
        )
        subject_matched = set().union(
            *(subject_ex_by_pool.get(pid, set()) for pid in pool)
        )
        material_matched = set().union(
            *(material_ex_by_pool.get(pid, set()) for pid in pool)
        )
        cids = (explicit_checkpoint | subject_matched | material_matched) - (
            explicit_practice - explicit_checkpoint
        )
        if cids:
            raw_candidates_by_node[node_id] = cids
            all_candidate_ex_ids.update(cids)

    if not all_candidate_ex_ids:
        return

    exercise_meta: dict[str, tuple[str, str | None]] = {}
    meta_stmt = sa.text(
        "SELECT e.id, e.origin, e.owner_id, e.type, e.prompt, e.answer, "
        "e.verification_status, r.verification_status, r.failed_checks "
        "FROM exercises e "
        "LEFT JOIN resources r ON r.id = e.resource_id "
        "WHERE e.id IN :exercise_ids"
    ).bindparams(sa.bindparam("exercise_ids", expanding=True))
    for chunk in _chunks(sorted(all_candidate_ex_ids)):
        for (
            ex_id,
            origin,
            owner_id,
            kind,
            prompt,
            answer,
            ex_status,
            res_status,
            failed_checks,
        ) in bind.execute(meta_stmt, {"exercise_ids": chunk}).all():
            if ex_status != "verified" or prompt is None or not _is_gradable(kind, answer):
                continue
            if origin == "catalog":
                if res_status != "verified" or (failed_checks or 0) >= 2:
                    continue
            elif origin != "user_material":
                continue
            exercise_meta[ex_id] = (origin, owner_id)

    checkpoint_ids_by_node: dict[str, set[str]] = {}
    for node_id, cids in raw_candidates_by_node.items():
        node_user_id = user_by_node[node_id]
        eligible = {
            ex_id
            for ex_id in cids
            if (meta := exercise_meta.get(ex_id)) is not None
            and (meta[0] == "catalog" or meta[1] == node_user_id)
        }
        if eligible:
            checkpoint_ids_by_node[node_id] = eligible

    scored_node_ids = sorted(checkpoint_ids_by_node)
    if not scored_node_ids:
        return

    attempt_stmt = sa.text(
        "SELECT node_id, user_id, exercise_id, correct FROM exercise_attempts "
        "WHERE node_id IN :node_ids AND correct IS NOT NULL "
        "ORDER BY created_at, id"
    ).bindparams(sa.bindparam("node_ids", expanding=True))
    best_by_node: dict[str, float] = {}
    # Chunk by node_id so every attempt for a given node is replayed in one chunk.
    for chunk in _chunks(scored_node_ids):
        answers_by_node: dict[str, dict[str, bool]] = {}
        for node_id, user_id, exercise_id, correct in bind.execute(
            attempt_stmt, {"node_ids": chunk}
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
        existing = existing_score_by_node.get(node_id)
        if existing is not None and existing >= score:
            continue
        bind.execute(
            sa.text(
                "UPDATE roadmap_nodes SET best_test_score = :score "
                "WHERE id = :node_id AND (best_test_score IS NULL OR best_test_score < :score)"
            ),
            {"score": score, "node_id": node_id},
        )


def downgrade() -> None:
    op.drop_index("ix_diagnostic_sessions_expires_at", table_name="diagnostic_sessions")
    op.drop_table("diagnostic_sessions")
