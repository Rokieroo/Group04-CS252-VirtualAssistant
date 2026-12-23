"""Persistence and retrieval for grounded stage formative assessments (#332)."""

from __future__ import annotations

import json
import random
import re
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Protocol
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.formative import (
    DEFAULT_QUESTION_COUNT,
    FormativeQuestion,
    SourcePassage,
    check_tier,
    generate_formative_questions,
    is_overview_page,
    is_quote_grounded,
    normalize_question_level,
    select_difficulty_profile,
)
from app.formative.generator import normalize_for_match
from app.llm import LLMClient, can_invoke_llm
from app.materials import REVIEW, count_bilingual_hits
from app.onboarding.frameworks import (
    COURSE_CODE_MAP,
    load_domain_framework,
    node_topics,
)
from app.roadmap import PASS_THRESHOLD_PCT
from app.vetting.injection import strip_commands

from .catalog_models import NodeMaterial
from .material_repository import REJECTED
from .models import (
    Course,
    FormativeAssessment,
    NodeStatusEvent,
    Roadmap,
    RoadmapNode,
    Source,
    User,
    utcnow,
)

_WORD_RE = re.compile(r"[a-zA-Z0-9_À-ỹ]{3,}")
_MAX_PASSAGES = 6
THRESHOLD_PCT = PASS_THRESHOLD_PCT
TIME_LIMIT_SECONDS = 600


_GENERATION_LOCK_STRIPES = 64
# Single flight per (learner, stage): one request generates while the others wait and
# then serve its set. Reentrant so a retry inside the same request can take it again.
_GENERATION_LOCKS: tuple[threading.RLock, ...] = tuple(
    threading.RLock() for _ in range(_GENERATION_LOCK_STRIPES)
)
_GENERATION_ATTEMPTS = 2
_PRACTICE_SEEN_MAX_PROMPTS = 40
_SIMILARITY_THRESHOLD = 0.75
_PRACTICE_EVENT_LOCK = threading.Lock()
_last_practice_event_us = 0


def _practice_event_id(ts: datetime) -> str:
    """Time-ordered id fitting String(36) so same-timestamp batches sort deterministically."""
    global _last_practice_event_us
    ts_us = int(ts.timestamp() * 1_000_000)
    with _PRACTICE_EVENT_LOCK:
        ts_us = max(ts_us, _last_practice_event_us + 1)
        _last_practice_event_us = ts_us
    return f"{ts_us:014x}-{uuid4().hex[:21]}"


def _record_practice_prompts(
    db, user_id: str, node_id: str, prompts: list[str], *, now: datetime | None = None
) -> None:
    cleaned = list(dict.fromkeys(p.strip() for p in prompts if p and p.strip()))
    if not cleaned:
        return
    ts = now or utcnow()
    db.add(NodeStatusEvent(
        id=_practice_event_id(ts), node_id=node_id, user_id=user_id,
        from_status=None, to_status="practice_generated", reason="practice_generated",
        result_json=json.dumps({"prompts": cleaned}, ensure_ascii=False),
        created_at=ts,
    ))
    db.flush()
    # Keep at most 40 rows (worst case: 40 single-prompt batches).
    older = db.scalars(
        select(NodeStatusEvent.id)
        .where(NodeStatusEvent.node_id == node_id, NodeStatusEvent.user_id == user_id,
               NodeStatusEvent.reason == "practice_generated")
        .order_by(NodeStatusEvent.created_at.desc(), NodeStatusEvent.id.desc())
        .offset(_PRACTICE_SEEN_MAX_PROMPTS)
    ).all()
    if older:
        db.execute(delete(NodeStatusEvent).where(NodeStatusEvent.id.in_(older)))
    db.commit()  # persist even when track_llm_usage(keep_empty=False) logs no row


def _practice_seen_prompts(db, user_id: str, node_id: str) -> list[str]:
    rows = db.scalars(
        select(NodeStatusEvent)
        .where(NodeStatusEvent.node_id == node_id, NodeStatusEvent.user_id == user_id,
               NodeStatusEvent.reason == "practice_generated")
        .order_by(NodeStatusEvent.created_at.desc(), NodeStatusEvent.id.desc())
        .limit(_PRACTICE_SEEN_MAX_PROMPTS)
    )
    recent: list[str] = []
    seen_norm: set[str] = set()
    for event in rows:
        try:
            payload = json.loads(event.result_json or "{}")
        except ValueError:
            continue
        batch = payload.get("prompts")
        if not isinstance(batch, list):
            continue
        for p in reversed(batch):
            if not isinstance(p, str):
                continue
            norm = normalize_for_match(p)
            if norm and norm not in seen_norm:
                seen_norm.add(norm)
                recent.append(p)
                if len(recent) >= _PRACTICE_SEEN_MAX_PROMPTS:
                    return list(reversed(recent))
    return list(reversed(recent))


