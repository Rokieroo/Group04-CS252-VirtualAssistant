"""Every day and time named in one message to Mina becomes its own slot (#613)."""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.companion import CurrentSettings, parse_companion_actions
from app.companion.actions.time_slots import MAX_SLOTS, expand_time_slots

ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
NOW = datetime(2026, 12, 22, 9, tzinfo=ZONE)  # a Tuesday
TUE, WED, THU, FRI, SAT, SUN, MON, _, WED2 = (f"2026-12-{day}" for day in range(22, 31))


def _parse(message: str):
    settings = CurrentSettings(
        language="vi", personality="warm", weekly_reminder=True, guide_enabled=True,
        weekly_hours=8, max_daily_minutes=120, account_level="university", availability=(),
    )
    return parse_companion_actions(message, settings, NOW, "Asia/Ho_Chi_Minh")


def _slots(message: str) -> list[tuple[str, str, str]]:
    """Every (kind, start, end) proposed on Tuesday 2026-12-22 09:00, in local time."""

    def local(value: str) -> str:
        return f"{datetime.fromisoformat(value).astimezone(ZONE):%Y-%m-%d %H}"

    return sorted(
        ("busy" if action.kind == "add_busy_block" else "free", local(w["starts_at"]), local(w["ends_at"]))
        for action in _parse(message).actions
        if action.kind in ("add_busy_block", "set_availability")
        for w in action.payload.get("windows", [action.payload])
    )


