"""Personalized weekly roadmap proposals & score-triggered re-proposals (#331).

Pure domain logic (ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports).
Canonical syllabus topics are never deleted; proposals only mark `skip_known`,
adjust durations, split heavy weeks, reorder within a week, or add foundations.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from app.llm import (
    LLMClient,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
    warn_live_fallback,
)

ProficiencyLevel = Literal["basic", "intermediate", "advanced"]
ProposalAction = Literal[
    "adjust_minutes",
    "skip_known",
    "add_foundation",
    "split_week",
    "reorder_within_week",
]
ALLOWED_ACTIONS: frozenset[str] = frozenset(
    {
        "adjust_minutes",
        "skip_known",
        "add_foundation",
        "split_week",
        "reorder_within_week",
    }
)

PROPOSAL_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string"},
                    "action": {"type": "string", "enum": sorted(ALLOWED_ACTIONS)},
                    "from_value": {},
                    "to_value": {},
                    "reason": {"type": "string"},
                },
                "required": ["node_id", "action", "to_value", "reason"],
            },
        },
    },
    "required": ["summary", "changes"],
}


@dataclass(frozen=True)
class StageSnapshot:
    node_id: str
    title: str
    kind: str
    week: int | None
    duration_minutes: int | None
    known: str | None
    origin: str = "syllabus"
    mastery: float | None = None
    last_score_pct: int | None = None


@dataclass(frozen=True)
class PersonalizeInput:
    course_title: str
    stages: list[StageSnapshot]
    weekly_hours: float
    target_goal: str
    current_level: ProficiencyLevel
    availability_hours: float | None = None
    diagnostic_known_titles: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProposalChange:
    node_id: str
    action: ProposalAction
    from_value: Any
    to_value: Any
    reason: str


@dataclass(frozen=True)
class RoadmapProposal:
    proposal_id: str
    provider: Literal["llm", "offline"]
    fallback_reason: str | None
    summary: str
    changes: list[ProposalChange]


def should_repropose_after_score(
    previous_score_pct: int | None, new_score_pct: int
) -> bool:
    """Return True when a test result warrants re-proposing the weekly roadmap."""
    if new_score_pct < 60:
        return True
    return bool(
        previous_score_pct is not None and abs(new_score_pct - previous_score_pct) >= 20
    )


def _is_valid_to_value(action: str, to_value: Any) -> bool:
    if action == "skip_known":
        return to_value is True or (
            isinstance(to_value, str) and to_value.strip() == "learner"
        )
    if action == "adjust_minutes":
        return (
            isinstance(to_value, int)
            and not isinstance(to_value, bool)
            and 15 <= to_value <= 600
        )
    if action == "add_foundation":
        if not isinstance(to_value, dict) or not to_value:
            return False
        if "title" in to_value:
            title = to_value["title"]
            if not isinstance(title, str) or not title.strip():
                return False
        if "duration_minutes" in to_value:
            dur = to_value["duration_minutes"]
            if (
                isinstance(dur, bool)
                or not isinstance(dur, (int, float))
                or not math.isfinite(dur)
                or not (15 <= dur <= 600)
            ):
                return False
        return "title" in to_value or "duration_minutes" in to_value
    if action == "split_week":
        if not isinstance(to_value, dict):
            return False
        part_minutes = to_value.get("part_minutes")
        next_week = to_value.get("next_week")
        return (
            isinstance(part_minutes, int)
            and not isinstance(part_minutes, bool)
            and 20 <= part_minutes <= 600
            and isinstance(next_week, int)
            and not isinstance(next_week, bool)
            and next_week >= 1
        )
    if action == "reorder_within_week":
        if isinstance(to_value, bool):
            return False
        if isinstance(to_value, int):
            return to_value >= 1
        if isinstance(to_value, dict):
            if "week" in to_value:
                return False
            pos_keys = [k for k in ("position", "order") if k in to_value]
            if not pos_keys:
                return False
            return all(
                isinstance(to_value[k], int)
                and not isinstance(to_value[k], bool)
                and to_value[k] >= 1
                for k in pos_keys
            )
        return False
    return False


_TOPIC_ONLY_ACTIONS = frozenset({"skip_known", "reorder_within_week"})


def _validate_changes(
    raw_changes: Any,
    valid_node_ids: set[str],
    topic_node_ids: set[str] | None = None,
) -> list[ProposalChange]:
    if not isinstance(raw_changes, list):
        return []
    allowed_topic_ids = (
        valid_node_ids if topic_node_ids is None else (valid_node_ids & topic_node_ids)
    )
    validated: list[ProposalChange] = []
    for item in raw_changes:
        if not isinstance(item, dict):
            continue
        raw_node_id = item.get("node_id")
        raw_action = item.get("action")
        raw_reason = item.get("reason")
        node_id = raw_node_id.strip() if isinstance(raw_node_id, str) else ""
        action = raw_action.strip() if isinstance(raw_action, str) else ""
        reason = raw_reason.strip() if isinstance(raw_reason, str) else ""
        to_value = item.get("to_value")
        if (
            node_id not in valid_node_ids
            or action not in ALLOWED_ACTIONS
            # Only topics can be marked known or reordered; acceptance refuses the rest.
            or (action in _TOPIC_ONLY_ACTIONS and node_id not in allowed_topic_ids)
            or not reason
            or not _is_valid_to_value(action, to_value)
        ):
            continue
        if action == "skip_known" and isinstance(to_value, str):
            to_value = "learner"
        validated.append(
            ProposalChange(
                node_id=node_id,
                action=action,  # type: ignore[arg-type]
                from_value=item.get("from_value"),
                to_value=to_value,
                reason=reason[:400],
            )
        )
    return validated


def _effective_budget_minutes(inp: PersonalizeInput) -> int:
    hours = inp.weekly_hours
    if inp.availability_hours is not None and inp.availability_hours > 0:
        hours = min(hours, inp.availability_hours) if hours > 0 else inp.availability_hours
    return max(1, round(hours * 60))


def _offline_propose(
    inp: PersonalizeInput, *, fallback_reason: str | None = None
) -> RoadmapProposal:
    """Deterministic personalized proposal tailored to level, budget, goal, and mastery."""
    budget_minutes = _effective_budget_minutes(inp)
    topics = [s for s in inp.stages if s.kind == "topic"] or list(inp.stages)
    changes: list[ProposalChange] = []
    known_titles = {t.casefold().strip() for t in inp.diagnostic_known_titles if t.strip()}

    # 1. Mark known topics when learner is advanced, matched diagnostic, or high mastery
    for stage in topics:
        if stage.kind != "topic" or stage.known is not None:
            continue
        is_diag_known = stage.title.casefold().strip() in known_titles
        high_mastery = stage.mastery is not None and stage.mastery >= 0.85
        is_intro = (stage.week or 1) <= 1 and inp.current_level == "advanced"
        if is_diag_known or high_mastery or is_intro:
            reason = (
                "Diagnostic or high mastery indicates you already know this topic; "
                "marked known while keeping it in your syllabus."
                if (is_diag_known or high_mastery)
                else f"As an advanced learner ({inp.weekly_hours:g}h/week), mark this Week {stage.week or 1} "
                "intro topic as known to focus on deeper stages."
            )
            changes.append(
                ProposalChange(
                    node_id=stage.node_id,
                    action="skip_known",
                    from_value=None,
                    to_value="inferred",
                    reason=reason,
                )
            )
            if len(changes) >= 2:
                break

    # 2. Add foundation prep for basic learners or stages with low test scores
    if inp.current_level == "basic" or any(
        s.last_score_pct is not None and s.last_score_pct < 60 for s in topics
    ):
        weak_stage = next(
            (s for s in topics if s.last_score_pct is not None and s.last_score_pct < 60),
            topics[0] if topics else None,
        )
        if weak_stage is not None:
            reason = (
                f"Recent score ({weak_stage.last_score_pct}%) suggests adding a guided foundation "
                f"review before continuing {weak_stage.title}."
                if weak_stage.last_score_pct is not None
                else f"At a basic starting level for {inp.course_title}, add a 35-min prerequisite "
                f"foundation session with starter reading before {weak_stage.title}."
            )
            changes.append(
                ProposalChange(
                    node_id=weak_stage.node_id,
                    action="add_foundation",
                    from_value=None,
                    to_value={
                        "title": f"Foundation Review: {weak_stage.title}",
                        "duration_minutes": 35,
                        "recommended_source": "Verified starter guide",
                    },
                    reason=reason,
                )
            )

    # 3. Fit weekly duration budget without ever deleting canonical syllabus topics
    by_week: dict[int, list[StageSnapshot]] = defaultdict(list)
    for stage in topics:
        if stage.week is not None:
            by_week[stage.week].append(stage)

    for week, week_nodes in sorted(by_week.items()):
        total_min = sum(n.duration_minutes or 60 for n in week_nodes)
        if total_min > budget_minutes and week_nodes:
            target = max(week_nodes, key=lambda n: n.duration_minutes or 60)
            old_min = target.duration_minutes or 60
            if len(week_nodes) == 1 and old_min >= 90 and inp.current_level == "basic":
                changes.append(
                    ProposalChange(
                        node_id=target.node_id,
                        action="split_week",
                        from_value=old_min,
                        to_value={"part_minutes": max(30, old_min // 2), "next_week": week + 1},
                        reason=(
                            f"Week {week} ({old_min} min) exceeds your {inp.weekly_hours:g}h/week budget; "
                            "splitting into two lighter sessions keeps pacing steady."
                        ),
                    )
                )
                break
            else:
                running_total = total_min
                pending_adjustments: list[tuple[StageSnapshot, int, int]] = []
                for node in sorted(
                    week_nodes,
                    key=lambda n: n.duration_minutes or 60,
                    reverse=True,
                ):
                    if running_total <= budget_minutes:
                        break
                    node_old_min = node.duration_minutes or 60
                    node_new_min = max(
                        25,
                        min(node_old_min - 15, round(budget_minutes / len(week_nodes))),
                    )
                    if node_new_min < node_old_min:
                        pending_adjustments.append((node, node_old_min, node_new_min))
                        running_total -= node_old_min - node_new_min

                if pending_adjustments:
                    if running_total <= budget_minutes:
                        reason = (
                            f"Fits Week {week} inside your {inp.weekly_hours:g}h/week budget "
                            f"({budget_minutes} min; total reduced from {total_min} to {running_total} min) "
                            "without removing any syllabus topic."
                        )
                    else:
                        reason = (
                            f"Partially reduces Week {week} from {total_min} to {running_total} min "
                            f"(still exceeds your {budget_minutes} min weekly budget) "
                            "without removing any syllabus topic."
                        )
                    for node, node_old_min, node_new_min in pending_adjustments:
                        changes.append(
                            ProposalChange(
                                node_id=node.node_id,
                                action="adjust_minutes",
                                from_value=node_old_min,
                                to_value=node_new_min,
                                reason=reason,
                            )
                        )
                    break

    # 4. Target goal prioritization (midterm/exam/high score/deep foundations)
    goal_lower = inp.target_goal.casefold()
    if topics and any(
        kw in goal_lower
        for kw in ("midterm", "exam", "final", "giữa kỳ", "cuối kỳ", "điểm cao", "foundation")
    ):
        focus_node = topics[min(1, len(topics) - 1)]
        if not any(
            c.node_id == focus_node.node_id
            and c.action in {"adjust_minutes", "split_week"}
            for c in changes
        ):
            old_min = focus_node.duration_minutes or 60
            delta = 15 if inp.current_level != "advanced" else -15
            new_min = max(25, old_min + delta)
            if new_min != old_min:
                changes.append(
                    ProposalChange(
                        node_id=focus_node.node_id,
                        action="adjust_minutes",
                        from_value=old_min,
                        to_value=new_min,
                        reason=f"Adjusted study time for '{focus_node.title}' to align with goal: {inp.target_goal[:80]}.",
                    )
                )

    # Guarantee at least one concrete personalized recommendation when stages exist
    if not changes and topics:
        first = topics[0]
        old_min = first.duration_minutes or 60
        scale = 1.2 if inp.current_level == "basic" else (0.75 if inp.current_level == "advanced" else 0.9)
        new_min = max(25, min(budget_minutes, round(old_min * scale)))
        if new_min == old_min:
            new_min = max(25, old_min - 10)
        changes.append(
            ProposalChange(
                node_id=first.node_id,
                action="adjust_minutes",
                from_value=old_min,
                to_value=new_min,
                reason=(
                    f"Calibrated for {inp.current_level} level and {inp.weekly_hours:g}h/week "
                    f"availability toward '{inp.target_goal or inp.course_title}'."
                ),
            )
        )

    summary = (
        f"Prepared {len(changes)} personalized adjustment(s) for {inp.course_title} "
        f"({inp.current_level} level, {inp.weekly_hours:g}h/week)."
    )
    return RoadmapProposal(
        proposal_id=f"prop_{uuid4().hex[:12]}",
        provider="offline",
        fallback_reason=fallback_reason,
        summary=summary,
        changes=changes,
    )


def propose_personalization(
    inp: PersonalizeInput, llm: LLMClient | None = None
) -> RoadmapProposal:
    """Propose personalized weekly roadmap adjustments via LLM or deterministic fallback."""
    if not inp.stages:
        return RoadmapProposal(
            proposal_id=f"prop_{uuid4().hex[:12]}",
            provider="offline",
            fallback_reason="empty_roadmap",
            summary="No stages available to personalize yet.",
            changes=[],
        )

    if not can_invoke_llm(llm):
        return _offline_propose(inp, fallback_reason="not_configured")

    assert llm is not None
    stages_payload = [
        {
            "node_id": s.node_id,
            "title": s.title,
            "kind": s.kind,
            "week": s.week,
            "duration_minutes": s.duration_minutes,
            "known": s.known,
            "origin": s.origin,
            "mastery": s.mastery,
            "last_score_pct": s.last_score_pct,
        }
        for s in inp.stages
    ]
    prompt = (
        "Personalize this study roadmap without deleting any canonical syllabus topic.\n"
        f"Course: {inp.course_title}\n"
        f"Learner level: {inp.current_level}\n"
        f"Weekly hours budget: {inp.weekly_hours}\n"
        f"Availability hours: {inp.availability_hours}\n"
        f"Target goal: {inp.target_goal}\n"
        f"Diagnostic known titles: {list(inp.diagnostic_known_titles)}\n"
        f"Stages JSON:\n{json.dumps(stages_payload, ensure_ascii=False)}\n\n"
        "Allowed actions: adjust_minutes, skip_known, add_foundation, split_week, reorder_within_week. "
        "Every change must include an existing node_id and a non-empty reason."
    )
    try:
        result = llm.complete(
            prompt,
            system="You are Pathly's curriculum personalizer. Return valid JSON matching the schema.",
            json_schema=PROPOSAL_SCHEMA,
            max_tokens=1024,
            temperature=0.2,
        )
        parsed = json.loads(result.text)
    except (RetryableError, RuntimeError, ValueError, TypeError, json.JSONDecodeError, OSError) as exc:
        reason = classify_llm_error(exc)
        if is_live_client(llm):
            warn_live_fallback(
                "roadmap_personalize",
                reason,
                error=type(exc).__name__,
                detail=str(exc)[:200] or None,
            )
        return _offline_propose(inp, fallback_reason=reason)

    valid_ids = {s.node_id for s in inp.stages}
    topic_ids = {s.node_id for s in inp.stages if s.kind == "topic"}
    changes = _validate_changes(
        parsed.get("changes") if isinstance(parsed, dict) else None,
        valid_ids,
        topic_node_ids=topic_ids,
    )
    if not changes:
        if is_live_client(llm):
            warn_live_fallback(
                "roadmap_personalize",
                "invalid_llm_output",
                detail="empty_valid_changes",
            )
        return _offline_propose(inp, fallback_reason="invalid_llm_output")

    summary = str(parsed.get("summary") or "").strip() or (
        f"Prepared {len(changes)} personalized adjustment(s) for {inp.course_title}."
    )
    return RoadmapProposal(
        proposal_id=f"prop_{uuid4().hex[:12]}",
        provider="llm",
        fallback_reason=None,
        summary=summary[:500],
        changes=changes,
    )


# Program-level onboarding pacing & deadline scheduling moved to app.roadmap.pacing (#557).
from app.roadmap.pacing import (
    KNOWN_INFERRED_SCALE,
    KNOWN_TESTED_SCALE,
    LEVEL_PACE_MULTIPLIER,
    TIER_BASE_TOPIC_MINUTES,
    WEAK_TOPIC_SCALE,
    PacedCourse,
    PacedTopic,
    ProgramCoursePlanInput,
    ProgramPacingResult,
    pace_program_courses,
)

__all__ = [
    "ALLOWED_ACTIONS",
    "KNOWN_INFERRED_SCALE",
    "KNOWN_TESTED_SCALE",
    "LEVEL_PACE_MULTIPLIER",
    "PROPOSAL_SCHEMA",
    "TIER_BASE_TOPIC_MINUTES",
    "WEAK_TOPIC_SCALE",
    "PacedCourse",
    "PacedTopic",
    "PersonalizeInput",
    "ProficiencyLevel",
    "ProgramCoursePlanInput",
    "ProgramPacingResult",
    "ProposalAction",
    "ProposalChange",
    "RoadmapProposal",
    "StageSnapshot",
    "pace_program_courses",
    "propose_personalization",
    "should_repropose_after_score",
]
