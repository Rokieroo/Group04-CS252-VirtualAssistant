"""DST-safe local calendar day and span boundaries converted to UTC."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, tzinfo


def local_day_start_utc(now: datetime, zone: tzinfo) -> datetime:
    """Return the UTC instant of local midnight starting ``now``'s calendar day in ``zone``."""
    return datetime.combine(now.astimezone(zone).date(), time.min, zone).astimezone(UTC)


def local_span_utc(start_date: date, days: int, zone: tzinfo) -> tuple[datetime, datetime]:
    """Return ``[start_utc, end_utc)`` covering ``days`` local calendar days from ``start_date``."""
    start = datetime.combine(start_date, time.min, zone).astimezone(UTC)
    end = datetime.combine(start_date + timedelta(days=days), time.min, zone).astimezone(UTC)
    return start, end


def local_day_window_utc(day: date, zone: tzinfo) -> tuple[datetime, datetime]:
    """Return ``[start_utc, end_utc)`` covering the single local calendar day ``day`` in ``zone``."""
    return local_span_utc(day, 1, zone)
