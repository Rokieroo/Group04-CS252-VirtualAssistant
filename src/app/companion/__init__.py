"""Companion: motivating, grounded chat by mode and personality (spec 6.1)."""

from app.companion.actions import (
    ActionDiff,
    ActionKind,
    ActionParseResult,
    AvailabilityWindow,
    CompanionAction,
    CurrentSettings,
    detect_action_language,
    format_action_confirmation_reply,
    parse_companion_actions,
)
from app.companion.chat import (
    ChatProvider,
    ChatProviderWithBackup,
    Companion,
    CompanionContext,
    CompanionReply,
    NextSession,
    PendingTask,
    ProviderUnavailable,
)
from app.companion.engagement import (
    DAILY_CHAT_LIMIT_MINUTES,
    compute_daily_chat_minutes,
    compute_triggers,
    compute_unlocks,
    daily_limit_reply,
)
from app.companion.insights import InsightTone, build_course_insight
from app.companion.persona import (
    MODES,
    PERSONALITIES,
    SYSTEM_PROMPT,
    companion_mode,
    girlfriend_access_state,
    girlfriend_mode_allowed,
)

__all__ = [
    "DAILY_CHAT_LIMIT_MINUTES",
    "MODES",
    "PERSONALITIES",
    "SYSTEM_PROMPT",
    "ActionDiff",
    "ActionKind",
    "ActionParseResult",
    "AvailabilityWindow",
    "ChatProvider",
    "ChatProviderWithBackup",
    "Companion",
    "CompanionAction",
    "CompanionContext",
    "CompanionReply",
    "CurrentSettings",
    "InsightTone",
    "NextSession",
    "PendingTask",
    "ProviderUnavailable",
    "build_course_insight",
    "companion_mode",
    "compute_daily_chat_minutes",
    "compute_triggers",
    "compute_unlocks",
    "daily_limit_reply",
    "detect_action_language",
    "format_action_confirmation_reply",
    "girlfriend_access_state",
    "girlfriend_mode_allowed",
    "parse_companion_actions",
]
