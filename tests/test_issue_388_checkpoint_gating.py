"""Regression tests for checkpoint pool scoring, migration 0033 backfill,
stage-scoped formative cards, schedule-only review filtering, SQLite write locking,
checkpoint gate enforcement/unlocks, and formative submit stale-ID rejection (#388)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from conftest import register
from sqlalchemy import create_engine, event, select, text

from alembic import command
from app.catalog.exercises import quote_hash, store_private
from assistant.backend.catalog_models import (
    Exercise,
    ExerciseAttempt,
    ExerciseSubject,
    Item,
    NodeExercise,
    NodeMaterial,
    NodeSubject,
    Subject,
)
from assistant.backend.database import Database
from assistant.backend.gating_repository import (
    _stage_write_lock,
    sync_checkpoint_score,
)
from assistant.backend.models import (
    FormativeAssessment,
    NodeStatusEvent,
    Resource,
    ReviewCard,
    ReviewLog,
    Roadmap,
    RoadmapNode,
    Source,
)

ROOT = Path(__file__).resolve().parents[1]


def _load_migration_0034():
    path = ROOT / "alembic" / "versions" / "0034_checkpoint_score_backfill.py"
    spec = importlib.util.spec_from_file_location("migration_0034_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _headers(client, email: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {register(client, email=email)['access_token']}"}


def _seed_ten_valid_exercises(db, course_id: str, node_id: str, user_id: str, *, role="checkpoint", prefix="ex"):
    """Insert a valid source page with 10 quoted MCQ exercises linked to ``node_id``."""
    lines = ["Exercises"]
    for i in range(10):
        lines.append(f"Exercise {i + 1}: Question {prefix}-{i}?")
        lines.append(f"A. Right {prefix}-{i}")
        lines.append(f"B. Wrong {prefix}-{i}")
        lines.append("Answer: A")
    source_text = "\n".join(lines) + "\n"
    src = Source(
        course_id=course_id,
        file_name=f"{prefix}.txt",
        page=1,
        text=source_text,
        kind="material",
    )
    db.add(src)
    db.flush()
    src_hash = hashlib.sha256(source_text.encode()).hexdigest()
    ex_ids: list[str] = []
    for i in range(10):
        choices = [f"Right {prefix}-{i}", f"Wrong {prefix}-{i}"]
        prompt = f"Question {prefix}-{i}?"
        ex = Exercise(
            id=f"{prefix}-{node_id[:8]}-{i}",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=user_id,
            type="mcq",
            prompt=prompt,
            choices=json.dumps(choices),
            answer="A",
            location=f"Exercise {i + 1}:",
            quote_hash=quote_hash(prompt, choices, "A"),
            source_hash=src_hash,
            license="private",
        )
        db.add(ex)
        db.flush()
        if role is not None:
            db.add(NodeExercise(node_id=node_id, exercise_id=ex.id, role=role))
        ex_ids.append(ex.id)
    db.flush()
    return src.id, ex_ids


# --- Item A: Checkpoint scoring membership ------------------------------------------------


def test_milestone_checkpoint_scores_subject_matched_catalog_and_material_exercises(
    app, client, clock
):
    """A milestone checkpoint scores catalog subject matches and attached material quotes
    from its covered topics even without explicit NodeExercise checkpoint links."""
    headers = _headers(client, "cp-membership@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS201", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Sorting", "week": 1, "type": "topic"},
                {"title": "Midterm", "week": 2, "type": "milestone"},
                {"title": "Graphs", "week": 5, "type": "topic"},
            ]
        },
    ).json()
    nodes_by_title = {n["title"]: n["id"] for n in rm["nodes"]}
    topic_covered = nodes_by_title["Sorting"]
    milestone_id = nodes_by_title["Midterm"]
    now = clock[0]

    with app.state.database.sessions() as db:
        milestone = db.get(RoadmapNode, milestone_id)
        user_id = db.get(Roadmap, milestone.roadmap_id).user_id

        # 6 auto-gradable catalog exercises matched via covered topic's NodeSubject (no NodeExercise).
        subj = Subject(id="subj-sorting", slug="sorting-388", name="Sorting")
        res = Resource(
            id="res-sorting-388",
            url="https://ocw.mit.edu/sorting-388",
            canonical_url="https://ocw.mit.edu/sorting-388",
            title="MIT Sorting",
            license="CC-BY-4.0",
            content_hash="hash-res-388",
            verification_status="verified",
            failed_checks=0,
        )
        db.add_all([subj, res])
        db.flush()
        db.add(NodeSubject(node_id=topic_covered, subject_id=subj.id, confidence=0.85, method="rule"))

        ex_ids: list[str] = []
        for i in range(6):
            ex = Exercise(
                id=f"ex-cat-subj-{i}",
                origin="catalog",
                resource_id=res.id,
                type="mcq",
                prompt=f"Catalog Q{i}?",
                choices='["A","B"]',
                answer="A",
                location=f"Problem {i + 1}",
                quote_hash=quote_hash(f"Catalog Q{i}?", ["A", "B"], "A"),
                source_hash="hash-res-388",
                license="CC-BY-4.0",
                verification_status="verified",
            )
            db.add(ex)
            db.flush()
            db.add(ExerciseSubject(exercise_id=ex.id, subject_id=subj.id))
            ex_ids.append(ex.id)

        # 4 user-material exercises attached to covered topic via NodeMaterial (no NodeExercise).
        src = Source(
            course_id=course["id"],
            file_name="sorting.txt",
            page=1,
            text="sorting exercises",
            kind="material",
        )
        db.add(src)
        db.flush()
        db.add(NodeMaterial(node_id=topic_covered, source_id=src.id, confidence=1.0, method="manual"))
        for i in range(4):
            ex = Exercise(
                id=f"ex-mat-{i}",
                origin="user_material",
                source_id=src.id,
                page=1,
                owner_id=user_id,
                type="numeric",
                prompt=f"Compute {i} + 1",
                choices="[]",
                answer=str(i + 1),
                location=f"Ex {i + 1}",
                quote_hash=quote_hash(f"Compute {i} + 1", [], str(i + 1)),
                source_hash=hashlib.sha256(b"sorting exercises").hexdigest(),
                license="private",
                verification_status="verified",
            )
            db.add(ex)
            ex_ids.append(ex.id)
        db.flush()

        # Record 10 attempts on the milestone node_id (8 correct, 2 wrong -> 80%).
        for idx, ex_id in enumerate(ex_ids):
            db.add(
                ExerciseAttempt(
                    user_id=user_id,
                    exercise_id=ex_id,
                    node_id=milestone_id,
                    response="A" if idx < 8 else "B",
                    correct=(idx < 8),
                    created_at=now + timedelta(seconds=idx),
                )
            )
        db.flush()

        sync_checkpoint_score(db, milestone, user_id, now + timedelta(seconds=20))
        assert milestone.best_test_score == 80.0
        assert milestone.status == "verified_passed"
        db.rollback()


def test_checkpoint_scoring_ignores_stale_catalog_and_material_quotes(app, client, clock):
    """An answer on a quote whose source changed since it was quoted (catalog resource
    re-fetched, learner page edited) or whose stored quote no longer hashes the same
    never counts toward the 10-answer checkpoint, as the listing would hide it too."""
    headers = _headers(client, "cp-stale@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "code": "CS163", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Trees", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]
    now = clock[0]
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        src_id, ex_ids = _seed_ten_valid_exercises(db, course["id"], node_id, user_id)
        # Swap one material quote for a catalog quote of a resource fetched again since.
        res = Resource(
            id="res-stale-388",
            url="https://ocw.mit.edu/trees-388",
            canonical_url="https://ocw.mit.edu/trees-388",
            title="MIT Trees",
            license="CC-BY-4.0",
            content_hash="hash-new",
            verification_status="verified",
            failed_checks=0,
        )
        db.add(res)
        db.flush()
        stale = Exercise(
            id="ex-stale-cat",
            origin="catalog",
            resource_id=res.id,
            type="mcq",
            prompt="Old catalog Q?",
            choices='["A","B"]',
            answer="A",
            location="Problem 1",
            quote_hash=quote_hash("Old catalog Q?", ["A", "B"], "A"),
            source_hash="hash-old",
            license="CC-BY-4.0",
            verification_status="verified",
        )
        db.add(stale)
        db.flush()
        db.add(NodeExercise(node_id=node_id, exercise_id=stale.id, role="checkpoint"))
        for idx, ex_id in enumerate([*ex_ids[:9], stale.id]):
            db.add(
                ExerciseAttempt(
                    user_id=user_id, exercise_id=ex_id, node_id=node_id, response="A",
                    correct=True, created_at=now + timedelta(seconds=idx),
                )
            )
        db.flush()
        assert sync_checkpoint_score(db, node, user_id, now) == []
        assert node.best_test_score is None

        # Once the resource is back to the quoted text, the tenth answer counts.
        res.content_hash = "hash-old"
        db.flush()
        sync_checkpoint_score(db, node, user_id, now)
        assert node.best_test_score == 100.0

        # A tampered stored quote does not count either.
        db.rollback()
        node = db.get(RoadmapNode, node_id)
        src_id, ex_ids = _seed_ten_valid_exercises(db, course["id"], node_id, user_id)
        db.get(Exercise, ex_ids[0]).prompt = "Changed after quoting?"
        for idx, ex_id in enumerate(ex_ids):
            db.add(
                ExerciseAttempt(
                    user_id=user_id, exercise_id=ex_id, node_id=node_id, response="A",
                    correct=True, created_at=now + timedelta(seconds=idx),
                )
            )
        db.flush()
        sync_checkpoint_score(db, node, user_id, now)
        assert node.best_test_score is None

        # An edited learner page makes all of its quotes stale.
        db.get(Exercise, ex_ids[0]).prompt = "Question ex-0?"
        db.get(Source, src_id).text = "Edited page"
        db.flush()
        sync_checkpoint_score(db, node, user_id, now)
        assert node.best_test_score is None
        db.rollback()


def test_checkpoint_scoring_excludes_practice_only_ineligible_and_uncovered(
    app, client, clock
):
    """Practice-only links, rejected exercises, stale catalog resources, non-gradable proofs,
    and uncovered topics never count toward the 10-answer checkpoint threshold."""
    headers = _headers(client, "cp-exclude@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS201", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Sorting", "week": 1, "type": "topic"},
                {"title": "Midterm", "week": 2, "type": "milestone"},
                {"title": "Graphs", "week": 5, "type": "topic"},
            ]
        },
    ).json()
    nodes_by_title = {n["title"]: n["id"] for n in rm["nodes"]}
    topic_covered = nodes_by_title["Sorting"]
    topic_uncovered = nodes_by_title["Graphs"]
    milestone_id = nodes_by_title["Midterm"]
    now = clock[0]

    with app.state.database.sessions() as db:
        milestone = db.get(RoadmapNode, milestone_id)
        user_id = db.get(Roadmap, milestone.roadmap_id).user_id
        src = Source(
            course_id=course["id"], file_name="mix.txt", page=1, text="mix", kind="material"
        )
        subj = Subject(id="subj-excl-388", slug="excl-388", name="Excl")
        stale_res = Resource(
            id="res-stale-388",
            url="https://ocw.mit.edu/stale-388",
            canonical_url="https://ocw.mit.edu/stale-388",
            title="Stale Resource",
            license="CC-BY-4.0",
            content_hash="hash-stale",
            verification_status="stale",
            failed_checks=0,
        )
        ok_res = Resource(
            id="res-ok-388",
            url="https://ocw.mit.edu/ok-388",
            canonical_url="https://ocw.mit.edu/ok-388",
            title="OK Resource",
            license="CC-BY-4.0",
            content_hash="hash-ok",
            verification_status="verified",
            failed_checks=0,
        )
        db.add_all([src, subj, stale_res, ok_res])
        db.flush()
        db.add(NodeSubject(node_id=topic_covered, subject_id=subj.id, confidence=0.9, method="rule"))

        # 9 valid checkpoint exercises (1 short of 10).
        valid_ids = []
        for i in range(9):
            ex = Exercise(
                id=f"ex-valid-{i}",
                origin="user_material",
                source_id=src.id,
                page=1,
                owner_id=user_id,
                type="mcq",
                prompt=f"V{i}",
                choices='["A","B"]',
                answer="A",
                location="p.1",
                quote_hash=f"qhv-{i}",
                source_hash=f"shv-{i}",
                license="private",
            )
            db.add(ex)
            db.flush()
            db.add(NodeExercise(node_id=topic_covered, exercise_id=ex.id, role="checkpoint"))
            valid_ids.append(ex.id)

        # 5 ineligible extras that MUST NOT push count from 9 to >= 10:
        # 1) practice-only link (even with a subject match)
        ex_prac = Exercise(
            id="ex-prac-only",
            origin="catalog",
            resource_id=ok_res.id,
            type="mcq",
            prompt="Practice only?",
            choices='["A","B"]',
            answer="A",
            location="P1",
            quote_hash="qhp1",
            source_hash="hash-ok",
            license="CC-BY-4.0",
        )
        # 2) rejected quote
        ex_rej = Exercise(
            id="ex-rejected",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=user_id,
            type="mcq",
            prompt="Removed?",
            choices='["A","B"]',
            answer="A",
            location="p.1",
            quote_hash="qhr1",
            source_hash="shr1",
            license="private",
            verification_status="rejected",
        )
        # 3) stale catalog resource
        ex_stale = Exercise(
            id="ex-stale-res",
            origin="catalog",
            resource_id=stale_res.id,
            type="mcq",
            prompt="Stale?",
            choices='["A","B"]',
            answer="A",
            location="P2",
            quote_hash="qhs1",
            source_hash="hash-stale",
            license="CC-BY-4.0",
        )
        # 4) non-gradable proof exercise
        ex_proof = Exercise(
            id="ex-proof",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=user_id,
            type="proof",
            prompt="Prove X.",
            choices="[]",
            answer="Proof sketch",
            location="p.1",
            quote_hash="qhpr1",
            source_hash="shpr1",
            license="private",
        )
        # 5) checkpoint on an UNCOVERED future topic (week 5 > milestone week 2)
        ex_uncovered = Exercise(
            id="ex-uncovered",
            origin="user_material",
            source_id=src.id,
            page=1,
            owner_id=user_id,
            type="mcq",
            prompt="Future?",
            choices='["A","B"]',
            answer="A",
            location="p.1",
            quote_hash="qhu1",
            source_hash="shu1",
            license="private",
        )
        db.add_all([ex_prac, ex_rej, ex_stale, ex_proof, ex_uncovered])
        db.flush()
        db.add_all(
            [
                ExerciseSubject(exercise_id=ex_prac.id, subject_id=subj.id),
                NodeExercise(node_id=topic_covered, exercise_id=ex_prac.id, role="practice"),
                NodeExercise(node_id=topic_covered, exercise_id=ex_rej.id, role="checkpoint"),
                ExerciseSubject(exercise_id=ex_stale.id, subject_id=subj.id),
                NodeExercise(node_id=topic_covered, exercise_id=ex_proof.id, role="checkpoint"),
                NodeExercise(node_id=topic_uncovered, exercise_id=ex_uncovered.id, role="checkpoint"),
            ]
        )

        for idx, ex_id in enumerate(
            [*valid_ids, ex_prac.id, ex_rej.id, ex_stale.id, ex_proof.id, ex_uncovered.id]
        ):
            db.add(
                ExerciseAttempt(
                    user_id=user_id,
                    exercise_id=ex_id,
                    node_id=milestone_id,
                    response="A",
                    correct=True,
                    created_at=now + timedelta(seconds=idx),
                )
            )
        db.flush()

        sync_checkpoint_score(db, milestone, user_id, now + timedelta(seconds=30))
        assert milestone.best_test_score is None
        assert milestone.status != "verified_passed"
        db.rollback()


# --- Item B: Migration 0034 score repair ----------------------------------------------------


def test_migration_0034_backfill_inherited_subject_max_score_and_conditional_update(
    monkeypatch,
):
    """B(1,2,3,5): The repair handles subject matches, preserves peak historical score,
    raises lower existing scores (60->80), never replaces higher scores (90), and works
    across chunked IN-lists on an in-memory DB."""
    m0034 = _load_migration_0034()
    # Force multi-chunk execution on small test fixtures to prove chunking correctness.
    monkeypatch.setattr(m0034, "_IN_CHUNK_SIZE", 2)
    chunk_lengths: list[int] = []
    real_chunks = m0034._chunks

    def recording_chunks(items, size=None):
        for chunk in real_chunks(items, size):
            chunk_lengths.append(len(chunk))
            yield chunk

    monkeypatch.setattr(m0034, "_chunks", recording_chunks)

    db_inst = Database("sqlite://")
    db_inst.create_schema()
    try:
        with db_inst.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, name, account_level, created_at) "
                    "VALUES ('u33', 'u33@example.com', 'h', 'U33', 'university', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO courses (id, owner_id, title, code, language, created_at) "
                    "VALUES ('c33', 'u33', 'CS', 'CS33', 'en', '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO roadmaps (id, course_id, user_id, title, created_at) "
                    "VALUES ('r33', 'c33', 'u33', 'RM33', '2026-01-01 00:00:00')"
                )
            )
            # 1 topic + 3 milestones: NULL (peak 90 then retake 40), 60 (raise -> 80), 90 (keep 90)
            for nid, title, ntype, week, covers, best in [
                ("t33", "Topic", "topic", 1, None, None),
                ("m33-null", "M Null", "milestone", 2, '["t33"]', None),
                ("m33-raise", "M Raise", "milestone", 2, '["t33"]', 60.0),
                ("m33-keep", "M Keep", "milestone", 2, '["t33"]', 90.0),
            ]:
                conn.execute(
                    text(
                        "INSERT INTO roadmap_nodes "
                        "(id, roadmap_id, title, type, week, covers, status, best_test_score, position) "
                        "VALUES (:id, 'r33', :title, :type, :week, :covers, 'available', :best, 0)"
                    ),
                    {
                        "id": nid,
                        "title": title,
                        "type": ntype,
                        "week": week,
                        "covers": covers,
                        "best": best,
                    },
                )
            conn.execute(
                text(
                    "INSERT INTO subjects (id, slug, name) VALUES ('s33', 'subj-33', 'Subj 33')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO node_subjects (node_id, subject_id, confidence, method) "
                    "VALUES ('t33', 's33', 0.85, 'rule')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO resources "
                    "(id, url, canonical_url, title, license, content_hash, verification_status, failed_checks) "
                    "VALUES ('res33', 'https://ocw.mit.edu/33', 'https://ocw.mit.edu/33', 'R33', "
                    "'CC-BY-4.0', 'ch33', 'verified', 0)"
                )
            )
            for i in range(10):
                conn.execute(
                    text(
                        "INSERT INTO exercises (id, origin, resource_id, type, prompt, choices, answer, "
                        "location, difficulty, bloom_level, quote_hash, source_hash, license, verification_status) "
                        "VALUES (:id, 'catalog', 'res33', 'mcq', :p, '[\"A\",\"B\"]', 'A', "
                        "'P', 1, 'understand', :qh, 'ch33', 'CC-BY-4.0', 'verified')"
                    ),
                    {"id": f"e33-{i}", "p": f"Q{i}", "qh": quote_hash(f"Q{i}", ["A", "B"], "A")},
                )
                conn.execute(
                    text(
                        "INSERT INTO exercise_subjects (exercise_id, subject_id) "
                        "VALUES (:eid, 's33')"
                    ),
                    {"eid": f"e33-{i}"},
                )

            # m33-null: first pass 9/10 = 90%, then retake down to 4/10 = 40% -> peak must be 90.0.
            for i in range(10):
                conn.execute(
                    text(
                        "INSERT INTO exercise_attempts (id, user_id, exercise_id, node_id, response, correct, created_at) "
                        "VALUES (:id, 'u33', :eid, 'm33-null', 'A', :ok, :ts)"
                    ),
                    {
                        "id": f"a33-n1-{i}",
                        "eid": f"e33-{i}",
                        "ok": 1 if i < 9 else 0,
                        "ts": f"2026-01-01 00:00:{i:02d}",
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO exercise_attempts (id, user_id, exercise_id, node_id, response, correct, created_at) "
                        "VALUES (:id, 'u33', :eid, 'm33-null', 'B', :ok, :ts)"
                    ),
                    {
                        "id": f"a33-n2-{i}",
                        "eid": f"e33-{i}",
                        "ok": 1 if i < 4 else 0,
                        "ts": f"2026-01-01 00:01:{i:02d}",
                    },
                )

            # m33-raise (stored 60.0) and m33-keep (stored 90.0): both score 8/10 = 80.0%.
            for nid in ("m33-raise", "m33-keep"):
                for i in range(10):
                    conn.execute(
                        text(
                            "INSERT INTO exercise_attempts (id, user_id, exercise_id, node_id, response, correct, created_at) "
                            "VALUES (:id, 'u33', :eid, :nid, 'A', :ok, :ts)"
                        ),
                        {
                            "id": f"a33-{nid}-{i}",
                            "eid": f"e33-{i}",
                            "nid": nid,
                            "ok": 1 if i < 8 else 0,
                            "ts": f"2026-01-01 00:02:{i:02d}",
                        },
                    )

            m0034._backfill_best_test_score(conn)

            scores = dict(
                conn.execute(
                    text(
                        "SELECT id, best_test_score FROM roadmap_nodes "
                        "WHERE id IN ('m33-null', 'm33-raise', 'm33-keep')"
                    )
                ).all()
            )
            assert scores == {"m33-null": 90.0, "m33-raise": 80.0, "m33-keep": 90.0}
            # Every candidate query really ran in several chunks of two.
            assert chunk_lengths and max(chunk_lengths) == 2
            assert chunk_lengths.count(2) > 1
    finally:
        db_inst.engine.dispose()


def test_migration_0034_offline_sql_mode_skips_backfill_without_crashing(capsys):
    """B(4): `alembic upgrade ... --sql` must emit DDL + a clear comment without crashing,
    telling an operator what to run before and after applying the SQL."""
    # No ini file: alembic/env.py would otherwise run logging.fileConfig, which disables
    # every existing logger and breaks caplog-based tests that run later in the session.
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(cfg, "0032_rec_target_proficiency:0034_checkpoint_score_backfill", sql=True)
    sql = capsys.readouterr().out
    assert "CREATE TABLE diagnostic_sessions" in sql
    assert "Skipped roadmap_nodes.best_test_score data backfill in offline SQL mode" in sql
    assert "Skipped roadmap_nodes.best_test_score repair (0034) in offline SQL mode" in sql
    assert "Before applying this SQL" in sql
    assert "After applying it" in sql


def test_migration_0034_repairs_db_at_0033_and_skips_gate_locked_stages(tmp_path):
    """A database already at 0033 gets the repair on `upgrade head`: a subject-matched
    checkpoint is scored, while a stage its unfinished prerequisite locks keeps its
    graded attempts without a (passing) score."""
    db_path = tmp_path / "m0034.db"
    url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    engine = create_engine(url)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0033_diagnostic_sessions")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, password_hash, name, account_level, created_at) "
                "VALUES ('u34', 'u34@example.com', 'h', 'U34', 'university', '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO courses (id, owner_id, title, code, language, created_at) "
                "VALUES ('c34', 'u34', 'CS', 'CS34', 'en', '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO roadmaps (id, course_id, user_id, title, created_at) "
                "VALUES ('r34', 'c34', 'u34', 'RM34', '2026-01-01 00:00:00')"
            )
        )
        # open -> its own subject match scores it; locked is behind an unfinished parent.
        for nid, title in [("parent", "Arrays"), ("open", "Sorting"), ("locked", "Trees")]:
            conn.execute(
                text(
                    "INSERT INTO roadmap_nodes (id, roadmap_id, title, type, week, status, position) "
                    "VALUES (:id, 'r34', :title, 'topic', 1, 'available', 0)"
                ),
                {"id": nid, "title": title},
            )
        conn.execute(
            text(
                "INSERT INTO roadmap_edges (roadmap_id, parent_id, child_id, kind, origin, "
                "confidence, reason, created_at) VALUES ('r34', 'parent', 'locked', "
                "'strict', 'llm', 1.0, '', '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            text("INSERT INTO subjects (id, slug, name) VALUES ('s34', 'subj-34', 'Subj 34')")
        )
        conn.execute(
            text(
                "INSERT INTO resources "
                "(id, url, canonical_url, title, license, content_hash, verification_status, "
                "failed_checks) VALUES ('res34', 'https://ocw.mit.edu/34', "
                "'https://ocw.mit.edu/34', 'R34', 'CC-BY-4.0', 'ch34', 'verified', 0)"
            )
        )
        for nid in ("open", "locked"):
            conn.execute(
                text(
                    "INSERT INTO node_subjects (node_id, subject_id, confidence, method) "
                    "VALUES (:nid, 's34', 0.85, 'rule')"
                ),
                {"nid": nid},
            )
        for i in range(10):
            conn.execute(
                text(
                    "INSERT INTO exercises (id, origin, resource_id, type, prompt, choices, answer, "
                    "location, difficulty, bloom_level, quote_hash, source_hash, license, "
                    "verification_status) VALUES (:id, 'catalog', 'res34', 'mcq', :p, "
                    "'[\"A\",\"B\"]', 'A', 'P', 1, 'understand', :qh, 'ch34', 'CC-BY-4.0', "
                    "'verified')"
                ),
                {"id": f"e34-{i}", "p": f"Q{i}", "qh": quote_hash(f"Q{i}", ["A", "B"], "A")},
            )
            conn.execute(
                text(
                    "INSERT INTO exercise_subjects (exercise_id, subject_id) VALUES (:eid, 's34')"
                ),
                {"eid": f"e34-{i}"},
            )
            for nid in ("open", "locked"):
                conn.execute(
                    text(
                        "INSERT INTO exercise_attempts (id, user_id, exercise_id, node_id, "
                        "response, correct, created_at) VALUES (:id, 'u34', :eid, :nid, 'A', 1, "
                        ":ts)"
                    ),
                    {
                        "id": f"a34-{nid}-{i}",
                        "eid": f"e34-{i}",
                        "nid": nid,
                        "ts": f"2026-01-01 00:00:{i:02d}",
                    },
                )
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    with engine.connect() as conn:
        scores = dict(
            conn.execute(text("SELECT id, best_test_score FROM roadmap_nodes")).all()
        )
        graded = conn.execute(
            text("SELECT COUNT(*) FROM exercise_attempts WHERE node_id = 'locked'")
        ).scalar()
    engine.dispose()
    assert scores == {"parent": None, "open": 100.0, "locked": None}
    assert graded == 10


# --- Item C: Formative cards stay attached to owning stage --------------------------------


def test_formative_cards_stay_attached_to_owning_stage_with_shared_concept(app, client):
    """Submitting Stage B when it shares a normalized concept/source with Stage A must not
    hijack Stage A's synthetic formative cards; repeat submissions keep updating each stage."""
    headers = _headers(client, "formative-stage-scope@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "code": "CS163", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Hash Tables", "week": 1, "type": "topic"},
                {"title": "Hash Tables!", "week": 2, "type": "topic"},
            ]
        },
    ).json()
    stage_a = next(n["id"] for n in rm["nodes"] if n["title"] == "Hash Tables")
    stage_b = next(n["id"] for n in rm["nodes"] if n["title"] == "Hash Tables!")

    upload = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={
            "file": (
                "hashing.txt",
                (
                    b"Hash Tables use a compression map to index buckets evenly. "
                    b"Separate chaining stores colliding keys inside linked lists at each bucket. "
                    b"Universal hashing picks a hash function at random for O(1) expected chains."
                ),
                "text/plain",
            )
        },
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text

    def _fetch_and_submit(node_id: str) -> list[str]:
        res_get = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
        assert res_get.status_code == 200, res_get.text
        with app.state.database.sessions() as db:
            rows = list(
                db.scalars(
                    select(FormativeAssessment).where(FormativeAssessment.node_id == node_id)
                )
            )
            assert rows
            answers = [{"question_id": r.id, "selected_index": r.correct_index} for r in rows]
            expected_item_ids = [f"formative:{r.id}" for r in rows]
        res_sub = client.post(
            f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
            headers=headers,
            json={"answers": answers},
        )
        assert res_sub.status_code == 200, res_sub.text
        return expected_item_ids

    items_a = _fetch_and_submit(stage_a)
    items_b = _fetch_and_submit(stage_b)
    assert set(items_a).isdisjoint(set(items_b))

    with app.state.database.sessions() as db:
        node_a = db.get(RoadmapNode, stage_a)
        node_b = db.get(RoadmapNode, stage_b)
        assert node_a.concept_id is not None and node_a.concept_id == node_b.concept_id
        cards_a = list(db.scalars(select(ReviewCard).where(ReviewCard.node_id == stage_a)))
        cards_b = list(db.scalars(select(ReviewCard).where(ReviewCard.node_id == stage_b)))
        assert sorted(c.item_id for c in cards_a) == sorted(items_a)
        assert sorted(c.item_id for c in cards_b) == sorted(items_b)
        logs_a_before = len(
            list(db.scalars(select(ReviewLog).where(ReviewLog.node_id == stage_a)))
        )

    # A retake on Stage A gets its own questions (#579): Stage A's cards are updated and
    # extended without touching Stage B's cards.
    items_a2 = _fetch_and_submit(stage_a)
    assert set(items_a2).isdisjoint(items_a)
    with app.state.database.sessions() as db:
        cards_a2 = list(db.scalars(select(ReviewCard).where(ReviewCard.node_id == stage_a)))
        cards_b2 = list(db.scalars(select(ReviewCard).where(ReviewCard.node_id == stage_b)))
        assert sorted(c.item_id for c in cards_a2) == sorted(items_a + items_a2)
        assert sorted(c.item_id for c in cards_b2) == sorted(items_b)
        logs_a_after = len(
            list(db.scalars(select(ReviewLog).where(ReviewLog.node_id == stage_a)))
        )
        assert logs_a_after == logs_a_before + len(items_a) + len(items_a2)