@pytest.mark.parametrize(("message", "kind", "days", "hours"), [
    ("mình bận thứ 7 và chủ nhật từ 8h đến 10h", "busy", [SAT, SUN], ("08", "10")),
    ("mình bận từ 8h đến 10h thứ 7 và chủ nhật", "busy", [SAT, SUN], ("08", "10")),
    ("mình bận thứ 7 từ 8h đến 10h và chủ nhật", "busy", [SAT, SUN], ("08", "10")),
    ("thứ 7 và chủ nhật mình bận từ 8h đến 10h", "busy", [SAT, SUN], ("08", "10")),
    ("tối thứ 3 và tối thứ 5 mình bận từ 19h đến 21h", "busy", [TUE, THU], ("19", "21")),
    ("mình bận tối thứ 3 và thứ 5 từ 7 đến 9 giờ", "busy", [TUE, THU], ("19", "21")),
    ("mình bận thứ 3, 5 và 7 từ 19h đến 21h", "busy", [TUE, THU, SAT], ("19", "21")),
    ("mình bận thứ 4 đến thứ 6 từ 8h đến 11h", "busy", [WED, THU, FRI], ("08", "11")),
    ("mình bận mai và thứ 5 từ 8h đến 10h", "busy", [WED, THU], ("08", "10")),
    ("mình bận ngày 25 và 26/12 từ 8h đến 10h", "busy", [FRI, SAT], ("08", "10")),
    ("I'm busy Saturday and Sunday 8am to 10am", "busy", [SAT, SUN], ("08", "10")),
    ("I'm busy Dec 25 and 26 from 8am to 10am", "busy", [FRI, SAT], ("08", "10")),
    ("I'm free tomorrow 9am-11am", "free", [WED], ("09", "11")),
    # One day named twice, and a day that is only the reason, are not extra slots.
    ("mình bận thứ 7 26/12 từ 8h đến 10h", "busy", [SAT], ("08", "10")),
    ("I'm busy Saturday, Dec 26 from 8am to 10am", "busy", [SAT], ("08", "10")),
    ("mình bận thứ 5 từ 19h đến 21h vì chủ nhật thi", "busy", [THU], ("19", "21")),
    ("mình bận thứ 7 và thứ 7 từ 8h đến 10h", "busy", [SAT], ("08", "10")),
    ("mình bận thứ 5 đến thứ 5 từ 8h đến 10h", "busy", [THU], ("08", "10")),
    # The month or "thứ" said once counts for every day of the list.
    ("mình bận ngày 25, 26 và 27/12 từ 8h đến 10h", "busy", [FRI, SAT, SUN], ("08", "10")),
    ("mình bận ngày 25, 26 và 27 tháng 12 từ 8h đến 10h", "busy", [FRI, SAT, SUN], ("08", "10")),
    ("mình bận 25, 26 và 27/12 từ 8h đến 10h", "busy", [FRI, SAT, SUN], ("08", "10")),
    ("mình bận từ 25 đến 27/12 từ 8h đến 10h", "busy", [FRI, SAT, SUN], ("08", "10")),
    ("mình bận 5, 6 và 7/1 từ 8h đến 10h", "busy", ["2027-01-05", "2027-01-06", "2027-01-07"], ("08", "10")),
    # ... but the end of a time or the number of a course is not a day.
    ("mình bận từ 8h đến 10, 25/12", "busy", [FRI], ("08", "10")),
    ("mình bận thi Toán 2, 25/12 từ 8h đến 10h", "busy", [FRI], ("08", "10")),
    ("mình bận ngày 25/12 và 26 từ 8h đến 10h", "busy", [FRI, SAT], ("08", "10")),
    ("I'm busy Dec 25, 26 and 27 from 8am to 10am", "busy", [FRI, SAT, SUN], ("08", "10")),
    ("I'm busy Dec 25-27 from 8am to 10am", "busy", [FRI, SAT, SUN], ("08", "10")),
    ("mình bận 25/12 đến 27/12 từ 8h đến 10h", "busy", [FRI, SAT, SUN], ("08", "10")),
    ("mình bận từ mai đến thứ 6 từ 8h đến 10h", "busy", [WED, THU, FRI], ("08", "10")),
    ("I'm busy Dec 25 and 26, 2027 from 8am to 10am", "busy", ["2027-12-25", "2027-12-26"], ("08", "10")),
    ("mình bận 31/12 đến 2/1 từ 8h đến 10h", "busy", ["2026-12-31", "2027-01-01", "2027-01-02"], ("08", "10")),
    ("mình bận thứ 2 - 4 - 6 từ 8h đến 10h", "busy", [WED, FRI, MON], ("08", "10")),
    ("mình bận thứ 4-5, 7 từ 8h đến 10h", "busy", [WED, THU, SAT], ("08", "10")),
    # Past Sunday the range goes on into Monday.
    ("mình bận thứ 7 đến thứ 2 từ 8h đến 10h", "busy", [SAT, SUN, MON], ("08", "10")),
    ("I'm busy next Monday and Wednesday from 8am to 10am", "busy", [MON, WED2], ("08", "10")),
    ("mình bận thứ 5 và thứ 6 tuần này từ 8h đến 10h", "busy", [THU, FRI], ("08", "10")),
    ("mình bận thứ 2 và thứ 4 tuần tới từ 8h tới 10h", "busy", [MON, WED2], ("08", "10")),
    # A number after the day is a time when no other time is given.
    ("mình bận thứ 5, 5-7 tối", "busy", [THU], ("17", "19")),
])
def test_every_day_in_a_message_gets_its_slot(message, kind, days, hours):
    assert _slots(message) == [(kind, f"{day} {hours[0]}", f"{day} {hours[1]}") for day in days]


