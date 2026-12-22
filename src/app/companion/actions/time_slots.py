"""Split one schedule request that names several times into one clause per time.

"mình bận thứ 7 và chủ nhật từ 8h đến 10h" becomes two clauses with one day and one time
range each, so the clause handlers never keep one slot and silently drop the others.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import pairwise
from unicodedata import combining, normalize

from app.companion.actions.datetime_parser import (
    _EN_DAY_NAMES,
    _EN_MONTH_PATTERN,
    _EN_WEEKDAYS,
    _TIME_RANGE_PATTERNS,
    _VI_DAY_NAMES,
    _VI_WEEKDAYS,
    _detect_period_hint,
)
from app.companion.actions.guards import (
    AVAIL_ADD_RE,
    AVAIL_REMOVE_RE,
    BUSY_RE,
    REPLAN_RE,
)
from app.companion.mina import MinaLanguage, fold_text

MAX_SLOTS = 14  # two weeks of days; a longer list is asked for in parts

_VI_WD = r"(?:thu\s*(?:[2-7]|hai|ba|tu|bon|nam|sau|bay)|t[2-7]|chu nhat|cn)"
_EN_WD = (
    r"(?:monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thur|thu|friday|fri|"
    r"saturday|sat|sunday|sun)"
)
_DATE = (
    r"(?:20\d{2}-\d{1,2}-\d{1,2}|(?:ngay\s+)?\d{1,2}/\d{1,2}(?:/20\d{2})?|"
    r"ngay\s+\d{1,2}\s+thang\s+\d{1,2}(?:\s+nam\s+20\d{2})?|"
    rf"\b{_EN_MONTH_PATTERN}\s+\d{{1,2}}(?:st|nd|rd|th)?\b|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_EN_MONTH_PATTERN}\b)"
)
_VI_PERIOD = r"(?:(?:buoi\s+)?(?:sang|trua|chieu|toi|dem)\s+)"
_EN_PERIOD = r"(?:\s+(?:morning|afternoon|evening|night))"
_DAY_RE = re.compile(
    r"(?<!\w)(?:"
    # "thu 7 26/12" and "Saturday, Dec 26" name one day twice.
    rf"{_VI_PERIOD}?{_VI_WD}(?:\s+(?:nay|tuan nay|tuan sau|tuan toi))?(?:,?\s*\(?{_DATE}\)?)?|"
    rf"(?:next\s+|this\s+)?{_EN_WD}{_EN_PERIOD}?(?:\s+(?:this|next)\s+week)?(?:,?\s*\(?{_DATE}\)?)?|"
    rf"{_VI_PERIOD}?{_DATE}|"
    r"(?:hom nay|ngay mai|ngay kia|ngay mot|(?:sang|trua|chieu|toi|dem)\s+(?:nay|mai))"
    rf"(?:\s+{_VI_WD})?|"
    rf"day after tomorrow|(?:today|tomorrow){_EN_PERIOD}?|tonight|this\s+(?:morning|afternoon|evening)|"
    r"mai"
    r")(?!\w)"
)
_JOIN_RE = re.compile(r"^[\s,]*(?:(?:va|and|ca|cung|ca\s+hai|plus|also|on|vao|&|\+)[\s,]*)*$")
_TO_RE = re.compile(r"^\s*(?:den|to|through|until|thru|-|–)\s*$")
_SPLIT_RE = re.compile(r"[,;]|\b(?:va|and|con|roi|then|cung)\b")
_CUES = (BUSY_RE, AVAIL_ADD_RE, AVAIL_REMOVE_RE, REPLAN_RE)

_NOT_A_TIME = r"(?!\s*(?:h|g|gio|:|\d|/|-|am|pm|den|to)\b|\s*[:/-]|\d|h\d)"
# "thu 3, 5 va 7" and "thu 2-4-6": the word "thu" is said once for every day.
_SHARED_THU_RE = re.compile(
    rf"\b(?:thu\s*|t)[2-7](?:\s*(?:,|va|,\s*va)\s*[2-7]{_NOT_A_TIME})+|"
    rf"\b(?:thu\s*|t)[2-7](?:-[2-7])+{_NOT_A_TIME}"
)
# "ngay 25 va 26/12", "ngay 25 va 26 thang 12", "Dec 25 and 26".
_SHARED_MONTH_RE = re.compile(
    r"\bngay\s+(?P<a>\d{1,2})(?P<j>\s*(?:,|va)\s*)(?P<b>\d{1,2})(?P<m>/\d{1,2}|\s+thang\s+\d{1,2})"
)
_SHARED_EN_MONTH_RE = re.compile(
    rf"\b(?P<m>{_EN_MONTH_PATTERN})\s+(?P<a>\d{{1,2}})(?P<j>\s*(?:,|and)\s*)(?P<b>\d{{1,2}}){_NOT_A_TIME}"
)
_PERIOD_WORDS = {
    "vi": {"morning": "buổi sáng", "noon": "buổi trưa", "afternoon": "buổi chiều",
           "evening": "buổi tối", "night": "buổi đêm"},
    "en": {"morning": "morning", "noon": "noon", "afternoon": "afternoon",
           "evening": "evening", "night": "night"},
}


@dataclass(frozen=True)
class _Item:
    kind: str  # "day" | "range"
    start: int
    end: int
    text: str


@dataclass
class _Group:
    days: list[str] = field(default_factory=list)
    ranges: list[_Item] = field(default_factory=list)


def _aligned(text: str) -> str:
    """``text`` lowercased without accents, each character at its original index.

    "tới" (until) and "tôi" (I) both fold to "toi" (evening), so they get other words first.
    """
    chars = []
    for char in text:
        base = [c for c in normalize("NFD", char.lower()) if not combining(c)]
        chars.append(base[0].replace("đ", "d") if len(base) == 1 else char)
    folded = "".join(chars)
    for word in re.finditer(r"\b(?:tới|tôi)\b", text, re.IGNORECASE):
        folded = folded[: word.start()] + ("den" if word[0].lower() == "tới" else "___") + folded[word.end():]
    return folded


def _spell_out(text: str) -> str:
    """Give each day of "thứ 3, 5 và 7" or "ngày 25 và 26/12" its own full name."""
    for pattern, spell in (
        (_SHARED_THU_RE, _spell_weekdays),
        (_SHARED_MONTH_RE, lambda m: f"ngày {m['a']}{_month(m['m'])}, ngày {m['b']}{_month(m['m'])}"),
        (_SHARED_EN_MONTH_RE, lambda m: f"{m['m']} {m['a']}, {m['m']} {m['b']}"),
    ):
        for match in reversed(list(pattern.finditer(_aligned(text)))):
            text = text[: match.start()] + spell(match) + text[match.end():]
    return text


def _month(folded: str) -> str:
    return folded.replace("thang", "tháng")


def _spell_weekdays(match: re.Match[str]) -> str:
    days = re.findall(r"[2-7]", match[0])
    if "-" in match[0] and len(days) == 2:
        return f"thứ {days[0]} đến thứ {days[1]}"
    return ", ".join(f"thứ {day}" for day in days)


def _find(text: str) -> tuple[list[_Item], list[_Item]]:
    folded = _aligned(text)
    days = [_Item("day", m.start(), m.end(), text[m.start():m.end()])
            for m in _DAY_RE.finditer(folded)
            # "Mai" is also a name; the day is written in lower case.
            if m[0] != "mai" or text[m.start()] == "m"]
    masked = folded
    for day in days:
        masked = masked[: day.start] + " " * (day.end - day.start) + masked[day.end:]
    ranges: list[_Item] = []
    for pattern in _TIME_RANGE_PATTERNS:
        for match in pattern.finditer(masked):
            if all(match.end() <= r.start or match.start() >= r.end for r in ranges):
                end = match.start() + len(match[0].rstrip())
                ranges.append(_Item("range", match.start(), end, text[match.start():end]))
    return days, sorted(ranges, key=lambda item: item.start)


def _weekday(text: str) -> int | None:
    folded = _aligned(text)
    return next((day for pattern, day in _VI_WEEKDAYS + _EN_WEEKDAYS if re.search(pattern, folded)), None)


def _between(first: str, last: str, lang: MinaLanguage) -> list[str]:
    """The weekdays strictly between two ("thứ 2 đến thứ 6"), in the message's language."""
    start, end = _weekday(first), _weekday(last)
    if start is None or end is None:
        return []
    names = _VI_DAY_NAMES if lang == "vi" else _EN_DAY_NAMES
    return [names[(start + step) % 7] for step in range(1, (end - start) % 7)]


