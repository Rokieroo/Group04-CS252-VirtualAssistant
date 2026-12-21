"""Bilingual date, time-range, duration, and interval helpers for companion actions.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
Reuses ``app.planner.merge`` and ``app.planner.subtract`` so availability counts
match ``PUT /schedule/availability``.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.companion.actions.guards import fold_keep_punct
from app.companion.actions.models import (
    MAX_DAILY_MINUTES,
    MAX_RANGE_DAYS,
    MAX_WEEKLY_HOURS,
    MIN_DAILY_MINUTES,
    MIN_WEEKLY_HOURS,
)
from app.companion.mina import MinaLanguage
from app.planner import Interval, merge, subtract

_VI_WEEKDAYS: tuple[tuple[str, int], ...] = (
    (r"\b(?:chu nhat|cn)\b", 6),
    (r"\b(?:thu\s*(?:2|hai)|t2)\b", 0),
    (r"\b(?:thu\s*(?:3|ba)|t3)\b", 1),
    (r"\b(?:thu\s*(?:4|tu|bon)|t4)\b", 2),
    (r"\b(?:thu\s*(?:5|nam)|t5)\b", 3),
    (r"\b(?:thu\s*(?:6|sau)|t6)\b", 4),
    (r"\b(?:thu\s*(?:7|bay)|t7)\b", 5),
)

_EN_WEEKDAYS: tuple[tuple[str, int], ...] = (
    (r"\b(?:monday|mon)\b", 0),
    (r"\b(?:tuesday|tues|tue)\b", 1),
    (r"\b(?:wednesday|wed)\b", 2),
    (r"\b(?:thursday|thurs|thur|thu)\b", 3),
    (r"\b(?:friday|fri)\b", 4),
    (r"\b(?:saturday|sat)\b", 5),
    (r"\b(?:sunday|sun)\b", 6),
)

_EN_MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_EN_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_VI_DAY_NAMES = ("Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật")
_EN_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

_WORD_HOURS: dict[str, int] = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "mot": 1,
    "hai": 2,
    "ba": 3,
    "bon": 4,
    "tu": 4,
    "nam": 5,
    "sau": 6,
    "bay": 7,
    "tam": 8,
}
_HOUR_QTY_PATTERN = (
    r"(?:-?\d+|mot|hai|ba|bon|tu|nam|sau|bay|tam|an?|one|two|three|four|five|six|seven|eight)"
)

_RANGE_END_TOMORROW_RE = re.compile(
    r"\b(?:den|toi|to|until)\s+\d{1,2}[^,;]{0,12}?\b(?:(?:sang\s+|ngay\s+)?mai|hom sau|tomorrow)\b"
)

_TIME_ATOM_START = (
    r"(?P<s_h>\d{1,2})"
    r"(?:"
    r":(?P<s_m_colon>\d{2})"
    r"|\s*(?P<s_h_unit>h|g|gio)\s*(?:(?P<s_m_h>\d{1,2})\s*(?:p|phut)?|(?P<s_ruoi>ruoi))?"
    r")?"
    r"(?:\s*(?P<s_meridiem>am|pm|sang|trua|chieu|dem|toi(?!\s*\d)))?"
)
_TIME_ATOM_END = (
    r"(?P<e_h>\d{1,2})"
    r"(?:"
    r":(?P<e_m_colon>\d{2})"
    r"|\s*(?P<e_h_unit>h|g|gio)\s*(?:(?P<e_m_h>\d{1,2})\s*(?:p|phut)?|(?P<e_ruoi>ruoi))?"
    r")?"
    r"(?:\s*(?P<e_meridiem>am|pm|sang|trua|chieu|dem|toi))?"
)

_TIME_RANGE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:tu|from|between)\s+"
        + _TIME_ATOM_START
        + r"\s*(?:den|toi|to|and|-)\s*"
        + _TIME_ATOM_END
        + r"(?!\w)"
    ),
    re.compile(
        r"(?<!\d)"
        + _TIME_ATOM_START
        + r"\s*(?:-|den|toi|\bto\b)\s*"
        + _TIME_ATOM_END
        + r"(?!\w)"
    ),
)

_PERIOD_HINT = Literal["morning", "noon", "afternoon", "evening", "night"]


def resolve_timezone(timezone: str) -> ZoneInfo:
    """Resolve an IANA timezone name, falling back to UTC on unknown values."""
    if timezone:
        try:
            return ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo("UTC")


def to_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(second=0, microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_utc_minute(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(second=0, microsecond=0)


def format_local_window(start: datetime, end: datetime, zone: ZoneInfo, lang: MinaLanguage) -> str:
    s_loc = start.astimezone(zone)
    e_loc = end.astimezone(zone)
    day_name = _VI_DAY_NAMES[s_loc.weekday()] if lang == "vi" else _EN_DAY_NAMES[s_loc.weekday()]
    if s_loc.date() == e_loc.date():
        return f"{day_name} {s_loc:%d/%m}, {s_loc:%H:%M}–{e_loc:%H:%M}"
    e_day = _VI_DAY_NAMES[e_loc.weekday()] if lang == "vi" else _EN_DAY_NAMES[e_loc.weekday()]
    return f"{day_name} {s_loc:%d/%m %H:%M}–{e_day} {e_loc:%d/%m %H:%M}"


def format_local_date_range(start: datetime, end: datetime, zone: ZoneInfo, lang: MinaLanguage) -> str:
    s_loc = start.astimezone(zone)
    e_loc = end.astimezone(zone)
    if lang == "vi":
        return f"{s_loc:%d/%m %H:%M} đến {e_loc:%d/%m %H:%M}"
    return f"{s_loc:%d/%m %H:%M} to {e_loc:%d/%m %H:%M}"


def _parse_signed_hour_qty(text: str, match: re.Match[str], group_idx: int = 1) -> int | None:
    token = match.group(group_idx)
    if token in _WORD_HOURS:
        return _WORD_HOURS[token]
    if token.startswith("-"):
        # Hyphen between two numbers (e.g. "1-2 hours" or "1 - 2 hours") is a range separator, not negative.
        prefix = text[: match.start(group_idx)].rstrip()
        if prefix and prefix[-1].isdigit():
            token = token[1:]
    try:
        return int(token)
    except ValueError:
        return None


def _parse_signed_float(text: str, match: re.Match[str], group_idx: int = 1) -> float:
    raw = match.group(group_idx)
    if raw.startswith("-"):
        prefix = text[: match.start(group_idx)].rstrip()
        if prefix and prefix[-1].isdigit():
            raw = raw[1:]
    return float(raw.replace(",", "."))


def _daily_range_msg(lang: MinaLanguage) -> str:
    if lang == "vi":
        return (
            f"Giới hạn học mỗi ngày phải nằm trong khoảng từ {MIN_DAILY_MINUTES} đến "
            f"{MAX_DAILY_MINUTES} phút (tối đa 8 giờ). Bạn muốn chọn mức nào?"
        )
    return (
        f"The daily study limit must be between {MIN_DAILY_MINUTES} and "
        f"{MAX_DAILY_MINUTES} minutes (up to 8 hours). What value would you like?"
    )


def _weekly_range_msg(lang: MinaLanguage) -> str:
    if lang == "vi":
        return (
            f"Số giờ học mỗi tuần phải là số nguyên từ {MIN_WEEKLY_HOURS} đến "
            f"{MAX_WEEKLY_HOURS} giờ. Bạn muốn chọn bao nhiêu giờ?"
        )
    return (
        f"Weekly study hours must be a whole number between {MIN_WEEKLY_HOURS} and "
        f"{MAX_WEEKLY_HOURS}. How many hours per week would you like?"
    )


def extract_daily_minutes(raw_clause: str, lang: MinaLanguage) -> tuple[int | None, str | None]:
    """Return ``(minutes, error_or_clarification)``."""
    text = fold_keep_punct(raw_clause)

    # 1. Half-hour phrases
    for pattern in (
        rf"(?<!\w)({_HOUR_QTY_PATTERN})\s*(?:h|g|gio|tieng)\s*ruoi\b",
        rf"\b({_HOUR_QTY_PATTERN})\s*(?:hours?|hrs?)\s+and\s+a\s+half\b",
        rf"\b({_HOUR_QTY_PATTERN})\s+and\s+a\s+half\s*(?:hours?|hrs?)\b",
    ):
        half_match = re.search(pattern, text)
        if half_match:
            hours = _parse_signed_hour_qty(text, half_match)
            if hours is None or hours < 0:
                return None, _daily_range_msg(lang)
            total = hours * 60 + 30
            if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
                return None, _daily_range_msg(lang)
            return total, None

    if re.search(r"\b(?:nua\s*(?:gio|tieng)|half\s+(?:an\s+)?hour)\b", text):
        return 30, None

    # 2. Combined hours + minutes
    combo = re.search(
        rf"(?<!\w)({_HOUR_QTY_PATTERN})\s*(?:h|g|gio|tieng|hours?|hrs?)\s*(?:and\s+|va\s+)?(\d{{1,2}})\s*(?:p|phut|m|mins?|minutes?)?\b",
        text,
    )
    if combo:
        hours = _parse_signed_hour_qty(text, combo)
        mins = int(combo.group(2))
        if hours is None or hours < 0 or mins >= 60:
            return None, _daily_range_msg(lang)
        total = hours * 60 + mins
        if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return total, None

    # 3. Explicit minutes
    min_match = re.search(
        r"(?<!\d)(-?\d+(?:[.,]\d+)?)\s*(?:phut|p\b|minutes?|mins?|m\b)",
        text,
    )
    if min_match:
        raw_val = _parse_signed_float(text, min_match)
        if raw_val != int(raw_val):
            return None, _daily_range_msg(lang)
        val = int(raw_val)
        if not (MIN_DAILY_MINUTES <= val <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return val, None

    # 4. Explicit hours (numeric or word)
    hr_match = re.search(
        r"(?<!\d)(-?\d+(?:[.,]\d+)?)\s*(?:h\b|g\b|gio|tieng|hours?|hrs?)",
        text,
    )
    if hr_match:
        raw_val = _parse_signed_float(text, hr_match)
        total_float = round(raw_val * 60, 6)
        if total_float != int(total_float):
            return None, _daily_range_msg(lang)
        total = int(total_float)
        if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return total, None

    word_hr = re.search(
        r"\b(an?|one|two|three|four|five|six|seven|eight|mot|hai|ba|bon|tu|nam|sau|bay|tam)\s*(?:gio|tieng|hours?|hrs?)\b",
        text,
    )
    if word_hr:
        hours = _parse_signed_hour_qty(text, word_hr)
        if hours is not None:
            total = hours * 60
            if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
                return None, _daily_range_msg(lang)
            return total, None

    # 5. Bare number after "thanh" / "con" / "to" / "is" / "="
    bare = re.search(r"\b(?:thanh|con|la|to|at|=)\s*(-?\d+(?:[.,]\d+)?)\b", text)
    if bare:
        raw_val = _parse_signed_float(text, bare)
        if raw_val != int(raw_val):
            return None, _daily_range_msg(lang)
        val = int(raw_val)
        if 1 <= val <= 8:
            return None, (
                f"Bạn muốn đặt giới hạn học mỗi ngày là {val} phút hay {val} giờ? "
                f"(Giá trị hợp lệ từ {MIN_DAILY_MINUTES} đến {MAX_DAILY_MINUTES} phút.)"
                if lang == "vi"
                else f"Did you mean {val} minutes or {val} hours per day? "
                f"(Valid range is {MIN_DAILY_MINUTES}–{MAX_DAILY_MINUTES} minutes.)"
            )
        if not (MIN_DAILY_MINUTES <= val <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return val, None

    return None, (
        f"Bạn muốn đặt giới hạn học mỗi ngày là bao nhiêu phút? "
        f"(Từ {MIN_DAILY_MINUTES} đến {MAX_DAILY_MINUTES} phút.)"
        if lang == "vi"
        else f"What daily study limit would you like to set? "
        f"(Choose between {MIN_DAILY_MINUTES} and {MAX_DAILY_MINUTES} minutes.)"
    )


def extract_weekly_hours(raw_clause: str, lang: MinaLanguage) -> tuple[int | None, str | None]:
    text = fold_keep_punct(raw_clause)
    hr_match = re.search(
        r"(?<!\d)(-?\d+(?:[.,]\d+)?)\s*(?:h\b|g\b|gio|tieng|hours?|hrs?)",
        text,
    )
    if not hr_match:
        hr_match = re.search(r"\b(?:thanh|la|to|at|=)\s*(-?\d+(?:[.,]\d+)?)\b", text)
    if not hr_match:
        return None, (
            f"Bạn muốn đặt mục tiêu học mỗi tuần là bao nhiêu giờ? "
            f"(Từ {MIN_WEEKLY_HOURS} đến {MAX_WEEKLY_HOURS} giờ/tuần.)"
            if lang == "vi"
            else f"How many weekly study hours would you like to set? "
            f"(Choose a whole number between {MIN_WEEKLY_HOURS} and {MAX_WEEKLY_HOURS}.)"
        )
    raw_val = _parse_signed_float(text, hr_match)
    if raw_val != int(raw_val):
        return None, _weekly_range_msg(lang)
    val = int(raw_val)
    if not (MIN_WEEKLY_HOURS <= val <= MAX_WEEKLY_HOURS):
        return None, _weekly_range_msg(lang)
    return val, None


def _detect_period_hint(raw_clause: str, folded: str) -> _PERIOD_HINT | None:
    raw_lower = (raw_clause or "").casefold()
    if re.search(r"\bđêm\b", raw_lower) or re.search(r"\bdem\b", folded):
        return "night"
    if (
        re.search(r"\btối\b", raw_lower)
        or re.search(
            r"\b(?:buoi toi|evening|night|tonight|toi\s+(?:nay|mai|kia|thu|chu nhat|t[2-7]|cn))\b",
            folded,
        )
        or re.search(r"\d+\s*(?:h|g|gio)?(?:\s*\d+)?\s*toi\b(?!\s*\d)", folded)
    ):
        return "evening"
    if re.search(r"\b(?:chieu|afternoon)\b", folded):
        return "afternoon"
    if re.search(r"\b(?:trua|noon|midday)\b", folded):
        return "noon"
    if (
        re.search(r"\bsáng\b", raw_lower)
        or re.search(
            r"\b(?:buoi sang|morning|sang\s+(?:nay|mai|kia|thu|chu nhat|t[2-7]|cn))\b",
            folded,
        )
        or re.search(r"\d+\s*(?:h|g|gio)?(?:\s*\d+)?\s*sang\b", folded)
    ):
        return "morning"
    return None


def _future_date_candidate(year_num: int, month_num: int, day_num: int, today: date, *, explicit_year: bool) -> tuple[date | None, str | None]:
    try:
        candidate = date(year_num, month_num, day_num)
    except ValueError:
        return None, "invalid_date"
    if not explicit_year and candidate < today:
        try:
            candidate = date(year_num + 1, month_num, day_num)
        except ValueError:
            return None, "invalid_date"
    return candidate, None


def parse_date_from_clause(
    raw_clause: str, folded_clause: str, local_now: datetime
) -> tuple[date | None, bool, str | None]:
    """Return ``(target_date, is_weekday_relative, error)``."""
    text = fold_keep_punct(raw_clause)
    today = local_now.date()
    if re.search(r"\b(?:hom nay|toi nay|dem nay|tonight|today)\b", folded_clause):
        folded_clause = _RANGE_END_TOMORROW_RE.sub(" ", folded_clause)

    # 1. Explicit ISO date YYYY-MM-DD
    iso_m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", text)
    if iso_m:
        cand, err = _future_date_candidate(
            int(iso_m.group(1)), int(iso_m.group(2)), int(iso_m.group(3)), today, explicit_year=True
        )
        return cand, False, err

    # 2. Explicit DD/MM(/YYYY) or "ngay D thang M"
    dmy = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b", text)
    if dmy:
        year_num = int(dmy.group(3)) if dmy.group(3) else today.year
        cand, err = _future_date_candidate(
            year_num, int(dmy.group(2)), int(dmy.group(1)), today, explicit_year=bool(dmy.group(3))
        )
        return cand, False, err

    vi_dm = re.search(r"\bngay\s+(\d{1,2})\s+thang\s+(\d{1,2})(?:\s+nam\s+(20\d{2}))?\b", folded_clause)
    if vi_dm:
        year_num = int(vi_dm.group(3)) if vi_dm.group(3) else today.year
        cand, err = _future_date_candidate(
            year_num, int(vi_dm.group(2)), int(vi_dm.group(1)), today, explicit_year=bool(vi_dm.group(3))
        )
        return cand, False, err

    # 3. English Month Day ("Dec 25", "December 25") or Day Month ("25 Dec", "25th December 2026")
    en_md = re.search(
        rf"\b({_EN_MONTH_PATTERN})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+(20\d{{2}}))?\b",
        folded_clause,
    )
    if en_md:
        year_num = int(en_md.group(3)) if en_md.group(3) else today.year
        cand, err = _future_date_candidate(
            year_num, _EN_MONTHS[en_md.group(1)], int(en_md.group(2)), today, explicit_year=bool(en_md.group(3))
        )
        return cand, False, err

    en_dm = re.search(
        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_EN_MONTH_PATTERN})(?:\s+(20\d{{2}}))?\b",
        folded_clause,
    )
    if en_dm:
        year_num = int(en_dm.group(3)) if en_dm.group(3) else today.year
        cand, err = _future_date_candidate(
            year_num, _EN_MONTHS[en_dm.group(2)], int(en_dm.group(1)), today, explicit_year=bool(en_dm.group(3))
        )
        return cand, False, err

    # 4. Relative days
    if re.search(r"\b(?:ngay kia|ngay mot|day after tomorrow)\b", folded_clause):
        return today + timedelta(days=2), False, None
    if re.search(r"\b(?:ngay mai|sang mai|trua mai|chieu mai|toi mai|dem mai|tomorrow)\b", folded_clause):
        return today + timedelta(days=1), False, None
    if re.search(
        r"\b(?:hom nay|sang nay|trua nay|chieu nay|toi nay|dem nay|today|tonight|"
        r"this morning|this afternoon|this evening)\b",
        folded_clause,
    ):
        return today, False, None

    # 5. Weekdays (Vietnamese & English)
    target_wd: int | None = None
    for pattern, wd in _VI_WEEKDAYS + _EN_WEEKDAYS:
        if re.search(pattern, folded_clause):
            target_wd = wd
            break
    if target_wd is not None:
        if re.search(r"\b(?:tuan sau|tuan toi|next week)\b", folded_clause):
            days_to_next_mon = 7 - today.weekday()
            return today + timedelta(days=days_to_next_mon + target_wd), False, None
        if re.search(r"\b(?:tuan nay|this week)\b", folded_clause):
            mon = today - timedelta(days=today.weekday())
            return mon + timedelta(days=target_wd), False, None
        delta = (target_wd - today.weekday()) % 7
        if delta == 0 and re.search(r"\bnext\s+(?:mon|tue|wed|thu|fri|sat|sun)", folded_clause):
            delta = 7
        return today + timedelta(days=delta), True, None

    return None, False, None


def _resolve_hour(hour: int, meridiem: str | None, period_hint: _PERIOD_HINT | None) -> int | None:
    if meridiem in ("am", "sang"):
        if hour > 12:
            return None
        return 0 if hour == 12 else hour
    if meridiem == "dem":
        if hour > 23:
            return None
        if hour == 12:
            return 0
        if 1 <= hour <= 4:
            return hour
        return hour + 12 if 5 <= hour <= 11 else hour
    if meridiem in ("pm", "chieu", "toi"):
        if hour > 12:
            return hour if hour <= 23 else None
        return 12 if hour == 12 else hour + 12
    if meridiem == "trua":
        if hour in (11, 12):
            return hour
        if 1 <= hour <= 3:
            return hour + 12
        return hour if 11 <= hour <= 15 else None

    if hour >= 13 or hour == 0:
        return hour
    if period_hint == "night":
        if hour == 12:
            return 0
        if 1 <= hour <= 4:
            return hour
        return hour + 12 if 5 <= hour <= 11 else hour
    if period_hint == "evening":
        return 12 if hour == 12 else hour + 12
    if period_hint == "afternoon":
        return 12 if hour == 12 else (hour + 12 if 1 <= hour <= 7 else hour)
    if period_hint == "noon":
        return hour + 12 if 1 <= hour <= 3 else hour
    return hour


def extract_time_range(
    raw_clause: str, folded_clause: str, lang: MinaLanguage
) -> tuple[tuple[int, int, int, int] | None, str | None]:
    """Extract ``(start_h, start_m, end_h, end_m)`` in 24-hour clock or return a clarification."""
    text = fold_keep_punct(raw_clause)
    scrubbed = re.sub(r"\b20\d{2}-\d{1,2}-\d{1,2}\b", " ", text)
    scrubbed = re.sub(r"\b\d{1,2}/\d{1,2}(?:/20\d{2})?\b", " ", scrubbed)
    scrubbed = re.sub(r"\bthu\s*[2-7]\b", " ", scrubbed)
    scrubbed = re.sub(r"\bt[2-7]\b", " ", scrubbed)
    scrubbed = re.sub(r"\b(sang|trua|chieu|toi|dem)\s+(?:nay|mai|hom sau)\b", r"\1", scrubbed)

    period_hint = _detect_period_hint(raw_clause, folded_clause)

    match: re.Match[str] | None = None
    for pat in _TIME_RANGE_PATTERNS:
        match = pat.search(scrubbed)
        if match is not None:
            break

    if match is None:
        return None, (
            "Bạn muốn chọn khung giờ từ mấy giờ đến mấy giờ? (Ví dụ: 19h–21h hoặc 8:00–11:00.)"
            if lang == "vi"
            else "What start and end time would you like? (For example, 7pm–9pm or 08:00–11:00.)"
        )

    sh_raw = int(match.group("s_h"))
    eh_raw = int(match.group("e_h"))
    sm = (
        int(match.group("s_m_colon"))
        if match.group("s_m_colon") is not None
        else int(match.group("s_m_h"))
        if match.group("s_m_h") is not None
        else 30
        if match.group("s_ruoi") is not None
        else 0
    )
    em = (
        int(match.group("e_m_colon"))
        if match.group("e_m_colon") is not None
        else int(match.group("e_m_h"))
        if match.group("e_m_h") is not None
        else 30
        if match.group("e_ruoi") is not None
        else 0
    )

    if not (0 <= sh_raw <= 23 and 0 <= eh_raw <= 24 and 0 <= sm <= 59 and 0 <= em <= 59):
        return None, (
            "Khung giờ chưa hợp lệ. Bạn hãy nhập giờ từ 00:00 đến 23:59 nhé."
            if lang == "vi"
            else "That time range isn't valid. Please use valid hours (00:00–23:59)."
        )
    if eh_raw == 24 and em != 0:
        return None, (
            "Khung giờ chưa hợp lệ. Bạn hãy nhập lại giờ bắt đầu và kết thúc nhé."
            if lang == "vi"
            else "That time range isn't valid. Please provide a valid start and end time."
        )

    s_mer = match.group("s_meridiem")
    e_mer = match.group("e_meridiem")
    if s_mer is None and e_mer is not None and 1 <= sh_raw <= 12:
        s_mer = e_mer
    if e_mer is None and s_mer is not None and 1 <= eh_raw <= 12:
        e_mer = s_mer

    s_is_24h = (
        sh_raw >= 13
        or sh_raw == 0
        or match.group("s_h").startswith("0")
        or match.group("s_h_unit") is not None
    )
    e_is_24h = (
        eh_raw >= 13
        or eh_raw == 0
        or match.group("e_h").startswith("0")
        or match.group("e_h_unit") is not None
    )
    if (
        s_mer is None
        and e_mer is None
        and period_hint is None
        and not s_is_24h
        and not e_is_24h
        and lang == "en"
    ):
        return None, (
            f"Did you mean {sh_raw}:{sm:02d}–{eh_raw}:{em:02d} AM or PM? Please specify AM/PM or 24-hour time."
        )

    sh = _resolve_hour(sh_raw, s_mer, period_hint)
    eh = _resolve_hour(eh_raw, e_mer, period_hint)
    if sh is None or eh is None:
        return None, (
            "Khung giờ chưa hợp lệ. Bạn hãy kiểm tra lại giờ bắt đầu và kết thúc nhé."
            if lang == "vi"
            else "That time range isn't valid. Please check the start and end time."
        )

    ends_at_night = match.group("e_meridiem") in (None, "am", "sang", "dem")
    if (eh, em) <= (sh, sm):
        # Evening/night ranges crossing midnight:
        # "11pm to 12am", "10pm to 12:30am", "22h den 1h", "tối nay 10h đến 12h".
        if sh >= 18 and ends_at_night:
            if eh <= 6:
                return (sh, sm, 24 + eh, em), None
            if match.group("e_meridiem") is None and 1 <= eh_raw <= 6:
                return (sh, sm, 24 + eh_raw, em), None
            if eh_raw == 12:
                return (sh, sm, 24, em), None
        return None, (
            "Giờ kết thúc phải sau giờ bắt đầu. Bạn hãy kiểm tra lại khung giờ nhé."
            if lang == "vi"
            else "The end time must be after the start time. Please double-check the time range."
        )

    return (sh, sm, eh, em), None


def build_local_interval(
    target_date: date,
    sh: int,
    sm: int,
    eh: int,
    em: int,
    zone: ZoneInfo,
    local_now: datetime,
    is_weekday_relative: bool,
) -> tuple[datetime, datetime]:
    start_dt = datetime(target_date.year, target_date.month, target_date.day, sh, sm, tzinfo=zone)
    if eh >= 24:
        next_day = target_date + timedelta(days=1)
        end_dt = datetime(next_day.year, next_day.month, next_day.day, eh - 24, em, tzinfo=zone)
    else:
        end_dt = datetime(target_date.year, target_date.month, target_date.day, eh, em, tzinfo=zone)
    if is_weekday_relative and start_dt <= local_now:
        start_dt = start_dt + timedelta(days=7)
        end_dt = end_dt + timedelta(days=7)
    return start_dt, end_dt


def resolve_future_interval(
    raw_clause: str,
    folded_clause: str,
    local_dt: datetime,
    zone: ZoneInfo,
    lang: MinaLanguage,
    *,
    is_explicit_cmd: bool,
    missing_date_msg: str,
    max_days_msg: str,
) -> tuple[Interval | None, str | None]:
    """Parse and validate a future ``(start_dt, end_dt)`` interval from a clause.

    Returns ``(None, None)`` for non-explicit declarative chat lacking both date/time
    or referencing an already-ended window.
    """
    target_date, is_wd_rel, date_err = parse_date_from_clause(raw_clause, folded_clause, local_dt)
    time_tuple, time_err = extract_time_range(raw_clause, folded_clause, lang)
    if not is_explicit_cmd and target_date is None and time_tuple is None:
        return None, None
    if date_err is not None:
        return None, (
            "Ngày bạn nhập chưa hợp lệ. Bạn hãy kiểm tra lại ngày tháng nhé."
            if lang == "vi"
            else "That date isn't valid. Please double-check the day and month."
        )
    if target_date is None:
        return None, missing_date_msg
    if time_err is not None or time_tuple is None:
        return None, time_err or ""
    start_dt, end_dt = build_local_interval(target_date, *time_tuple, zone, local_dt, is_wd_rel)
    if end_dt <= local_dt:
        if is_explicit_cmd:
            return None, (
                "Khung giờ đó đã qua rồi. Bạn hãy chọn một khung giờ trong tương lai nhé."
                if lang == "vi"
                else "That time window has already ended. Please choose a future time window."
            )
        return None, None
    if (end_dt - start_dt).days > MAX_RANGE_DAYS:
        return None, max_days_msg
    return (start_dt, end_dt), None


def add_interval(existing: list[Interval], add_start: datetime, add_end: datetime) -> list[Interval]:
    """Add ``[add_start, add_end)`` and merge overlapping/adjacent windows via ``app.planner.merge``."""
    return merge(
        [
            *[(_normalize_utc_minute(s), _normalize_utc_minute(e)) for s, e in existing],
            (_normalize_utc_minute(add_start), _normalize_utc_minute(add_end)),
        ]
    )


def subtract_interval(
    existing: list[Interval], rem_start: datetime, rem_end: datetime
) -> tuple[list[Interval], bool]:
    """Subtract ``[rem_start, rem_end)`` from ``existing`` using ``app.planner.subtract``."""
    normalized = merge([(_normalize_utc_minute(s), _normalize_utc_minute(e)) for s, e in existing])
    rem_s = _normalize_utc_minute(rem_start)
    rem_e = _normalize_utc_minute(rem_end)
    updated = subtract(normalized, [(rem_s, rem_e)])
    return updated, updated != normalized


def build_replan_window(
    folded_clause: str, local_now: datetime, zone: ZoneInfo
) -> Interval:
    now_min = local_now.replace(second=0, microsecond=0)
    today = local_now.date()
    if re.search(r"\b(?:tuan sau|tuan toi|next week)\b", folded_clause):
        next_mon = today + timedelta(days=7 - today.weekday())
        return (
            datetime.combine(next_mon, time(0, 0), tzinfo=zone),
            datetime.combine(next_mon + timedelta(days=7), time(0, 0), tzinfo=zone),
        )
    if re.search(r"\b(?:tuan nay|this week)\b", folded_clause):
        days_left = 6 - today.weekday()
        return now_min, datetime.combine(today + timedelta(days=days_left + 1), time(0, 0), tzinfo=zone)
    if re.search(r"\b(?:ngay mai|tomorrow)\b", folded_clause):
        tmrw = today + timedelta(days=1)
        return (
            datetime.combine(tmrw, time(0, 0), tzinfo=zone),
            datetime.combine(tmrw + timedelta(days=1), time(0, 0), tzinfo=zone),
        )
    if re.search(r"\b(?:hom nay|today)\b", folded_clause):
        return now_min, datetime.combine(today + timedelta(days=1), time(0, 0), tzinfo=zone)
    return now_min, now_min + timedelta(days=7)