@pytest.mark.parametrize(("message", "expected"), [
    ("mình rảnh sáng mai 9h-11h và chiều thứ 5 14h-16h",
     [("free", f"{WED} 09", f"{WED} 11"), ("free", f"{THU} 14", f"{THU} 16")]),
    ("mình bận tối thứ 3 từ 19h đến 21h và tối thứ 5 từ 20h đến 22h",
     [("busy", f"{TUE} 19", f"{TUE} 21"), ("busy", f"{THU} 20", f"{THU} 22")]),
    ("mình bận thứ 7 8h-10h và 14h-16h",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SAT} 14", f"{SAT} 16")]),
    ("mình rảnh sáng mai 9h-11h và mình bận chiều thứ 5 14h-16h",
     [("busy", f"{THU} 14", f"{THU} 16"), ("free", f"{WED} 09", f"{WED} 11")]),
    ("mình bận từ 23h tối nay đến 1h sáng mai và tối thứ 5 19h-21h",
     [("busy", f"{TUE} 23", f"{WED} 01"), ("busy", f"{THU} 19", f"{THU} 21")]),
    ("đừng thêm lịch bận thứ 7 và chủ nhật 8h-10h", []),
    # A second request needs no "mình" / "I'm".
    ("mình bận thứ 2 từ 8h-10h, rảnh thứ 4 từ 14h-16h",
     [("busy", f"{MON} 08", f"{MON} 10"), ("free", f"{WED} 14", f"{WED} 16")]),
    ("mình rảnh thứ 2 8h-10h, thứ 4 bận 14h-16h",
     [("busy", f"{WED} 14", f"{WED} 16"), ("free", f"{MON} 08", f"{MON} 10")]),
    ("I'm busy Mon 8am-10am and free Wed 2pm-4pm",
     [("busy", f"{MON} 08", f"{MON} 10"), ("free", f"{WED} 14", f"{WED} 16")]),
    # Days said before the second cue are the second request's, up to the strongest separator.
    *((message, [("busy", f"{MON} 08", f"{MON} 10"), ("free", f"{TUE} 14", f"{TUE} 16"),
                 ("free", f"{WED} 14", f"{WED} 16")]) for message in (
        "mình bận thứ 2 8h-10h, thứ 3 và thứ 4 rảnh 14h-16h",
        "mình bận thứ 2 8h-10h, thứ 3 và thứ 4 mình rảnh 14h-16h",
        "mình bận thứ 2 8h-10h, thứ 3 và thứ 4 14h-16h mình rảnh",
        "I'm busy Mon 8am-10am, Tue and Wed I'm free 2pm-4pm",
    )),
    *((message, [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SUN} 08", f"{SUN} 10"),
                 ("free", f"{THU} 14", f"{THU} 16")]) for message in (
        "mình bận thứ 7 8h-10h và chủ nhật, thứ 5 mình rảnh 14h-16h",
        "mình bận thứ 7 8h-10h, chủ nhật còn thứ 5 mình rảnh 14h-16h",
        "mình bận 8h-10h thứ 7, chủ nhật, thứ 5 mình rảnh 14h-16h",
    )),
    ("mình bận thứ 7 và chủ nhật 8h-10h nên xếp lại lịch giúp mình",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SUN} 08", f"{SUN} 10")]),
    ("Nam bận thứ 7 và chủ nhật 8h-10h", []),
    # A period word goes with the time it stands before, or else behind.
    ("mình bận thứ 7 sáng 8-10h chiều 2-4h tối 7-9h",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SAT} 14", f"{SAT} 16"), ("busy", f"{SAT} 19", f"{SAT} 21")]),
    ("mình bận thứ 7 sáng 8h-10h và chiều 2h-4h",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SAT} 14", f"{SAT} 16")]),
    ("mình bận thứ 7 8h-10h sáng 2h-4h chiều",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SAT} 14", f"{SAT} 16")]),
    ("I'm busy Saturday 8-10 in the morning and 2-4 in the afternoon",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SAT} 14", f"{SAT} 16")]),
    ("mình bận 8h-10h thứ 7 và chủ nhật 14h-16h",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SUN} 14", f"{SUN} 16")]),
    ("mình bận 8h-10h thứ 5 đến thứ 6 và 14h-16h",
     [("busy", f"{THU} 08", f"{THU} 10"), ("busy", f"{THU} 14", f"{THU} 16"),
      ("busy", f"{FRI} 08", f"{FRI} 10"), ("busy", f"{FRI} 14", f"{FRI} 16")]),
])
def test_each_slot_keeps_its_own_time_and_kind(message, expected):
    assert _slots(message) == expected