def _has_cue(text: str) -> bool:
    folded = fold_text(text)
    return any(cue.search(folded) for cue in _CUES)


def _segments(clause: str) -> list[str]:
    """Cut where a new request starts: "mình rảnh ... và mình bận ..."."""
    folded, starts = _aligned(clause), [0]
    cuts = list(_SPLIT_RE.finditer(folded))
    for index, cut in enumerate(cuts):
        until = cuts[index + 1].start() if index + 1 < len(cuts) else len(folded)
        # "tối thứ 3 và tối thứ 5 mình bận ..." is one request: the first part asks for nothing.
        if _has_cue(clause[starts[-1]:cut.start()]) and _has_cue(clause[cut.end():until]):
            starts.append(cut.end())
    parts = [clause[a:b].strip(" ,;") for a, b in zip(starts, [*starts[1:], len(clause)], strict=False)]
    return [re.sub(r"\s+(?:và|va|and|còn|rồi|then|cũng)$", "", p, flags=re.IGNORECASE) for p in parts if p]


def _groups(text: str, days: list[_Item], ranges: list[_Item], lang: MinaLanguage) -> tuple[list[_Group], set[_Item]]:
    folded = _aligned(text)
    used: set[_Item] = set()
    groups: list[_Group] = []
    own: dict[_Item, list[str]] = {}
    for item in ranges:  # "23h tối nay đến 1h sáng mai" holds its own day
        inside = [d for d in days if item.start <= d.start < item.end]
        if inside:
            after = [d for d in days if d.start >= item.end and not folded[item.end:d.start].strip()]
            own[item] = [d.text for d in inside]
            used.update(inside, after)
    items = sorted([*(d for d in days if d not in used), *ranges], key=lambda item: item.start)
    days_first = items[0].kind == "day"
    group, previous = _Group(), None
    for item in items:
        gap = folded[previous.end:item.start] if previous else ""
        if item in own:
            groups.append(_Group([], [item]))
            previous = item
            continue
        if item.kind == "day":
            joined = previous is not None and bool(_JOIN_RE.match(gap))
            spans = previous is not None and previous.kind == "day" and bool(_TO_RE.match(gap))
            if days_first and (group.ranges or not (joined or spans)):
                if group.ranges:
                    groups.append(group)
                    # A day after a finished pair counts when it is joined to it or gets a time.
                    follows = any(r.start > item.start for r in ranges)
                    if not joined and not follows:
                        group, previous = _Group(), item
                        continue
                    group = _Group([], [] if follows else list(group.ranges))
                else:
                    group = _Group()
            elif not days_first and group.days and not (joined or spans):
                continue  # "... thứ 7 vì thứ 5 thi": a day the request is not about
            if spans:
                group.days.extend(_between(group.days[-1] if group.days else "", item.text, lang))
            group.days.append(item.text)
            used.add(item)
        else:
            if not days_first and group.days:
                last_range = not any(d.start > item.start for d in days if d not in used)
                carried = [group.days.pop()] if last_range and len(group.days) > 1 else (
                    list(group.days) if last_range else [])
                groups.append(group)
                group = _Group(carried)
            group.ranges.append(item)
        previous = item
    groups.append(group)
    return [g for g in groups if g.ranges], used


