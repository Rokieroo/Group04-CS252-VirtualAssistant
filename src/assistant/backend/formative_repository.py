"""Persistence and retrieval for grounded stage formative assessments (#332)."""

from __future__ import annotations

import json
import re
import threading
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.formative import (
    DEFAULT_QUESTION_COUNT,
    SourcePassage,
    generate_formative_questions,
    is_overview_page,
    is_quote_grounded,
)
from app.llm import LLMClient, can_invoke_llm
from app.materials import REVIEW, count_bilingual_hits

from .catalog_models import NodeMaterial
from .material_repository import REJECTED
from .models import Course, FormativeAssessment, Roadmap, RoadmapNode, Source, User

_WORD_RE = re.compile(r"[a-zA-Z0-9_À-ỹ]{3,}")
THRESHOLD_PCT = 70
TIME_LIMIT_SECONDS = 600


_GENERATION_LOCK_STRIPES = 64
# Single flight per (learner, stage): one request generates while the others wait and
# then serve its set. Reentrant so a retry inside the same request can take it again.
_GENERATION_LOCKS: tuple[threading.RLock, ...] = tuple(
    threading.RLock() for _ in range(_GENERATION_LOCK_STRIPES)
)
_GENERATION_ATTEMPTS = 2


def _generation_lock(user_id: str, node_id: str) -> threading.RLock:
    return _GENERATION_LOCKS[hash((user_id, node_id)) % _GENERATION_LOCK_STRIPES]


def _node_passages(db, node_id: str, node_title: str, course_id: str) -> list[SourcePassage]:
    """Gather attached and course-local document passages ordered by relevance."""
    node_materials = list(
        db.execute(
            select(NodeMaterial.source_id, NodeMaterial.confidence)
            .where(NodeMaterial.node_id == node_id)
            .order_by(NodeMaterial.confidence.desc(), NodeMaterial.source_id)
        )
    )
    attached_set = {
        source_id for source_id, confidence in node_materials if confidence >= REVIEW
    }
    rejected_set = {
        source_id for source_id, confidence in node_materials if confidence <= REJECTED
    }

    all_sources = list(
        db.scalars(
            select(Source)
            .where(Source.course_id == course_id)
            .order_by(Source.page.asc(), Source.file_name, Source.id)
        )
    )
    topic_terms = {t.casefold() for t in _WORD_RE.findall(node_title or "")}

    def _hits(src: Source) -> int:
        text_lower = (src.text or "").casefold()
        direct = sum(1 for term in topic_terms if term in text_lower)
        bilingual = count_bilingual_hits(node_title or "", src.text or "")
        return direct * 2 + bilingual

    scored_eligible: list[tuple[Source, int]] = []
    for src in all_sources:
        if not (src.text or "").strip() or src.id in rejected_set:
            continue
        hits = _hits(src)
        if src.id in attached_set or hits > 0:
            scored_eligible.append((src, hits))

    def _priority(item: tuple[Source, int]) -> tuple[int, int, int, int, int, str]:
        # Contents and syllabus pages name every topic, so they win on hits alone;
        # questions written from them ask about headings instead of the subject (#532).
        src, hits = item
        overview_rank = 1 if is_overview_page(src.text or "", src.file_name) else 0
        attached_rank = 0 if src.id in attached_set else 1
        kind_rank = 0 if src.kind == "material" else 1
        return (overview_rank, attached_rank, kind_rank, -hits, src.page, src.file_name)

    ranked = [src for src, _ in sorted(scored_eligible, key=_priority)]
    return [
        SourcePassage(
            source_ref=f"{src.file_name} · p.{src.page}",
            source_page=src.page,
            text=src.text,
            origin="ai_formative",
            is_paginated=True,
            source_id=src.id,
        )
        for src in ranked[:6]
    ]


def _serialize_question(row: FormativeAssessment) -> dict:
    """Public anti-cheat projection: omits correct_index, expected_answer, and explanation."""
    location = (
        f"p.{row.source_page}" if row.source_page is not None else row.source_ref
    )
    return {
        "id": row.id,
        "kind": row.kind or "multiple_choice",
        "prompt": row.prompt,
        "choices": json.loads(row.choices_json),
        "origin": row.origin,
        "source_id": row.source_id,
        "location": location,
        "source_ref": row.source_ref,
        "source_page": row.source_page,
        "quote": row.quote,
    }


def _stored_questions(db, node_id: str, user_id: str) -> list[FormativeAssessment]:
    return list(
        db.scalars(
            select(FormativeAssessment)
            .where(
                FormativeAssessment.node_id == node_id,
                FormativeAssessment.user_id == user_id,
            )
            .order_by(FormativeAssessment.question_index.asc(), FormativeAssessment.id)
        )
    )


def _cached_set_is_valid(db, existing: list[FormativeAssessment], course_id: str, node_id: str) -> bool:
    """Return False when any cached item's source was deleted, replaced, or rejected."""
    source_ids = {row.source_id for row in existing if row.source_id}
    if any(not row.source_id for row in existing):
        return False
    sources_by_id = {
        src.id: src
        for src in db.scalars(
            select(Source).where(Source.course_id == course_id, Source.id.in_(source_ids))
        )
    }
    rejected_ids = set(
        db.scalars(
            select(NodeMaterial.source_id).where(
                NodeMaterial.node_id == node_id,
                NodeMaterial.source_id.in_(source_ids),
                NodeMaterial.confidence <= REJECTED,
            )
        )
    )
    for row in existing:
        if row.source_id in rejected_ids:
            return False
        src = sources_by_id.get(row.source_id)
        if src is None:
            return False
        if row.source_page != src.page or not is_quote_grounded(row.quote, src.text):
            return False
    return True


