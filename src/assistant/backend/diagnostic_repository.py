"""Storage and session lifecycle for self-study onboarding diagnostic (#330)."""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.llm import LLMClient
from app.onboarding import (
    DiagnosticSession,
    grade_diagnostic_session,
    start_diagnostic_session,
)

from .models import Course, Roadmap, RoadmapNode, User

_SESSION_TTL_SECONDS = 24 * 3600
_SESSION_MAX_ENTRIES = 512
_SUBMIT_LOCK_STRIPES = 64
_DIAGNOSTICS: OrderedDict[tuple[str, str], tuple[float, DiagnosticSession]] = OrderedDict()
_SUBMITTED_RESULTS: OrderedDict[tuple[str, str], tuple[float, dict[str, Any]]] = OrderedDict()
_SUBMIT_LOCKS: tuple[threading.Lock, ...] = tuple(
    threading.Lock() for _ in range(_SUBMIT_LOCK_STRIPES)
)
_DIAGNOSTICS_LOCK = threading.Lock()


def _store_session(user_id: str, session: DiagnosticSession) -> None:
    key = (user_id, session.diagnostic_id)
    now_mono = time.monotonic()
    with _DIAGNOSTICS_LOCK:
        expired = [
            k
            for k, (created_at, _) in _DIAGNOSTICS.items()
            if now_mono - created_at > _SESSION_TTL_SECONDS
        ]
        for k in expired:
            del _DIAGNOSTICS[k]
        _DIAGNOSTICS[key] = (now_mono, session)
        _DIAGNOSTICS.move_to_end(key)
        while len(_DIAGNOSTICS) > _SESSION_MAX_ENTRIES:
            _DIAGNOSTICS.popitem(last=False)


def _get_session(user_id: str, diagnostic_id: str) -> DiagnosticSession | None:
    key = (user_id, diagnostic_id)
    now_mono = time.monotonic()
    with _DIAGNOSTICS_LOCK:
        entry = _DIAGNOSTICS.get(key)
        if entry is None:
            return None
        created_at, session = entry
        if now_mono - created_at > _SESSION_TTL_SECONDS:
            del _DIAGNOSTICS[key]
            return None
        return session


def start_onboarding_diagnostic(
    user: User,
    *,
    track: str | None,
    goal_text: str,
    self_level: str,
    weekly_hours: float,
    target_deadline: str | None,
    llm: LLMClient | None = None,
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
    _store_session(user.id, session)
    return {
        "diagnostic_id": session.diagnostic_id,
        "track": session.track,
        "provider": session.provider,
        "fallback_reason": session.fallback_reason,
        "questions": [q.public_dict() for q in session.questions],
    }


def _get_submit_lock(key: tuple[str, str]) -> threading.Lock:
    return _SUBMIT_LOCKS[hash(key) % _SUBMIT_LOCK_STRIPES]


def _get_submitted_result(key: tuple[str, str]) -> dict[str, Any] | None:
    now_mono = time.monotonic()
    with _DIAGNOSTICS_LOCK:
        entry = _SUBMITTED_RESULTS.get(key)
        if entry is None:
            return None
        created_at, result = entry
        if now_mono - created_at > _SESSION_TTL_SECONDS:
            del _SUBMITTED_RESULTS[key]
            return None
        return result


def _store_submitted_result(key: tuple[str, str], result: dict[str, Any]) -> None:
    now_mono = time.monotonic()
    with _DIAGNOSTICS_LOCK:
        _SUBMITTED_RESULTS[key] = (now_mono, result)
        _SUBMITTED_RESULTS.move_to_end(key)
        while len(_SUBMITTED_RESULTS) > _SESSION_MAX_ENTRIES:
            _SUBMITTED_RESULTS.popitem(last=False)


def submit_onboarding_diagnostic(
    db: Session,
    user: User,
    diagnostic_id: str,
    answers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Grade diagnostic answers, persist seeded courses/roadmaps, and return ProgramMapOut."""
    key = (user.id, diagnostic_id)
    with _get_submit_lock(key):
        existing = _get_submitted_result(key)
        if existing is not None:
            return existing

        session = _get_session(user.id, diagnostic_id)
        if session is None:
            raise HTTPException(404, "Diagnostic session not found")

        graded = grade_diagnostic_session(session, answers)
        program_map = graded["program_map"]
        nodes_by_id = {n["id"]: n for n in session.framework["nodes"]}
        level_label = "k12" if session.track == "k12_vn" else "university"
        lang = "vi" if session.track == "k12_vn" else "en"

        id_remap: dict[str, str] = {}
        rm_remap: dict[str, str] = {}
        first_node_by_course: dict[str, str] = {}

        for entry in program_map["courses"]:
            fw_id = entry["framework_course_id"]
            fw_node = nodes_by_id[fw_id]
            tested_topics = set(entry.get("tested_topics", ()))
            course = Course(
                owner_id=user.id,
                title=entry["title"],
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

            topics = fw_node.get("topics") or [entry["title"]]
            first_node_id: str | None = None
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
                if first_node_id is None:
                    first_node_id = node.id

            id_remap[entry["id"]] = course.id
            rm_remap[entry["roadmap_id"]] = roadmap.id
            if first_node_id is not None:
                first_node_by_course[course.id] = first_node_id
            entry["id"] = course.id
            entry["roadmap_id"] = roadmap.id

        for edge in program_map["edges"]:
            edge["parent_course_id"] = id_remap.get(
                edge["parent_course_id"], edge["parent_course_id"]
            )
            edge["child_course_id"] = id_remap.get(
                edge["child_course_id"], edge["child_course_id"]
            )

        if program_map["up_next"] is not None:
            old_cid = program_map["up_next"]["course_id"]
            old_rm = program_map["up_next"]["roadmap_id"]
            new_cid = id_remap.get(old_cid, old_cid)
            program_map["up_next"]["course_id"] = new_cid
            program_map["up_next"]["roadmap_id"] = rm_remap.get(old_rm, old_rm)
            if new_cid in first_node_by_course:
                program_map["up_next"]["node_id"] = first_node_by_course[new_cid]

        db.commit()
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
        _store_submitted_result(key, result)
        return result