@pytest.mark.parametrize("days", ["30 và 2/1", "30 và 2 tháng 1"])
def test_a_day_without_a_clear_month_is_asked_for(days):
    result = _parse(f"mình bận ngày {days} từ 8h đến 10h")
    assert [action.payload["starts_at"] for action in result.actions] == ["2027-01-02T01:00:00Z"]
    assert "ngày nào" in result.clarification


def test_too_many_slots_are_asked_for_in_parts():
    ranges = ", ".join(f"{hour}h-{hour + 1}h" for hour in (6, 8, 10))
    assert _slots(f"mình bận thứ 2 đến thứ 6 {ranges}") == []


def test_the_slot_limit_counts_the_whole_message():
    week = "mình bận thứ 2 đến chủ nhật"
    assert len(_slots(f"{week} 10h-11h. {week} 12h-13h.")) == MAX_SLOTS
    result = _parse(f"{week} 6h-7h, 8h-9h. {week} 10h-11h, 12h-13h.")
    assert result.actions == ()
    assert str(MAX_SLOTS) in result.clarification


def test_a_pasted_timetable_is_not_a_request():
    timetable = "Lớp A học thứ 2 đến thứ 6 7h-9h, 9h-11h, 13h-15h"
    assert expand_time_slots(timetable, "vi", NOW) == [timetable]


@pytest.mark.parametrize("reason", ["problem 2", "2 hard problems"])
def test_free_needs_a_time_not_just_a_number(reason):
    result = _parse(f"I'm free tomorrow to practice {reason}")
    assert result.actions == () and result.clarification is None


@pytest.mark.parametrize("message", [
    "mình bận 8h-10h " + "t2|" * 1050,
    "mình bận " + "thứ 2, " * 550 + "8h-10h",
    "mình bận thứ 2 8h-10h " + "25, " * 950,
])
def test_a_day_repeated_up_to_the_message_limit_is_one_slot(message):
    assert _slots(message) == [("busy", f"{MON} 08", f"{MON} 10")]


# --- Issue #630 regressions ---


@pytest.mark.parametrize(("message", "expected"), [
    # Free then busy (bare cue, "mình bận", English, with and without comma)
    *((message, [
        ("busy", f"{WED} 18", f"{WED} 20"),
        ("free", f"{TUE} 14", f"{TUE} 16"),
        ("free", f"{MON} 08", f"{MON} 10"),
    ]) for message in (
        "mình rảnh thứ 2 8h-10h, thứ 3 14h-16h bận thứ 4 18h-20h",
        "mình rảnh thứ 2 8h-10h, thứ 3 14h-16h mình bận thứ 4 18h-20h",
        "mình rảnh thứ 2 8h-10h, thứ 3 14h-16h, bận thứ 4 18h-20h",
        "mình rảnh thứ 2 8h-10h, thứ 3 14h-16h thứ 4 bận 18h-20h",
        "I'm free Mon 8am-10am, Tue 2pm-4pm busy Wed 6pm-8pm",
        "I'm free Mon 8am-10am, Tue 2pm-4pm I'm busy Wed 6pm-8pm",
        "I'm free Mon 8am-10am, Tue 2pm-4pm, busy Wed 6pm-8pm",
    )),
    # Busy then free (reverse direction)
    *((message, [
        ("busy", f"{TUE} 14", f"{TUE} 16"),
        ("busy", f"{MON} 08", f"{MON} 10"),
        ("free", f"{WED} 18", f"{WED} 20"),
    ]) for message in (
        "mình bận thứ 2 8h-10h, thứ 3 14h-16h rảnh thứ 4 18h-20h",
        "mình bận thứ 2 8h-10h, thứ 3 14h-16h mình rảnh thứ 4 18h-20h",
        "mình bận thứ 2 8h-10h, thứ 3 14h-16h, rảnh thứ 4 18h-20h",
        "I'm busy Mon 8am-10am, Tue 2pm-4pm free Wed 6pm-8pm",
        "I'm busy Mon 8am-10am, Tue 2pm-4pm I'm free Wed 6pm-8pm",
        "I'm busy Mon 8am-10am, Tue 2pm-4pm, free Wed 6pm-8pm",
    )),
    # Day-first forms still work standalone and in chains
    ("thứ 3 14h-16h mình bận", [("busy", f"{TUE} 14", f"{TUE} 16")]),
    ("thứ 3 14h-16h mình rảnh", [("free", f"{TUE} 14", f"{TUE} 16")]),
    ("Tue 2pm-4pm I'm busy", [("busy", f"{TUE} 14", f"{TUE} 16")]),
    ("Tue 2pm-4pm I'm free", [("free", f"{TUE} 14", f"{TUE} 16")]),
    ("mình rảnh thứ 2 8h-10h, thứ 3 14h-16h mình bận",
     [("busy", f"{TUE} 14", f"{TUE} 16"), ("free", f"{MON} 08", f"{MON} 10")]),
    ("mình rảnh thứ 2 8h-10h, thứ 3 14h-16h mình bận, thứ 4 18h-20h mình rảnh",
     [("busy", f"{TUE} 14", f"{TUE} 16"), ("free", f"{WED} 18", f"{WED} 20"), ("free", f"{MON} 08", f"{MON} 10")]),
    ("mình rảnh thứ 2 8h-10h, thứ 3 14h-16h nên xếp lại lịch giúp mình",
     [("free", f"{TUE} 14", f"{TUE} 16"), ("free", f"{MON} 08", f"{MON} 10")]),
])
def test_mixed_free_and_busy_without_comma_keeps_each_kind(message, expected):
    assert _slots(message) == expected


