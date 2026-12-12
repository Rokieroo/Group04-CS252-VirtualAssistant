"""Re-score stage best_test_score from checkpoint attempts with the live rules (#388).

0033 already ran on deployed databases, so its backfill is never replayed there. This
revision repairs existing rows with the rules ``sync_checkpoint_score`` uses today:
milestones inherit their covered topics' exercises, subject matches and attached
material quotes count, practice-only links and stale quotes do not, a stored score is
only ever raised, and a stage its prerequisites still lock gets no score.

Revision ID: 0034_checkpoint_score_backfill
Revises: 0033_diagnostic_sessions
Create Date: 2026-12-12
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "0034_checkpoint_score_backfill"
down_revision: str | None = "0033_diagnostic_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A full checkpoint (exercise_repository.REQUIRED["checkpoint"]).
_CHECKPOINT_ANSWERS = 10
# Stay well under SQLite's ~999 bind-parameter cap for expanding IN clauses.
_IN_CHUNK_SIZE = 500
# Mirrors app.materials.REVIEW and the NodeSubject match threshold in exercise_repository.
_MIN_MATCH_CONFIDENCE = 0.6
# Mirrors app.catalog.grading.gradable without importing app code in a migration.
_SHORT_KEY_WORDS = 4
_NEVER_MARKED = frozenset({"proof", "code"})
# Mirrors app.roadmap.gating.PASS_THRESHOLD_PCT.
_PASS_MASTERY = 0.7


def upgrade() -> None:
    _backfill_best_test_score()


def downgrade() -> None:
    # A data repair: the scores it raised are what the live scorer would have written.
    pass


def _chunks(items: Sequence[str], size: int | None = None) -> Iterator[list[str]]:
    size = size or _IN_CHUNK_SIZE  # read at call time, so a test can shrink it
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


def _is_gradable(kind: str | None, answer: str | None) -> bool:
    if not answer or not answer.strip() or kind in _NEVER_MARKED:
        return False
    return kind in {"mcq", "numeric"} or len(answer.split()) <= _SHORT_KEY_WORDS


def _collapse(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _quote_hash(prompt: str | None, choices: Iterable[str], answer: str | None) -> str:
    """Match app.catalog.exercises.quote_hash."""
    return hashlib.sha256(
        "\x1f".join(_collapse(s) for s in [prompt or "", *choices, answer or ""]).encode()
    ).hexdigest()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _decode_covers(value: str | None) -> list[str]:
    """Match app.roadmap.nodes.decode_covers."""
    raw = (value or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return [part.strip() for part in raw.split(",") if part.strip()]
    return [str(item) for item in parsed] if isinstance(parsed, list) else [str(parsed)]


def _resolve_status(
    status: str | None, known: str | None, task_status: str | None, mastery: float
) -> str:
    """Match app.roadmap.gating.resolve_persisted_status."""
    status = status or "available"
    if status == "verified_passed" or known == "tested" or mastery >= _PASS_MASTERY:
        return "verified_passed"
    if status == "needs_review":
        return "needs_review"
    if status == "self_marked" or known is not None or task_status == "completed":
        return "self_marked"
    if status == "in_progress" or task_status == "in_progress" or mastery > 0.0:
        return "in_progress"
    return "available" if status in {"locked", "available"} else status


def _gate_locks(
    node_ids: Iterable[str],
    strict_edges: Iterable[tuple[str, str]],
    statuses: Mapping[str, str],
    gating_mode: str,
) -> dict[str, bool]:
    """Match app.roadmap.gating.compute_gate_locks."""
    known_ids = set(node_ids)
    parents: dict[str, list[str]] = {nid: [] for nid in known_ids}
    for parent_id, child_id in strict_edges:
        if parent_id in known_ids and child_id in known_ids and parent_id != child_id:
            parents[child_id].append(parent_id)
    satisfied = (
        {"verified_passed", "self_marked"} if gating_mode == "soft" else {"verified_passed"}
    )
    locks: dict[str, bool] = {}
    for nid in known_ids:
        if statuses.get(nid) == "verified_passed":
            locks[nid] = False
            continue
        stack, visited, locked = list(parents[nid]), set(), False
        while stack:
            anc = stack.pop()
            if anc in visited:
                continue
            visited.add(anc)
            if statuses.get(anc, "available") not in satisfied:
                locked = True
                break
            stack.extend(parents.get(anc, ()))
        locks[nid] = locked
    return locks


def _roadmap_locks(bind: sa.Connection, roadmap_id: str, user_id: str) -> dict[str, bool]:
    """Match gating_repository.compute_roadmap_stage_states: which stages the gate locks."""
    nodes = bind.execute(
        sa.text(
            "SELECT id, status, known, best_test_score FROM roadmap_nodes "
            "WHERE roadmap_id = :rid AND archived_at IS NULL"
        ),
        {"rid": roadmap_id},
    ).all()
    edges = [
        (parent_id, child_id)
        for parent_id, child_id in bind.execute(
            sa.text(
                "SELECT parent_id, child_id FROM roadmap_edges "
                "WHERE roadmap_id = :rid AND kind = 'strict'"
            ),
            {"rid": roadmap_id},
        ).all()
    ]
    gating_mode = (
        bind.execute(
            sa.text(
                "SELECT c.gating_mode FROM roadmaps r JOIN courses c ON c.id = r.course_id "
                "WHERE r.id = :rid"
            ),
            {"rid": roadmap_id},
        ).scalar()
        or "strict"
    )
    tasks: dict[str, str] = {}
    task_stmt = sa.text(
        "SELECT roadmap_node_id, status FROM tasks "
        "WHERE owner_id = :uid AND roadmap_node_id IN :node_ids"
    ).bindparams(sa.bindparam("node_ids", expanding=True))
    for chunk in _chunks(sorted(row[0] for row in nodes)):
        for node_id, status in bind.execute(
            task_stmt, {"uid": user_id, "node_ids": chunk}
        ).all():
            tasks[node_id] = status
    raw = {
        nid: _resolve_status(status, known, tasks.get(nid), (best or 0.0) / 100.0)
        for nid, status, known, best in nodes
    }
    node_ids = list(raw)
    # A placement-inferred prerequisite satisfies a strict gate like a tested one.
    inferred = {
        nid for nid, _, known, _ in nodes if known == "inferred" and raw[nid] == "self_marked"
    }
    gate_statuses = raw | {nid: "verified_passed" for nid in inferred}
    locks = _gate_locks(node_ids, edges, gate_statuses, gating_mode)
    for nid in inferred:  # its own lock still follows its parents
        locks[nid] = _gate_locks(
            node_ids, edges, gate_statuses | {nid: raw[nid]}, gating_mode
        )[nid]
    return locks


def _backfill_best_test_score(bind: sa.Connection | None = None) -> None:
    """Score each stage from its best completed checkpoint, raising NULL or lower stored
    scores and never lowering a higher one; a gate-locked stage keeps its graded
    attempts but gets no score (``sync_checkpoint_score`` returns early for it, and a
    score of 70% or more would make it verified and lift its own lock).

    ``alembic upgrade --sql`` cannot read the attempts, so offline mode emits a comment
    instead; see its text for how to run the repair.
    """
    if bind is None:
        if context.is_offline_mode() or op.get_context().as_sql:
            op.execute(
                "-- Skipped roadmap_nodes.best_test_score repair (0034) in offline SQL mode. "
                "Before applying this SQL: run `alembic upgrade head` online (without --sql) "
                "instead, which repairs the scores as it records the revision. "
                "After applying it (0034 already recorded, so upgrade will not run it "
                "again): call _backfill_best_test_score(connection) from "
                "alembic/versions/0034_checkpoint_score_backfill.py with a live "
                "SQLAlchemy connection to the target database, inside a transaction."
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
            "WHERE a.correct IS NOT NULL AND n.archived_at IS NULL"
        )
    ).all()
    if not candidates:
        return

    milestone_roadmaps = sorted(
        {roadmap_id for _, roadmap_id, node_type, *_ in candidates if node_type == "milestone"}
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
    roadmap_by_node: dict[str, str] = {}
    existing_score_by_node: dict[str, float | None] = {}
    for node_id, roadmap_id, node_type, week, covers, best_score, user_id in candidates:
        user_by_node[node_id] = user_id
        roadmap_by_node[node_id] = roadmap_id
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
        "SELECT node_id, exercise_id, role FROM node_exercises WHERE node_id IN :pool_ids"
    ).bindparams(sa.bindparam("pool_ids", expanding=True))
    for chunk in _chunks(sorted_pool_ids):
        for pnode_id, exercise_id, role in bind.execute(ex_stmt, {"pool_ids": chunk}).all():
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
        subject_matched = set().union(*(subject_ex_by_pool.get(pid, set()) for pid in pool))
        material_matched = set().union(*(material_ex_by_pool.get(pid, set()) for pid in pool))
        cids = (explicit_checkpoint | subject_matched | material_matched) - (
            explicit_practice - explicit_checkpoint
        )
        if cids:
            raw_candidates_by_node[node_id] = cids
            all_candidate_ex_ids.update(cids)

    if not all_candidate_ex_ids:
        return

    # Same evidence rules as exercise_repository.checkpoint_exercise_ids: an answer on a
    # quote whose source changed since it was quoted, or whose stored quote no longer
    # hashes the same, never counts.
    exercise_meta: dict[str, tuple[str, str | None]] = {}
    meta_stmt = sa.text(
        "SELECT e.id, e.origin, e.owner_id, e.type, e.prompt, e.answer, "
        "e.verification_status, r.verification_status, r.failed_checks, "
        "e.choices, e.quote_hash, e.source_hash, r.content_hash, s.text "
        "FROM exercises e "
        "LEFT JOIN resources r ON r.id = e.resource_id "
        "LEFT JOIN sources s ON s.id = e.source_id "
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
            choices,
            stored_quote_hash,
            source_hash,
            resource_hash,
            source_text,
        ) in bind.execute(meta_stmt, {"exercise_ids": chunk}).all():
            if ex_status != "verified" or prompt is None or not _is_gradable(kind, answer):
                continue
            if origin == "catalog":
                if res_status != "verified" or (failed_checks or 0) >= 2:
                    continue
                if resource_hash is None or resource_hash != source_hash:
                    continue
            elif origin == "user_material":
                if source_text is None or _sha256(source_text) != source_hash:
                    continue
            else:
                continue
            try:
                parsed_choices = json.loads(choices or "[]")
            except ValueError:
                continue
            if _quote_hash(prompt, parsed_choices, answer) != stored_quote_hash:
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

    # The gate is read from the state before any repair: a stage a prerequisite locks
    # keeps its graded attempts and gets no score, as the live scorer leaves it.
    locks_by_roadmap: dict[str, dict[str, bool]] = {}
    for node_id, score in sorted(best_by_node.items()):
        existing = existing_score_by_node.get(node_id)
        if existing is not None and existing >= score:
            continue
        roadmap_id = roadmap_by_node[node_id]
        if roadmap_id not in locks_by_roadmap:
            locks_by_roadmap[roadmap_id] = _roadmap_locks(
                bind, roadmap_id, user_by_node[node_id]
            )
        if locks_by_roadmap[roadmap_id].get(node_id, False):
            continue
        bind.execute(
            sa.text(
                "UPDATE roadmap_nodes SET best_test_score = :score "
                "WHERE id = :node_id AND (best_test_score IS NULL OR best_test_score < :score)"
            ),
            {"score": score, "node_id": node_id},
        )
