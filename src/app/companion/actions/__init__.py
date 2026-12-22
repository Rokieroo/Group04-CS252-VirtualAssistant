"""Deterministic bilingual parser for Mina companion setting & schedule proposals.

Pure domain logic (ADR 003): no FastAPI, Starlette, or database imports.
Mina never writes directly during chat; this package parses clear imperative requests
in Vietnamese (accent-insensitive) or English into validated action proposals for
the learner to review and confirm via existing endpoints.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.companion.actions.datetime_parser import resolve_timezone
from app.companion.actions.guards import (
    FORBIDDEN_SETTING_RE,
    QUOTED_SPAN_RE,
    detect_action_language,
    has_imperative_or_schedule_intent,
    is_blocked_clause,
    settings_redirect_message,
    split_clauses,
)
from app.companion.actions.handlers import (
    apply_availability_clause,
    apply_busy_clause,
    apply_setting_specs,
    build_merged_availability_action,
    build_replan_action,
    collect_replan_window,
)
from app.companion.actions.models import (
    MAX_DAILY_MINUTES,
    MAX_RANGE_DAYS,
    MAX_WEEKLY_HOURS,
    MIN_DAILY_MINUTES,
    MIN_WEEKLY_HOURS,
    ActionDiff,
    ActionKind,
    ActionParseResult,
    AvailabilityWindow,
    CompanionAction,
    CurrentSettings,
)
from app.companion.actions.time_slots import MAX_SLOTS, expand_time_slots
from app.companion.mina import MinaLanguage, fold_text
from app.planner import Interval, merge

MAX_AVAILABILITY_WINDOWS = 200  # also the API's limit for one availability update

__all__ = [
    "MAX_AVAILABILITY_WINDOWS",
    "MAX_DAILY_MINUTES",
    "MAX_RANGE_DAYS",
    "MAX_WEEKLY_HOURS",
    "MIN_DAILY_MINUTES",
    "MIN_WEEKLY_HOURS",
    "ActionDiff",
    "ActionKind",
    "ActionParseResult",
    "AvailabilityWindow",
    "CompanionAction",
    "CurrentSettings",
    "detect_action_language",
    "format_action_confirmation_reply",
    "parse_companion_actions",
]


def parse_companion_actions(
    message: str,
    current_settings: CurrentSettings,
    local_now: datetime,
    timezone: str,
) -> ActionParseResult:
    """Deterministically parse a learner's message into validated companion action proposals.

    Preserves ``clarification`` and ``settings_redirect`` alongside ``actions`` when a
    multi-sentence message mixes a valid proposal with a forbidden setting or ambiguous clause.
    """
    zone = resolve_timezone(timezone)
    local_dt = (
        local_now.replace(tzinfo=zone)
        if local_now.tzinfo is None
        else local_now.astimezone(zone)
    )
    lang = detect_action_language(message, current_settings)

    cleaned = QUOTED_SPAN_RE.sub(" ", message or "").strip()
    if not cleaned:
        return ActionParseResult()

    pref_payload: dict[str, Any] = {}
    pref_diffs: list[ActionDiff] = []
    profile_payload: dict[str, Any] = {}
    profile_diffs: list[ActionDiff] = []
    other_actions: list[CompanionAction] = []
    replan_windows: list[Interval] = []
    clarifications: list[str] = []
    saw_forbidden = False

    initial_availability = merge([(w.starts_at, w.ends_at) for w in current_settings.availability])
    working_availability: list[Interval] = list(initial_availability)
    availability_diffs: list[ActionDiff] = []
    availability_any_remove = False
    too_many_slots = False

    for clause in split_clauses(cleaned):
        folded = fold_text(clause)
        if is_blocked_clause(clause, folded):
            continue

        if FORBIDDEN_SETTING_RE.search(folded):
            if has_imperative_or_schedule_intent(folded):
                saw_forbidden = True
            continue

        apply_setting_specs(
            clause,
            folded,
            current_settings,
            lang,
            pref_payload,
            pref_diffs,
            profile_payload,
            profile_diffs,
            clarifications,
        )

        slots = expand_time_slots(clause, lang, local_dt)
        too_many_slots = too_many_slots or len(slots) > MAX_SLOTS
        for slot in slots:
            slot_folded = fold_text(slot)
            working_availability, avail_changed, was_remove = apply_availability_clause(
                slot,
                slot_folded,
                local_dt,
                zone,
                lang,
                working_availability,
                availability_diffs,
                clarifications,
            )
            if avail_changed and was_remove:
                availability_any_remove = True

            apply_busy_clause(
                slot, slot_folded, local_dt, zone, lang, other_actions, clarifications
            )

        # Never skip replan_schedule when busy/availability also matched this clause.
        replan_win = collect_replan_window(folded, local_dt, zone)
        if replan_win is not None:
            replan_windows.append(replan_win)

    if too_many_slots or len(other_actions) + len(availability_diffs) > MAX_SLOTS:
        # The whole message counts, and none of its slots are kept: a partial list looks complete.
        clarifications.append(
            f"Mình chỉ nhận tối đa {MAX_SLOTS} khung giờ một lần. Bạn chia nhỏ yêu cầu giúp mình nhé."
            if lang == "vi"
            else f"I can take up to {MAX_SLOTS} time slots at once. Please split your request."
        )
        other_actions.clear()
        availability_diffs.clear()

    actions: list[CompanionAction] = []
    if pref_payload:
        actions.append(
            CompanionAction(
                kind="update_preferences",
                title="Cập nhật tùy chọn học tập" if lang == "vi" else "Update learning preferences",
                changes=tuple(pref_diffs),
                payload=pref_payload,
            )
        )
    if profile_payload:
        actions.append(
            CompanionAction(
                kind="update_profile",
                title="Cập nhật hồ sơ" if lang == "vi" else "Update profile",
                changes=tuple(profile_diffs),
                payload=profile_payload,
            )
        )
    if availability_diffs:
        if len(working_availability) > MAX_AVAILABILITY_WINDOWS:
            clarifications.append(
                f"Thay đổi này sẽ để lại {len(working_availability)} khung giờ rảnh, vượt giới hạn "
                f"{MAX_AVAILABILITY_WINDOWS}. Bạn hãy gộp hoặc xóa bớt khung giờ trước nhé."
                if lang == "vi"
                else f"This change would leave {len(working_availability)} availability windows, over "
                f"the limit of {MAX_AVAILABILITY_WINDOWS}. Please merge or remove some first."
            )
        else:
            actions.append(
                build_merged_availability_action(
                    len(initial_availability),
                    working_availability,
                    availability_diffs,
                    any_remove=availability_any_remove,
                    lang=lang,
                )
            )
    actions.extend(other_actions)
    for win in replan_windows:
        actions.append(build_replan_action(win, current_settings, pref_payload, zone, lang))

    clarification_text = " ".join(dict.fromkeys(c for c in clarifications if c)).strip() or None
    redirect_text = settings_redirect_message(lang) if saw_forbidden else None
    return ActionParseResult(
        actions=tuple(actions),
        clarification=clarification_text,
        settings_redirect=redirect_text,
    )


def format_action_confirmation_reply(
    actions: tuple[CompanionAction, ...], lang: MinaLanguage
) -> str:
    """Format Mina's reply when actions are proposed: prepared, needs confirmation, never done."""
    titles = ", ".join(dict.fromkeys(action.title for action in actions))
    if lang == "vi":
        return (
            f"Mình đã chuẩn bị đề xuất thay đổi ({titles}) ở thẻ bên dưới. "
            "Thay đổi chưa được lưu — bạn hãy kiểm tra và nhấn Áp dụng để xác nhận, "
            "hoặc nhấn Hủy nếu không muốn thực hiện nhé."
        )
    return (
        f"I've prepared the proposed change ({titles}) in the card below. "
        "Nothing has been saved yet — please review it and click Apply to confirm, "
        "or Cancel to dismiss."
    )