@pytest.mark.parametrize(("message", "expected"), [
    ("mình bận thứ 2 và thứ 3 rồi thứ 4 mình bận 8h-10h", [("busy", f"{WED} 08", f"{WED} 10")]),
    ("mình rảnh thứ 2 và thứ 3 rồi thứ 4 mình rảnh 8h-10h", [("free", f"{WED} 08", f"{WED} 10")]),
    ("mình bận thứ 2 và thứ 3 rồi thứ 4 mình rảnh 8h-10h", [("free", f"{WED} 08", f"{WED} 10")]),
    ("mình rảnh thứ 2 và thứ 3 rồi thứ 4 mình bận 8h-10h", [("busy", f"{WED} 08", f"{WED} 10")]),
    ("I'm busy Mon and Tue then Wed I'm busy 8am-10am", [("busy", f"{WED} 08", f"{WED} 10")]),
    ("I'm free Mon and Tue then Wed I'm free 8am-10am", [("free", f"{WED} 08", f"{WED} 10")]),
    ("I'm free Mon and Tue then Wed I'm busy 8am-10am", [("busy", f"{WED} 08", f"{WED} 10")]),
    ("I'm busy Mon and Tue then Wed I'm free 8am-10am", [("free", f"{WED} 08", f"{WED} 10")]),
    ("mình bận thứ 2 8h-10h rồi thứ 3", [("busy", f"{MON} 08", f"{MON} 10")]),
    ("mình bận thứ 2 rồi thứ 3 8h-10h", [("busy", "2026-12-29 08", "2026-12-29 10")]),
    ("I'm free Mon 8am-10am then Tue", [("free", f"{MON} 08", f"{MON} 10")]),
])
def test_named_days_without_a_time_are_asked_about_not_dropped(message, expected):
    result = _parse(message)
    slots = sorted(
        (
            "busy" if a.kind == "add_busy_block" else "free",
            f"{datetime.fromisoformat(w['starts_at']).astimezone(ZONE):%Y-%m-%d %H}",
            f"{datetime.fromisoformat(w['ends_at']).astimezone(ZONE):%Y-%m-%d %H}",
        )
        for a in result.actions
        if a.kind in ("add_busy_block", "set_availability")
        for w in a.payload.get("windows", [a.payload])
    )
    assert slots == expected
    assert result.clarification is not None


