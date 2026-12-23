"""Storage and session lifecycle for self-study onboarding diagnostic (#330).

Sessions live in ``diagnostic_sessions`` so that start and submit may be served by
different workers (#407); the stored result makes a repeated submit idempotent.
"""
from __future__ import annotations

import json
import math
import threading
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import case, delete, select, update
from sqlalchemy.orm import Session

from app.catalog.taxonomy import tag_records
from app.llm import LLMClient
from app.onboarding import (
    DiagnosticQuestion,
    DiagnosticSession,
    grade_diagnostic_session,
    load_domain_framework,
    resolve_goal_language,
    start_diagnostic_session,
)
from app.planner import most_weekly_hours
from app.roadmap.graph import would_create_cycle_adjacency
from app.roadmap.program import _filter_cycle_free_edges

from .catalog_models import RoadmapEdge
from .catalog_repository import save_node_sources, verified_catalog
from .gating_repository import DONE_STATUSES
from .models import (
    Course,
    CourseInfo,
    DiagnosticSessionRow,
    Roadmap,
    RoadmapNode,
    User,
    utcnow,
)
from .program_repository import (
    _existing_course_edges,
    _match_course_entry,
    _save_course_edges,
    build_program_map,
)

_SESSION_TTL = timedelta(hours=24)
_SUBMIT_LOCK_STRIPES = 64
# In-process serialization in front of the row lock (SQLite has no row locks).
_SUBMIT_LOCKS: tuple[threading.Lock, ...] = tuple(
    threading.Lock() for _ in range(_SUBMIT_LOCK_STRIPES)
)


# Key in the stored session JSON: the profile's weekly_hours when the test started,
# present only when submit may save the session's hours to the profile.
_PROFILE_HOURS_KEY = "profile_weekly_hours_at_start"
_UNSET = object()


def _encode_session(session: DiagnosticSession, extra: dict[str, Any] | None = None) -> str:
    payload = asdict(session)
    # Do not duplicate the 110-133 KB built-in domain framework in every DB row;
    # keep it only if a custom framework dict differs from the cached built-in track.
    try:
        builtin = load_domain_framework(session.track)
    except ValueError:
        builtin = None
    if builtin is not None and (session.framework is builtin or session.framework == builtin):
        payload.pop("framework", None)
    if extra:
        payload.update(extra)
    return json.dumps(payload, ensure_ascii=False)


def _decode_session(payload: str) -> tuple[DiagnosticSession, Any]:
    data = json.loads(payload)
    profile_hours_at_start = data.pop(_PROFILE_HOURS_KEY, _UNSET)
    if "framework" not in data or data["framework"] is None:
        data["framework"] = load_domain_framework(data["track"])
    data["mapped_course_ids"] = tuple(data["mapped_course_ids"])
    data["questions"] = tuple(
        DiagnosticQuestion(**{**q, "choices": tuple(q["choices"])}) for q in data["questions"]
    )
    data.setdefault("target_deadline", None)
    data.setdefault("selection_reasons", {})
    return DiagnosticSession(**data), profile_hours_at_start


def _store_session(
    db: Session,
    user_id: str,
    session: DiagnosticSession,
    *,
    save_weekly_hours: bool = False,
    profile_weekly_hours: int | None = None,
) -> None:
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
            session=_encode_session(
                session,
                {_PROFILE_HOURS_KEY: profile_weekly_hours} if save_weekly_hours else None,
            ),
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
    session, _ = _decode_session(row.session)
    return session