def _prompt_tokens(prompt: str) -> set[str]:
    return set(normalize_for_match(prompt).split())


def _is_reserved_prompt(
    prompt: str, reserved_norm: set[str], reserved_tokens: list[set[str]]
) -> bool:
    norm = normalize_for_match(prompt)
    if norm in reserved_norm:
        return True
    tokens = set(norm.split())
    if not tokens:
        return False
    return any(
        (len(tokens & other) / len(tokens | other)) >= _SIMILARITY_THRESHOLD
        for other in reserved_tokens
        if other
    )


def _generation_lock(user_id: str, node_id: str) -> threading.RLock:
    return _GENERATION_LOCKS[hash((user_id, node_id)) % _GENERATION_LOCK_STRIPES]


class _SourceTextLike(Protocol):
    @property
    def text(self) -> str | None: ...

    @property
    def visual_notes(self) -> str | None: ...


def _source_text(src: _SourceTextLike) -> str:
    """Combine a page's extracted text and vision notes."""
    text = (src.text or "").strip()
    notes = (src.visual_notes or "").strip()
    if text and notes:
        return f"{text}\n{notes}"
    return text or notes


def _term_hits(term: str, text_lower: str) -> bool:
    if term in text_lower:
        return True
    if len(term) < 4:
        return False
    if f"{term}s" in text_lower or f"{term}es" in text_lower:
        return True
    if term.endswith("s") and len(term) >= 5 and term[:-1] in text_lower:
        return True
    return term.endswith("es") and len(term) >= 6 and term[:-2] in text_lower


def _round_robin_by_file(sources: list[Source], limit: int = _MAX_PASSAGES) -> list[Source]:
    """Interleave ranked sources across files so one large file cannot crowd out others."""
    by_file: dict[str, list[Source]] = {}
    for src in sources:
        by_file.setdefault(src.file_name, []).append(src)
    selected: list[Source] = []
    buckets = list(by_file.values())
    depth = 0
    while len(selected) < limit:
        added = False
        for bucket in buckets:
            if depth < len(bucket):
                selected.append(bucket[depth])
                added = True
                if len(selected) >= limit:
                    break
        if not added:
            break
        depth += 1
    return selected


