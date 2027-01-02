"""Unit tests for DST-safe local-to-UTC time window helpers."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from assistant.backend.time_windows import (
    local_day_start_utc,
    local_day_window_utc,
    local_span_utc,
)


def test_new_york_spring_forward_day_is_23_hours():
    ny = ZoneInfo("America/New_York")
    # 2026-03-08: clocks jump from 02:00 EST (UTC-5) to 03:00 EDT (UTC-4).
    spring_day = date(2026, 3, 8)
    start, end = local_day_window_utc(spring_day, ny)

    assert start == datetime(2026, 3, 8, 5, 0, tzinfo=UTC)
    assert end == datetime(2026, 3, 9, 4, 0, tzinfo=UTC)
    assert end - start == timedelta(hours=23)

    # Just after spring-forward still maps to 2026-03-08 midnight EST.
    assert local_day_start_utc(datetime(2026, 3, 8, 12, 30, tzinfo=UTC), ny) == start
    assert local_span_utc(spring_day, 1, ny) == (start, end)


def test_new_york_fall_back_day_is_25_hours():
    ny = ZoneInfo("America/New_York")
    # 2026-11-01: clocks fall back from 02:00 EDT (UTC-4) to 01:00 EST (UTC-5).
    fall_day = date(2026, 11, 1)
    start, end = local_day_window_utc(fall_day, ny)

    assert start == datetime(2026, 11, 1, 4, 0, tzinfo=UTC)
    assert end == datetime(2026, 11, 2, 5, 0, tzinfo=UTC)
    assert end - start == timedelta(hours=25)

    # 23:30 EST on Nov 1 (2026-11-02T04:30Z) belongs to Nov 1's local day.
    late_nov1 = datetime(2026, 11, 2, 4, 30, tzinfo=UTC)
    assert start <= late_nov1 < end
    assert local_day_start_utc(late_nov1, ny) == start
    assert local_span_utc(fall_day, 1, ny) == (start, end)


def test_ho_chi_minh_day_start_window_and_weekly_span():
    hcm = ZoneInfo("Asia/Ho_Chi_Minh")
    # Vietnam is fixed UTC+7 with no DST.
    day = date(2026, 5, 10)
    # 2026-05-09T20:00Z is 2026-05-10 03:00+07:00.
    now = datetime(2026, 5, 9, 20, 0, tzinfo=UTC)

    expected_start = datetime(2026, 5, 9, 17, 0, tzinfo=UTC)
    assert local_day_start_utc(now, hcm) == expected_start

    start, end = local_day_window_utc(day, hcm)
    assert start == expected_start
    assert end == datetime(2026, 5, 10, 17, 0, tzinfo=UTC)
    assert end - start == timedelta(hours=24)

    span_start, span_end = local_span_utc(day, 7, hcm)
    assert span_start == expected_start
    assert span_end == datetime(2026, 5, 16, 17, 0, tzinfo=UTC)
    assert span_end - span_start == timedelta(days=7)