def start_onboarding_diagnostic(
    user: User,
    *,
    track: str | None,
    goal_text: str,
    self_level: str,
    weekly_hours: float,
    target_deadline: str | None,
    save_weekly_hours: bool = True,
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
    _store_session(
        db,
        user.id,
        session,
        save_weekly_hours=save_weekly_hours,
        profile_weekly_hours=user.weekly_hours,
    )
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
    *,
    now: datetime | None = None,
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
        # One learner's submits run one at a time, so a second one finds the courses the
        # first one made: a row lock on PostgreSQL; SQLite already holds its write lock.
        db.execute(update(User).where(User.id == user.id).values(id=User.id))
        session, profile_hours_at_start = _decode_session(row.session)
        effective_now = now or utcnow()

        if (
            profile_hours_at_start is not _UNSET
            and isinstance(session.weekly_hours, (int, float))
            and not isinstance(session.weekly_hours, bool)
            and math.isfinite(float(session.weekly_hours))
            and session.weekly_hours > 0
        ):
            # Atomic compare-and-swap update so concurrent profile edits are never overwritten.
            saved_hours = max(2, min(30, round(session.weekly_hours)))
            expected_cond = (
                User.weekly_hours.is_(None)
                if profile_hours_at_start is None
                else User.weekly_hours == profile_hours_at_start
            )
            most_hours = most_weekly_hours(User.max_daily_minutes)
            db.execute(
                update(User)
                .where(User.id == user.id, expected_cond)
                .values(weekly_hours=case((most_hours < saved_hours, most_hours), else_=saved_hours))
            )

        graded = grade_diagnostic_session(session, answers, today=effective_now.date())
        program_map = graded["program_map"]
        nodes_by_id = {n["id"]: n for n in session.framework["nodes"]}
        level_label = "k12" if session.track == "k12_vn" else "university"
        lang = session.language or resolve_goal_language(session.track, session.goal_text)

        # Later rows win in the indexes: among copies, a visible course, then the oldest.
        owned = db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.hidden.desc(), Course.created_at.desc(), Course.id.desc())
        ).all()
        by_code = {c.code.strip().casefold(): c for c in owned if (c.code or "").strip()}
        by_title = {c.title.strip().casefold(): c for c in owned}

        id_remap: dict[str, str] = {}
        up_next_by_entry: dict[str, dict[str, str]] = {}
        kept: set[str] = set()  # reused courses whose own roadmap and progress stay
        created_bundles: list[tuple[Course, Roadmap, list[RoadmapNode]]] = []

        for entry in program_map["courses"]:
            fw_id = entry["framework_course_id"]
            fw_node = nodes_by_id[fw_id]
            wrong_choice_topics = {
                str(t).casefold().strip() for t in entry.get("wrong_choice_topics", ())
            }
            course = _match_course_entry(entry, by_code, by_title, {})
            if course is None:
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

                raw_credits = fw_node.get("credits")
                credits_val = (
                    float(raw_credits)
                    if isinstance(raw_credits, (int, float))
                    and not isinstance(raw_credits, bool)
                    else None
                )
                db.add(
                    CourseInfo(
                        course_id=course.id,
                        code=entry.get("code") or None,
                        title=entry["title"],
                        credits=credits_val,
                        language=lang,
                        term_start=entry.get("scheduled_start_date"),
                        term_end=entry.get("scheduled_end_date"),
                        description=str(entry.get("selection_reason") or ""),
                    )
                )
            else:
                entry.update(title=course.title, code=course.code or "", origin=course.origin)
                own_roadmap_id = db.scalar(
                    select(Roadmap.id)
                    .where(Roadmap.course_id == course.id, Roadmap.user_id == user.id)
                    .order_by(Roadmap.created_at.desc(), Roadmap.id)
                    .limit(1)
                )
                if own_roadmap_id is not None:
                    kept.add(course.id)
                    id_remap[entry["id"]] = course.id
                    # The wizard's schedule is not applied to a roadmap the learner has.
                    entry.update(
                        id=course.id,
                        roadmap_id=own_roadmap_id,
                        estimated_hours=None,
                        scheduled_start_date=None,
                        scheduled_end_date=None,
                    )
                    continue

            roadmap = Roadmap(
                course_id=course.id,
                user_id=user.id,
                title=f"{entry['title']} roadmap",
            )
            db.add(roadmap)
            db.flush()

            paced_topics = entry.get("paced_topics") or ()
            first_node_id: str | None = None
            first_unmastered_id: str | None = None
            course_nodes: list[RoadmapNode] = []
            for topic in paced_topics:
                if topic.known == "tested":
                    node_status = "verified_passed"
                elif topic.title.casefold().strip() in wrong_choice_topics:
                    node_status = "needs_review"
                else:
                    node_status = "available"
                course_nodes.append(
                    RoadmapNode(
                        roadmap_id=roadmap.id,
                        type="topic",
                        title=topic.title,
                        week=topic.week,
                        duration_minutes=topic.duration_minutes,
                        due_at=topic.due_at,
                        known=topic.known,
                        status=node_status,
                    )
                )
            if course_nodes:
                db.add_all(course_nodes)
                db.flush()
                first_node_id = course_nodes[0].id
                first_unmastered_id = next(
                    (n.id for n in course_nodes if n.known is None), None
                )
            tg_edges = entry.get("topic_graph_edges") or ()
            if tg_edges and course_nodes:
                node_id_by_title = {n.title.casefold(): n.id for n in course_nodes}
                adj: dict[str, list[str]] = {n.id: [] for n in course_nodes}
                seen_tg_pairs: set[tuple[str, str]] = set()
                for parent_title, child_title, reason in tg_edges:
                    pid = node_id_by_title.get(str(parent_title).casefold())
                    cid_node = node_id_by_title.get(str(child_title).casefold())
                    if (
                        not pid
                        or not cid_node
                        or pid == cid_node
                        or (pid, cid_node) in seen_tg_pairs
                        or would_create_cycle_adjacency(adj, pid, cid_node)
                    ):
                        continue
                    seen_tg_pairs.add((pid, cid_node))
                    adj[pid].append(cid_node)
                    db.add(
                        RoadmapEdge(
                            roadmap_id=roadmap.id,
                            parent_id=pid,
                            child_id=cid_node,
                            kind="strict",
                            origin="week_order",
                            confidence=1.0,
                            reason=str(reason or "")[:300],
                            created_by=user.id,
                        )
                    )
            created_bundles.append((course, roadmap, course_nodes))

            id_remap[entry["id"]] = course.id
            up_next_by_entry[entry["id"]] = {
                "course_id": course.id,
                "roadmap_id": roadmap.id,
                "course_title": course.title,
            }
            chosen_next = first_unmastered_id or first_node_id
            if chosen_next is not None:
                up_next_by_entry[entry["id"]]["node_id"] = chosen_next
            entry["id"] = course.id
            entry["roadmap_id"] = roadmap.id

        # A link the learner has stays as it is; one that would close a loop is left out.
        all_ids = [c.id for c in owned] + [c.id for c, _, _ in created_bundles]
        links = [
            {
                **edge,
                "parent_course_id": id_remap[edge["parent_course_id"]],
                "child_course_id": id_remap[edge["child_course_id"]],
                "confidence": 1.0,
            }
            for edge in program_map["edges"]
        ]
        _save_course_edges(
            db,
            user.id,
            _filter_cycle_free_edges(all_ids, _existing_course_edges(db, all_ids), links),
        )

        stored = build_program_map(db, user, effective_now, course_ids=id_remap.values())
        program_map["edges"] = stored["edges"]
        if kept:
            _apply_kept_progress(program_map, stored, kept)
        elif program_map["up_next"] is not None:
            up_next = program_map["up_next"]
            up_next.update(up_next_by_entry[up_next["course_id"]])

        tag_payloads = [
            {"id": node.id, "title": node.title, "course": course.title}
            for course, _roadmap, nodes in created_bundles
            for node in nodes
        ]
        if tag_payloads:
            tag_records(db, "node", tag_payloads, embedding=None, llm=None)
            catalog = verified_catalog(db, effective_now)
            for course, roadmap, nodes in created_bundles:
                if nodes:
                    save_node_sources(db, nodes, roadmap, course, effective_now, catalog=catalog)

        result = {
            "diagnostic_summary": graded["diagnostic_summary"],
            "pacing_warning": graded.get("pacing_warning"),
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
                        "selection_reason": c.get("selection_reason"),
                        "estimated_hours": c.get("estimated_hours"),
                        "scheduled_start_date": c.get("scheduled_start_date"),
                        "scheduled_end_date": c.get("scheduled_end_date"),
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


def _apply_kept_progress(
    program_map: dict[str, Any], stored: dict[str, Any], kept: set[str]
) -> None:
    """Report reused courses, and what they open, as stored rather than as tested."""
    stored_by_id = {c["id"]: c for c in stored["courses"]}
    unfinished = {c["id"] for c in stored["courses"] if c["status"] not in DONE_STATUSES}
    blocked = {
        e["child_course_id"] for e in stored["edges"] if e["parent_course_id"] in unfinished
    }
    for entry in program_map["courses"]:
        now_stored = stored_by_id[entry["id"]]
        if entry["id"] in kept:
            entry["status"] = now_stored["status"]
            entry["progress_pct"] = round(now_stored["progress_pct"])
        elif entry["status"] == "locked" and entry["id"] not in blocked:
            entry["status"] = now_stored["status"]
    program_map["term_progress_pct"] = round(
        sum(c["progress_pct"] for c in program_map["courses"]) / len(program_map["courses"])
    )
    program_map["up_next"] = stored["up_next"]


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
