"""Persistence and retrieval for grounded stage formative assessments (#332)."""

from __future__ import annotations

import json
import re
from uuid import uuid4

from sqlalchemy import select

import app.llm as app_llm
from app.formative import (
    DEFAULT_QUESTION_COUNT,
    MIN_QUESTION_COUNT,
    SourcePassage,
    generate_formative_questions,
)
from app.llm import LLMClient

from .catalog_models import NodeMaterial
from .models import Course, FormativeAssessment, Roadmap, RoadmapNode, Source, User

_WORD_RE = re.compile(r"[a-zA-Z0-9_À-ỹ]{3,}")
THRESHOLD_PCT = 70
TIME_LIMIT_SECONDS = 600


def _node_passages(db, node: RoadmapNode, course_id: str) -> list[SourcePassage]:
    """Gather attached and course-local document passages ordered by relevance."""
    attached_ids = list(
        db.scalars(
            select(NodeMaterial.source_id)
            .where(NodeMaterial.node_id == node.id)
            .order_by(NodeMaterial.confidence.desc(), NodeMaterial.source_id)
        )
    )
    attached_set = set(attached_ids)

    all_sources = list(
        db.scalars(
            select(Source)
            .where(Source.course_id == course_id)
            .order_by(Source.page.asc(), Source.file_name, Source.id)
        )
    )
    topic_terms = {t.casefold() for t in _WORD_RE.findall(node.title or "")}

    def _priority(src: Source) -> tuple[int, int, int, str]:
        attached_rank = 0 if src.id in attached_set else 1
        kind_rank = 0 if src.kind == "material" else 1
        text_lower = (src.text or "").casefold()
        hits = sum(1 for term in topic_terms if term in text_lower)
        return (attached_rank, kind_rank, -hits, src.page, src.file_name)

    ranked = sorted(
        [s for s in all_sources if (s.text or "").strip()],
        key=_priority,
    )
    passages: list[SourcePassage] = []
    for src in ranked[:6]:
        if src.id not in attached_set and topic_terms:
            lower = (src.text or "").casefold()
            if src.kind == "syllabus" and not any(t in lower for t in topic_terms):
                continue
        passages.append(
            SourcePassage(
                source_ref=f"{src.file_name} · p.{src.page}",
                source_page=src.page,
                text=src.text,
                origin="ai_formative",
                is_paginated=True,
                source_id=src.id,
            )
        )
    return passages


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


def get_or_create_stage_assessment(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    user: User,
    *,
    llm: LLMClient | None = None,
) -> dict:
    """Return existing or newly generated cited questions for a stage (never exposes keys)."""
    existing = list(
        db.scalars(
            select(FormativeAssessment)
            .where(
                FormativeAssessment.node_id == node.id,
                FormativeAssessment.user_id == user.id,
            )
            .order_by(FormativeAssessment.question_index.asc(), FormativeAssessment.id)
        )
    )
    if len(existing) >= MIN_QUESTION_COUNT:
        provider = "llm" if existing[0].provider == "llm" else "offline"
        fallback_reason = None if provider == "llm" else "not_configured"
        return {
            "node_id": node.id,
            "title": node.title,
            "threshold_pct": THRESHOLD_PCT,
            "time_limit_seconds": TIME_LIMIT_SECONDS,
            "provider": provider,
            "fallback_reason": fallback_reason,
            "questions": [_serialize_question(row) for row in existing],
        }

    passages = _node_passages(db, node, course.id)
    track = "k12_vn" if user.account_level == "k12" else "it_cs"
    client = llm if llm is not None else app_llm.get_client()
    generated = generate_formative_questions(
        node.title,
        passages,
        llm=client,
        track=track,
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
    db.commit()

    return {
        "node_id": node.id,
        "title": node.title,
        "threshold_pct": THRESHOLD_PCT,
        "time_limit_seconds": TIME_LIMIT_SECONDS,
        "provider": generated.provider,
        "fallback_reason": generated.fallback_reason,
        "questions": [_serialize_question(row) for row in rows],
    }
