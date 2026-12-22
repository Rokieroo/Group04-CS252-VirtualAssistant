"""Program-level onboarding pacing & deadline scheduling (Issue #557).

Pure domain logic (ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports).
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from app.roadmap.builder import resolve_weekly_budget
from app.roadmap.nodes import parse_iso_date

ProficiencyLevel = Literal["basic", "intermediate", "advanced"]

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
MAX_TOPIC_MINUTES = 480  # a week of a 4-credit course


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


def _round_minutes(value: float, *, minimum: int, maximum: int) -> int:
    rounded = int(round(value / 5.0) * 5)
    return max(minimum, min(maximum, rounded))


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
            if (
                parent_id in by_id
                and parent_id != course.course_id
                and parent_id not in seen_parents
            ):
                seen_parents.add(parent_id)
                indegree[course.course_id] += 1
                children[parent_id].append(course.course_id)

    ready = sorted(
        (cid for cid, deg in indegree.items() if deg == 0), key=lambda cid: rank[cid]
    )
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
        if isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
        and v > 0
    }

    entries: list[tuple[str, int, str | None, bool]] = []
    for title in course.topics:
        key = title.casefold().strip()
        base = custom_minutes.get(key, default_base_min) * level_scale
        if key in tested_keys:
            entries.append(
                (
                    title,
                    _round_minutes(base * KNOWN_TESTED_SCALE, minimum=15, maximum=90),
                    "tested",
                    False,
                )
            )
        elif course.known:
            entries.append(
                (
                    title,
                    _round_minutes(base * KNOWN_INFERRED_SCALE, minimum=20, maximum=100),
                    "inferred",
                    False,
                )
            )
        elif key in weak_keys:
            entries.append(
                (
                    title,
                    _round_minutes(base * WEAK_TOPIC_SCALE, minimum=30, maximum=MAX_TOPIC_MINUTES),
                    None,
                    True,
                )
            )
        else:
            entries.append(
                (title, _round_minutes(base, minimum=25, maximum=MAX_TOPIC_MINUTES), None, False)
            )
    return entries


def _safe_weekly_hours(weekly_hours: float | None, default: float = 6.0) -> float:
    if weekly_hours is None or isinstance(weekly_hours, bool):
        return default
    try:
        hours = float(weekly_hours)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(hours) or hours <= 0:
        return default
    return hours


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
    safe_hours = _safe_weekly_hours(weekly_hours, default=6.0)
    weekly_budget = resolve_weekly_budget(weekly_hours=safe_hours)
    start_day = today or datetime.now(UTC).date()
    deadline_date = parse_iso_date(target_deadline)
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
    preliminary: list[
        tuple[ProgramCoursePlanInput, list[tuple[str, int, str | None, bool]]]
    ] = [
        (course, _topic_plan_entries(course, self_level=self_level))
        for course in ordered_unknown
    ]
    total_unknown_minutes = sum(
        dur for _, entries in preliminary for _, dur, _, _ in entries
    )
    estimated_total_hours = round(total_unknown_minutes / 60.0, 1)
    estimated_weeks = (
        math.ceil(total_unknown_minutes / weekly_budget)
        if total_unknown_minutes > 0
        else 0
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
        if not entries:
            paced_by_id[course.course_id] = PacedCourse(
                course_id=course.course_id,
                topics=(),
                estimated_minutes=0,
                estimated_hours=0.0,
                start_week=None,
                end_week=None,
                scheduled_start_date=None,
                scheduled_end_date=None,
            )
            continue

        course_start_day_offset = math.ceil((elapsed_minutes / weekly_budget) * 7.0)
        local_week = 1
        local_week_used = 0
        paced_topics_list: list[PacedTopic] = []

        for title, dur, known, needs_review in entries:
            if local_week_used > 0 and local_week_used + dur > weekly_budget:
                # A topic longer than the weekly budget takes several weeks.
                local_week += math.ceil(local_week_used / weekly_budget)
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
            due_at = datetime(
                due_day.year, due_day.month, due_day.day, 23, 59, tzinfo=UTC
            )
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
