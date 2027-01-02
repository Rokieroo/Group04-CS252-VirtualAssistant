"""Pure self-study onboarding engine: diagnostic session creation & grading (#330, #557).

Framework loading lives in ``app.onboarding.frameworks`` and goal mapping lives in
``app.onboarding.goal_mapper``. Common public and internal symbols are re-exported
here for backward compatibility.

ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal
from uuid import uuid4

from app.llm import LLMClient
from app.onboarding.diagnostic_bank import (
    _DIAGNOSTIC_BANK,
    _DIAGNOSTIC_BANK_EN,
    DiagnosticQuestion,
)
from app.onboarding.frameworks import (
    COURSE_CODE_MAP,
    DOMAINS_DIR,
    ROOT,
    ProficiencyLevel,
    TrackKind,
    _edge_reason,
    _node_title,
    _node_topics,
    _resolve_goal_language,
    _topic_graph_metadata,
    load_domain_framework,
    node_title,
    node_topics,
    resolve_goal_language,
    tier_labels,
)
from app.onboarding.goal_mapper import (
    _GOAL_MATCH_RATIO,
    GOAL_COURSE_MAP_SCHEMA,
    _alias_matches,
    _bm25_tokens,
    _build_selection_reasons,
    _expand_with_prereqs,
    _map_goal_to_courses_with_details,
    _map_goal_to_courses_with_explicit,
    _node_aliases_for_goal,
    _strip_diacritics,
    map_goal_to_courses,
)
from app.roadmap.gating import PASS_THRESHOLD_PCT
from app.roadmap.pacing import (
    ProgramCoursePlanInput,
    pace_program_courses,
)

# A course counts as already known only after this many questions about it (#583).
MIN_QUESTIONS_TO_SKIP_COURSE = 3


@dataclass(frozen=True)
class DiagnosticSession:
    diagnostic_id: str
    track: TrackKind
    goal_text: str
    self_level: ProficiencyLevel
    weekly_hours: float
    provider: Literal["llm", "offline"]
    fallback_reason: str | None
    framework: dict[str, Any]
    mapped_course_ids: tuple[str, ...]
    questions: tuple[DiagnosticQuestion, ...]
    language: Literal["en", "vi"] | None = None
    target_deadline: str | None = None
    selection_reasons: dict[str, str] = field(default_factory=dict)


def start_diagnostic_session(
    *,
    track: TrackKind,
    goal_text: str,
    self_level: ProficiencyLevel,
    weekly_hours: float = 6.0,
    target_deadline: str | None = None,
    llm: LLMClient | None = None,
) -> DiagnosticSession:
    """Create a 5-8 question cited diagnostic test calibrated to goal and self_level."""
    framework = load_domain_framework(track)
    language = resolve_goal_language(track, goal_text)
    mapped_ids, explicit_ids, selection_reasons, provider, fallback_reason = (
        _map_goal_to_courses_with_details(
            track, goal_text, self_level, llm=llm, framework=framework
        )
    )
    mapped_set = set(mapped_ids)
    bank = (
        _DIAGNOSTIC_BANK_EN[track]
        if track == "it_cs" and language == "en"
        else _DIAGNOSTIC_BANK[track]
    )
    candidates = [q for q in bank if q.course_id in mapped_set]

    # Calibrate ordering by self_level while covering every mapped course first
    def _priority(q: DiagnosticQuestion) -> tuple[int, int, str]:
        if self_level == "basic":
            tier_rank = q.tier
        elif self_level == "advanced":
            tier_rank = -q.tier
        else:
            tier_rank = abs(q.tier - 2)
        return (tier_rank, q.tier, q.id)

    by_course: dict[str, list[DiagnosticQuestion]] = defaultdict(list)
    for q in sorted(candidates, key=_priority):
        by_course[q.course_id].append(q)

    selected: list[DiagnosticQuestion] = []
    # First pass: prioritize explicit goal courses first, then fill remaining slots (up to 8)
    # with prerequisites/other mapped courses in topological mapped_ids order.
    prioritized_course_ids = list(dict.fromkeys([*explicit_ids, *mapped_ids]))
    for cid in prioritized_course_ids:
        if by_course.get(cid):
            selected.append(by_course[cid].pop(0))
        if len(selected) >= 8:
            break

    # Second pass: fill up to 7 questions strictly from remaining mapped-course candidates.
    target_fill = 7
    if len(selected) < target_fill:
        selected_ids = {item.id for item in selected}
        remaining_mapped = sorted(
            (q for qs in by_course.values() for q in qs),
            key=_priority,
        )
        for q in remaining_mapped:
            if len(selected) >= target_fill:
                break
            if q.id not in selected_ids:
                selected.append(q)
                selected_ids.add(q.id)

    return DiagnosticSession(
        diagnostic_id=f"diag_{uuid4().hex[:12]}",
        track=track,
        goal_text=goal_text,
        self_level=self_level,
        weekly_hours=weekly_hours,
        provider=provider,
        fallback_reason=fallback_reason,
        framework=framework,
        mapped_course_ids=tuple(mapped_ids),
        questions=tuple(selected[:8]),
        language=language,
        target_deadline=target_deadline,
        selection_reasons=selection_reasons,
    )


def grade_diagnostic_session(
    session: DiagnosticSession,
    answers: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Grade answers, apply pacing/deadline schedule, and build ProgramMap courses & edges."""
    lang = session.language or resolve_goal_language(session.track, session.goal_text)
    answer_by_qid = {str(a["question_id"]): a for a in answers if "question_id" in a}
    mapped_set = set(session.mapped_course_ids)
    course_correct: dict[str, int] = defaultdict(int)
    course_total: dict[str, int] = defaultdict(int)
    tested_topics_by_course: dict[str, list[str]] = defaultdict(list)
    weak_topics_by_course: dict[str, list[str]] = defaultdict(list)
    wrong_choice_topics_by_course: dict[str, list[str]] = defaultdict(list)
    total_correct = 0
    total_q = 0

    for q in session.questions:
        if q.course_id not in mapped_set:
            continue
        ans = answer_by_qid.get(q.id)
        is_right = False
        if ans and not ans.get("unsure", False):
            selected = ans.get("selected_index")
            is_right = not isinstance(selected, bool) and selected == q.correct_index
        total_q += 1
        course_total[q.course_id] += 1
        if is_right:
            course_correct[q.course_id] += 1
            if q.topic not in tested_topics_by_course[q.course_id]:
                tested_topics_by_course[q.course_id].append(q.topic)
            total_correct += 1
        elif ans is not None:
            if q.topic not in weak_topics_by_course[q.course_id]:
                weak_topics_by_course[q.course_id].append(q.topic)
            if (
                not ans.get("unsure", False)
                and ans.get("selected_index") is not None
                and not isinstance(ans.get("selected_index"), bool)
                and q.topic not in wrong_choice_topics_by_course[q.course_id]
            ):
                wrong_choice_topics_by_course[q.course_id].append(q.topic)

    score_pct = round(total_correct * 100 / total_q, 1) if total_q else 0.0

    # Build mapped prerequisite adjacency once for inference and ProgramMap construction.
    nodes_by_id = {n["id"]: n for n in session.framework["nodes"]}
    mapped_edges = [
        e
        for e in session.framework["edges"]
        if e["from"] in mapped_set and e["to"] in mapped_set
    ]
    parents_by_child: dict[str, list[str]] = defaultdict(list)
    for edge in mapped_edges:
        parents_by_child[edge["to"]].append(edge["from"])

    # Determine known courses from diagnostic answers (+ self_level calibration). One right
    # answer proves its topic, not the course: a guess would skip a whole term (#583).
    known_ids: set[str] = set()
    passed_ids: set[str] = set()  # right so far: enough to open the courses that follow
    for cid in session.mapped_course_ids:
        total_c = course_total.get(cid, 0)
        correct_c = course_correct.get(cid, 0)
        if total_c > 0 and (correct_c * 100 / total_c) >= PASS_THRESHOLD_PCT:
            passed_ids.add(cid)
            if total_c >= MIN_QUESTIONS_TO_SKIP_COURSE:
                known_ids.add(cid)

    # Advanced learners who pass a Tier 2+ course infer mapped Tier 1 prerequisites as known.
    if session.self_level == "advanced":
        for cid in list(known_ids):
            if nodes_by_id[cid]["tier"] >= 2:
                for p in parents_by_child.get(cid, ()):
                    if (
                        p in mapped_set
                        and p in nodes_by_id
                        and nodes_by_id[p]["tier"] == 1
                        and course_total.get(p, 0) == 0
                    ):
                        known_ids.add(p)
    passed_ids |= known_ids

    # Build skill bands grouped by course
    skill_bands: list[dict[str, Any]] = []
    for cid in session.mapped_course_ids:
        total_c = course_total.get(cid, 0)
        if total_c == 0:
            continue
        pct = round(course_correct[cid] * 100 / total_c, 1)
        band_level: ProficiencyLevel = (
            "advanced" if pct >= 85 else ("intermediate" if pct >= 60 else "basic")
        )
        skill_bands.append(
            {
                "area": _node_title(nodes_by_id[cid], lang),
                "level": band_level,
                "score_pct": pct,
            }
        )

    # Compute paced topic durations, weekly packing, and deadline schedule across courses.
    tg_meta_by_cid = {
        cid: _topic_graph_metadata(nodes_by_id[cid], lang)
        for cid in session.mapped_course_ids
    }
    pacing = pace_program_courses(
        [
            ProgramCoursePlanInput(
                course_id=cid,
                title=_node_title(nodes_by_id[cid], lang),
                tier=int(nodes_by_id[cid]["tier"]),
                topics=tuple(node_topics(nodes_by_id[cid], lang)),
                known=cid in known_ids,
                tested_topics=tuple(tested_topics_by_course.get(cid, ())),
                weak_topics=tuple(weak_topics_by_course.get(cid, ())),
                prereq_ids=tuple(parents_by_child.get(cid, ())),
                topic_base_minutes=tg_meta_by_cid[cid][0],
            )
            for cid in session.mapped_course_ids
        ],
        weekly_hours=session.weekly_hours,
        self_level=session.self_level,
        target_deadline=session.target_deadline,
        today=today,
        language=lang,
    )

    max_tier = max(
        (int(nodes_by_id[cid]["tier"]) for cid in session.mapped_course_ids if cid in nodes_by_id),
        default=3,
    )
    tiers = tier_labels(session.track, max_tier=max_tier)

    default_reason = (
        "Được chọn theo mục tiêu học tập của bạn."
        if lang == "vi"
        else "Selected to support your study goal."
    )
    courses: list[dict[str, Any]] = []
    for cid in session.mapped_course_ids:
        node = nodes_by_id[cid]
        is_known = cid in known_ids
        prereqs_unsatisfied = any(
            p not in passed_ids for p in parents_by_child.get(cid, ())
        )
        tested = tuple(tested_topics_by_course.get(cid, ()))
        status = (
            "verified_passed"
            if is_known
            else "locked"
            if prereqs_unsatisfied
            else ("in_progress" if tested else "available")
        )
        paced_course = pacing.courses[cid]
        courses.append(
            {
                "id": f"crs_{cid}",
                "roadmap_id": f"rm_{cid}",
                "framework_course_id": cid,
                "code": node.get("code") or COURSE_CODE_MAP.get(cid, cid.upper()),
                "title": _node_title(node, lang),
                "tier": node["tier"],
                "status": status,
                "progress_pct": (
                    100 if is_known else round(100 * len(tested) / max(1, len(node_topics(node, lang))))
                ),
                "origin": "curriculum_seed",
                "known": is_known,
                "selection_reason": (session.selection_reasons or {}).get(cid)
                or default_reason,
                "estimated_hours": paced_course.estimated_hours,
                "scheduled_start_date": paced_course.scheduled_start_date,
                "scheduled_end_date": paced_course.scheduled_end_date,
                "tested_topics": tested,
                "weak_topics": tuple(weak_topics_by_course.get(cid, ())),
                "wrong_choice_topics": tuple(wrong_choice_topics_by_course.get(cid, ())),
                "paced_topics": paced_course.topics,
                "topic_graph_edges": tuple(tg_meta_by_cid[cid][1]),
            }
        )

    edges = [
        {
            "parent_course_id": f"crs_{e['from']}",
            "child_course_id": f"crs_{e['to']}",
            "origin": "curriculum_seed",
            "reason": _edge_reason(e, lang),
        }
        for e in mapped_edges
    ]

    term_progress_pct = (
        round(sum(c["progress_pct"] for c in courses) / len(courses))
        if courses
        else 0
    )

    next_course = next(
        (c for c in courses if c["status"] in ("in_progress", "available")),
        next((c for c in courses if not c["known"]), None),
    )
    up_next = None
    if next_course is not None:
        paced_topics = next_course["paced_topics"]
        first_idx = next(
            (idx for idx, t in enumerate(paced_topics, start=1) if t.known is None),
            1 if paced_topics else None,
        )
        first_topic = (
            paced_topics[first_idx - 1]
            if first_idx is not None and paced_topics
            else None
        )
        up_next = {
            "course_id": next_course["id"],
            "roadmap_id": next_course["roadmap_id"],
            "course_title": next_course["title"],
            "node_id": f"nd_{next_course['framework_course_id']}_{first_idx or 1}",
            "week": first_topic.week if first_topic is not None else 1,
            "title": (
                first_topic.title
                if first_topic is not None
                else node_topics(nodes_by_id[next_course["framework_course_id"]], lang)[0]
            ),
            "reason": (
                "Next unlocked course matching your diagnostic result."
                if lang == "en"
                else "Môn học tiếp theo đã mở khóa phù hợp với kết quả kiểm tra đầu vào."
            ),
        }

    return {
        "diagnostic_summary": {
            "score_pct": score_pct,
            "skill_bands": skill_bands,
            "weekly_hours": pacing.weekly_hours,
            "target_deadline": pacing.target_deadline,
            "estimated_total_hours": pacing.estimated_total_hours,
            "estimated_weeks": pacing.estimated_weeks,
            "required_weekly_hours": pacing.required_weekly_hours,
            "pacing_warning": pacing.pacing_warning,
        },
        "pacing_warning": pacing.pacing_warning,
        "known_course_ids": sorted(known_ids),
        "program_map": {
            "track": session.track,
            "up_next": up_next,
            "term_progress_pct": term_progress_pct,
            "tiers": tiers,
            "courses": courses,
            "edges": edges,
        },
    }


__all__ = [
    "COURSE_CODE_MAP",
    "DOMAINS_DIR",
    "GOAL_COURSE_MAP_SCHEMA",
    "ROOT",
    "_DIAGNOSTIC_BANK",
    "_DIAGNOSTIC_BANK_EN",
    "_GOAL_MATCH_RATIO",
    "DiagnosticQuestion",
    "DiagnosticSession",
    "ProficiencyLevel",
    "TrackKind",
    "_alias_matches",
    "_bm25_tokens",
    "_build_selection_reasons",
    "_edge_reason",
    "_expand_with_prereqs",
    "_map_goal_to_courses_with_details",
    "_map_goal_to_courses_with_explicit",
    "_node_aliases_for_goal",
    "_node_title",
    "_node_topics",
    "_resolve_goal_language",
    "_strip_diacritics",
    "_topic_graph_metadata",
    "grade_diagnostic_session",
    "load_domain_framework",
    "map_goal_to_courses",
    "node_title",
    "node_topics",
    "resolve_goal_language",
    "start_diagnostic_session",
    "tier_labels",
]
