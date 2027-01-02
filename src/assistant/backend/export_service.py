"""GDPR personal data export assembly and pre-submit answer-key redaction."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .catalog_models import ExerciseAttempt, Placement, PointerReview, RoadmapEdge
from .library_repository import library_items
from .models import (
    Availability,
    BusyBlock,
    ChatMessage,
    Course,
    CourseInfo,
    CoursePrereq,
    CourseTextbook,
    DiagnosticSessionRow,
    FormativeAssessment,
    Goal,
    Job,
    Membership,
    MinaAchievement,
    MinaStoryChoice,
    NodeStatusEvent,
    Notification,
    PreparedCourseEnrollment,
    Recommendation,
    RecommendationEvent,
    ResourceFeedback,
    ResourceSearch,
    ReviewCard,
    ReviewLog,
    Roadmap,
    RoadmapNode,
    RoadmapProposal,
    RoadmapUndo,
    ScheduleEntry,
    SearchRun,
    Source,
    Task,
    Team,
    User,
)
from .provider_quota import RESERVED_STATUS

UNSUBMITTED_ANSWER_KEYS = frozenset(
    {
        "correct_index",
        "expected_answer",
        "explanation",
        "choice_explanations",
        "answer",
        "hint_answer",
        "solution",
        "rubric_answer",
    }
)


def _strip_answer_keys(question: dict) -> dict:
    """Return an unsubmitted question dict with answer keys and spoiling quotes redacted."""
    quote = question.get("quote")
    choices = question.get("choices")
    correct_index = question.get("correct_index")
    cleaned_quote = quote
    if (
        isinstance(quote, str)
        and quote.strip()
        and isinstance(choices, list)
        and isinstance(correct_index, int)
        and not isinstance(correct_index, bool)
        and 0 <= correct_index < len(choices)
        and isinstance(choices[correct_index], str)
    ):
        needle = choices[correct_index].strip()
        if needle and needle.casefold() in quote.casefold():
            cleaned_quote = None
    elif (
        isinstance(quote, str)
        and quote.strip()
        and isinstance(question.get("expected_answer"), str)
    ):
        needle = question["expected_answer"].strip()
        if needle and needle.casefold() in quote.casefold():
            cleaned_quote = None
    stripped = {k: v for k, v in question.items() if k not in UNSUBMITTED_ANSWER_KEYS}
    if cleaned_quote is None and "quote" in stripped:
        stripped["quote"] = None
    return stripped


def _unsubmitted_formative_quote(row: FormativeAssessment) -> str | None:
    """Match live quiz API unless the verbatim quote reveals expected_answer pre-submit."""
    quote = row.quote
    expected = (row.expected_answer or "").strip()
    if quote and expected and expected.casefold() in quote.casefold():
        return None
    return quote


def _export_profile(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "account_level": user.account_level,
        "birth_year": user.birth_year,
        "companion_mode": user.companion_mode,
        "adult_verified": bool(user.adult_verified),
        "parental_consent": bool(user.parental_consent),
        "parental_consent_at": user.parental_consent_at,
        "timezone": user.timezone,
        "personality": user.personality,
        "language": user.language,
        "guide_enabled": bool(user.guide_enabled),
        "weekly_reminder": bool(user.weekly_reminder),
        "weekly_hours": user.weekly_hours,
        "max_daily_minutes": user.max_daily_minutes,
        "program_name": user.program_name,
        "program_source_file": user.program_source_file,
        "created_at": str(user.created_at),
    }


def _export_courses_and_roadmaps(db: Session, user_id: str) -> dict[str, Any]:
    courses = db.scalars(select(Course).where(Course.owner_id == user_id)).all()
    courses_data = [
        {
            "id": c.id,
            "title": c.title,
            "level": c.level,
            "created_at": str(c.created_at),
        }
        for c in courses
    ]

    roadmaps = db.scalars(select(Roadmap).where(Roadmap.user_id == user_id)).all()
    roadmap_ids = [r.id for r in roadmaps]
    nodes_by_roadmap: dict[str, list[RoadmapNode]] = defaultdict(list)
    edges_by_roadmap: dict[str, list[RoadmapEdge]] = defaultdict(list)
    if roadmap_ids:
        for node in db.scalars(
            # Archived nodes are the learner's data too (#230).
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id.in_(roadmap_ids))
            .execution_options(include_archived=True)
        ):
            nodes_by_roadmap[node.roadmap_id].append(node)
        for edge in db.scalars(
            select(RoadmapEdge).where(RoadmapEdge.roadmap_id.in_(roadmap_ids))
        ):
            edges_by_roadmap[edge.roadmap_id].append(edge)

    roadmaps_data = [
        {
            "id": r.id,
            "course_id": r.course_id,
            "title": r.title,
            "nodes": [
                {
                    "id": n.id,
                    "title": n.title,
                    "type": getattr(n, "type", ""),
                    "week": n.week,
                    "due_at": str(n.due_at) if n.due_at else None,
                    "duration_minutes": getattr(n, "duration_minutes", None),
                    "known": n.known,
                    "archived_at": str(n.archived_at) if n.archived_at else None,
                }
                for n in nodes_by_roadmap[r.id]
            ],
            "edges": [
                {"parent_id": e.parent_id, "child_id": e.child_id}
                for e in edges_by_roadmap[r.id]
            ],
        }
        for r in roadmaps
    ]

    course_ids = [c.id for c in courses]
    sources = (
        db.scalars(select(Source).where(Source.course_id.in_(course_ids))).all()
        if course_ids
        else []
    )
    sources_data = [
        {
            "id": s.id,
            "course_id": s.course_id,
            "file_name": s.file_name,
            "page": s.page,
            "kind": getattr(s, "kind", ""),
        }
        for s in sources
    ]

    roadmap_proposals_data = [
        {
            "proposal_id": row.proposal_id,
            "course_id": row.course_id,
            "roadmap_id": row.roadmap_id,
            "proposal": json.loads(row.proposal),
            "snapshot_hash": row.snapshot_hash,
            "applied_indices": json.loads(row.applied_indices),
            "created_at": str(row.created_at),
            "expires_at": str(row.expires_at),
        }
        for row in db.scalars(
            select(RoadmapProposal)
            .where(RoadmapProposal.user_id == user_id)
            .order_by(RoadmapProposal.created_at)
        )
    ]

    course_info_data = (
        [
            {
                "course_id": row.course_id,
                "syllabus_id": row.syllabus_id,
                "code": row.code,
                "title": row.title,
                "credits": row.credits,
                "language": row.language,
                "term_start": row.term_start,
                "term_end": row.term_end,
                "description": row.description,
                "source_page": row.source_page,
                "semester": row.semester,
            }
            for row in db.scalars(
                select(CourseInfo).where(CourseInfo.course_id.in_(course_ids))
            )
        ]
        if course_ids
        else []
    )

    course_textbooks_data = (
        [
            {
                "id": row.id,
                "course_id": row.course_id,
                "syllabus_id": row.syllabus_id,
                "title": row.title,
                "authors": row.authors,
                "required": bool(row.required),
                "url": row.url,
                "source_page": row.source_page,
            }
            for row in db.scalars(
                select(CourseTextbook).where(CourseTextbook.course_id.in_(course_ids))
            )
        ]
        if course_ids
        else []
    )

    course_prereqs_data = (
        [
            {
                "id": row.id,
                "parent_course_id": row.parent_course_id,
                "child_course_id": row.child_course_id,
                "reason": row.reason,
                "origin": row.origin,
                "confidence": row.confidence,
                "created_at": str(row.created_at),
            }
            for row in db.scalars(
                select(CoursePrereq)
                .where(
                    CoursePrereq.parent_course_id.in_(course_ids)
                    | CoursePrereq.child_course_id.in_(course_ids)
                )
                .order_by(CoursePrereq.created_at)
            )
        ]
        if course_ids
        else []
    )

    roadmap_undo_data = (
        [
            {
                "roadmap_id": row.roadmap_id,
                "created_at": str(row.created_at),
                "snapshot": json.loads(row.snapshot),
            }
            for row in db.scalars(
                select(RoadmapUndo).where(RoadmapUndo.roadmap_id.in_(roadmap_ids))
            )
        ]
        if roadmap_ids
        else []
    )

    return {
        "courses": courses_data,
        "course_info": course_info_data,
        "course_textbooks": course_textbooks_data,
        "course_prereqs": course_prereqs_data,
        "roadmaps": roadmaps_data,
        "roadmap_proposals": roadmap_proposals_data,
        "roadmap_undo": roadmap_undo_data,
        "sources": sources_data,
    }


def _export_schedule_and_tasks(db: Session, user_id: str) -> dict[str, Any]:
    tasks = db.scalars(
        select(Task).where((Task.owner_id == user_id) | (Task.assignee_id == user_id))
    ).all()
    tasks_data = [
        {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "due_at": str(t.due_at) if t.due_at else None,
            "duration_minutes": t.duration_minutes,
            "completed_minutes": t.completed_minutes,
            "roadmap_node_id": t.roadmap_node_id,
        }
        for t in tasks
    ]

    schedule_entries = db.scalars(
        select(ScheduleEntry).where(ScheduleEntry.user_id == user_id)
    ).all()
    schedule_data = [
        {
            "id": s.id,
            "task_id": s.task_id,
            "starts_at": str(s.starts_at),
            "ends_at": str(s.ends_at),
            "status": s.status,
        }
        for s in schedule_entries
    ]

    goals = db.scalars(select(Goal).where(Goal.owner_id == user_id)).all()
    goals_data = [
        {
            "id": g.id,
            "title": g.title,
            "description": g.description,
            "due_at": str(g.due_at) if g.due_at else None,
        }
        for g in goals
    ]

    availability_data = [
        {
            "id": row.id,
            "starts_at": str(row.starts_at),
            "ends_at": str(row.ends_at),
        }
        for row in db.scalars(
            select(Availability)
            .where(Availability.user_id == user_id)
            .order_by(Availability.starts_at)
        )
    ]

    busy_blocks_data = [
        {
            "id": row.id,
            "title": row.title,
            "starts_at": str(row.starts_at),
            "ends_at": str(row.ends_at),
        }
        for row in db.scalars(
            select(BusyBlock)
            .where(BusyBlock.user_id == user_id)
            .order_by(BusyBlock.starts_at)
        )
    ]

    teams_data = [
        {
            "id": row.id,
            "name": row.name,
            "owner_id": row.owner_id,
        }
        for row in db.scalars(select(Team).where(Team.owner_id == user_id))
    ]

    memberships_data = [
        {"team_id": row.team_id, "user_id": row.user_id}
        for row in db.scalars(select(Membership).where(Membership.user_id == user_id))
    ]

    return {
        "goals": goals_data,
        "teams": teams_data,
        "memberships": memberships_data,
        "tasks": tasks_data,
        "availability": availability_data,
        "busy_blocks": busy_blocks_data,
        "schedule_entries": schedule_data,
    }


def _export_assessments(db: Session, user_id: str) -> dict[str, Any]:
    review_cards = db.scalars(
        select(ReviewCard).where(ReviewCard.user_id == user_id)
    ).all()
    review_cards_data = [
        {
            "item_id": rc.item_id,
            "node_id": rc.node_id,
            "due_at": str(rc.due_at),
            "stability": rc.stability,
            "difficulty": rc.difficulty,
            "state": rc.state,
            "step": rc.step,
            "last_review": str(rc.last_review) if rc.last_review else None,
        }
        for rc in review_cards
    ]

    review_logs = db.scalars(
        select(ReviewLog)
        .where(ReviewLog.user_id == user_id)
        .order_by(ReviewLog.reviewed_at)
    ).all()
    review_logs_data = [
        {
            "id": rl.id,
            "item_id": rl.item_id,
            "node_id": rl.node_id,
            "rating": rl.rating,
            "reviewed_at": str(rl.reviewed_at),
            "elapsed_days": rl.elapsed_days,
            "scheduled_days": rl.scheduled_days,
        }
        for rl in review_logs
    ]

    attempts = db.scalars(
        select(ExerciseAttempt)
        .where(ExerciseAttempt.user_id == user_id)
        .order_by(ExerciseAttempt.created_at)
    ).all()
    attempts_data = [
        {
            "id": a.id,
            "exercise_id": a.exercise_id,
            "node_id": a.node_id,
            "response": a.response,
            "correct": a.correct,
            "created_at": str(a.created_at),
        }
        for a in attempts
    ]

    pointer_reviews_data = [
        {
            "id": r.id,
            "pointer_id": r.pointer_id,
            "number": r.number,
            "node_id": r.node_id,
            "rating": r.rating,
            "reviewed_at": str(r.reviewed_at),
            "due_at": str(r.due_at),
            "stability": r.stability,
            "difficulty": r.difficulty,
            "state": r.state,
            "step": r.step,
        }
        for r in db.scalars(
            select(PointerReview)
            .where(PointerReview.user_id == user_id)
            .order_by(PointerReview.reviewed_at)
        )
    ]

    placements_data = [
        {
            "id": p.id,
            "roadmap_id": p.roadmap_id,
            "answers": json.loads(p.answers),
            "skipped": json.loads(p.skipped),
            "created_at": str(p.created_at),
            "finished_at": str(p.finished_at) if p.finished_at else None,
        }
        for p in db.scalars(
            select(Placement)
            .where(Placement.user_id == user_id)
            .order_by(Placement.created_at)
        )
    ]

    node_status_events_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "from_status": row.from_status,
            "to_status": row.to_status,
            "score_pct": row.score_pct,
            "passed": row.passed,
            "reason": row.reason,
            "result": json.loads(row.result_json) if row.result_json else None,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(NodeStatusEvent)
            .where(NodeStatusEvent.user_id == user_id)
            .order_by(NodeStatusEvent.created_at)
        )
    ]
    # Answer keys only for questions a graded submit actually covered: a retake makes a
    # new set with new ids, and its keys must stay hidden until it is submitted too.
    graded_question_ids = {
        r.get("question_id")
        for ev in node_status_events_data
        if ev["reason"] == "assessment_submit" and isinstance(ev["result"], dict)
        for r in (ev["result"].get("question_results") or ())
        if isinstance(r, dict) and r.get("question_id")
    }

    formative_assessments_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "question_index": row.question_index,
            "kind": row.kind,
            "level": row.level,
            "prompt": row.prompt,
            "choices": json.loads(row.choices_json),
            "choice_explanations": (
                json.loads(row.choice_explanations_json)
                if row.id in graded_question_ids
                else []
            ),
            "correct_index": (
                row.correct_index if row.id in graded_question_ids else None
            ),
            "expected_answer": (
                row.expected_answer if row.id in graded_question_ids else None
            ),
            "origin": row.origin,
            "source_ref": row.source_ref,
            "source_id": row.source_id,
            "source_page": row.source_page,
            "quote": (
                row.quote
                if row.id in graded_question_ids
                else _unsubmitted_formative_quote(row)
            ),
            "explanation": (
                row.explanation if row.id in graded_question_ids else None
            ),
            "provider": row.provider,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(FormativeAssessment)
            .where(FormativeAssessment.user_id == user_id)
            .order_by(FormativeAssessment.created_at, FormativeAssessment.question_index)
        )
    ]

    diagnostic_sessions_data = []
    for row in db.scalars(
        select(DiagnosticSessionRow)
        .where(DiagnosticSessionRow.user_id == user_id)
        .order_by(DiagnosticSessionRow.created_at)
    ):
        session_payload = json.loads(row.session)
        if row.submitted_at is None and isinstance(session_payload, dict):
            questions = session_payload.get("questions")
            if isinstance(questions, list):
                session_payload["questions"] = [
                    _strip_answer_keys(q) if isinstance(q, dict) else q
                    for q in questions
                ]
        diagnostic_sessions_data.append(
            {
                "diagnostic_id": row.diagnostic_id,
                "track": row.track,
                "session": session_payload,
                "answers": json.loads(row.answers) if row.answers else None,
                "result": json.loads(row.result) if row.result else None,
                "created_at": str(row.created_at),
                "expires_at": str(row.expires_at),
                "submitted_at": str(row.submitted_at) if row.submitted_at else None,
            }
        )

    return {
        "review_cards": review_cards_data,
        "review_logs": review_logs_data,
        "exercise_attempts": attempts_data,
        "pointer_reviews": pointer_reviews_data,
        "placements": placements_data,
        "formative_assessments": formative_assessments_data,
        "node_status_events": node_status_events_data,
        "diagnostic_sessions": diagnostic_sessions_data,
    }


def _export_activity_and_companion(db: Session, user_id: str) -> dict[str, Any]:
    chat_messages = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == user_id)
        .order_by(ChatMessage.created_at)
    ).all()
    chat_data = [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "created_at": str(m.created_at),
            "safety_flag": bool(m.safety_flag),
        }
        for m in chat_messages
    ]

    notifications = db.scalars(
        select(Notification).where(Notification.user_id == user_id)
    ).all()
    notifications_data = [
        {
            "id": n.id,
            "message": n.message,
            "read": n.read,
            "created_at": str(n.created_at),
        }
        for n in notifications
    ]

    feedback = db.scalars(
        select(ResourceFeedback).where(ResourceFeedback.user_id == user_id)
    ).all()
    feedback_data = [
        {
            "id": f.id,
            "resource_id": f.resource_id,
            "rating": f.rating,
            "comment": f.comment,
        }
        for f in feedback
    ]

    mina_story_choices_data = [
        {
            "id": row.id,
            "route": row.route,
            "chapter_id": row.chapter_id,
            "beat_id": row.beat_id,
            "choice_id": row.choice_id,
            "points": row.points,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(MinaStoryChoice)
            .where(MinaStoryChoice.user_id == user_id)
            .order_by(MinaStoryChoice.created_at)
        )
    ]

    mina_achievements_data = [
        {
            "achievement_id": row.achievement_id,
            "unlocked_at": str(row.unlocked_at),
        }
        for row in db.scalars(
            select(MinaAchievement)
            .where(MinaAchievement.user_id == user_id)
            .order_by(MinaAchievement.unlocked_at)
        )
    ]

    prepared_course_enrollments_data = [
        {
            "prepared_course_id": row.prepared_course_id,
            "enrolled": bool(row.enrolled),
            "updated_at": str(row.updated_at),
        }
        for row in db.scalars(
            select(PreparedCourseEnrollment)
            .where(PreparedCourseEnrollment.user_id == user_id)
            .order_by(PreparedCourseEnrollment.updated_at)
        )
    ]

    rec_rows = list(
        db.scalars(
            select(Recommendation)
            .where(Recommendation.user_id == user_id)
            .order_by(Recommendation.created_at)
        )
    )
    recommendations_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "resource_ref": row.resource_ref,
            "kind": row.kind,
            "rank": row.rank,
            "score": row.score,
            "created_at": str(row.created_at),
        }
        for row in rec_rows
    ]
    rec_ids = [row.id for row in rec_rows]
    recommendation_events_data = (
        [
            {
                "id": row.id,
                "recommendation_id": row.recommendation_id,
                "event": row.event,
                "created_at": str(row.created_at),
            }
            for row in db.scalars(
                select(RecommendationEvent)
                .where(RecommendationEvent.recommendation_id.in_(rec_ids))
                .order_by(RecommendationEvent.created_at)
            )
        ]
        if rec_ids
        else []
    )

    resource_searches_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "node_title": row.node_title,
            "status": row.status,
            "cache_hit": bool(row.cache_hit),
            "queries": row.queries,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(ResourceSearch)
            .where(ResourceSearch.user_id == user_id)
            .order_by(ResourceSearch.created_at)
        )
    ]

    search_runs_data = [
        {
            "id": row.id,
            "query": row.query,
            "provider": row.provider,
            "status": row.status,
            "results_count": row.results_count,
            "latency_ms": row.latency_ms,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(SearchRun)
            .where(
                SearchRun.user_id == user_id,
                SearchRun.status != RESERVED_STATUS,
            )
            .order_by(SearchRun.created_at)
        )
    ]

    jobs_data = [
        {
            "id": row.id,
            "kind": row.kind,
            "status": row.status,
            "attempts": row.attempts,
            "error": row.error,
            "created_at": str(row.created_at),
            "updated_at": str(row.updated_at),
        }
        for row in db.scalars(
            select(Job).where(Job.user_id == user_id).order_by(Job.created_at)
        )
    ]

    return {
        "chat_messages": chat_data,
        "notifications": notifications_data,
        "recommendations": recommendations_data,
        "recommendation_events": recommendation_events_data,
        "resource_searches": resource_searches_data,
        "search_runs": search_runs_data,
        "resource_feedback": feedback_data,
        "jobs": jobs_data,
        "prepared_course_enrollments": prepared_course_enrollments_data,
        "mina_story_choices": mina_story_choices_data,
        "mina_achievements": mina_achievements_data,
    }


def build_user_export(db: Session, user: User, now: datetime) -> dict[str, Any]:
    """Assemble a complete personal data export JSON payload (Issue #164, GDPR/Child Safety)."""
    courses_and_roadmaps = _export_courses_and_roadmaps(db, user.id)
    schedule_and_tasks = _export_schedule_and_tasks(db, user.id)
    assessments = _export_assessments(db, user.id)
    activity_and_companion = _export_activity_and_companion(db, user.id)
    return {
        "exported_at": now.isoformat(),
        "user": _export_profile(user),
        "courses": courses_and_roadmaps["courses"],
        "course_info": courses_and_roadmaps["course_info"],
        "course_textbooks": courses_and_roadmaps["course_textbooks"],
        "course_prereqs": courses_and_roadmaps["course_prereqs"],
        "roadmaps": courses_and_roadmaps["roadmaps"],
        "roadmap_proposals": courses_and_roadmaps["roadmap_proposals"],
        "roadmap_undo": courses_and_roadmaps["roadmap_undo"],
        "goals": schedule_and_tasks["goals"],
        "teams": schedule_and_tasks["teams"],
        "memberships": schedule_and_tasks["memberships"],
        "tasks": schedule_and_tasks["tasks"],
        "availability": schedule_and_tasks["availability"],
        "busy_blocks": schedule_and_tasks["busy_blocks"],
        "schedule_entries": schedule_and_tasks["schedule_entries"],
        "chat_messages": activity_and_companion["chat_messages"],
        "sources": courses_and_roadmaps["sources"],
        "notifications": activity_and_companion["notifications"],
        "recommendations": activity_and_companion["recommendations"],
        "recommendation_events": activity_and_companion["recommendation_events"],
        "resource_searches": activity_and_companion["resource_searches"],
        "search_runs": activity_and_companion["search_runs"],
        "resource_feedback": activity_and_companion["resource_feedback"],
        "jobs": activity_and_companion["jobs"],
        "review_cards": assessments["review_cards"],
        "review_logs": assessments["review_logs"],
        "exercise_attempts": assessments["exercise_attempts"],
        "pointer_reviews": assessments["pointer_reviews"],
        "placements": assessments["placements"],
        "formative_assessments": assessments["formative_assessments"],
        "node_status_events": assessments["node_status_events"],
        "diagnostic_sessions": assessments["diagnostic_sessions"],
        "prepared_course_enrollments": activity_and_companion["prepared_course_enrollments"],
        "mina_story_choices": activity_and_companion["mina_story_choices"],
        "mina_achievements": activity_and_companion["mina_achievements"],
        "personal_library": library_items(db, user.id, now),
    }