def _eligible_sources(
    db, node_id: str, node_title: str, course_id: str
) -> tuple[list[Source], bool]:
    """Return ``(ranked_sources, has_content_material)`` for a stage.

    When at least one real content material page is eligible, syllabus and
    overview/contents/reference pages are dropped completely. Otherwise, all
    eligible sources (including syllabus) remain as a fallback.
    """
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
    suggested_set = {
        source_id for source_id, confidence in node_materials if REJECTED < confidence < REVIEW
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

    def _hits(combined: str) -> int:
        text_lower = combined.casefold()
        direct = sum(1 for term in topic_terms if _term_hits(term, text_lower))
        bilingual = count_bilingual_hits(node_title or "", combined)
        return direct * 2 + bilingual

    scored_eligible: list[tuple[Source, int, str]] = []
    for src in all_sources:
        combined = _source_text(src)
        if not combined or src.id in rejected_set:
            continue
        hits = _hits(combined)
        if src.id in attached_set or src.id in suggested_set or hits > 0:
            scored_eligible.append((src, hits, combined))

    content_materials = [
        item
        for item in scored_eligible
        if item[0].kind == "material" and not is_overview_page(item[2], item[0].file_name)
    ]
    has_content_material = bool(content_materials)
    chosen = content_materials if has_content_material else scored_eligible

    def _priority(item: tuple[Source, int, str]) -> tuple[int, int, int, int, int, str, str]:
        # Contents and syllabus pages name every topic, so they win on hits alone;
        # questions written from them ask about headings instead of the subject (#532).
        src, hits, combined = item
        overview_rank = 1 if is_overview_page(combined, src.file_name) else 0
        if src.id in attached_set:
            attachment_tier = 0
        elif src.id in suggested_set:
            attachment_tier = 1
        else:
            attachment_tier = 2
        kind_rank = 0 if src.kind == "material" else 1
        return (overview_rank, attachment_tier, kind_rank, -hits, src.page, src.file_name, src.id)

    ranked = [src for src, _, _ in sorted(chosen, key=_priority)]
    return ranked, has_content_material


OUTLINE_FILE = "Pathly_course_outline.txt"


def _framework_node(course: Course) -> dict | None:
    """The built-in curriculum entry a goal-first course was seeded from."""
    framework = load_domain_framework("k12_vn" if course.level == "k12" else "it_cs")
    for entry in framework["nodes"]:
        if (entry.get("code") or COURSE_CODE_MAP.get(entry["id"], entry["id"].upper())) == course.code:
            return entry
    return None


def ensure_course_outline(db, course: Course, now: datetime | None) -> None:
    """Give a built-in course its curated outline as a source, so its stages have a check.

    Goal-first courses start without any document, and a stage without a check can never be
    passed, which locked the whole course. Only the repository's own curriculum is stored,
    with the syllabus it was taken from: never an AI outline (``origin = "ai_draft"``)."""
    if course.origin != "curriculum_seed":
        return
    if db.scalar(select(Source.id).where(Source.course_id == course.id).limit(1)):
        return
    entry = _framework_node(course)
    if entry is None:
        return
    language = "vi" if course.language == "vi" else "en"
    vi = language == "vi"
    reference = (entry.get("source") or {}).get("reference") or ""
    clos = (entry.get("clos_vi") if vi else None) or entry.get("clos") or []
    lines = [
        f"{'Đề cương môn' if vi else 'Course outline'}: {course.title}",
        *([f"{'Nguồn' if vi else 'Source'}: {reference}"] if reference else []),
        "",
        "Chủ đề" if vi else "Topics",
        *(f"{i}. {topic}" for i, topic in enumerate(node_topics(entry, language), 1)),
        "",
        "Chuẩn đầu ra" if vi else "Learning outcomes",
        *(f"- {clo}" for clo in clos),
    ]
    db.add(
        Source(
            course_id=course.id,
            file_name=OUTLINE_FILE,
            page=1,
            text="\n".join(lines),
            kind="syllabus",
            created_at=now or utcnow(),
        )
    )
    try:
        db.commit()
    except IntegrityError:  # another stage of this course stored it first
        db.rollback()


def _node_passages(db, node_id: str, node_title: str, course_id: str) -> list[SourcePassage]:
    """Gather attached and course-local document passages balanced across files."""
    ranked, _ = _eligible_sources(db, node_id, node_title, course_id)
    selected = _round_robin_by_file(ranked, limit=_MAX_PASSAGES)
    out: list[SourcePassage] = []
    for src in selected:
        combined = _source_text(src)
        out.append(
            SourcePassage(
                source_ref=f"{src.file_name} · p.{src.page}",
                source_page=src.page,
                text=combined,
                origin="ai_formative",
                is_paginated=True,
                source_id=src.id,
                is_outline=src.kind == "syllabus" and is_overview_page(combined, src.file_name),
            )
        )
    return out


def _serialize_question(row: FormativeAssessment) -> dict:
    """Public anti-cheat projection: omits correct_index, expected_answer, and explanation."""
    location = (
        f"p.{row.source_page}" if row.source_page is not None else row.source_ref
    )
    return {
        "id": row.id,
        "kind": row.kind or "multiple_choice",
        "level": normalize_question_level(row.level),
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


def _cached_set_is_valid(
    db, existing: list[FormativeAssessment], course_id: str, node_id: str, node_title: str
) -> bool:
    """Return False when cached citations are stale or newer material should be tested."""
    source_ids = {row.source_id for row in existing if row.source_id}
    if any(not row.source_id for row in existing):
        return False
    sources_by_id = {
        row.id: row
        for row in db.execute(
            select(
                Source.id,
                Source.page,
                Source.text,
                Source.visual_notes,
                Source.kind,
                Source.file_name,
            ).where(
                Source.course_id == course_id,
                Source.id.in_(source_ids),
            )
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
        if row.source_page != src.page or not is_quote_grounded(row.quote, _source_text(src)):
            return False
    eligible_sources, has_content_material = _eligible_sources(db, node_id, node_title, course_id)
    if has_content_material:
        for row in existing:
            src = sources_by_id[row.source_id]
            if src.kind != "material" or is_overview_page(_source_text(src), src.file_name):
                return False
        cached_at = max(
            (row.created_at for row in existing if row.created_at is not None),
            default=None,
        )
        if cached_at is not None and any(
            src.created_at is not None and src.created_at > cached_at
            for src in eligible_sources
        ):
            return False
    return True


def _payload(node_id: str, title: str, provider: str, fallback_reason, rows) -> dict:
    return {
        "node_id": node_id,
        "title": title,
        "threshold_pct": THRESHOLD_PCT,
        "time_limit_seconds": TIME_LIMIT_SECONDS,
        "provider": provider,
        "check_tier": check_tier(provider, [row.level for row in rows]),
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


def _graded_prompts(db, existing: list[FormativeAssessment], node_id: str, user_id: str) -> list[str]:
    """Prompts from recent graded attempts once the current stored set was graded.

    Grading shows every answer, so taking the same set again would only test memory of the
    result page: a retake avoids the current set and prior recent attempts (#579). Keeping
    this empty while the latest submit did not grade ``existing`` leaves untouched sets cached."""
    if not existing:
        return []
    events = list(
        db.scalars(
            select(NodeStatusEvent.result_json)
            .where(
                NodeStatusEvent.node_id == node_id,
                NodeStatusEvent.user_id == user_id,
                NodeStatusEvent.reason == "assessment_submit",
                NodeStatusEvent.result_json.is_not(None),
            )
            .order_by(NodeStatusEvent.created_at.desc(), NodeStatusEvent.id.desc())
            .limit(10)
        )
    )
    if not events:
        return []
    parsed_events: list[dict] = []
    for raw in events:
        try:
            payload = json.loads(raw or "{}")
        except ValueError:
            continue
        if isinstance(payload, dict):
            parsed_events.append(payload)
    current_ids = {row.id for row in existing}
    # Match any recent submit against the current set's UUIDs so same-timestamp submits
    # (e.g. frozen clock) never lose the match to UUID ordering.
    if not any(
        {
            r.get("question_id")
            for r in (payload.get("question_results") or ())
            if isinstance(r, dict)
        }
        & current_ids
        for payload in parsed_events
    ):
        return []
    prompts: list[str] = [row.prompt for row in existing]
    for payload in parsed_events:
        for p in payload.get("seen_prompts") or ():
            if isinstance(p, str) and p.strip():
                prompts.append(p)
        for row in payload.get("question_results") or ():
            p = row.get("prompt") if isinstance(row, dict) else None
            if isinstance(p, str) and p.strip():
                prompts.append(p)
    return list(dict.fromkeys(prompts))


def _shuffled(question: FormativeQuestion) -> tuple[list[str], int | None, list[str]]:
    """Choices (and aligned choice_explanations) in an order set by the prompt (#579, #632)."""
    exps = list(question.choice_explanations) if len(question.choice_explanations) == len(question.choices) else []
    if question.kind != "multiple_choice" or question.correct_index is None:
        return question.choices, question.correct_index, exps
    order = list(range(len(question.choices)))
    random.Random(question.prompt).shuffle(order)
    shuffled_exps = [exps[i] for i in order] if exps else []
    return [question.choices[i] for i in order], order.index(question.correct_index), shuffled_exps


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
    now: datetime | None = None,
    before_generate: Callable[[], None] | None = None,
) -> dict:
    """Return existing or newly generated cited questions for a stage (never exposes keys).

    Only a full set (3-5 questions) is stored, so a stage either has its test or none.
    Generation runs outside any database transaction: a provider call can take longer
    than the database lock timeout, so the stale set is replaced only afterwards, in one
    short write that deletes exactly the rows it read.
    """
    difficulty_profile = select_difficulty_profile(
        course_level=course.level,
        user_account_level=user.account_level,
        best_test_score=node.best_test_score,
    )
    node_id, title, user_id = node.id, node.title, user.id
    course_id, language = course.id, course.language or "vi"
    ensure_course_outline(db, course, now)
    effective_mode = "mixed" if mode == "mixed" else "mcq"
    existing = _stored_questions(db, node_id, user_id)
    if (
        existing
        and _cached_set_matches_mode(existing, effective_mode)
        and _cached_set_is_valid(db, existing, course_id, node_id, title)
        and not _graded_prompts(db, existing, node_id, user_id)
    ):
        return _cached_payload(node_id, title, existing, llm)
    # Release the connection before waiting: requests queued on the lock must not hold
    # pool connections the generating request needs to store its set.
    db.rollback()
    charged = False
    with _generation_lock(user_id, node_id):
        for attempt in range(_GENERATION_ATTEMPTS):
            # Another request may have replaced the set while this one waited.
            existing = _stored_questions(db, node_id, user_id)
            seen = _graded_prompts(db, existing, node_id, user_id)
            if (
                existing
                and not seen
                and _cached_set_matches_mode(existing, effective_mode)
                and _cached_set_is_valid(db, existing, course_id, node_id, title)
            ):
                return _cached_payload(node_id, title, existing, llm)
            stale_ids = [row.id for row in existing]
            passages = _node_passages(db, node_id, title, course_id)
            avoid_prompts = [*seen, *_practice_seen_prompts(db, user_id, node_id)]
            db.rollback()  # end the read transaction: hold no lock during generation
            if passages and before_generate is not None and not charged:
                before_generate()  # without passages no model is asked
                charged = True
            generated = generate_formative_questions(
                title,
                passages,
                llm=llm,
                language=language,
                count=DEFAULT_QUESTION_COUNT,
                mode=effective_mode,
                avoid_prompts=avoid_prompts,
                difficulty_profile=difficulty_profile,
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
            shuffled = [(q, *_shuffled(q)) for q in generated.questions]
            rows = [
                FormativeAssessment(
                    id=str(uuid4()),
                    node_id=node_id,
                    user_id=user_id,
                    question_index=idx,
                    kind=q.kind,
                    level=normalize_question_level(q.level),
                    prompt=q.prompt,
                    choices_json=json.dumps(choices, ensure_ascii=False),
                    choice_explanations_json=json.dumps(choice_explanations, ensure_ascii=False),
                    correct_index=correct_index,
                    expected_answer=q.expected_answer,
                    origin=q.origin,
                    source_ref=q.source_ref,
                    source_id=q.source_id,
                    source_page=q.source_page,
                    quote=q.quote,
                    explanation=q.explanation,
                    provider=generated.provider,
                    created_at=now or utcnow(),
                )
                for idx, (q, choices, correct_index, choice_explanations) in enumerate(shuffled)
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


def generate_practice(
    db,
    node: RoadmapNode,
    course: Course,
    user: User,
    *,
    llm: LLMClient | None,
    avoid: list[str],
    now: datetime | None = None,
) -> dict:
    """Fresh ungraded questions for a stage, cited like its check and never stored (#600).

    They come with their answers, so none may repeat a question of the stage check."""
    node_id, title = node.id, node.title
    user_id = user.id
    language = course.language or "vi"
    ensure_course_outline(db, course, now)
    check = [row.prompt for row in _stored_questions(db, node_id, user_id)]
    passages = _node_passages(db, node_id, title, course.id)
    db.rollback()  # hold no transaction while the model writes
    sanitized_avoid = [
        cleaned
        for p in avoid
        if (cleaned := " ".join(strip_commands(p).split())[:300])
    ]
    difficulty_profile = select_difficulty_profile(
        course_level=course.level,
        user_account_level=user.account_level,
        best_test_score=node.best_test_score,
    )
    made = generate_formative_questions(
        title,
        passages,
        llm=llm,
        language=language,
        count=DEFAULT_QUESTION_COUNT,
        mode="mcq",
        avoid_prompts=[*check, *sanitized_avoid],
        difficulty_profile=difficulty_profile,
    )
    latest_check = [row.prompt for row in _stored_questions(db, node_id, user_id)]
    db.rollback()
    reserved_prompts = [*check, *latest_check]
    reserved_norm = {normalize_for_match(p) for p in reserved_prompts if p}
    reserved_tokens = [_prompt_tokens(p) for p in reserved_prompts if p]
    avoid_norm = {normalize_for_match(p) for p in sanitized_avoid}
    avoid_tokens = [_prompt_tokens(p) for p in sanitized_avoid]
    questions = []
    avoided_questions = []
    for q in made.questions:
        if q.correct_index is None or q.source_page is None:
            continue
        if _is_reserved_prompt(q.prompt, reserved_norm, reserved_tokens):
            continue
        choices, correct, choice_explanations = _shuffled(q)
        item = {
            "level": normalize_question_level(q.level),
            "prompt": q.prompt, "choices": choices,
            "choice_explanations": choice_explanations,
            "correct_index": correct,
            "explanation": q.explanation, "source_id": q.source_id,
            "location": f"p.{q.source_page}", "origin": "ai_formative",
            "source_ref": q.source_ref, "source_page": q.source_page, "quote": q.quote,
        }
        (avoided_questions if _is_reserved_prompt(q.prompt, avoid_norm, avoid_tokens) else questions).append(item)
    if not questions:
        questions = avoided_questions
    if db.scalar(select(RoadmapNode.id).where(RoadmapNode.id == node_id)) is None:
        db.rollback()  # archived or deleted while generating: nothing to store
        raise HTTPException(404, "Roadmap node not found")
    _record_practice_prompts(db, user_id, node_id, [q["prompt"] for q in questions], now=now)
    return {
        "node_id": node_id, "provider": made.provider,
        "check_tier": check_tier(made.provider, [q["level"] for q in questions]),
        "fallback_reason": made.fallback_reason, "questions": questions,
    }
