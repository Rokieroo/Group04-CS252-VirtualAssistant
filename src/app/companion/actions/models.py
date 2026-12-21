"""Data types, bounds constants, and display labels for companion action proposals.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from app.companion.mina import MinaLanguage

ActionKind = Literal[
    "update_preferences",
    "update_profile",
    "add_busy_block",
    "set_availability",
    "replan_schedule",
]

MIN_DAILY_MINUTES = 30
MAX_DAILY_MINUTES = 480
MIN_WEEKLY_HOURS = 2
MAX_WEEKLY_HOURS = 30
MAX_RANGE_DAYS = 90

PERSONALITY_LABELS: dict[MinaLanguage, dict[str, str]] = {
    "vi": {"warm": "Ấm áp", "direct": "Thẳng thắn", "playful": "Vui vẻ"},
    "en": {"warm": "Warm", "direct": "Direct", "playful": "Playful"},
}
LANGUAGE_LABELS: dict[MinaLanguage, dict[str, str]] = {
    "vi": {"vi": "Tiếng Việt", "en": "Tiếng Anh"},
    "en": {"vi": "Vietnamese", "en": "English"},
}


@dataclass(frozen=True)
class AvailabilityWindow:
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class CurrentSettings:
    language: str | None
    personality: str
    weekly_reminder: bool
    guide_enabled: bool
    weekly_hours: int | None
    max_daily_minutes: int | None
    account_level: str = "university"
    availability: tuple[AvailabilityWindow, ...] = ()


@dataclass(frozen=True)
class ActionDiff:
    label: str
    before: str
    after: str


@dataclass(frozen=True)
class CompanionAction:
    kind: ActionKind
    title: str
    changes: tuple[ActionDiff, ...]
    payload: dict[str, Any]


@dataclass(frozen=True)
class ActionParseResult:
    actions: tuple[CompanionAction, ...] = ()
    clarification: str | None = None
    settings_redirect: str | None = None
