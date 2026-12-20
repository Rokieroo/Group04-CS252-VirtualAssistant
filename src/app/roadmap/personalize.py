"""Personalized weekly roadmap proposals & score-triggered re-proposals (#331).

Pure domain logic (ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports).
Canonical syllabus topics are never deleted; proposals only mark `skip_known`,
adjust durations, split heavy weeks, reorder within a week, or add foundations.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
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


# ---------------------------------------------------------------------------
# Program-level onboarding pacing & deadline scheduling (Issue #557)
# ---------------------------------------------------------------------------

LEVEL_PACE_MULTIPLIER: dict[str, float] = {
    "basic": 1.2,
    "intermediate": 1.0,
    "advanced": 0.8,
}
TIER_BASE_TOPIC_MINUTES: dict[int, int] = {
    1: 90,
    2: 105,
    3: 120,
}
KNOWN_TESTED_SCALE = 0.4
KNOWN_INFERRED_SCALE = 0.5
WEAK_TOPIC_SCALE = 1.4


@dataclass(frozen=True)
class ProgramCoursePlanInput:
    course_id: str
    title: str
    tier: int
    topics: tuple[str, ...]
    known: bool
    tested_topics: tuple[str, ...] = ()
    weak_topics: tuple[str, ...] = ()
    prereq_ids: tuple[str, ...] = ()
    topic_base_minutes: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class PacedTopic:
    title: str
    week: int
    program_week: int
    duration_minutes: int
    known: str | None
    needs_review: bool
    due_at: datetime | None


@dataclass(frozen=True)
class PacedCourse:
    course_id: str
    topics: tuple[PacedTopic, ...]
    estimated_minutes: int
    estimated_hours: float
    start_week: int | None
    end_week: int | None
    scheduled_start_date: str | None
    scheduled_end_date: str | None


@dataclass(frozen=True)
class ProgramPacingResult:
    courses: dict[str, PacedCourse]
    ordered_unknown_course_ids: tuple[str, ...]
    weekly_hours: float
    target_deadline: str | None
    estimated_total_hours: float
    estimated_weeks: int
    required_weekly_hours: float | None
    pacing_warning: str | None


def _round_minutes(value: float, *, minimum: int = 15, maximum: int = 240) -> int:
    rounded = int(round(value / 5.0) * 5)
    return max(minimum, min(maximum, rounded))


def _parse_deadline_date(value: str | date | datetime | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    if not raw:
        return None
    try:
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            return date.fromisoformat(raw)
        parsed = datetime.fromisoformat(raw)
        return parsed.astimezone(UTC).date() if parsed.tzinfo else parsed.date()
    except ValueError:
        return None


def _topo_order_unknown_courses(
    courses: list[ProgramCoursePlanInput],
) -> list[ProgramCoursePlanInput]:
    """Order unknown courses respecting prerequisites first, then tier and input order."""
    unknown = [c for c in courses if not c.known]
    if not unknown:
        return []
    by_id = {c.course_id: c for c in unknown}
    rank = {c.course_id: (c.tier, idx) for idx, c in enumerate(unknown)}
    indegree: dict[str, int] = {c.course_id: 0 for c in unknown}
    children: dict[str, list[str]] = defaultdict(list)
    for course in unknown:
        seen_parents: set[str] = set()
        for parent_id in course.prereq_ids:
            if parent_id in by_id and parent_id != course.course_id and parent_id not in seen_parents:
                seen_parents.add(parent_id)
                indegree[course.course_id] += 1
                children[parent_id].append(course.course_id)

    ready = sorted((cid for cid, deg in indegree.items() if deg == 0), key=lambda cid: rank[cid])
    ordered: list[ProgramCoursePlanInput] = []
    visited: set[str] = set()
    while ready:
        cid = ready.pop(0)
        visited.add(cid)
        ordered.append(by_id[cid])
        for child_id in children.get(cid, ()):
            indegree[child_id] -= 1
            if indegree[child_id] == 0:
                ready.append(child_id)
                ready.sort(key=lambda item: rank[item])

    if len(ordered) < len(unknown):
        leftovers = sorted(
            (c for c in unknown if c.course_id not in visited),
            key=lambda c: rank[c.course_id],
        )
        ordered.extend(leftovers)
    return ordered


def _topic_plan_entries(
    course: ProgramCoursePlanInput,
    *,
    self_level: ProficiencyLevel,
) -> list[tuple[str, int, str | None, bool]]:
    """Compute (title, duration_minutes, known, needs_review) for each course topic."""
    default_base_min = TIER_BASE_TOPIC_MINUTES.get(course.tier, 105)
    level_scale = LEVEL_PACE_MULTIPLIER.get(self_level, 1.0)
    tested_keys = {t.casefold().strip() for t in course.tested_topics if t.strip()}
    weak_keys = {t.casefold().strip() for t in course.weak_topics if t.strip()}
    custom_minutes = {
        k.casefold().strip(): int(v)
        for k, v in (course.topic_base_minutes or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
    }

    entries: list[tuple[str, int, str | None, bool]] = []
    for title in course.topics:
        key = title.casefold().strip()
        base = custom_minutes.get(key, default_base_min) * level_scale
        if key in tested_keys:
            entries.append((title, _round_minutes(base * KNOWN_TESTED_SCALE, minimum=15, maximum=90), "tested", False))
        elif course.known:
            entries.append((title, _round_minutes(base * KNOWN_INFERRED_SCALE, minimum=20, maximum=100), "inferred", False))
        elif key in weak_keys:
            entries.append((title, _round_minutes(base * WEAK_TOPIC_SCALE, minimum=30, maximum=240), None, True))
        else:
            entries.append((title, _round_minutes(base, minimum=25, maximum=180), None, False))
    return entries


def pace_program_courses(
    courses: list[ProgramCoursePlanInput],
    *,
    weekly_hours: float = 6.0,
    self_level: ProficiencyLevel = "intermediate",
    target_deadline: str | date | datetime | None = None,
    today: date | None = None,
    language: Literal["en", "vi"] = "vi",
) -> ProgramPacingResult:
    """Pace onboarding courses by weekly_hours, level, diagnostic mastery, and deadline.

    Unknown courses are scheduled sequentially from ``today`` in tier/prerequisite order.
    If ``target_deadline`` requires more weekly hours than ``weekly_hours``, returns a
    clear localized ``pacing_warning`` including the required weekly hours.
    """
    safe_hours = float(weekly_hours) if weekly_hours and float(weekly_hours) > 0 else 6.0
    weekly_budget = max(
        30,
        _effective_budget_minutes(
            PersonalizeInput(
                course_title="",
                stages=[],
                weekly_hours=safe_hours,
                target_goal="",
                current_level=self_level,
            )
        ),
    )
    start_day = today or datetime.now(UTC).date()
    deadline_date = _parse_deadline_date(target_deadline)
    deadline_iso = deadline_date.isoformat() if deadline_date is not None else None

    paced_by_id: dict[str, PacedCourse] = {}

    # 1. Known courses keep canonical per-topic weeks (1..N) with shortened review durations.
    for course in courses:
        if not course.known:
            continue
        raw_topics = _topic_plan_entries(course, self_level=self_level)
        paced_topics = tuple(
            PacedTopic(
                title=title,
                week=idx,
                program_week=idx,
                duration_minutes=dur,
                known=known,
                needs_review=needs_review,
                due_at=None,
            )
            for idx, (title, dur, known, needs_review) in enumerate(raw_topics, start=1)
        )
        total_min = sum(t.duration_minutes for t in paced_topics)
        paced_by_id[course.course_id] = PacedCourse(
            course_id=course.course_id,
            topics=paced_topics,
            estimated_minutes=total_min,
            estimated_hours=round(total_min / 60.0, 1),
            start_week=None,
            end_week=None,
            scheduled_start_date=None,
            scheduled_end_date=None,
        )

    # 2. Unknown courses: schedule in tier / prerequisite order from today.
    ordered_unknown = _topo_order_unknown_courses(courses)
    preliminary: list[tuple[ProgramCoursePlanInput, list[tuple[str, int, str | None, bool]]]] = [
        (course, _topic_plan_entries(course, self_level=self_level))
        for course in ordered_unknown
    ]
    total_unknown_minutes = sum(
        dur for _, entries in preliminary for _, dur, _, _ in entries
    )
    estimated_total_hours = round(total_unknown_minutes / 60.0, 1)
    estimated_weeks = (
        math.ceil(total_unknown_minutes / weekly_budget) if total_unknown_minutes > 0 else 0
    )

    required_weekly_hours: float | None = None
    pacing_warning: str | None = None
    deadline_feasible = True
    if deadline_date is not None and total_unknown_minutes > 0:
        days_available = (deadline_date - start_day).days
        if days_available <= 0:
            deadline_feasible = False
            required_weekly_hours = round(max(estimated_total_hours, 1.0), 1)
            if language == "vi":
                pacing_warning = (
                    f"Hạn hoàn thành {deadline_iso} đã qua hoặc quá gấp: cần {required_weekly_hours:g} giờ/tuần "
                    f"(tổng {estimated_total_hours:g} giờ học) — hãy chọn hạn hoàn thành muộn hơn hoặc tăng thời lượng học mỗi tuần."
                )
            else:
                pacing_warning = (
                    f"Target deadline {deadline_iso} has passed or is too soon: you need {required_weekly_hours:g} h/week "
                    f"({estimated_total_hours:g}h total) — choose a later deadline or increase weekly study hours."
                )
        else:
            available_weeks = days_available / 7.0
            raw_required = (total_unknown_minutes / 60.0) / available_weeks
            required_weekly_hours = round(math.ceil(raw_required * 10.0) / 10.0, 1)
            if raw_required > safe_hours + 0.05:
                deadline_feasible = False
                weeks_display = round(available_weeks, 1)
                if language == "vi":
                    pacing_warning = (
                        f"Hạn hoàn thành {deadline_iso} quá gấp với tốc độ {safe_hours:g} giờ/tuần: "
                        f"cần {required_weekly_hours:g} giờ/tuần (tổng {estimated_total_hours:g} giờ trong {weeks_display:g} tuần) "
                        "để hoàn thành đúng hạn."
                    )
                else:
                    pacing_warning = (
                        f"Target deadline {deadline_iso} is too tight at {safe_hours:g} h/week: "
                        f"you need {required_weekly_hours:g} h/week ({estimated_total_hours:g}h across {weeks_display:g} weeks) "
                        "to finish on time."
                    )

    elapsed_minutes = 0
    for course, entries in preliminary:
        course_start_day_offset = math.ceil((elapsed_minutes / weekly_budget) * 7.0)
        local_week = 1
        local_week_used = 0
        paced_topics_list: list[PacedTopic] = []

        for title, dur, known, needs_review in entries:
            if local_week_used > 0 and local_week_used + dur > weekly_budget:
                local_week += 1
                local_week_used = 0
            local_week_used += dur

            elapsed_minutes += dur
            topic_day_offset = max(
                course_start_day_offset + 1,
                math.ceil((elapsed_minutes / weekly_budget) * 7.0),
            )
            program_week = max(1, math.ceil(topic_day_offset / 7.0))
            due_day = start_day + timedelta(days=topic_day_offset)
            if deadline_date is not None and deadline_feasible and due_day > deadline_date:
                due_day = deadline_date
            due_at = datetime(due_day.year, due_day.month, due_day.day, 23, 59, tzinfo=UTC)
            paced_topics_list.append(
                PacedTopic(
                    title=title,
                    week=local_week,
                    program_week=program_week,
                    duration_minutes=dur,
                    known=known,
                    needs_review=needs_review,
                    due_at=due_at,
                )
            )

        course_end_day_offset = max(
            course_start_day_offset + 1,
            math.ceil((elapsed_minutes / weekly_budget) * 7.0),
        )
        c_start_date = start_day + timedelta(days=course_start_day_offset)
        c_end_date = start_day + timedelta(days=course_end_day_offset)
        if deadline_date is not None and deadline_feasible:
            c_end_date = min(c_end_date, deadline_date)
            c_start_date = min(c_start_date, c_end_date)
        c_start_week = (course_start_day_offset // 7) + 1
        c_end_week = max(c_start_week, math.ceil(course_end_day_offset / 7.0))
        course_minutes = sum(t.duration_minutes for t in paced_topics_list)

        paced_by_id[course.course_id] = PacedCourse(
            course_id=course.course_id,
            topics=tuple(paced_topics_list),
            estimated_minutes=course_minutes,
            estimated_hours=round(course_minutes / 60.0, 1),
            start_week=c_start_week,
            end_week=c_end_week,
            scheduled_start_date=c_start_date.isoformat(),
            scheduled_end_date=c_end_date.isoformat(),
        )

    return ProgramPacingResult(
        courses=paced_by_id,
        ordered_unknown_course_ids=tuple(c.course_id for c in ordered_unknown),
        weekly_hours=safe_hours,
        target_deadline=deadline_iso,
        estimated_total_hours=estimated_total_hours,
        estimated_weeks=estimated_weeks,
        required_weekly_hours=required_weekly_hours,
        pacing_warning=pacing_warning,
    )