# --- Item D: Schedule-only cards excluded from /reviews/due BEFORE LIMIT ------------------


def test_schedule_only_formative_cards_stay_out_of_due_reviews_before_limit(
    app, client, clock
):
    """Schedule-only formative cards and rejected-exercise items stay out of `/reviews/due`
    before LIMIT so they cannot crowd out real verified review cards, while remaining in
    `review_cards` for internal scheduling."""
    headers = _headers(client, "due-filter@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "code": "CS163", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Hash Tables", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]

    upload = client.post(
        f"/api/v1/courses/{course['id']}/sources",
        headers=headers,
        files={
            "file": (
                "hashing.txt",
                (
                    b"Hash Tables use a compression map to index buckets evenly. "
                    b"Separate chaining stores colliding keys inside linked lists at each bucket. "
                    b"Universal hashing picks a hash function at random for O(1) expected chains."
                ),
                "text/plain",
            )
        },
        data={"kind": "material"},
    )
    assert upload.status_code == 201, upload.text
    assert client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers).status_code == 200

    with app.state.database.sessions() as db:
        rows = list(
            db.scalars(select(FormativeAssessment).where(FormativeAssessment.node_id == node_id))
        )
        answers = [{"question_id": r.id, "selected_index": r.correct_index} for r in rows]
    assert (
        client.post(
            f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
            headers=headers,
            json={"answers": answers},
        ).status_code
        == 200
    )

    now = clock[0]
    verified_item_id = str(uuid4())
    rejected_item_id = str(uuid4())
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        user_id = db.get(Roadmap, node.roadmap_id).user_id
        # Make formative schedule-only cards heavily overdue (3 days ago).
        formative_cards = list(
            db.scalars(select(ReviewCard).where(ReviewCard.user_id == user_id))
        )
        assert formative_cards and all(c.item_id.startswith("formative:") for c in formative_cards)
        for card in formative_cards:
            card.due_at = now - timedelta(days=3)

        # Create 1 verified quoted exercise item (due 1 hour ago) and 1 rejected exercise item (due 4 days ago).
        page_text = (
            "Hash Tables\n"
            "Exercise 1: What is expected lookup time?\nA. O(1)\nB. O(n)\nAnswer: A\n"
            "Exercise 2: Rejected quote?\nA. Yes\nB. No\nAnswer: A\n"
        )
        src = Source(
            course_id=course["id"],
            file_name="qs.txt",
            page=1,
            text=page_text,
            kind="material",
        )
        db.add(src)
        db.flush()
        ex_ok, ex_bad = store_private(db, course["id"], "qs.txt", user_id)
        db.get(Exercise, ex_bad["id"]).verification_status = "rejected"
        db.add_all(
            [
                Item(
                    id=verified_item_id,
                    concept_id=node.concept_id,
                    exercise_id=ex_ok["id"],
                    source_id=src.id,
                    type="mcq",
                    prompt=ex_ok["prompt"],
                    choices=json.dumps(ex_ok["choices"]),
                    answer=ex_ok["answer"],
                    status="ready",
                ),
                Item(
                    id=rejected_item_id,
                    concept_id=node.concept_id,
                    exercise_id=ex_bad["id"],
                    source_id=src.id,
                    type="mcq",
                    prompt=ex_bad["prompt"],
                    choices=json.dumps(ex_bad["choices"]),
                    answer=ex_bad["answer"],
                    status="ready",
                ),
                ReviewCard(
                    user_id=user_id,
                    item_id=verified_item_id,
                    node_id=node_id,
                    due_at=now - timedelta(hours=1),
                ),
                ReviewCard(
                    user_id=user_id,
                    item_id=rejected_item_id,
                    node_id=node_id,
                    due_at=now - timedelta(days=4),
                ),
            ]
        )
        db.commit()

    # With limit=1, the older formative & rejected cards MUST NOT consume the slot.
    due_one = client.get("/api/v1/reviews/due?limit=1", headers=headers)
    assert due_one.status_code == 200, due_one.text
    assert [c["item_id"] for c in due_one.json()] == [verified_item_id]
    assert due_one.json()[0]["prompt"] == "What is expected lookup time?"

    # With limit=50, formative & rejected cards still stay out of /reviews/due.
    due_all = client.get("/api/v1/reviews/due?limit=50", headers=headers).json()
    assert [c["item_id"] for c in due_all] == [verified_item_id]

    # The weekly summary lists the stage for its one shown card, and drops it once only
    # hidden formative and rejected cards are left.
    weekly = client.get("/api/v1/reports/weekly", headers=headers).json()
    assert [n["id"] for n in weekly["review_nodes"]] == [node_id]
    with app.state.database.sessions() as db:
        db.delete(db.get(ReviewCard, (user_id, verified_item_id)))
        db.commit()
    weekly = client.get("/api/v1/reports/weekly", headers=headers).json()
    assert weekly["review_nodes"] == []

    # Internal scheduling still sees the formative schedule-only cards in review_cards.
    with app.state.database.sessions() as db:
        stored_formative = list(
            db.scalars(
                select(ReviewCard).where(
                    ReviewCard.node_id == node_id,
                    ReviewCard.item_id.startswith("formative:"),
                )
            )
        )
        assert len(stored_formative) == len(formative_cards)