def expand_time_slots(clause: str, lang: MinaLanguage) -> list[str]:
    """``clause`` as one clause per (day, time range), unchanged when it names at most one."""
    if not _has_cue(clause):  # a pasted timetable asks for nothing
        return [clause]
    return [slot for segment in _segments(_spell_out(clause)) for slot in _expand(segment, lang)]


def _expand(text: str, lang: MinaLanguage) -> list[str]:
    days, ranges = _find(text)
    if not days or not ranges or (len(days) == 1 and len(ranges) == 1):
        return [text]
    groups, used = _groups(text, days, ranges, lang)
    named = sorted([*used, *ranges], key=lambda item: item.start)
    head_end, tail_start = named[0].start, named[-1].end

    def rest(start: int, end: int) -> str:
        # Leave out days the request is not about, or they would be read as its day.
        for day in reversed([d for d in days if d not in used and start <= d.start < end]):
            end_text = text[day.end:end]
            return f"{rest(start, day.start)} {end_text}".strip()
        return text[start:end].strip(" ,")

    head, tail = rest(0, head_end), rest(tail_start, len(text))
    if not _has_cue(f"{head} {tail}"):  # "thứ 7 và chủ nhật mình bận từ 8h đến 10h"
        gaps = (text[a.end:b.start].strip(" ,") for a, b in pairwise(named))
        head = f"{head} {next((gap for gap in gaps if _has_cue(gap)), '')}".strip()
    loose = _detect_period_hint(f"{head} {tail}", fold_text(f"{head} {tail}"))
    slots: list[str] = []
    for group in groups:
        periods = [_detect_period_hint(day, fold_text(day)) for day in group.days]
        shared = next((p for p in periods if p), None) or loose
        week = next((w for d in group.days if (w := re.search(r"tuan sau|tuan toi|next week", _aligned(d)))), None)
        for time in group.ranges:
            starts = "" if re.match(r"(?:tu|from|between)\b", _aligned(time.text)) else ("từ " if lang == "vi" else "from ")
            if not group.days:
                slots.append(f"{head} {starts}{time.text} {tail}".strip())
            for day, period in zip(group.days, periods, strict=False):
                if _aligned(day) == "mai":
                    day = "ngày mai"
                if shared and not period:
                    word = _PERIOD_WORDS[lang][shared]
                    day = f"{word} {day}" if lang == "vi" else f"{day} {word}"
                if week and _weekday(day) is not None and not re.search(r"\b(?:tuan|nay|week|this)\b", _aligned(day)):
                    day = f"{day} {'tuần sau' if lang == 'vi' else 'next week'}"
                slots.append(f"{head} {day} {starts}{time.text} {tail}".strip())
    return slots