def test_reason_and_third_person_days_stay_ignored():
    for msg in (
        "mình bận thứ 5 từ 19h đến 21h vì chủ nhật thi",
        "I'm busy Thu 7pm-9pm because Sunday is the exam",
    ):
        result = _parse(msg)
        assert result.clarification is None
        assert len(result.actions) == 1

    third = _parse("Nam bận thứ 7 8h-10h rồi chủ nhật")
    assert third.actions == ()
    assert third.clarification is None


@pytest.mark.parametrize("message", [
    "mình rảnh " + "thứ 2 8h-10h, " * 200 + "thứ 3 14h-16h bận thứ 4 18h-20h",
    "mình bận " + "thứ 2 rồi " * 400 + "thứ 4 mình bận 8h-10h",
    "mình bận " + "thứ 2 rồi " * 400 + "thứ 4 8h-10h",
    "mình bận thứ 2 8h-10h rảnh thứ 3 14h-16h " * 80,
])
def test_long_multi_slot_inputs_stay_fast(message):
    t0 = time.perf_counter()
    result = _parse(message)
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0, f"took {elapsed:.3f}s"
    assert result.actions or result.clarification


# --- Issue #707 regressions ---


def test_vi_dung_and_tranh_thu_are_not_blocked_as_negations():
    lang_res = _parse("dùng tiếng anh cho giao diện nhé")
    assert lang_res.clarification is None
    assert len(lang_res.actions) == 1
    assert lang_res.actions[0].kind == "update_profile"
    assert lang_res.actions[0].payload == {"language": "en"}

    assert _slots("mình rảnh ngày mai 8h-10h, tranh thủ ôn tập") == [
        ("free", f"{WED} 08", f"{WED} 10")
    ]
    # True accented and unaccented negations remain blocked.
    assert _parse("đừng đổi ngôn ngữ sang tiếng anh").actions == ()
    assert _parse("dung them lich ban thu 2 8h-10h").actions == ()
    assert _parse("tránh xếp lịch thứ 2 8h-10h").actions == ()


def test_vi_ban_you_not_busy_and_ban_ngay_parses():
    you_res = _parse("bạn thứ 2 8h-10h")
    assert you_res.actions == ()
    assert you_res.clarification is None

    assert _slots("bận ngày 30/12 từ 8h đến 10h") == [
        ("busy", f"{WED2} 08", f"{WED2} 10")
    ]


def test_vi_expand_time_slots_uses_vietnamese_prefixes():
    expanded = expand_time_slots("mình bận thứ 2 8h-10h, rảnh thứ 3 14h-16h", "vi", NOW)
    assert len(expanded) == 2
    assert all("I'm " not in slot for slot in expanded)
    assert expanded[1] == "mình rảnh thứ 3 14h-16h"
    assert "rảnh rảnh" not in expanded[1].lower()
    assert _slots("mình bận thứ 2 8h-10h, rảnh thứ 3 14h-16h") == [
        ("busy", f"{MON} 08", f"{MON} 10"),
        ("free", f"{TUE} 14", f"{TUE} 16"),
    ]


