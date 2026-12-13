"""Database transactions and ownership rules shared by the API routes.

Facade module re-exporting planning, companion-context, and companion services
from their dedicated submodules while preserving existing import and test seams.
"""

from app.companion import DAILY_CHAT_LIMIT_MINUTES
from app.planner import build_plan
from app.roadmap import task_due_at, task_release_at

from .companion_context import (
    CHECKPOINT_REQUIRED_ANSWERS,
    _course_insight_facts,
    _live_context_snapshot,
    _stage_progress_rows,
    _today_agenda,
    course_insights,
)
from .companion_service import (
    _format_change_value,
    _format_roadmap_proposal_reply,
    _has_direct_roadmap_personalize_intent,
    _localize_proposal_summary,
    _proposal_reply_language,
    _resolve_proposal_course,
    companion_daily_minutes,
    companion_reply,
    companion_status,
    crisis_chat_reply,
)
from .planning_service import (
    MAX_PLAN_HORIZON,
    REMINDER_LEAD,
    REPLAN_DAILY_MINUTES,
    ROADMAP_SESSION_MINUTES,
    _roadmap_rules,
    _to_study,
    add_reminders,
    invalidate_future,
    lock_task_for_edit,
    make_plan,
    owned_goal,
    progress_report,
    schedule_roadmap,
    serialize_schedule_changes,
    team_member,
    visible_task,
)

__all__ = [
    "CHECKPOINT_REQUIRED_ANSWERS",
    "DAILY_CHAT_LIMIT_MINUTES",
    "MAX_PLAN_HORIZON",
    "REMINDER_LEAD",
    "REPLAN_DAILY_MINUTES",
    "ROADMAP_SESSION_MINUTES",
    "_course_insight_facts",
    "_format_change_value",
    "_format_roadmap_proposal_reply",
    "_has_direct_roadmap_personalize_intent",
    "_live_context_snapshot",
    "_localize_proposal_summary",
    "_proposal_reply_language",
    "_resolve_proposal_course",
    "_roadmap_rules",
    "_stage_progress_rows",
    "_to_study",
    "_today_agenda",
    "add_reminders",
    "build_plan",
    "companion_daily_minutes",
    "companion_reply",
    "companion_status",
    "course_insights",
    "crisis_chat_reply",
    "invalidate_future",
    "lock_task_for_edit",
    "make_plan",
    "owned_goal",
    "progress_report",
    "schedule_roadmap",
    "serialize_schedule_changes",
    "task_due_at",
    "task_release_at",
    "team_member",
    "visible_task",
]