def _payload(node_id: str, title: str, provider: str, fallback_reason, rows) -> dict:
    return {
        "node_id": node_id,
        "title": title,
        "threshold_pct": THRESHOLD_PCT,
        "time_limit_seconds": TIME_LIMIT_SECONDS,
        "provider": provider,
        "fallback_reason": fallback_reason,
        "questions": [_serialize_question(row) for row in rows],
    }


def _cached_payload(node_id: str, title: str, existing, llm: LLMClient | None) -> dict:
    provider = "llm" if existing[0].provider == "llm" else "offline"
    fallback_reason = (
        None
        if provider == "llm"
        else ("cached_offline" if can_invoke_llm(llm) else "not_configured")
    )
    return _payload(node_id, title, provider, fallback_reason, existing)


def _sources_still_usable(db, questions, course_id: str, node_id: str) -> bool:
    """Every cited source still exists in the course and was not rejected for the stage
    while the questions were being generated."""
    source_ids = {q.source_id for q in questions}
    if None in source_ids:
        return False
    present = set(
        db.scalars(select(Source.id).where(Source.course_id == course_id, Source.id.in_(source_ids)))
    )
    rejected = set(
        db.scalars(
            select(NodeMaterial.source_id).where(
                NodeMaterial.node_id == node_id,
                NodeMaterial.source_id.in_(source_ids),
                NodeMaterial.confidence <= REJECTED,
            )
        )
    )
    return present == source_ids and not rejected


def _cached_set_matches_mode(existing: list[FormativeAssessment], mode: str) -> bool:
    if mode == "mixed":
        return any((row.kind or "multiple_choice") != "multiple_choice" for row in existing)
    return all((row.kind or "multiple_choice") == "multiple_choice" for row in existing)


def get_or_create_stage_assessment(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    user: User,
    *,
    llm: LLMClient | None,
    mode: str = "mcq",
) -> dict:
    """Return existing or newly generated cited questions for a stage (never exposes keys).

    Only a full set (3-5 questions) is stored, so a stage either has its test or none.
    Generation runs outside any database transaction: a provider call can take longer
    than the database lock timeout, so the stale set is replaced only afterwards, in one
    short write that deletes exactly the rows it read.
    """
    node_id, title, user_id = node.id, node.title, user.id
    course_id, language = course.id, course.language or "vi"
    effective_mode = "mixed" if mode == "mixed" else "mcq"
    existing = _stored_questions(db, node_id, user_id)
    if (
        existing
        and _cached_set_matches_mode(existing, effective_mode)
        and _cached_set_is_valid(db, existing, course_id, node_id)
    ):
        return _cached_payload(node_id, title, existing, llm)
    # Release the connection before waiting: requests queued on the lock must not hold
    # pool connections the generating request needs to store its set.
    db.rollback()
    with _generation_lock(user_id, node_id):
        for attempt in range(_GENERATION_ATTEMPTS):
            # Another request may have replaced the set while this one waited.
            existing = _stored_questions(db, node_id, user_id)
            if (
                existing
                and _cached_set_matches_mode(existing, effective_mode)
                and _cached_set_is_valid(db, existing, course_id, node_id)
            ):
                return _cached_payload(node_id, title, existing, llm)
            stale_ids = [row.id for row in existing]
            passages = _node_passages(db, node_id, title, course_id)
            db.rollback()  # end the read transaction: hold no lock during generation
            generated = generate_formative_questions(
                title,
                passages,
                llm=llm,
                language=language,
                count=DEFAULT_QUESTION_COUNT,
                mode=effective_mode,
            )
            if db.scalar(select(RoadmapNode.id).where(RoadmapNode.id == node_id)) is None:
                db.rollback()  # archived or deleted while generating: nothing to store
                raise HTTPException(404, "Roadmap node not found")
            if generated.questions and not _sources_still_usable(
                db, generated.questions, course_id, node_id
            ):
                # A cited source was replaced, deleted or rejected meanwhile: select the
                # sources again rather than store citations that no longer resolve.
                db.rollback()
                continue
            if stale_ids:
                db.execute(delete(FormativeAssessment).where(FormativeAssessment.id.in_(stale_ids)))
            rows = [
                FormativeAssessment(
                    id=str(uuid4()),
                    node_id=node_id,
                    user_id=user_id,
                    question_index=idx,
                    kind=q.kind,
                    prompt=q.prompt,
                    choices_json=json.dumps(q.choices, ensure_ascii=False),
                    correct_index=q.correct_index,
                    expected_answer=q.expected_answer,
                    origin=q.origin,
                    source_ref=q.source_ref,
                    source_id=q.source_id,
                    source_page=q.source_page,
                    quote=q.quote,
                    explanation=q.explanation,
                    provider=generated.provider,
                )
                for idx, q in enumerate(generated.questions)
            ]
            db.add_all(rows)
            try:
                db.commit()
            except IntegrityError:  # another process stored its set first: serve that one
                db.rollback()
                if not _stored_questions(db, node_id, user_id):
                    raise
                continue
            return _payload(node_id, title, generated.provider, generated.fallback_reason, rows)
    raise HTTPException(409, "assessment_sources_changed")
