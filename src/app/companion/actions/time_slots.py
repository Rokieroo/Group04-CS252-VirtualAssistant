"""Split one schedule request that names several times into one clause per time.

"mình bận thứ 7 và chủ nhật từ 8h đến 10h" becomes two clauses with one day and one time
range each, so the clause handlers never keep one slot and silently drop the others.

Steps: find the days and time ranges, cut where a new request starts, pair days with
ranges, write one clause per pair. A day that cannot be told is left out of its clause,
so the handlers ask which day it is.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import NamedTuple
from unicodedata import normalize

from app.companion.actions.datetime_parser import (
    _EN_DAY_NAMES,
    _EN_MONTH_PATTERN,
    _EN_MONTHS,
    _EN_WEEKDAYS,
    _TIME_RANGE_PATTERNS,
    _VI_DAY_NAMES,
    _VI_WEEKDAYS,
    _detect_period_hint,
    parse_date_from_clause,
)
from app.companion.actions.guards import (
    AVAIL_ADD_RE,
    AVAIL_REMOVE_RE,
    BUSY_RE,
    REPLAN_RE,
    has_imperative_or_schedule_intent,
)
from app.companion.mina import MinaLanguage, fold_text

MAX_SLOTS = 14  # two weeks of days; a longer list is asked for in parts

_CUES = {"busy": BUSY_RE, "free": AVAIL_ADD_RE, "remove": AVAIL_REMOVE_RE, "replan": REPLAN_RE}
_SPLIT = r"(?:[,;]|\b(?:va|and|con|roi|then|cung)\b)"
_SPLIT_RE = re.compile(_SPLIT)
_SPLIT_STRENGTH = {",": 1, ";": 2, "con": 2, "roi": 2, "then": 2}  # "và", "cũng" are weakest: 0
# "..., rảnh thứ 3" and "thứ 3 rảnh ..." (a named time is masked as #): a new request without "I".
_BARE_CUE_RE = re.compile(rf"(?:#|{_SPLIT})\s*(?:thi\s+)?(?P<cue>ban|busy|ranh|free|available)\b")
_JOIN_RE = re.compile(r"[\s,]*(?:(?:(?:va|and|ca|cung|hai|plus|also|on|vao)\b|[&+])[\s,]*)*")
_TO_RE = re.compile(r"\s*(?:den|to|through|until|thru|-)\s*")
_REASON_GAP_RE = re.compile(r"\b(?:vi|boi\s+vi|do|because|since)\b")
_FREE_TO_AVAILABLE_RE = re.compile(r"\b(i(?:'m|\u2019m| am|m))\s+free\b", re.IGNORECASE)

_VI_PERIODS = ("sang", "trua", "chieu", "toi", "dem")
_VI_PERIOD = rf"(?:buoi\s+)?(?:{'|'.join(_VI_PERIODS)})"
_EN_PERIOD = r"(?:morning|noon|afternoon|evening|night)"
_PERIOD_BEFORE_RE = re.compile(rf"\b(?:{_VI_PERIOD}|{_EN_PERIOD})\s*:?\s*$")
_PERIOD_AFTER_RE = re.compile(rf"\s*(?:in the|at)\s+{_EN_PERIOD}\b")

# Lists that say "thứ", "ngày" or the month once: "thứ 2-4, 6", "ngày 25, 26 và 27/12", "Dec 25-27".
_SEP = r"\s*(?:,\s*(?:va|and)\b|[,&-]|(?:va|and|den|to)\b)\s*"
_NOT_HOUR = r"(?!\d|\s*(?:(?:h|g|gio|am|pm)\b|h\d|:\d))"
_NOT_TIME = rf"{_NOT_HOUR}(?!\s*(?:(?:den|to)\b|[/-]))"
_DM = r"\d{1,2}/\d{1,2}(?:/20\d{2})?(?!\d)"
# "25, 26 và " or "25 đến " said before "27/12". Not the end of a time ("8h đến 10, 25/12"), and
# one digit only right after the cue: elsewhere it is mostly part of a name ("Toán 2, 25/12").
_AFTER_CUE = r"(?:(?<=\bban )|(?<=\branh )|(?<=\bbusy )|(?<=\bfree ))"
_NOT_AFTER_TIME = r"(?<!\bden )(?<!\bto )(?<!\buntil )(?<!\bgio )(?<!\bh )(?<!- )"
_BEFORE_DM = (
    rf"(?:{_AFTER_CUE}|{_NOT_AFTER_TIME}(?=\d\d))"
    r"(?:\d{1,2}\s*(?:,(?:\s*(?:va|and)\b)?|&|(?:va|and)\b)\s*){0,30}"
    r"(?:\d{1,2}\s*(?:-|(?:den|to)\b)\s*)?"
)
_NTH = r"\d{1,2}(?:st|nd|rd|th)?"
_MORE = r"{1,30}"  # a month has 31 days; an open end is quadratic on "8-8-8-..."
_YEAR = r"(?:,?\s+20\d{2})?"
_DATES = (
    r"(?:20\d{2}-\d{1,2}-\d{1,2}|"
    rf"(?:ngay\s+(?:{_DM}|\d{{1,2}}{_NOT_HOUR})|(?<![\w:/-])(?:{_BEFORE_DM})?{_DM})"
    rf"(?:(?:{_SEP}(?:ngay\s+)?(?:{_DM}|\d{{1,2}})){_MORE}(?:(?<=/\d)|(?<=/\d\d)|(?<=/20\d\d)|{_NOT_TIME}))?"
    r"(?:\s+thang\s+\d{1,2}(?:\s+nam\s+20\d{2})?)?|"
    rf"{_EN_MONTH_PATTERN}\s+{_NTH}(?:(?:{_SEP}{_NTH}){_MORE}{_NOT_TIME})?{_YEAR}|"
    rf"{_NTH}(?:(?:{_SEP}{_NTH}){_MORE})?\s+{_EN_MONTH_PATTERN}{_YEAR})"
)
_WEEKDAY = (
    r"(?:thu\s*(?:[2-7]|hai|ba|tu|bon|nam|sau|bay)|t[2-7]|chu nhat|cn|"
    r"monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thur|thu|friday|fri|"
    r"saturday|sat|sunday|sun)"
)
_DAY_RE = re.compile(
    rf"(?<!\w)(?:{_VI_PERIOD}\s+)?(?:"
    rf"(?:thu\s*|t)(?P<numbers>[2-7](?:{_SEP}[2-7])+){_NOT_TIME}|"
    # "thu 7 26/12" and "Saturday, Dec 26" name one day twice.
    rf"(?:(?P<next>next)\s+|this\s+)?(?P<weekday>{_WEEKDAY})(?:\s+{_EN_PERIOD})?"
    r"(?:\s+(?P<week>nay|tuan nay|tuan sau|tuan toi|this week|next week))?"
    rf"(?:,?\s*\(?(?P<its_date>{_DATES})\)?)?|"
    rf"(?P<dates>{_DATES})|"
    rf"(?:hom nay|ngay mai|ngay kia|ngay mot|(?:{'|'.join(_VI_PERIODS)})\s+(?:nay|mai)|"
    r"day after tomorrow|today|tomorrow|tonight|this\s+(?:morning|afternoon|evening)|mai)"
    rf"(?:\s+{_EN_PERIOD})?(?:\s+{_WEEKDAY})?"
    r")(?!\w)"
)


@dataclass
class _Token:
    """Days said together ("thứ 3, 5 và 7"), or one time range when ``days`` is empty."""

    start: int
    end: int
    text: str = ""
    period: str | None = None
    days: list[str] = field(default_factory=list)
    week: str = ""
    through: bool = False  # "... đến" this day


class _Request(NamedTuple):
    start: int
    end: int
    cue_at: int
    kind: str | None  # None: nothing is asked for
    words: str  # what a request without "I" means, as its handler reads it


def expand_time_slots(clause: str, lang: MinaLanguage, local_now: datetime) -> list[str]:
    """``clause`` as one clause per (day, time range), unchanged when it names at most one.

    Stops just past ``MAX_SLOTS``: the caller asks for a longer list in parts.
    """
    slots: dict[str, None] = {}
    for slot in _slots(" ".join(normalize("NFC", clause).split()), lang, local_now):
        slots[slot] = None
        if len(slots) > MAX_SLOTS:
            break
    return list(slots)


def _join_vi_prefix(words: str, body: str) -> str:
    """Avoid duplicating bare Vietnamese cues like ``mình rảnh rảnh ...``."""
    stripped = body.lstrip()
    nfc_stripped = normalize("NFC", stripped)
    if words == "mình rảnh" and re.match(r"(?:rảnh|ranh)\b", nfc_stripped, re.IGNORECASE):
        return f"mình {nfc_stripped}".strip()
    if words == "mình bận" and re.match(r"(?:bận|ban)\b", nfc_stripped, re.IGNORECASE):
        return f"mình {nfc_stripped}".strip()
    return f"{words} {body}".strip()


def _slots(clause: str, lang: MinaLanguage, now: datetime) -> Iterator[str]:
    # Normalize to NFC before any accent-aware masking or folding (macOS NFD paste).
    clause = normalize("NFC", clause)
    # Lowercased without accents, each character at its original index.
    plain = "".join(normalize("NFD", char)[0].lower()[0] for char in clause)
    plain = plain.replace("đ", "d").replace("–", "-").replace("—", "-")
    folded = plain
    # "tới" (until) and "tôi" (I) both fold to "toi" (evening), so they get other words first.
    # "thủ" in "tranh thủ" (make use of) folds to "thu", which also reads as Thursday.
    for word in re.finditer(
        r"(?<!tuần )\btới\b|\btôi\b|\btoi(?=\s+(?:ban|ranh)\b)|(?<=\btranh )thủ\b", clause, re.IGNORECASE
    ):
        folded = folded[: word.start()] + ("den" if word[0].lower() == "tới" else "___") + folded[word.end():]

    days = [
        _day_token(match, clause, lang, now)
        for match in _DAY_RE.finditer(folded)
        if clause[match.start():match.end()] != "Mai"  # also a name; the day is in lower case
    ]
    ranges = _range_tokens(_mask(folded, days, " "), clause)
    requests = _requests(clause, plain, _mask(folded, [*days, *ranges], "#"), days, ranges, lang)
    for start, end, cue_at, kind, words in requests:
        own_days = [token for token in days if start <= token.start < end]
        own_ranges = [token for token in ranges if start <= token.start < end]
        one_slot = len(own_ranges) < 2 and sum(len(token.days) for token in own_days) < 2
        if kind in (None, "replan") or not own_ranges or one_slot:
            piece = _join_vi_prefix(words, clause[start:end].strip(" ,;"))
            if (
                kind == "free"
                and not own_ranges
                and own_days
                and not AVAIL_ADD_RE.search(fold_text(piece))
            ):
                piece = _FREE_TO_AVAILABLE_RE.sub(r"\1 available", piece)
            yield piece
            continue
        pairs, across, unpaired = _pair(
            sorted([*own_ranges, *own_days], key=lambda token: token.start), folded
        )
        used = [*across, *(token for pair in pairs for tokens in pair for token in tokens)]
        # Days the request is not about are masked, or they would be read as its day.
        rest = _mask(clause, own_days, " ")
        first, last = min(token.start for token in used), max(token.end for token in used)
        if first < cue_at < last:  # "thứ 7 và chủ nhật mình bận từ 8h đến 10h"
            words = words or rest[cue_at:min((token.start for token in used if token.start > cue_at), default=last)]
        head, tail = _join_vi_prefix(words, rest[start:first]), rest[last:end]
        paired_days: set[str] = set()
        for token in across:
            yield f"{head} {_from(token.text)} {tail}"
            for day_tok in own_days:
                if token.start <= day_tok.start < token.end or day_tok.start <= token.start < day_tok.end:
                    paired_days.update(_named_days([day_tok], lang, now))
        for day_tokens, range_tokens in pairs:
            times, period = {}, None
            for token in range_tokens:
                period = token.period or period  # "chiều 2h-4h và 5h-6h"
                times[_from(token.text), period] = None
            named = _named_days(day_tokens, lang, now)
            paired_days.update(named)
            for day, its_period in named.items():
                for time, period in times:
                    yield f"{head} {day} {period or its_period or ''} {time} {tail}"
        if unpaired:
            unused_days = [day for day in _named_days(unpaired, lang, now) if day not in paired_days]
            for day in unused_days:
                timeless = f"{head} {day} {tail}".strip()
                if kind == "free" and not AVAIL_ADD_RE.search(fold_text(timeless)):
                    timeless = _FREE_TO_AVAILABLE_RE.sub(r"\1 available", timeless)
                if not day and has_imperative_or_schedule_intent(
                    fold_text(timeless), allow_declarative_schedule=True
                ):
                    cmd = {
                        "busy": "thêm lịch bận" if lang == "vi" else "add busy block",
                        "free": "thêm giờ rảnh" if lang == "vi" else "add availability",
                        "remove": "xóa giờ rảnh" if lang == "vi" else "remove availability",
                    }.get(kind)
                    if cmd:
                        timeless = f"{cmd} {timeless}"
                yield timeless


def _mask(text: str, tokens: list[_Token], char: str) -> str:
    parts, last = [], 0
    for token in sorted(tokens, key=lambda token: token.start):
        if token.start >= last:
            parts += [text[last:token.start], char * (token.end - token.start)]
            last = token.end
    return "".join([*parts, text[last:]])


def _from(time: str) -> str:
    return time if fold_text(time).startswith(("tu ", "from ", "between ")) else f"from {time}"


# --- 1. The days and time ranges named


def _day_token(match: re.Match[str], clause: str, lang: MinaLanguage, now: datetime) -> _Token:
    text, folded = clause[match.start():match.end()], match[0]
    names = _VI_DAY_NAMES if lang == "vi" else _EN_DAY_NAMES
    week = "next week" if match["next"] else ""
    if match["week"] and match["week"] != "nay":
        week = "this week" if match["week"] in ("tuan nay", "this week") else "next week"
    dates = match["its_date"] or match["dates"]
    days: list[str] = []
    if match["numbers"]:
        days = _list(match["numbers"], lambda numbers: [names[n - 2] for n, _ in numbers], lang, now)
    elif dates:
        days = [dates] if re.match(r"20\d{2}-", dates) else _dates(dates, lang, now)
    if match["weekday"] and (not days or "" in days):
        days = [next(names[day] for pattern, day in _VI_WEEKDAYS + _EN_WEEKDAYS
                     if re.search(pattern, match["weekday"]))]
    if not days:
        later = re.search(r"kia|mot|after ", folded)
        days = ["day after tomorrow" if later else "tomorrow" if re.search(r"mai|tomorrow", folded) else "today"]
    period = _detect_period_hint(text, fold_text(text))
    return _Token(match.start(), match.end(), text, period, days, week)


def _dates(folded: str, lang: MinaLanguage, now: datetime) -> list[str]:
    """ "ngay 25, 26 va 27/12" as 25/12, 26/12, 27/12: a day alone takes the month said near it."""
    month_name = re.search(_EN_MONTH_PATTERN, folded)
    month = re.search(r"thang\s+(\d{1,2})", folded)
    year = re.search(r"(?<!/)\b20\d{2}", folded)
    shared = f"/{_EN_MONTHS[month_name[0]] if month_name else month[1]}" if month_name or month else ""
    shared += f"/{year[0]}" if shared and year else ""
    numbers = re.sub(rf"\s+thang\b.*|{_EN_MONTH_PATTERN}|(?<!/)\b20\d{{2}}", " ", folded)

    def name(items: list[tuple[int, str]]) -> list[str]:
        days, months = [day for day, _ in items], [month for _, month in items]
        edge = 0 if month_name and month_name.start() == 0 else -1
        months[edge] = months[edge] or shared
        # "ngày 30 và 2/1" does not say which month the 30th is in: no month is given to it.
        for i in reversed(range(len(days) - 1)):
            months[i] = months[i] or (months[i + 1] if days[i] <= days[i + 1] else "")
        for i in range(1, len(days)):
            months[i] = months[i] or (months[i - 1] if days[i] >= days[i - 1] else "")
        return [f"{day}{month}" if month else "" for day, month in zip(days, months, strict=True)]

    return _list(numbers, name, lang, now)


def _list(numbers: str, name, lang: MinaLanguage, now: datetime) -> list[str]:
    """The days of "2-4, 6": ``name`` turns the (number, "/month") items into day names."""
    items = re.findall(r"(?:(-|\bden\b|\bto\b)\s*(?:ngay\s+)?)?(\d{1,2})((?:/\d{1,2}(?:/20\d{2})?)?)", numbers)
    chain = re.search(r"\d\s*-\s*\d+\s*-\s*\d", numbers)  # "2-4-6" is three days, "2-4" a span
    names = name([(int(number), month) for _, number, month in items])
    spans = [bool(to) and not (chain and to == "-") for to, _, _ in items]
    return _spread(list(zip(names, spans, strict=True)), lang, now)


def _spread(days: list[tuple[str, bool]], lang: MinaLanguage, now: datetime) -> list[str]:
    """The days named, and for "A đến B" (B's flag is set) every day from A to B."""
    names = _VI_DAY_NAMES if lang == "vi" else _EN_DAY_NAMES
    spread: list[str] = []
    for day, through in days:
        if not (through and spread):
            spread.append(day)
            continue
        first = spread.pop()
        if first in names and day in names:
            start = names.index(first)
            spread += [names[(start + i) % 7] for i in range((names.index(day) - start) % 7 + 1)]
            continue
        start, end = (parse_date_from_clause(name, fold_text(name), now)[0] for name in (first, day))
        if start is None or end is None or end < start:
            spread.append("")
        else:
            count = min((end - start).days, MAX_SLOTS) + 1
            spread += [f"{start + timedelta(days=i):%d/%m/%Y}" for i in range(count)]
    return spread


def _range_tokens(masked: str, clause: str) -> list[_Token]:
    found: list[re.Match[str]] = []
    unread = masked
    for pattern in _TIME_RANGE_PATTERNS:
        matches = list(pattern.finditer(unread))
        unread = _mask(unread, [_Token(match.start(), match.end()) for match in matches], "#")
        found += matches

    ranges: list[_Token] = []
    keeps_period = False  # does the range after this one say its period behind it?
    for match in sorted(found, key=lambda match: match.start(), reverse=True):
        token = _Token(match.start(), match.start() + len(match[0].rstrip()))
        period = match["e_meridiem"]
        after = ranges[-1] if ranges else None
        # "sáng 8-10h chiều 2-4h": "chiều" is about 2-4h, unless 2-4h has its own word behind it.
        moves = after and period in _VI_PERIODS and not keeps_period and not masked[token.end:after.start].strip()
        if moves:
            token.end = match.start("e_meridiem")
        keeps_period = bool(period) and not moves
        token.text = clause[token.start:token.end].strip()
        ranges.append(token)
    ranges.reverse()

    last_end = 0
    for token in ranges:
        if before := _PERIOD_BEFORE_RE.search(masked, last_end, token.start):
            token.start = before.start()
            token.period = _detect_period_hint(clause[before.start():before.end()], f"buoi {before[0]}")
        elif behind := _PERIOD_AFTER_RE.match(masked, token.end):
            token.end = behind.end()
            token.period = _detect_period_hint(behind[0], behind[0])
        last_end = token.end
    return ranges


# --- 2. The requests


def _requests(
    clause: str,
    plain: str,
    masked: str,
    days: list[_Token],
    ranges: list[_Token],
    lang: MinaLanguage,
) -> list[_Request]:
    """Cut where a new request starts: "mình rảnh ... và mình bận ..." is two."""
    words = re.sub(r"[^a-z0-9]", " ", plain)
    cues = {match.start(): (kind, "") for kind, regex in _CUES.items() for match in regex.finditer(words)}
    first = min(cues, default=None)
    if first is None:  # a pasted timetable asks for nothing
        return [_Request(0, len(clause), 0, None, "")]
    busy_prefix = "mình bận" if lang == "vi" else "I'm busy"
    free_prefix = "mình rảnh" if lang == "vi" else "I'm available"
    for match in _BARE_CUE_RE.finditer(masked, first):
        busy = match["cue"] in ("ban", "busy")
        cues[match.start("cue")] = ("busy", busy_prefix) if busy else ("free", free_prefix)

    # "bạn" (you), "bán" (sell), "bàn" (discuss/table), "bản" (version) fold to "ban" (busy).
    cue_starts = [
        at
        for at in sorted(cues)
        if not re.match(r"(?:bạn|bán|bàn|bản)\b", normalize("NFC", clause[at:]), re.IGNORECASE)
    ]
    if not cue_starts:
        return [_Request(0, len(clause), 0, None, "")]
    day_starts = [token.start for token in days]
    range_starts = [token.start for token in ranges]
    range_ends = [token.end for token in ranges]
    splits = {match.end(): _SPLIT_STRENGTH.get(match[0], 0) for match in _SPLIT_RE.finditer(masked)}
    split_ends = list(splits)

    requests: list[_Request] = []
    start, current = 0, cue_starts[0]
    for idx, at in enumerate(cue_starts[1:], start=1):
        next_at = cue_starts[idx + 1] if idx + 1 < len(cue_starts) else len(clause)
        after_splits = _between(split_ends, at + 1, next_at)
        after_end = next_at
        if after_splits:
            first_split = after_splits[0]
            if not _between(day_starts, at, first_split) and not _between(range_starts, at, first_split):
                after_end = first_split
        after_times = _between(range_starts, at, after_end)
        after_days = _between(day_starts, at, after_end)
        times = _between(range_starts, start, at)
        # The words before the cue belong to it, but never the only time of the request before.
        cuts = _between(split_ends, current + 1, at)
        if not times:
            days_before = _between(day_starts, start, at)
            if after_days:
                if cues[at][0] == cues[current][0] and not days_before:
                    continue
                cand = [cut for cut in cuts if days_before and cut > days_before[-1]]
                strongest = max((splits[cut] for cut in cand), default=0)
                best = [cut for cut in cand if splits[cut] == strongest]
                cut = best[-1] if best else at
            else:
                day_cuts = [cut for cut in cuts if days_before and cut > days_before[0]]
                if cues[at][0] == cues[current][0] and not day_cuts:
                    continue
                strongest = max((splits[cut] for cut in day_cuts), default=0)
                best = [cut for cut in day_cuts if splits[cut] == strongest]
                cut = best[-1] if best else at
        else:
            owns_prior_time = not after_times and not after_days and cues[at][0] != "replan"
            day_first = bool(_between(day_starts, start, times[0]))
            if owns_prior_time:
                timed = [time for time in times if cuts and time < cuts[-1]]
                cuts = [cut for cut in cuts if timed and cut > timed[-1]]
            else:
                cuts = [cut for cut in cuts if cut > times[-1]]
            strongest = max((splits[cut] for cut in cuts), default=0)
            cuts = [cut for cut in cuts if splits[cut] == strongest]
            if cuts:
                cut = cuts[0] if day_first else cuts[-1]
            elif not owns_prior_time and day_first and not after_days and cues[at][0] != "replan":
                last_range_end = range_ends[bisect_left(range_starts, times[-1])]
                trailing_days = _between(day_starts, last_range_end, at)
                cut = trailing_days[0] if trailing_days else at
            elif owns_prior_time and day_first and len(times) >= 2:
                prev_range_end = range_ends[bisect_left(range_starts, times[-2])]
                slot_days = _between(day_starts, prev_range_end, times[-1])
                cut = slot_days[0] if slot_days else at
            else:
                cut = at
        requests.append(_Request(start, cut, current, *cues[current]))
        start, current = cut, at
    return [*requests, _Request(start, len(clause), current, *cues[current])]


def _between(positions: list[int], start: int, end: int) -> list[int]:
    return positions[bisect_left(positions, start):bisect_left(positions, end)]


# --- 3. Which days go with which ranges


def _pair(
    tokens: list[_Token], folded: str
) -> tuple[list[tuple[list[_Token], list[_Token]]], list[_Token], list[_Token]]:
    """(days, ranges) that go together, ranges that say their own days, and unpaired days."""
    runs: list[list[_Token]] = []  # days or ranges in a row; days not joined by "và" start a new run
    joined: list[bool] = []
    across: list[_Token] = []  # "23h tối nay đến 1h sáng mai"
    previous: _Token | None = None
    time: _Token | None = None
    for token in tokens:
        if not token.days:
            time = token
        elif time and (token.start < time.end or (time in across and not folded[time.end:token.start].strip())):
            if time not in across:
                across.append(time)
                runs[-1].remove(time)
                if not runs[-1]:
                    runs.pop()
                    joined.pop()
            continue
        gap = folded[previous.end:token.start] if previous else ""
        token.through = bool(previous and previous.days and token.days and _TO_RE.fullmatch(gap))
        is_joined = token.through or bool(_JOIN_RE.fullmatch(gap))
        if runs and bool(runs[-1][0].days) == bool(token.days) and (is_joined or not token.days):
            runs[-1].append(token)
        else:
            runs.append([token])
            joined.append(is_joined)
        previous = token

    pairs: list[tuple[list[_Token], list[_Token]]] = []
    free = [bool(run[0].days) for run in runs]
    for i, run in enumerate(runs):
        if run[0].days:
            continue
        days: list[_Token] = []
        if i and free[i - 1]:
            days, free[i - 1] = runs[i - 1], False
        elif i + 1 < len(runs) and (joined[i + 1] or not i):
            days, free[i + 1] = runs[i + 1], False
        elif i:  # "8h-10h thứ 7 và chủ nhật 14h-16h", or "... thứ 7, 14h-16h"
            days = runs[i - 1]
            own = len(days) > 1 and not days[-1].through and not folded[days[-1].end:run[0].start].strip()
            days = [days.pop()] if own else days
        pairs.append((days, run))
    if pairs and free[-1] and joined[-1]:  # "thứ 7 8h-10h và chủ nhật"
        pairs.append((runs[-1], pairs[-1][1]))
        free[-1] = False
    unpaired: list[_Token] = []
    for i, run in enumerate(runs):
        if not free[i]:
            continue
        if i > 0 and _REASON_GAP_RE.search(folded[runs[i - 1][-1].end : run[0].start]):
            continue
        unpaired.extend(run)
    return pairs, across, unpaired


def _named_days(tokens: list[_Token], lang: MinaLanguage, now: datetime) -> dict[str, str | None]:
    """Each day with its period; "tối", "tuần sau" said once count for every day."""
    names = _VI_DAY_NAMES if lang == "vi" else _EN_DAY_NAMES
    week = next((token.week for token in tokens if token.week), "")
    period = next((token.period for token in tokens if token.period), None)
    days: list[tuple[str, bool]] = []
    periods: dict[str, str | None] = {}
    for token in tokens:
        for i, day in enumerate(token.days):
            day = f"{day} {token.week or week}".strip() if day in names else day
            days.append((day, token.through and not i))
            periods[day] = token.period
    return {day: periods.get(day) or period for day in _spread(days, lang, now) or [""]}
