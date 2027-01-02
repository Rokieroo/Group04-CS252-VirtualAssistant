"""Declarative setting field specs and clause-level action handlers.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from app.companion.actions.datetime_parser import (
    add_interval,
    build_replan_window,
    extract_daily_minutes,
    extract_weekly_hours,
    format_local_date_range,
    format_local_window,
    resolve_future_interval,
    subtract_interval,
    to_utc_iso,
)
from app.companion.actions.guards import (
    AVAIL_ADD_RE,
    AVAIL_CS_EXCLUSION_RE,
    AVAIL_REMOVE_RE,
    BUSY_CS_EXCLUSION_RE,
    DAILY_LIMIT_RE,
    DISABLE_CUE_RE,
    ENABLE_CUE_RE,
    EXPLICIT_SCHEDULE_CMD_RE,
    GUIDE_RE,
    LANGUAGE_CONTENT_EXCLUSION_RE,
    LANGUAGE_RE,
    PERSONALITY_RE,
    REPLAN_CS_EXCLUSION_RE,
    REPLAN_RE,
    WEEKLY_HOURS_RE,
    WEEKLY_REMINDER_RE,
    has_busy_cue,
    has_imperative_or_schedule_intent,
)
from app.companion.actions.models import (
    LANGUAGE_LABELS,
    PERSONALITY_LABELS,
    ActionDiff,
    CompanionAction,
    CurrentSettings,
)
from app.companion.mina import MinaLanguage
from app.planner import Interval

_CONJUNCTION_SPLIT_RE = re.compile(r"\b(?:and|va|then|roi)\b|[,;]", re.IGNORECASE)


def _local_bool_toggle(
    folded_clause: str, field_match: re.Match[str], other_spans: list[tuple[int, int]]
) -> bool | None:
    """Detect enable/disable cues scoped to ``field_match`` so opposing toggles coexist."""
    start, end = field_match.span()
    span_start = 0
    span_end = len(folded_clause)

    # Trim window at the nearest unrelated field match.
    for os, oe in other_spans:
        if oe <= start:
            span_start = max(span_start, oe)
        elif os >= end:
            span_end = min(span_end, os)

    # Trim at the nearest coordinating conjunction between another field and this one.
    left = folded_clause[span_start:start]
    conj_matches = list(_CONJUNCTION_SPLIT_RE.finditer(left))
    if conj_matches:
        # Only trim left if there is an actual cue word after the conjunction or another match before it.
        after_last_conj = left[conj_matches[-1].end() :]
        if ENABLE_CUE_RE.search(after_last_conj) or DISABLE_CUE_RE.search(after_last_conj):
            span_start = span_start + conj_matches[-1].end()

    right = folded_clause[end:span_end]
    first_right_conj = _CONJUNCTION_SPLIT_RE.search(right)
    if first_right_conj:
        span_end = end + first_right_conj.start()

    local_span = folded_clause[span_start:span_end]
    has_enable = bool(ENABLE_CUE_RE.search(local_span))
    has_disable = bool(DISABLE_CUE_RE.search(local_span))
    if has_enable and not has_disable:
        return True
    if has_disable and not has_enable:
        return False
    return None


def _extract_language(folded_clause: str, lang: MinaLanguage) -> tuple[str | None, str | None]:
    has_en = bool(re.search(r"\b(?:tieng anh|anh ngu|english)\b", folded_clause))
    has_vi = bool(re.search(r"\b(?:tieng viet|viet ngu|vietnamese)\b", folded_clause))
    if has_en and not has_vi:
        return "en", None
    if has_vi and not has_en:
        return "vi", None
    if has_en and has_vi:
        to_en = re.search(r"\b(?:sang|qua|thanh|to)\s+(?:tieng anh|english)\b", folded_clause)
        to_vi = re.search(r"\b(?:sang|qua|thanh|to)\s+(?:tieng viet|vietnamese)\b", folded_clause)
        if to_en and not to_vi:
            return "en", None
        if to_vi and not to_en:
            return "vi", None
    if re.search(
        r"\b(?:tieng nhat|tieng han|tieng phap|tieng trung|tieng duc|tieng tay ban nha|"
        r"japanese|korean|french|chinese|german|spanish)\b",
        folded_clause,
    ):
        return None, (
            "Hiện tại Pathly chỉ hỗ trợ Tiếng Việt và Tiếng Anh. Bạn muốn chọn ngôn ngữ nào?"
            if lang == "vi"
            else "Pathly currently supports English and Vietnamese only. Which one would you like?"
        )
    return None, (
        "Bạn muốn chuyển ngôn ngữ sang Tiếng Việt hay Tiếng Anh?"
        if lang == "vi"
        else "Would you like to switch the language to English or Vietnamese?"
    )


def _extract_personality(folded_clause: str, lang: MinaLanguage) -> tuple[str | None, str | None]:
    matches: list[str] = []
    if re.search(r"\b(?:warm|am ap|diu dang|than thien|nhe nhang|gentle)\b", folded_clause):
        matches.append("warm")
    if re.search(r"\b(?:direct|thang than|truc tiep|ngan gon|thuc te|concise|practical)\b", folded_clause):
        matches.append("direct")
    if re.search(r"\b(?:playful|vui ve|hai huoc|nhi nhanh|vui tinh|lighthearted)\b", folded_clause):
        matches.append("playful")
    if len(matches) == 1:
        return matches[0], None
    return None, (
        "Bạn muốn chọn phong cách nào cho Mina: Ấm áp (warm), Thẳng thắn (direct), hay Vui vẻ (playful)?"
        if lang == "vi"
        else "Which personality would you like for Mina: warm, direct, or playful?"
    )


def _extract_busy_title(folded_clause: str, lang: MinaLanguage) -> str:
    label_map: tuple[tuple[str, str, str], ...] = (
        (r"\b(?:hop nhom|hop|meeting)\b", "Họp", "Meeting"),
        (r"\b(?:lop hoc|di hoc|hoc them|class|lecture)\b", "Lớp học", "Class"),
        (r"\b(?:thi|kiem tra|exam)\b", "Thi / Kiểm tra", "Exam"),
        (r"\b(?:di lam|ca lam|work|shift)\b", "Làm việc", "Work"),
        (r"\b(?:kham|bac si|appointment|doctor)\b", "Lịch hẹn", "Appointment"),
    )
    for pattern, vi_title, en_title in label_map:
        if re.search(pattern, folded_clause):
            return vi_title if lang == "vi" else en_title
    return "Bận" if lang == "vi" else "Busy"


def _fmt_toggle(val: bool, lang: MinaLanguage) -> str:
    on_txt, off_txt = ("Bật", "Tắt") if lang == "vi" else ("On", "Off")
    return on_txt if val else off_txt


def _fmt_daily(val: int | None, lang: MinaLanguage) -> str:
    if lang == "vi":
        return f"{val} phút" if val is not None else "Chưa đặt"
    return f"{val} min" if val is not None else "Not set"


def _fmt_weekly(val: int | None, lang: MinaLanguage) -> str:
    if lang == "vi":
        return f"{val} giờ/tuần" if val is not None else "Chưa đặt"
    return f"{val} h/week" if val is not None else "Not set"


def _fmt_language(cur: CurrentSettings, lang: MinaLanguage) -> str:
    default_lang = "vi" if cur.account_level == "k12" else "en"
    if cur.language in ("vi", "en"):
        return LANGUAGE_LABELS[lang][cur.language]
    return (
        f"Mặc định ({LANGUAGE_LABELS[lang][default_lang]})"
        if lang == "vi"
        else f"Default ({LANGUAGE_LABELS[lang][default_lang]})"
    )


@dataclass(frozen=True)
class SettingFieldSpec:
    target: Literal["preferences", "profile"]
    key: str
    trigger_re: re.Pattern[str]
    exclusion_re: re.Pattern[str] | None
    label_vi: str
    label_en: str
    extract: Callable[[str, str, re.Match[str], list[tuple[int, int]], MinaLanguage], tuple[Any, str | None]]
    format_before: Callable[[CurrentSettings, MinaLanguage], str]
    format_after: Callable[[Any, MinaLanguage], str]


def _bool_extractor(prompt_vi: str, prompt_en: str):
    def _run(
        _raw: str,
        folded: str,
        match: re.Match[str],
        other_spans: list[tuple[int, int]],
        lang: MinaLanguage,
    ) -> tuple[bool | None, str | None]:
        toggle = _local_bool_toggle(folded, match, other_spans)
        if toggle is None:
            return None, prompt_vi if lang == "vi" else prompt_en
        return toggle, None

    return _run


SETTING_FIELD_SPECS: tuple[SettingFieldSpec, ...] = (
    SettingFieldSpec(
        target="preferences",
        key="max_daily_minutes",
        trigger_re=DAILY_LIMIT_RE,
        exclusion_re=None,
        label_vi="Giới hạn học mỗi ngày",
        label_en="Daily study limit",
        extract=lambda raw, _f, _m, _o, lang: extract_daily_minutes(raw, lang),
        format_before=lambda cur, lang: _fmt_daily(cur.max_daily_minutes, lang),
        format_after=lambda val, lang: _fmt_daily(val, lang),
    ),
    SettingFieldSpec(
        target="preferences",
        key="weekly_hours",
        trigger_re=WEEKLY_HOURS_RE,
        exclusion_re=None,
        label_vi="Mục tiêu giờ học mỗi tuần",
        label_en="Weekly study hours",
        extract=lambda raw, _f, _m, _o, lang: extract_weekly_hours(raw, lang),
        format_before=lambda cur, lang: _fmt_weekly(cur.weekly_hours, lang),
        format_after=lambda val, lang: _fmt_weekly(val, lang),
    ),
    SettingFieldSpec(
        target="preferences",
        key="weekly_reminder",
        trigger_re=WEEKLY_REMINDER_RE,
        exclusion_re=None,
        label_vi="Nhắc nhở hằng tuần",
        label_en="Weekly reminder",
        extract=_bool_extractor(
            "Bạn muốn bật hay tắt nhắc nhở hằng tuần?",
            "Would you like to turn weekly reminders on or off?",
        ),
        format_before=lambda cur, lang: _fmt_toggle(cur.weekly_reminder, lang),
        format_after=lambda val, lang: _fmt_toggle(bool(val), lang),
    ),
    SettingFieldSpec(
        target="preferences",
        key="guide_enabled",
        trigger_re=GUIDE_RE,
        exclusion_re=None,
        label_vi="Hướng dẫn bắt đầu",
        label_en="Getting started guide",
        extract=_bool_extractor(
            "Bạn muốn bật hay tắt hướng dẫn bắt đầu?",
            "Would you like to turn the getting started guide on or off?",
        ),
        format_before=lambda cur, lang: _fmt_toggle(cur.guide_enabled, lang),
        format_after=lambda val, lang: _fmt_toggle(bool(val), lang),
    ),
    SettingFieldSpec(
        target="profile",
        key="language",
        trigger_re=LANGUAGE_RE,
        exclusion_re=LANGUAGE_CONTENT_EXCLUSION_RE,
        label_vi="Ngôn ngữ",
        label_en="Language",
        extract=lambda _r, folded, _m, _o, lang: _extract_language(folded, lang),
        format_before=_fmt_language,
        format_after=lambda val, lang: LANGUAGE_LABELS[lang][val],
    ),
    SettingFieldSpec(
        target="profile",
        key="personality",
        trigger_re=PERSONALITY_RE,
        exclusion_re=None,
        label_vi="Tính cách của Mina",
        label_en="Mina's personality",
        extract=lambda _r, folded, _m, _o, lang: _extract_personality(folded, lang),
        format_before=lambda cur, lang: PERSONALITY_LABELS[lang].get(cur.personality, cur.personality),
        format_after=lambda val, lang: PERSONALITY_LABELS[lang][val],
    ),
)


def apply_setting_specs(
    clause: str,
    folded: str,
    current_settings: CurrentSettings,
    lang: MinaLanguage,
    pref_payload: dict[str, Any],
    pref_diffs: list[ActionDiff],
    profile_payload: dict[str, Any],
    profile_diffs: list[ActionDiff],
    clarifications: list[str],
) -> None:
    if not has_imperative_or_schedule_intent(folded):
        return
    matched_specs: list[tuple[SettingFieldSpec, re.Match[str]]] = []
    for spec in SETTING_FIELD_SPECS:
        if spec.exclusion_re is not None and spec.exclusion_re.search(folded):
            continue
        match = spec.trigger_re.search(folded)
        if match is not None:
            matched_specs.append((spec, match))

    for spec, match in matched_specs:
        other_spans = [m.span() for other, m in matched_specs if other is not spec]
        val, err = spec.extract(clause, folded, match, other_spans, lang)
        if err is not None:
            clarifications.append(err)
            continue
        if val is None:
            continue
        diff = ActionDiff(
            label=spec.label_vi if lang == "vi" else spec.label_en,
            before=spec.format_before(current_settings, lang),
            after=spec.format_after(val, lang),
        )
        if spec.target == "preferences":
            pref_payload[spec.key] = val
            pref_diffs.append(diff)
        else:
            profile_payload[spec.key] = val
            profile_diffs.append(diff)


def apply_availability_clause(
    clause: str,
    folded: str,
    local_dt,
    zone,
    lang: MinaLanguage,
    working_availability: list[Interval],
    availability_diffs: list[ActionDiff],
    clarifications: list[str],
) -> tuple[list[Interval], bool, bool]:
    """Handle one add/remove availability clause against mutable ``working_availability``.

    Returns ``(updated_windows, changed_any, is_remove)``.
    """
    is_avail_remove = bool(AVAIL_REMOVE_RE.search(folded))
    is_avail_add = not is_avail_remove and bool(AVAIL_ADD_RE.search(folded))
    if not (is_avail_add or is_avail_remove) or AVAIL_CS_EXCLUSION_RE.search(folded):
        return working_availability, False, False
    if not has_imperative_or_schedule_intent(folded, allow_declarative_schedule=is_avail_add):
        return working_availability, False, False

    is_explicit_cmd = is_avail_remove or bool(EXPLICIT_SCHEDULE_CMD_RE.search(folded))
    interval, err = resolve_future_interval(
        clause,
        folded,
        local_dt,
        zone,
        lang,
        is_explicit_cmd=is_explicit_cmd,
        missing_date_msg=(
            "Bạn muốn cập nhật giờ rảnh vào ngày nào (ví dụ: ngày mai, thứ 7)?"
            if lang == "vi"
            else "Which day would you like to update your availability for?"
        ),
        max_days_msg=(
            "Khung giờ không được vượt quá 90 ngày."
            if lang == "vi"
            else "A time range cannot exceed 90 days."
        ),
    )
    if err is not None:
        clarifications.append(err)
        return working_availability, False, False
    if interval is None:
        return working_availability, False, False

    start_dt, end_dt = interval
    window_label = format_local_window(start_dt, end_dt, zone, lang)
    if is_avail_remove:
        updated, changed = subtract_interval(working_availability, start_dt, end_dt)
        if not changed:
            clarifications.append(
                f"Mình không tìm thấy khung giờ rảnh nào trùng với {window_label} để xóa."
                if lang == "vi"
                else f"I couldn't find an existing availability window overlapping {window_label}."
            )
            return working_availability, False, False
        availability_diffs.append(
            ActionDiff(
                label="Giờ rảnh" if lang == "vi" else "Availability",
                before="",
                after=f"− {window_label}",
            )
        )
        return updated, True, True

    updated = add_interval(working_availability, start_dt, end_dt)
    availability_diffs.append(
        ActionDiff(
            label="Giờ rảnh" if lang == "vi" else "Availability",
            before="",
            after=f"+ {window_label}",
        )
    )
    return updated, True, False


def build_merged_availability_action(
    initial_count: int,
    working_availability: list[Interval],
    availability_diffs: list[ActionDiff],
    *,
    any_remove: bool,
    lang: MinaLanguage,
) -> CompanionAction:
    before = (
        (f"{initial_count} khung giờ" if initial_count else "Chưa có")
        if lang == "vi"
        else (f"{initial_count} window(s)" if initial_count else "None")
    )
    final_count = len(working_availability)
    summary_parts = [d.after for d in availability_diffs]
    after_suffix = (
        (f" (còn {final_count} khung giờ)" if any_remove else f" (tổng {final_count} khung giờ)")
        if lang == "vi"
        else (f" ({final_count} remaining)" if any_remove else f" ({final_count} total)")
    )
    if any_remove and len(availability_diffs) == 1 and not summary_parts[0].startswith("+"):
        title = "Xóa khung giờ rảnh" if lang == "vi" else "Remove availability window"
    elif len(availability_diffs) == 1:
        title = "Thêm khung giờ rảnh" if lang == "vi" else "Add availability window"
    else:
        title = "Cập nhật giờ rảnh" if lang == "vi" else "Update availability"

    return CompanionAction(
        kind="set_availability",
        title=title,
        changes=(
            ActionDiff(
                label="Giờ rảnh" if lang == "vi" else "Availability",
                before=before,
                after=", ".join(summary_parts) + after_suffix,
            ),
        ),
        payload={
            "windows": [
                {"starts_at": to_utc_iso(s), "ends_at": to_utc_iso(e)}
                for s, e in working_availability
            ],
            "keep_sessions": not any_remove,
        },
    )


def apply_busy_clause(
    clause: str,
    folded: str,
    local_dt,
    zone,
    lang: MinaLanguage,
    other_actions: list[CompanionAction],
    clarifications: list[str],
) -> None:
    if not has_busy_cue(clause, folded) or BUSY_CS_EXCLUSION_RE.search(folded):
        return
    if not has_imperative_or_schedule_intent(folded, allow_declarative_schedule=True):
        return

    is_explicit_cmd = bool(EXPLICIT_SCHEDULE_CMD_RE.search(folded))
    interval, err = resolve_future_interval(
        clause,
        folded,
        local_dt,
        zone,
        lang,
        is_explicit_cmd=is_explicit_cmd,
        missing_date_msg=(
            "Bạn bận vào ngày nào (ví dụ: hôm nay, ngày mai, tối thứ 3)?"
            if lang == "vi"
            else "Which day are you busy (for example, today, tomorrow, or Tuesday)?"
        ),
        max_days_msg=(
            "Khung giờ bận không được vượt quá 90 ngày."
            if lang == "vi"
            else "A busy block cannot exceed 90 days."
        ),
    )
    if err is not None:
        clarifications.append(err)
        return
    if interval is None:
        return

    start_dt, end_dt = interval
    block_title = _extract_busy_title(folded, lang)
    window_label = format_local_window(start_dt, end_dt, zone, lang)
    other_actions.append(
        CompanionAction(
            kind="add_busy_block",
            title="Thêm khung giờ bận" if lang == "vi" else "Add busy block",
            changes=(
                ActionDiff(
                    label="Lịch bận" if lang == "vi" else "Busy block",
                    before="Chưa chặn" if lang == "vi" else "Not blocked",
                    after=f"{block_title} · {window_label}",
                ),
            ),
            payload={
                "title": block_title,
                "starts_at": to_utc_iso(start_dt),
                "ends_at": to_utc_iso(end_dt),
            },
        )
    )


def collect_replan_window(folded: str, local_dt, zone) -> Interval | None:
    if not REPLAN_RE.search(folded) or REPLAN_CS_EXCLUSION_RE.search(folded):
        return None
    if not has_imperative_or_schedule_intent(folded):
        return None
    return build_replan_window(folded, local_dt, zone)


def build_replan_action(
    window: Interval,
    current_settings: CurrentSettings,
    pref_payload: dict[str, Any],
    zone,
    lang: MinaLanguage,
) -> CompanionAction:
    start_dt, end_dt = window
    prev_daily = current_settings.max_daily_minutes or 120
    daily_limit = pref_payload.get("max_daily_minutes", prev_daily)
    weekly_hours = pref_payload.get("weekly_hours", current_settings.weekly_hours)
    weekly_limit = weekly_hours * 60 if weekly_hours is not None else 10080

    changes: list[ActionDiff] = [
        ActionDiff(
            label="Khoảng thời gian" if lang == "vi" else "Planning window",
            before="Lịch hiện tại" if lang == "vi" else "Current schedule",
            after=format_local_date_range(start_dt, end_dt, zone, lang),
        ),
    ]
    before_daily = f"{prev_daily} phút" if lang == "vi" else f"{prev_daily} min"
    after_daily = f"{daily_limit} phút" if lang == "vi" else f"{daily_limit} min"
    if before_daily != after_daily:
        changes.append(
            ActionDiff(
                label="Giới hạn mỗi ngày" if lang == "vi" else "Daily limit",
                before=before_daily,
                after=after_daily,
            )
        )

    return CompanionAction(
        kind="replan_schedule",
        title="Xếp lại lịch học" if lang == "vi" else "Replan study schedule",
        changes=tuple(changes),
        payload={
            "starts_at": to_utc_iso(start_dt),
            "ends_at": to_utc_iso(end_dt),
            "max_session_minutes": 60,
            "min_session_minutes": 15,
            "daily_limit_minutes": daily_limit,
            "weekly_limit_minutes": weekly_limit,
            "commit": True,
        },
    )