def test_vi_edge_cases_nfd_negations_and_ban_homographs():
    import unicodedata

    # Accented and unaccented negation before times, weekdays, periods, and busy slots.
    for phrase in (
        "tránh thứ 2 8h-10h",
        "tránh khung giờ 8h-10h",
        "tránh buổi sáng",
        "tránh bận thứ 2 8h-10h",
        "tranh lich thu 2 8h-10h",
        "tranh thu 2 8h-10h",
        "tranh khung gio 8h-10h",
        "tranh buoi sang",
    ):
        assert _parse(phrase).actions == (), f"should block: {phrase}"

    # NFD decomposed Vietnamese (macOS paste, #670).
    nfd_lang = unicodedata.normalize("NFD", "dùng tiếng anh cho giao diện nhé")
    res_lang = _parse(nfd_lang)
    assert len(res_lang.actions) == 1
    assert res_lang.actions[0].payload == {"language": "en"}

    nfd_you_then_busy = unicodedata.normalize("NFD", "bạn ơi mình bận thứ 2 8h-10h")
    assert _slots(nfd_you_then_busy) == [("busy", f"{MON} 08", f"{MON} 10")]

    nfd_neg = unicodedata.normalize("NFD", "tránh thứ 2 8h-10h")
    assert _parse(nfd_neg).actions == ()

    # Learning phrase must not switch app language.
    assert _parse("dùng tiếng anh để viết bài luận").actions == ()

    # Non-busy Vietnamese homographs folding to "ban" must not create busy blocks.
    assert _parse("mình bán sách thứ 2 8h-10h").actions == ()
    assert _parse("mình bàn về thuật toán thứ 2 8h-10h").actions == ()
    assert _parse(unicodedata.normalize("NFD", "mình bán sách thứ 2 8h-10h")).actions == ()
    assert _parse(unicodedata.normalize("NFD", "mình bàn về thuật toán thứ 2 8h-10h")).actions == ()
    assert _parse("bạn ơi mình bận thứ 2 8h-10h, bận thứ 3 14h-16h").actions
    expanded_busy = expand_time_slots("bạn ơi mình bận thứ 2 8h-10h, bận thứ 3 14h-16h", "vi", NOW)
    assert all("bận bận" not in slot.lower() for slot in expanded_busy)

    nfd_expanded = expand_time_slots(
        unicodedata.normalize("NFD", "mình bận thứ 2 8h-10h, rảnh thứ 3 14h-16h"), "vi", NOW
    )
    assert len(nfd_expanded) == 2
    nfd_second = unicodedata.normalize("NFC", nfd_expanded[1])
    assert "rảnh rảnh" not in nfd_second.lower()
    assert nfd_second == "mình rảnh thứ 3 14h-16h"



@pytest.mark.parametrize("message", [
    "ban ngày thứ 7 8h-11h mình rảnh",
    "ban ngày thứ 7 mình rảnh 8h-11h",
    "thứ 7 ban ngày 8h-11h mình rảnh",
])
def test_vi_ban_ngay_daytime_is_not_busy(message):
    # "ban ngày" (daytime) folds like "bận ngày"; only a date after it makes it busy.
    assert _slots(message) == [("free", f"{SAT} 08", f"{SAT} 11")]
    assert _parse(message).clarification is None


def test_vi_ban_ngay_with_a_date_is_still_busy():
    assert _slots("bận ngày 27/12 8h-10h") == [("busy", f"{SUN} 08", f"{SUN} 10")]
    assert _slots("bận 27/12 8h-10h") == [("busy", f"{SUN} 08", f"{SUN} 10")]
    assert _slots("mình bận ban ngày thứ 7 8h-11h") == [("busy", f"{SAT} 08", f"{SAT} 11")]


@pytest.mark.parametrize("message", [
    "mình rảnh ngày mai 8h-10h tranh thủ 2 tiếng ôn tập",
    "mình rảnh ngày mai 8h-10h tranh thủ hai tiếng ôn tập",
    "mình rảnh ngày mai 8h-10h, tranh thủ ôn tập",
])
def test_vi_tranh_thu_is_neither_a_negation_nor_thursday(message):
    result = _parse(message)
    assert _slots(message) == [("free", f"{WED} 08", f"{WED} 10")]
    assert result.clarification is None


@pytest.mark.parametrize("message", [
    "dùng đồng hồ 24h, mình rảnh thứ 7 8h-10h",
    "dùng mô hình pomodoro, mình rảnh thứ 7 8h-10h",
    "đúng rồi, mình rảnh thứ 7 8h-10h",
])
def test_vi_accented_dung_does_not_read_as_unaccented_dung(message):
    assert _slots(message) == [("free", f"{SAT} 08", f"{SAT} 10")]


