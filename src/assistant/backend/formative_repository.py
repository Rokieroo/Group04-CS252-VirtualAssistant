"""Persistence and retrieval for grounded stage formative assessments (#332)."""

from __future__ import annotations

import json
import re
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.formative import (
    DEFAULT_QUESTION_COUNT,
    SourcePassage,
    generate_formative_questions,
    is_quote_grounded,
)
from app.llm import LLMClient, can_invoke_llm
from app.materials import REVIEW

from .catalog_models import NodeMaterial
from .material_repository import REJECTED
from .models import Course, FormativeAssessment, Roadmap, RoadmapNode, Source, User

_WORD_RE = re.compile(r"[a-zA-Z0-9_À-ỹ]{3,}")
THRESHOLD_PCT = 70
TIME_LIMIT_SECONDS = 600


def _node_passages(db, node: RoadmapNode, course_id: str) -> list[SourcePassage]:
    """Gather attached and course-local document passages ordered by relevance."""
    node_materials = list(
        db.execute(
            select(NodeMaterial.source_id, NodeMaterial.confidence)
            .where(NodeMaterial.node_id == node.id)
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
    topic_terms = {t.casefold() for t in _WORD_RE.findall(node.title or "")}

    def _hits(src: Source) -> int:
        text_lower = (src.text or "").casefold()
        return sum(1 for term in topic_terms if term in text_lower)

    def _priority(src: Source) -> tuple[int, int, int, int, str]:
        attached_rank = 0 if src.id in attached_set else 1
        kind_rank = 0 if src.kind == "material" else 1
        return (attached_rank, kind_rank, -_hits(src), src.page, src.file_name)

    eligible = [
        s
        for s in all_sources
        if (s.text or "").strip()
        and s.id not in rejected_set
        and (s.id in attached_set or _hits(s) > 0)
    ]
    ranked = sorted(eligible, key=_priority)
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
    """Public anti-cheat projection: omits correct_index and explanation."""
    location = (
        f"p.{row.source_page}" if row.source_page is not None else row.source_ref
    )
    return {
        "id": row.id,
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


def get_or_create_stage_assessment(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    user: User,
    *,
    llm: LLMClient | None,
) -> dict:
    """Return existing or newly generated cited questions for a stage (never exposes keys).

    Only a full set (3-5 questions) is stored, so a stage either has its test or none.
    """
    existing = _stored_questions(db, node.id, user.id)
    if existing and _cached_set_is_valid(db, existing, course.id, node.id):
        provider = "llm" if existing[0].provider == "llm" else "offline"
        fallback_reason = (
            None
            if provider == "llm"
            else ("cached_offline" if can_invoke_llm(llm) else "not_configured")
        )
        return {
            "node_id": node.id,
            "title": node.title,
            "threshold_pct": THRESHOLD_PCT,
            "time_limit_seconds": TIME_LIMIT_SECONDS,
            "provider": provider,
            "fallback_reason": fallback_reason,
            "questions": [_serialize_question(row) for row in existing],
        }
    if existing:
        db.execute(
            delete(FormativeAssessment).where(
                FormativeAssessment.node_id == node.id,
                FormativeAssessment.user_id == user.id,
            )
        )
        db.flush()

    passages = _node_passages(db, node, course.id)
    generated = generate_formative_questions(
        node.title,
        passages,
        llm=llm,
        language=course.language or "vi",
        count=DEFAULT_QUESTION_COUNT,
    )

    rows: list[FormativeAssessment] = []
    for idx, q in enumerate(generated.questions):
        row = FormativeAssessment(
            id=str(uuid4()),
            node_id=node.id,
            user_id=user.id,
            question_index=idx,
            prompt=q.prompt,
            choices_json=json.dumps(q.choices, ensure_ascii=False),
            correct_index=q.correct_index,
            origin=q.origin,
            source_ref=q.source_ref,
            source_id=q.source_id,
            source_page=q.source_page,
            quote=q.quote,
            explanation=q.explanation,
            provider=generated.provider,
        )
        db.add(row)
        rows.append(row)
    try:
        db.commit()
    except IntegrityError:  # a concurrent first fetch stored its set first: serve that one
        db.rollback()
        if not _stored_questions(db, node.id, user.id):
            raise
        return get_or_create_stage_assessment(db, node, roadmap, course, user, llm=llm)

    return {
        "node_id": node.id,
        "title": node.title,
        "threshold_pct": THRESHOLD_PCT,
        "time_limit_seconds": TIME_LIMIT_SECONDS,
        "provider": generated.provider,
        "fallback_reason": generated.fallback_reason,
        "questions": [_serialize_question(row) for row in rows],
    }