# --- Item E: SQLite write reservation inside _stage_write_lock ----------------------------


def test_stage_write_lock_acquires_sqlite_write_reservation_before_read(app, client):
    """_stage_write_lock takes its write lock before any read and rolls back on exception:
    on SQLite a write-reservation UPDATE, on PostgreSQL the roadmap then the node row lock."""
    headers = _headers(client, "sqlite-lock@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "code": "CS163", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Trees", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]

    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement.strip())

    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        engine = db.get_bind()
        dialect = engine.dialect.name
        event.listen(engine, "before_cursor_execute", _capture)
        try:
            with pytest.raises(RuntimeError, match="abort"), _stage_write_lock(db, node):
                raise RuntimeError("abort")
        finally:
            event.remove(engine, "before_cursor_execute", _capture)
        assert not db.in_transaction()

    assert statements, "expected SQL statements under _stage_write_lock"
    if dialect == "sqlite":
        # The write reservation comes before any read.
        assert statements[0].upper().startswith("UPDATE ROADMAP_NODES"), statements
    else:
        # PostgreSQL: the roadmap row lock, then the node row lock, before the refresh.
        first, second = (" ".join(s.upper().split()) for s in statements[:2])
        assert first.startswith("SELECT ROADMAPS.ID"), statements
        assert first.endswith("FOR NO KEY UPDATE"), statements
        assert second.startswith("SELECT ROADMAP_NODES.ID"), statements
        assert second.endswith("FOR UPDATE"), statements


