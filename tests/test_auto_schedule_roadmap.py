"""Tests for non-fatal best-effort auto-scheduling after roadmap generation (#608)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from assistant.backend import routes_core


def test_auto_schedule_skips_without_weekly_hours(monkeypatch):
    called = False

    def fake_plan(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(routes_core, "plan_roadmap", fake_plan)
    db = MagicMock()
    user = SimpleNamespace(weekly_hours=None, max_daily_minutes=None)
    roadmap = SimpleNamespace(id="rm-1")
    routes_core._auto_schedule_roadmap(db, user, roadmap, [], datetime(2026, 12, 21, tzinfo=UTC))
    assert not called


def test_auto_schedule_calls_plan_roadmap_with_weekly_minutes(monkeypatch):
    captured = {}

    def fake_plan(db, user, roadmap, nodes, max_daily, starts_at, now, *, weekly_minutes=None):
        captured["weekly_minutes"] = weekly_minutes
        captured["max_daily"] = max_daily

    monkeypatch.setattr(routes_core, "plan_roadmap", fake_plan)
    db = MagicMock()
    user = SimpleNamespace(weekly_hours=6, max_daily_minutes=90)
    roadmap = SimpleNamespace(id="rm-2")
    routes_core._auto_schedule_roadmap(db, user, roadmap, [], datetime(2026, 12, 21, tzinfo=UTC))
    assert captured == {"weekly_minutes": 360, "max_daily": 90}


def test_auto_schedule_rolls_back_on_error(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("planner unavailable")

    monkeypatch.setattr(routes_core, "plan_roadmap", boom)
    db = MagicMock()
    user = SimpleNamespace(weekly_hours=4, max_daily_minutes=60)
    roadmap = SimpleNamespace(id="rm-3")
    routes_core._auto_schedule_roadmap(db, user, roadmap, [], datetime(2026, 12, 21, tzinfo=UTC))
    db.rollback.assert_called_once()
