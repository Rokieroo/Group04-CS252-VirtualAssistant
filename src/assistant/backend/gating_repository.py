"""Stage opening, manual progress, prerequisite gating, and assessment submit (#323)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update

from app.llm import (
    LLMClient,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
)
from app.planner.fsrs import schedule_card_review
from app.roadmap import (
    PASS_THRESHOLD_PCT,
    compute_gate_locks,
    effective_stage_status,
    evaluate_assessment_outcome,
    next_manual_stage_status,
    recommended_level_for_score,
    resolve_persisted_status,
    resolve_week,
)

from .catalog_models import Item, NodeMaterial, RoadmapEdge
from .catalog_repository import node_sources
from .models import (
    Course,
    FormativeAssessment,
    NodeStatusEvent,
    Recommendation,
    ReviewCard,
    ReviewLog,
    Roadmap,
    RoadmapNode,
    Task,
    User,
)


def _strict_edges_for_roadmap(db, roadmap_id: str) -> list[tuple[str, str]]:
    return [
        (edge.parent_id, edge.child_id)
        for edge in db.scalars(
            select(RoadmapEdge).where(
                RoadmapEdge.roadmap_id == roadmap_id,
                RoadmapEdge.kind == "strict",
            )
        )
    ]


def _task_statuses(db, user_id: str, node_ids: list[str]) -> dict[str, str]:
    if not node_ids:
        return {}
    return dict(
        db.execute(
            select(Task.roadmap_node_id, Task.status).where(
                Task.owner_id == user_id,
                Task.roadmap_node_id.in_(node_ids),
            )
        ).all()
    )


def compute_roadmap_stage_states(
    nodes: Sequence[RoadmapNode],
    strict_edges: Sequence[tuple[str, str]],
    *,
    task_statuses: dict[str, str] | None = None,
    gating_mode: str = "strict",
) -> tuple[dict[str, str], dict[str, bool], dict[str, str]]:
    """Compute (raw_statuses, gate_locked, effective_statuses) for a roadmap."""
    tasks = task_statuses or {}
    raw_statuses: dict[str, str] = {}
    for node in nodes:
        best_mastery = (node.best_test_score or 0.0) / 100.0
        raw_statuses[node.id] = resolve_persisted_status(
            node.status,
            known=node.known,
            task_status=tasks.get(node.id),
            mastery=best_mastery,
        )
    locks = compute_gate_locks(
        [n.id for n in nodes],
        strict_edges,
        raw_statuses,
        gating_mode=gating_mode,
    )
    effective = {
        nid: effective_stage_status(raw_statuses[nid], gate_locked=locks[nid])
        for nid in raw_statuses
    }
    return raw_statuses, locks, effective


def open_stage_material(db, node: RoadmapNode, now: datetime) -> None:
    """Record first material-open timestamp for study-to-test analytics."""
    if node.material_opened_at is None:
        node.material_opened_at = now
        db.commit()


def update_stage_progress(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    user: User,
    requested_status: str,
    now: datetime,
) -> dict:
    """Transition manual stage progress while enforcing gate locks and no-downgrade."""
    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap.id))
    )
    strict_edges = _strict_edges_for_roadmap(db, roadmap.id)
    tasks = _task_statuses(db, user.id, [n.id for n in nodes])
    raw_statuses, locks, _ = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=course.gating_mode,
    )
    is_locked = locks.get(node.id, False)
    previous_status = raw_statuses.get(node.id, node.status)
    try:
        new_status = next_manual_stage_status(
            previous_status, requested_status, gate_locked=is_locked
        )
    except ValueError as exc:
        if str(exc) == "stage_locked":
            raise HTTPException(409, "stage_locked") from None
        raise HTTPException(422, str(exc)) from None

    if new_status != node.status:
        prev_db = node.status
        node.status = new_status
        db.add(
            NodeStatusEvent(
                id=str(uuid4()),
                node_id=node.id,
                user_id=user.id,
                from_status=prev_db,
                to_status=new_status,
                reason="manual_progress",
                created_at=now,
            )
        )
    db.commit()

    done_count = sum(
        1
        for item in nodes
        if (
            (new_status if item.id == node.id else raw_statuses.get(item.id, item.status))
            in {"verified_passed", "self_marked"}
        )
    )
    progress_pct = round(100.0 * done_count / len(nodes), 1) if nodes else 0.0
    return {
        "node_id": node.id,
        "status": new_status,
        "course_progress_pct": progress_pct,
    }


def _update_fsrs_cards_for_node(
    db, user_id: str, node: RoadmapNode, *, score_pct: float, passed: bool, now: datetime
) -> None:
    """Apply FSRS scheduling update to ReviewCards associated with this stage."""
    rating = 4 if score_pct >= 85.0 else (3 if passed else 1)
    existing_cards = list(
        db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user_id,
                ReviewCard.node_id == node.id,
            )
        )
    )
    seen_item_ids = {card.item_id for card in existing_cards}

    # Also locate course items linked via node concept or attached materials.
    source_ids = list(
        db.scalars(select(NodeMaterial.source_id).where(NodeMaterial.node_id == node.id))
    )
    candidate_items: list[Item] = []
    if node.concept_id:
        candidate_items.extend(
            db.scalars(select(Item).where(Item.concept_id == node.concept_id))
        )
    if source_ids:
        candidate_items.extend(
            db.scalars(select(Item).where(Item.source_id.in_(source_ids)))
        )

    for item in candidate_items:
        if item.id in seen_item_ids:
            continue
        card = db.get(ReviewCard, (user_id, item.id))
        if card is not None:
            existing_cards.append(card)
            seen_item_ids.add(item.id)
            continue
        res = schedule_card_review(rating=rating, reviewed_at=now)
        db.add(
            ReviewCard(
                user_id=user_id,
                item_id=item.id,
                node_id=node.id,
                due_at=res.due_at,
                stability=res.stability,
                difficulty=res.difficulty,
                state=res.state,
                step=res.step,
                last_review=res.last_review,
            )
        )
        db.add(
            ReviewLog(
                id=str(uuid4()),
                user_id=user_id,
                item_id=item.id,
                node_id=node.id,
                rating=rating,
                reviewed_at=now,
                elapsed_days=res.elapsed_days,
                scheduled_days=res.scheduled_days,
                stability=res.stability,
                difficulty=res.difficulty,
            )
        )
        seen_item_ids.add(item.id)

    for card in existing_cards:
        res = schedule_card_review(
            rating=rating,
            reviewed_at=now,
            current_state=card.state,
            current_step=card.step,
            stability=card.stability,
            difficulty=card.difficulty,
            due_at=card.due_at,
            last_review=card.last_review,
        )
        card.due_at = res.due_at
        card.stability = res.stability
        card.difficulty = res.difficulty
        card.state = res.state
        card.step = res.step
        card.last_review = res.last_review
        card.node_id = node.id
        db.add(
            ReviewLog(
                id=str(uuid4()),
                user_id=user_id,
                item_id=card.item_id,
                node_id=node.id,
                rating=rating,
                reviewed_at=now,
                elapsed_days=res.elapsed_days,
                scheduled_days=res.scheduled_days,
                stability=res.stability,
                difficulty=res.difficulty,
            )
        )


def _recommended_resources_for_submit(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    *,
    recommended_level: str,
    passed: bool,
    now: datetime,
) -> list[dict]:
    summary = node_sources(
        db,
        [node],
        roadmap,
        course,
        now,
        target_proficiency_by_node={node.id: recommended_level},
    ).get(node.id, {})
    candidates = list(summary.get("sources") or [])
    reason = (
        f"Next-level enrichment calibrated for {recommended_level} mastery."
        if passed
        else "Focused foundational review material matching your current review areas."
    )
    out: list[dict] = []
    for item in candidates[:5]:
        url = str(item.get("url") or "")
        if not url and item.get("kind") != "user_material":
            continue
        out.append(
            {
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or node.title),
                "url": url,
                "format": str(item.get("format") or "article"),
                "proficiency_level": str(
                    item.get("proficiency_level") or recommended_level
                ),
                "verified": bool(
                    item.get("verification_status", "verified") == "verified"
                    or item.get("kind") == "user_material"
                ),
                "reason": reason,
            }
        )
    return out


def submit_stage_assessment(
    db,
    node: RoadmapNode,
    roadmap: Roadmap,
    course: Course,
    user: User,
    answers: Sequence[dict],
    now: datetime,
) -> dict:
    """Grade stage quiz, update FSRS + gating state, unlock dependents, recommend level."""
    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap.id))
    )
    strict_edges = _strict_edges_for_roadmap(db, roadmap.id)
    tasks = _task_statuses(db, user.id, [n.id for n in nodes])
    raw_before, locks_before, _ = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=course.gating_mode,
    )
    if locks_before.get(node.id, False):
        raise HTTPException(409, "stage_locked")

    questions = list(
        db.scalars(
            select(FormativeAssessment)
            .where(
                FormativeAssessment.node_id == node.id,
                FormativeAssessment.user_id == user.id,
            )
            .order_by(FormativeAssessment.question_index.asc(), FormativeAssessment.id)
        )
    )
    if not questions:
        raise HTTPException(404, "assessment_not_found")

    answer_map = {a["question_id"]: int(a["selected_index"]) for a in answers}
    correct_count = 0
    question_results: list[dict] = []
    weak_topics: list[str] = []
    seen_weak: set[str] = set()

    for q in questions:
        selected = answer_map.get(q.id, -1)
        is_correct = selected == q.correct_index
        if is_correct:
            correct_count += 1
        elif q.source_ref not in seen_weak:
            weak_topics.append(q.source_ref)
            seen_weak.add(q.source_ref)
        question_results.append(
            {
                "question_id": q.id,
                "correct": is_correct,
                "selected_index": selected,
                "correct_index": q.correct_index,
                "explanation": q.explanation,
                "source_ref": q.source_ref,
                "source_page": q.source_page,
                "quote": q.quote,
            }
        )

    score_pct = round(100.0 * correct_count / len(questions), 1)
    prev_status = raw_before.get(node.id, node.status)
    new_status, passed = evaluate_assessment_outcome(
        score_pct, prev_status, threshold_pct=PASS_THRESHOLD_PCT
    )
    best_score = (
        max(node.best_test_score, score_pct)
        if node.best_test_score is not None
        else score_pct
    )

    prev_db = node.status
    node.status = new_status
    node.best_test_score = best_score
    db.add(
        NodeStatusEvent(
            id=str(uuid4()),
            node_id=node.id,
            user_id=user.id,
            from_status=prev_db,
            to_status=new_status,
            score_pct=score_pct,
            passed=passed,
            reason="assessment_submit",
            created_at=now,
        )
    )

    _update_fsrs_cards_for_node(
        db, user.id, node, score_pct=score_pct, passed=passed, now=now
    )

    _, locks_after, _ = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=tasks,
        gating_mode=course.gating_mode,
    )
    unlocked_ids: list[str] = []
    node_by_id = {n.id: n for n in nodes}
    for nid, was_locked in locks_before.items():
        if nid == node.id:
            continue
        if was_locked and not locks_after.get(nid, True):
            unlocked_ids.append(nid)
            child = node_by_id.get(nid)
            if child is not None and child.status == "locked":
                child.status = "available"
                db.add(
                    NodeStatusEvent(
                        id=str(uuid4()),
                        node_id=child.id,
                        user_id=user.id,
                        from_status="locked",
                        to_status="available",
                        reason=f"unlocked_by:{node.id}",
                        created_at=now,
                    )
                )

    recommended_level = recommended_level_for_score(score_pct)
    # Invalidate active recommendation cache so next read reflects new proficiency level.
    db.execute(
        update(Recommendation)
        .where(
            Recommendation.node_id == node.id,
            Recommendation.user_id == user.id,
            Recommendation.dismissed_at.is_(None),
        )
        .values(dismissed_at=now)
    )
    recommended_resources = _recommended_resources_for_submit(
        db,
        node,
        roadmap,
        course,
        recommended_level=recommended_level,
        passed=passed,
        now=now,
    )
    db.commit()

    return {
        "score_pct": score_pct,
        "best_test_score": best_score,
        "passed": passed,
        "threshold_pct": PASS_THRESHOLD_PCT,
        "new_status": new_status,
        "unlocked_next_node_ids": unlocked_ids,
        "weak_topics": ([] if passed else weak_topics),
        "recommended_level": recommended_level,
        "question_results": question_results,
        "recommended_resources": recommended_resources,
    }


def _default_insight_message_vi(
    *,
    tone: str,
    current_week: int,
    active_title: str,
    avg_hours: float | None,
    last_score: float | None,
    remaining_in_week: int,
) -> str:
    if tone == "celebrate":
        score_part = f" với {round(last_score)}%" if last_score is not None else ""
        return (
            f"Tuyệt vời! Bạn đã vượt qua chặng '{active_title}'{score_part} ở Tuần {current_week}. "
            "Hãy tiếp tục giữ nhịp học này để chinh phục các chặng tiếp theo nhé!"
        )
    if tone == "nudge":
        delay_part = (
            f" sau khoảng {avg_hours:.1f} giờ kể từ lúc mở học"
            if avg_hours is not None
            else ""
        )
        if last_score is not None and last_score < PASS_THRESHOLD_PCT:
            return (
                f"Bạn đã đạt {round(last_score)}% ở '{active_title}' (Tuần {current_week}){delay_part}. "
                "Ôn nhanh 25 phút tài liệu cốt lõi rồi làm lại test để đạt >=70% mở khóa chặng tiếp theo nhé!"
            )
        return (
            f"Bạn còn {remaining_in_week} chặng ở Tuần {current_week} chưa kiểm tra xác nhận (như '{active_title}'). "
            "Dành 20 phút ôn tập và làm test nhanh để chốt kiến thức vững vàng nhé!"
        )
    return (
        f"Bạn đang ở Tuần {current_week} với chặng '{active_title}'. "
        "Hãy mở tài liệu gợi ý và hoàn thành bài test ngắn khi sẵn sàng để mở khóa bước tiếp theo!"
    )


def compute_course_insights(
    db,
    user: User,
    course: Course,
    now: datetime,
    *,
    llm: LLMClient | None = None,
) -> dict:
    """Compute real-time study-to-test analytics and Mina insight for Tab 3 (#325)."""
    roadmap = db.scalar(
        select(Roadmap)
        .where(Roadmap.course_id == course.id, Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc(), Roadmap.id.desc())
        .limit(1)
    )
    if roadmap is None:
        return {
            "course_id": course.id,
            "current_week": 1,
            "total_stages": 0,
            "verified_passed_count": 0,
            "self_marked_count": 0,
            "remaining_to_pass_stage": 0,
            "avg_study_to_test_hours": None,
            "last_test_score_pct": None,
            "tone": "encourage",
            "provider": "offline",
            "fallback_reason": None,
            "message_vi": f"Môn {course.title} chưa có lộ trình học. Tạo lộ trình để bắt đầu theo dõi tiến độ nhé!",
        }

    nodes = list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap.id)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
        )
    )
    topic_nodes = [n for n in nodes if n.type == "topic"]
    topic_weeks = [n.week for n in topic_nodes if n.week is not None]
    resolved = {
        n.id: (
            resolve_week(
                n.week,
                due_date=n.due_at,
                term_start=roadmap.created_at,
                topic_weeks=topic_weeks,
                is_milestone=n.type == "milestone",
            )
            or 1
        )
        for n in nodes
    }
    strict_edges = _strict_edges_for_roadmap(db, roadmap.id)
    _, _, effective_statuses = compute_roadmap_stage_states(
        nodes, strict_edges, gating_mode=course.gating_mode
    )

    verified_passed_count = sum(
        1 for n in topic_nodes if effective_statuses.get(n.id) == "verified_passed"
    )
    self_marked_count = sum(
        1 for n in topic_nodes if effective_statuses.get(n.id) == "self_marked"
    )

    active_node = next(
        (
            n
            for n in topic_nodes
            if effective_statuses.get(n.id) not in {"verified_passed", "locked"}
        ),
        topic_nodes[-1] if topic_nodes else None,
    )
    current_week = resolved.get(active_node.id, 1) if active_node is not None else 1
    active_title = active_node.title if active_node is not None else course.title
    remaining_to_pass_stage = sum(
        1
        for n in topic_nodes
        if resolved.get(n.id, 1) == current_week
        and effective_statuses.get(n.id) != "verified_passed"
    )

    topic_ids = [n.id for n in topic_nodes]
    events = (
        list(
            db.scalars(
                select(NodeStatusEvent)
                .where(
                    NodeStatusEvent.user_id == user.id,
                    NodeStatusEvent.node_id.in_(topic_ids),
                    NodeStatusEvent.score_pct.is_not(None),
                )
                .order_by(NodeStatusEvent.created_at.desc(), NodeStatusEvent.id.desc())
            )
        )
        if topic_ids
        else []
    )
    last_test_score_pct = float(events[0].score_pct) if events else None

    node_by_id = {n.id: n for n in topic_nodes}
    deltas: list[float] = []
    seen_node_delta: set[str] = set()
    for ev in events:
        if ev.node_id in seen_node_delta:
            continue
        nd = node_by_id.get(ev.node_id)
        if nd is None or nd.material_opened_at is None:
            continue
        diff_hours = (ev.created_at - nd.material_opened_at).total_seconds() / 3600.0
        if diff_hours >= 0.0:
            deltas.append(diff_hours)
            seen_node_delta.add(ev.node_id)
    avg_study_to_test_hours = (
        round(sum(deltas) / len(deltas), 1) if deltas else None
    )

    if (
        (last_test_score_pct is not None and last_test_score_pct >= PASS_THRESHOLD_PCT)
        or (topic_nodes and verified_passed_count == len(topic_nodes))
    ):
        tone = "celebrate"
    elif (
        (last_test_score_pct is not None and last_test_score_pct < PASS_THRESHOLD_PCT)
        or (avg_study_to_test_hours is not None and avg_study_to_test_hours >= 24.0)
        or self_marked_count > verified_passed_count
    ):
        tone = "nudge"
    else:
        tone = "encourage"

    message_vi = _default_insight_message_vi(
        tone=tone,
        current_week=current_week,
        active_title=active_title,
        avg_hours=avg_study_to_test_hours,
        last_score=last_test_score_pct,
        remaining_in_week=remaining_to_pass_stage,
    )
    provider = "offline"
    fallback_reason: str | None = None

    if can_invoke_llm(llm):
        live = is_live_client(llm)
        facts = (
            f"Course={course.title}; week={current_week}; active_stage={active_title}; "
            f"verified_passed={verified_passed_count}/{len(topic_nodes)}; self_marked={self_marked_count}; "
            f"last_test_score_pct={last_test_score_pct}; avg_study_to_test_hours={avg_study_to_test_hours}; tone={tone}"
        )
        try:
            res = llm.complete(
                facts,
                system=(
                    "Write one concise (max 45 words), warm Vietnamese coaching message from Mina "
                    "grounded strictly in the provided course progress numbers."
                ),
                max_tokens=160,
                temperature=0.2,
            )
            text = (res.text or "").strip()
            if text:
                message_vi = text[:400]
            provider = "llm" if live else "offline"
            fallback_reason = None if live else "not_configured"
        except RetryableError as exc:
            fallback_reason = exc.reason
        except Exception as exc:  # noqa: BLE001
            fallback_reason = classify_llm_error(exc)

    return {
        "course_id": course.id,
        "current_week": current_week,
        "total_stages": len(topic_nodes),
        "verified_passed_count": verified_passed_count,
        "self_marked_count": self_marked_count,
        "remaining_to_pass_stage": remaining_to_pass_stage,
        "avg_study_to_test_hours": avg_study_to_test_hours,
        "last_test_score_pct": last_test_score_pct,
        "tone": tone,
        "provider": provider,
        "fallback_reason": fallback_reason,
        "message_vi": message_vi,
    }