# --- Items F & G: Prerequisite gate check and downstream unlock on checkpoint -------------


def test_locked_stage_checkpoint_attempts_record_grades_without_verifying(app, client):
    """F: Answering a full 10-question checkpoint on a gate-locked stage still records graded
    attempts (201, correct=True), but never sets best_test_score or verified_passed."""
    headers = _headers(client, "cp-locked-gate@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "code": "CS163", "language": "en", "gating_mode": "strict"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Arrays", "week": 1, "type": "topic"},
                {"title": "Trees", "week": 2, "type": "topic"},
            ]
        },
    ).json()
    stage_a = next(n["id"] for n in rm["nodes"] if n["title"] == "Arrays")
    stage_b = next(n["id"] for n in rm["nodes"] if n["title"] == "Trees")
    edge = client.post(
        f"/api/v1/roadmaps/{rm['id']}/graph/edges",
        headers=headers,
        json={"parent": stage_a, "child": stage_b, "kind": "strict", "reason": "prereq"},
    )
    assert edge.status_code == 201, edge.text

    with app.state.database.sessions() as db:
        user_id = db.get(Roadmap, rm["id"]).user_id
        _, ex_ids = _seed_ten_valid_exercises(
            db, course["id"], stage_b, user_id, role="checkpoint", prefix="lockedb"
        )
        db.commit()

    for ex_id in ex_ids:
        resp = client.post(
            f"/api/v1/roadmap-nodes/{stage_b}/exercises/{ex_id}/attempts",
            headers=headers,
            json={"response": "A"},
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["correct"] is True

    with app.state.database.sessions() as db:
        attempts = list(
            db.scalars(select(ExerciseAttempt).where(ExerciseAttempt.node_id == stage_b))
        )
        assert len(attempts) == 10 and all(a.correct is True for a in attempts)
        node_b = db.get(RoadmapNode, stage_b)
        assert node_b.best_test_score is None
        assert node_b.status != "verified_passed"
        events = list(
            db.scalars(select(NodeStatusEvent).where(NodeStatusEvent.node_id == stage_b))
        )
        assert events == []


def test_checkpoint_pass_records_downstream_unlock_events(app, client):
    """G: Passing a prerequisite stage via its 10-question checkpoint verifies the stage
    and audits downstream unlocks (`unlocked_by:<parent_id>`) before commit."""
    headers = _headers(client, "cp-unlock@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "DSA", "code": "CS163", "language": "en", "gating_mode": "strict"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Arrays", "week": 1, "type": "topic"},
                {"title": "Trees", "week": 2, "type": "topic"},
            ]
        },
    ).json()
    stage_a = next(n["id"] for n in rm["nodes"] if n["title"] == "Arrays")
    stage_b = next(n["id"] for n in rm["nodes"] if n["title"] == "Trees")
    edge = client.post(
        f"/api/v1/roadmaps/{rm['id']}/graph/edges",
        headers=headers,
        json={"parent": stage_a, "child": stage_b, "kind": "strict", "reason": "prereq"},
    )
    assert edge.status_code == 201, edge.text

    with app.state.database.sessions() as db:
        user_id = db.get(Roadmap, rm["id"]).user_id
        _, ex_ids = _seed_ten_valid_exercises(
            db, course["id"], stage_a, user_id, role="checkpoint", prefix="unlocka"
        )
        db.commit()

    for idx, ex_id in enumerate(ex_ids):
        resp = client.post(
            f"/api/v1/roadmap-nodes/{stage_a}/exercises/{ex_id}/attempts",
            headers=headers,
            json={"response": "A" if idx < 8 else "B"},
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["correct"] is (idx < 8)

    with app.state.database.sessions() as db:
        node_a = db.get(RoadmapNode, stage_a)
        assert node_a.best_test_score == 80.0
        assert node_a.status == "verified_passed"
        unlock_events = [
            (e.from_status, e.to_status, e.reason)
            for e in db.scalars(select(NodeStatusEvent).where(NodeStatusEvent.node_id == stage_b))
            if e.reason.startswith("unlocked_by:")
        ]
        assert unlock_events == [("locked", "available", f"unlocked_by:{stage_a}")]

    ws = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    stages = {s["node_id"]: s for s in ws["stages"]}
    assert stages[stage_a]["status"] == "verified_passed"
    assert stages[stage_b]["gate_locked"] is False
    assert stages[stage_b]["status"] == "available"


# --- Item H: Formative submit rejects stale/mismatched question_ids -----------------------


def test_formative_submit_rejects_stale_or_mismatched_question_ids_with_409(app, client):
    """H: Submitting stale question_ids after a formative assessment refresh (or extra/
    duplicate ids) must return 409 assessment_changed without scoring 0% or mutating state."""
    headers = _headers(client, "stale-submit@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS200", "language": "en"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Graph Traversal", "week": 1, "type": "topic"}]},
    ).json()
    node_id = rm["nodes"][0]["id"]

    with app.state.database.sessions() as db:
        db.add(
            Source(
                id="src-old-388",
                course_id=course["id"],
                kind="material",
                file_name="old.txt",
                page=1,
                text=(
                    "Graph Traversal uses breadth-first search with a queue for shortest paths. "
                    "Depth-first search explores vertices recursively using a discovery stack. "
                    "Topological ordering sequences directed acyclic graphs in linear time."
                ),
            )
        )
        db.commit()

    first = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert first.status_code == 200, first.text
    old_questions = first.json()["questions"]
    assert len(old_questions) >= 3

    # Replace source and trigger regeneration so old question IDs become stale.
    with app.state.database.sessions() as db:
        db.delete(db.get(Source, "src-old-388"))
        db.add(
            Source(
                id="src-new-388",
                course_id=course["id"],
                kind="material",
                file_name="new.txt",
                page=1,
                text=(
                    "Graph Traversal visits reachable vertices systematically across edges. "
                    "Adjacency lists store outgoing neighbors efficiently for sparse graphs. "
                    "Connected components partition undirected graphs into maximal subgraphs."
                ),
            )
        )
        db.commit()

    refreshed = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers)
    assert refreshed.status_code == 200, refreshed.text
    new_questions = refreshed.json()["questions"]
    assert {q["id"] for q in new_questions}.isdisjoint({q["id"] for q in old_questions})

    # 1. Stale question IDs from before refresh -> 409 assessment_changed (never 0% needs_review).
    stale_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={
            "answers": [
                {"question_id": q["id"], "selected_index": 0} for q in old_questions
            ]
        },
    )
    assert stale_resp.status_code == 409, stale_resp.text
    assert stale_resp.json()["detail"] == "assessment_changed"

    # 2. A partial answer set of current ids is still graded (unanswered count as wrong),
    # so it is not rejected; covered by existing formative tests. Skip submitting it here
    # to keep the stage unmutated for the assertions below.

    # 3. Duplicate question IDs -> 409 assessment_changed.
    dup_answers = [{"question_id": q["id"], "selected_index": 0} for q in new_questions]
    dup_answers.append({"question_id": new_questions[0]["id"], "selected_index": 1})
    dup_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={"answers": dup_answers},
    )
    assert dup_resp.status_code == 409, dup_resp.text
    assert dup_resp.json()["detail"] == "assessment_changed"

    # Stage must remain unmutated after all rejected submissions.
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        assert node.best_test_score is None
        assert node.status == "available"
        rows = list(
            db.scalars(select(FormativeAssessment).where(FormativeAssessment.node_id == node_id))
        )
        valid_answers = [{"question_id": r.id, "selected_index": r.correct_index} for r in rows]

    # 4. Current question IDs succeed normally.
    ok_resp = client.post(
        f"/api/v1/roadmap-nodes/{node_id}/assessment:submit",
        headers=headers,
        json={"answers": valid_answers},
    )
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["score_pct"] == 100.0
    assert ok_resp.json()["new_status"] == "verified_passed"
