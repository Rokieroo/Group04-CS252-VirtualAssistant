"""Storage and session lifecycle for self-study onboarding diagnostic (#330).

Sessions live in ``diagnostic_sessions`` so that start and submit may be served by
different workers (#407); the stored result makes a repeated submit idempotent.
"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.catalog.taxonomy import tag_records
from app.llm import LLMClient
from app.onboarding import (
    DiagnosticSession,
    grade_diagnostic_session,
    start_diagnostic_session,
)
from app.onboarding.diagnostic import (
    DiagnosticQuestion,
    _node_topics,
    _resolve_goal_language,
)

from .catalog_repository import save_node_sources, verified_catalog
from .models import (
    Course,
    CoursePrereq,
    DiagnosticSessionRow,
    Roadmap,
    RoadmapNode,
    User,
    utcnow,
)

_SESSION_TTL = timedelta(hours=24)
_SUBMIT_LOCK_STRIPES = 64
# In-process serialization in front of the row lock (SQLite has no row locks).
_SUBMIT_LOCKS: tuple[threading.Lock, ...] = tuple(
    threading.Lock() for _ in range(_SUBMIT_LOCK_STRIPES)
)


def _encode_session(session: DiagnosticSession) -> str:
    return json.dumps(asdict(session), ensure_ascii=False)


def _decode_session(payload: str) -> DiagnosticSession:
    data = json.loads(payload)
    data["mapped_course_ids"] = tuple(data["mapped_course_ids"])
    data["questions"] = tuple(
        DiagnosticQuestion(**{**q, "choices": tuple(q["choices"])}) for q in data["questions"]
    )
    return DiagnosticSession(**data)


def _store_session(db: Session, user_id: str, session: DiagnosticSession) -> None:
    now = utcnow()
    # The learner's expired, never-submitted sessions go as a new one starts.
    db.execute(
        delete(DiagnosticSessionRow).where(
            DiagnosticSessionRow.user_id == user_id,
            DiagnosticSessionRow.expires_at <= now,
            DiagnosticSessionRow.submitted_at.is_(None),
        )
    )
    db.add(
        DiagnosticSessionRow(
            user_id=user_id,
            diagnostic_id=session.diagnostic_id,
            track=session.track,
            session=_encode_session(session),
            created_at=now,
            expires_at=now + _SESSION_TTL,
        )
    )
    db.commit()


def _get_session(user_id: str, diagnostic_id: str, db: Session) -> DiagnosticSession | None:
    """The learner's unexpired session (another learner's is never found)."""
    row = db.get(DiagnosticSessionRow, (user_id, diagnostic_id))
    if row is None or (row.submitted_at is None and row.expires_at <= utcnow()):
        return None
    return _decode_session(row.session)


def start_onboarding_diagnostic(
    user: User,
    *,
    track: str | None,
    goal_text: str,
    self_level: str,
    weekly_hours: float,
    target_deadline: str | None,
    llm: LLMClient | None = None,
    db: Session,
) -> dict[str, Any]:
    """Start a 5-8 question cited diagnostic session without leaking answer keys."""
    resolved_track = track or ("k12_vn" if user.account_level == "k12" else "it_cs")
    session = start_diagnostic_session(
        track=resolved_track,  # type: ignore[arg-type]
        goal_text=goal_text,
        self_level=self_level,  # type: ignore[arg-type]
        weekly_hours=weekly_hours,
        target_deadline=target_deadline,
        llm=llm,
    )
    _store_session(db, user.id, session)
    return {
        "diagnostic_id": session.diagnostic_id,
        "track": session.track,
        "provider": session.provider,
        "fallback_reason": session.fallback_reason,
        "questions": [q.public_dict() for q in session.questions],
    }


def _get_submit_lock(key: tuple[str, str]) -> threading.Lock:
    return _SUBMIT_LOCKS[hash(key) % _SUBMIT_LOCK_STRIPES]


def submit_onboarding_diagnostic(
    db: Session,
    user: User,
    diagnostic_id: str,
    answers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Grade diagnostic answers, persist seeded courses/roadmaps, and return ProgramMapOut."""
    key = (user.id, diagnostic_id)
    with _get_submit_lock(key):
        row = _lock_session_row(db, user.id, diagnostic_id)
        if row is None:
            db.rollback()
            raise HTTPException(404, "Diagnostic session not found")
        if row.result is not None:
            result = json.loads(row.result)
            db.rollback()
            return result
        if row.expires_at <= utcnow():
            db.rollback()
            raise HTTPException(404, "Diagnostic session not found")
        session = _decode_session(row.session)

        graded = grade_diagnostic_session(session, answers)
        program_map = graded["program_map"]
        nodes_by_id = {n["id"]: n for n in session.framework["nodes"]}
        level_label = "k12" if session.track == "k12_vn" else "university"
        lang = session.language or _resolve_goal_language(session.track, session.goal_text)

        id_remap: dict[str, str] = {}
        rm_remap: dict[str, str] = {}
        first_node_by_course: dict[str, str] = {}
        created_bundles: list[tuple[Course, Roadmap, list[RoadmapNode]]] = []

        for entry in program_map["courses"]:
            fw_id = entry["framework_course_id"]
            fw_node = nodes_by_id[fw_id]
            tested_topics = set(entry.get("tested_topics", ()))
            course = Course(
                owner_id=user.id,
                title=entry["title"],
                code=entry.get("code") or None,
                origin=entry.get("origin") or "curriculum_seed",
                level=level_label,
                language=lang,
            )
            db.add(course)
            db.flush()

            roadmap = Roadmap(
                course_id=course.id,
                user_id=user.id,
                title=f"{entry['title']} roadmap",
            )
            db.add(roadmap)
            db.flush()

            topics = _node_topics(fw_node, lang)
            first_node_id: str | None = None
            course_nodes: list[RoadmapNode] = []
            for idx, topic_title in enumerate(topics, start=1):
                node_known = (
                    "tested"
                    if topic_title in tested_topics
                    else ("inferred" if entry["known"] else None)
                )
                node = RoadmapNode(
                    roadmap_id=roadmap.id,
                    type="topic",
                    title=topic_title,
                    week=idx,
                    duration_minutes=60,
                    known=node_known,
                )
                db.add(node)
                db.flush()
                course_nodes.append(node)
                if first_node_id is None:
                    first_node_id = node.id
            created_bundles.append((course, roadmap, course_nodes))

            id_remap[entry["id"]] = course.id
            rm_remap[entry["roadmap_id"]] = roadmap.id
            if first_node_id is not None:
                first_node_by_course[course.id] = first_node_id
            entry["id"] = course.id
            entry["roadmap_id"] = roadmap.id

        seen_edges: set[tuple[str, str]] = set()
        created = set(id_remap.values())
        for edge in program_map["edges"]:
            edge["parent_course_id"] = id_remap.get(
                edge["parent_course_id"], edge["parent_course_id"]
            )
            edge["child_course_id"] = id_remap.get(
                edge["child_course_id"], edge["child_course_id"]
            )
            pair = (edge["parent_course_id"], edge["child_course_id"])
            # The program map's prerequisite edges are kept, between created courses only.
            if pair[0] in created and pair[1] in created and pair[0] != pair[1] and (
                pair not in seen_edges
            ):
                seen_edges.add(pair)
                db.add(
                    CoursePrereq(
                        parent_course_id=pair[0],
                        child_course_id=pair[1],
                        reason=str(edge.get("reason") or ""),
                        origin="curriculum_seed",
                    )
                )

        if program_map["up_next"] is not None:
            old_cid = program_map["up_next"]["course_id"]
            old_rm = program_map["up_next"]["roadmap_id"]
            new_cid = id_remap.get(old_cid, old_cid)
            program_map["up_next"]["course_id"] = new_cid
            program_map["up_next"]["roadmap_id"] = rm_remap.get(old_rm, old_rm)
            if new_cid in first_node_by_course:
                program_map["up_next"]["node_id"] = first_node_by_course[new_cid]

        tag_payloads = [
            {"id": node.id, "title": node.title, "course": course.title}
            for course, _roadmap, nodes in created_bundles
            for node in nodes
        ]
        if tag_payloads:
            tag_records(db, "node", tag_payloads, embedding=None, llm=None)
            now = utcnow()
            catalog = verified_catalog(db, now)
            for course, roadmap, nodes in created_bundles:
                if nodes:
                    save_node_sources(db, nodes, roadmap, course, now, catalog=catalog)

        result = {
            "diagnostic_summary": graded["diagnostic_summary"],
            "program_map": {
                "track": program_map["track"],
                "up_next": program_map["up_next"],
                "term_progress_pct": program_map["term_progress_pct"],
                "tiers": program_map["tiers"],
                "courses": [
                    {
                        "id": c["id"],
                        "roadmap_id": c["roadmap_id"],
                        "code": c["code"],
                        "title": c["title"],
                        "tier": c["tier"],
                        "status": c["status"],
                        "progress_pct": c["progress_pct"],
                        "origin": c["origin"],
                    }
                    for c in program_map["courses"]
                ],
                "edges": program_map["edges"],
            },
        }
        row.answers = json.dumps(answers, ensure_ascii=False)
        row.result = json.dumps(result, ensure_ascii=False)
        row.submitted_at = utcnow()
        db.commit()
        return result


def _lock_session_row(db: Session, user_id: str, diagnostic_id: str) -> DiagnosticSessionRow | None:
    """The session row, write-locked until commit so concurrent submits on any worker
    grade it once: a row lock on PostgreSQL, the database write lock on SQLite."""
    match = (
        DiagnosticSessionRow.user_id == user_id,
        DiagnosticSessionRow.diagnostic_id == diagnostic_id,
    )
    db.execute(update(DiagnosticSessionRow).where(*match).values(track=DiagnosticSessionRow.track))
    return db.scalar(
        select(DiagnosticSessionRow)
        .where(*match)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