def test_vi_real_negations_stay_blocked_after_707_fixes():
    for phrase in ("tránh thứ 7 nhé", "tranh thu 7 8h-10h", "dung doi lich", "đừng đổi lịch thứ 7 8h-10h"):
        assert _parse(phrase).actions == (), phrase


@pytest.mark.parametrize(("message", "expected_slots"), [
    ("ban ngày thứ 7 8h-11h mình rảnh", [("free", f"{SAT} 08", f"{SAT} 11")]),
    ("mình rảnh ngày mai 8h-10h tranh thủ 2 tiếng ôn tập", [("free", f"{WED} 08", f"{WED} 10")]),
    ("mình rảnh ngày mai 8h-10h, tranh thủ ôn tập", [("free", f"{WED} 08", f"{WED} 10")]),
    ("dùng đồng hồ 24h, mình rảnh thứ 7 8h-10h", [("free", f"{SAT} 08", f"{SAT} 10")]),
    ("bận ngày 27/12 8h-10h", [("busy", f"{SUN} 08", f"{SUN} 10")]),
    ("bận 27/12 8h-10h", [("busy", f"{SUN} 08", f"{SUN} 10")]),
])
def test_pr725_cases_identical_under_nfd_and_nfc(message, expected_slots):
    import unicodedata

    from app.companion.actions.time_slots import _slots as raw_slots

    nfd = unicodedata.normalize("NFD", message)
    res_nfc = _parse(message)
    res_nfd = _parse(nfd)
    assert _slots(message) == expected_slots
    assert _slots(nfd) == expected_slots
    assert res_nfc.clarification is None
    assert res_nfd.clarification is None
    assert [(a.kind, a.payload) for a in res_nfc.actions] == [
        (a.kind, a.payload) for a in res_nfd.actions
    ]
    assert list(raw_slots(message, "vi", NOW)) == list(raw_slots(nfd, "vi", NOW))


def test_vietnamese_homonym_non_collisions():
    import unicodedata

    from app.companion.actions.time_slots import _slots as raw_slots

    for msg in ("bạn ngày mai rảnh không?", "bạn ngày 27/12 8h-10h"):
        nfd = unicodedata.normalize("NFD", msg)
        assert not any(a.kind == "add_busy_block" for a in _parse(msg).actions), msg
        assert not any(a.kind == "add_busy_block" for a in _parse(nfd).actions), msg
        assert list(raw_slots(msg, "vi", NOW)) == list(raw_slots(nfd, "vi", NOW))

    assert _slots("đúng thứ 2 8h-10h mình rảnh") == [("free", f"{MON} 08", f"{MON} 10")]
    assert _slots(unicodedata.normalize("NFD", "đúng thứ 2 8h-10h mình rảnh")) == [
        ("free", f"{MON} 08", f"{MON} 10")
    ]
    assert _slots("dừng lại, mình rảnh thứ 2 8h-10h") == [("free", f"{MON} 08", f"{MON} 10")]
    assert _slots("mình rãnh thứ 4 14h-16h") == [("free", f"{WED} 14", f"{WED} 16")]
    assert _slots("tối thứ 5 19h-21h mình bận") == [("busy", f"{THU} 19", f"{THU} 21")]
    assert _slots(unicodedata.normalize("NFD", "tối thứ 5 19h-21h mình bận")) == [
        ("busy", f"{THU} 19", f"{THU} 21")
    ]
    assert _parse("tôi thứ 5 8h-10h rảnh").actions == ()


def test_real_vietnamese_negations_still_blocked_under_nfd():
    import unicodedata

    for phrase in ("tránh thứ 7", "tranh thu 7", "đừng đổi lịch", "dung doi lich"):
        assert _parse(phrase).actions == (), phrase
        assert _parse(unicodedata.normalize("NFD", phrase)).actions == (), phrase
