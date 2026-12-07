"""Pure domain unit tests for roadmap personalization (#331)."""
from __future__ import annotations

import json
import logging

from app.llm import LLMResult, RetryableError
from app.roadmap.personalize import (
    PersonalizeInput,
    StageSnapshot,
    _effective_budget_minutes,
    _validate_changes,
    propose_personalization,
)


class _StubLiveClient:
    """Non-FakeLLM stub so telemetry.is_live_client() treats it as a live client."""

    def __init__(self, *, text: str = "{}", exc: Exception | None = None) -> None:
        self._text = text
        self._exc = exc

    def complete(self, prompt: str, **kwargs) -> LLMResult:
        if self._exc is not None:
            raise self._exc
        return LLMResult(
            text=self._text,
            input_tokens=10,
            output_tokens=20,
            cost_usd=0.0,
        )


def _sample_input(
    *,
    stages: list[StageSnapshot] | None = None,
    weekly_hours: float = 4.0,
    current_level: str = "intermediate",
    target_goal: str = "Build fluency",
) -> PersonalizeInput:
    return PersonalizeInput(
        course_title="Data Structures & Algorithms",
        stages=stages
        or [
            StageSnapshot(
                node_id="n1",
                title="Big-O Notation",
                kind="topic",
                week=1,
                duration_minutes=90,
                known=None,
            ),
            StageSnapshot(
                node_id="n2",
                title="Linked Lists",
                kind="topic",
                week=1,
                duration_minutes=90,
                known=None,
            ),
        ],
        weekly_hours=weekly_hours,
        target_goal=target_goal,
        current_level=current_level,  # type: ignore[arg-type]
    )


def test_live_client_errors_and_invalid_json_fall_back_without_typeerror(
    monkeypatch, caplog
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-live-key")
    inp = _sample_input()

    with caplog.at_level(logging.WARNING, logger="app.llm"):
        rate_prop = propose_personalization(
            inp, llm=_StubLiveClient(exc=RetryableError("429 quota exceeded"))
        )
        json_prop = propose_personalization(inp, llm=_StubLiveClient(text="not-valid-json"))
        empty_prop = propose_personalization(
            inp, llm=_StubLiveClient(text=json.dumps({"summary": "ok", "changes": []}))
        )

    assert rate_prop.provider == "offline"
    assert rate_prop.fallback_reason == "provider_rate_limit"
    assert json_prop.provider == "offline"
    assert json_prop.fallback_reason == "invalid_json"
    assert empty_prop.provider == "offline"
    assert empty_prop.fallback_reason == "invalid_llm_output"

    messages = [rec.getMessage() for rec in caplog.records]
    assert any("step=roadmap_personalize reason=provider_rate_limit" in m for m in messages)
    assert any("step=roadmap_personalize reason=invalid_json" in m for m in messages)
    assert any("step=roadmap_personalize reason=invalid_llm_output" in m for m in messages)


def test_validate_changes_filters_unusable_to_values_per_action() -> None:
    valid_ids = {"n1", "n2"}
    raw = [
        # Valid cases across all 5 actions
        {"node_id": "n1", "action": "skip_known", "to_value": True, "reason": "Already mastered"},
        {"node_id": "n2", "action": "skip_known", "to_value": "learner", "reason": "Self-marked"},
        {"node_id": "n1", "action": "adjust_minutes", "to_value": 45, "reason": "Fits week"},
        {
            "node_id": "n1",
            "action": "add_foundation",
            "to_value": {"title": "Math Warmup", "duration_minutes": 30},
            "reason": "Need prep",
        },
        {"node_id": "n2", "action": "add_foundation", "to_value": {"duration_minutes": 25}, "reason": "Prep"},
        {
            "node_id": "n1",
            "action": "split_week",
            "to_value": {"part_minutes": 45, "next_week": 2},
            "reason": "Too heavy",
        },
        {"node_id": "n1", "action": "reorder_within_week", "to_value": 2, "reason": "Reorder"},
        {"node_id": "n2", "action": "reorder_within_week", "to_value": {"position": 1}, "reason": "First"},
        {"node_id": "n2", "action": "reorder_within_week", "to_value": {"order": 2}, "reason": "Second"},
        # Unusable skip_known
        {"node_id": "n1", "action": "skip_known", "to_value": False, "reason": "Invalid bool"},
        {"node_id": "n1", "action": "skip_known", "to_value": 1, "reason": "Int not bool"},
        {"node_id": "n1", "action": "skip_known", "to_value": "bogus", "reason": "Bad string"},
        # Unusable adjust_minutes
        {"node_id": "n1", "action": "adjust_minutes", "to_value": True, "reason": "Bool not int"},
        {"node_id": "n1", "action": "adjust_minutes", "to_value": 10, "reason": "Too short"},
        {"node_id": "n1", "action": "adjust_minutes", "to_value": 601, "reason": "Too long"},
        {"node_id": "n1", "action": "adjust_minutes", "to_value": "45", "reason": "String"},
        # Unusable add_foundation
        {"node_id": "n1", "action": "add_foundation", "to_value": {}, "reason": "Empty dict"},
        {"node_id": "n1", "action": "add_foundation", "to_value": {"title": "  ", "duration_minutes": 30}, "reason": "Blank title"},
        {"node_id": "n1", "action": "add_foundation", "to_value": {"duration_minutes": 10}, "reason": "Too short"},
        {"node_id": "n1", "action": "add_foundation", "to_value": {"duration_minutes": True}, "reason": "Bool"},
        # Unusable split_week
        {"node_id": "n1", "action": "split_week", "to_value": {"part_minutes": 15, "next_week": 2}, "reason": "Part too short"},
        {"node_id": "n1", "action": "split_week", "to_value": {"part_minutes": 30, "next_week": 0}, "reason": "Bad week"},
        {"node_id": "n1", "action": "split_week", "to_value": {"part_minutes": True, "next_week": 2}, "reason": "Bool"},
        # Unusable reorder_within_week (including moving weeks!)
        {"node_id": "n1", "action": "reorder_within_week", "to_value": {"week": 2}, "reason": "Moves week"},
        {"node_id": "n1", "action": "reorder_within_week", "to_value": {"position": 1, "week": 2}, "reason": "Moves week"},
        {"node_id": "n1", "action": "reorder_within_week", "to_value": 0, "reason": "Non-positive"},
        {"node_id": "n1", "action": "reorder_within_week", "to_value": True, "reason": "Bool"},
        {"node_id": "n1", "action": "reorder_within_week", "to_value": {"position": 0}, "reason": "Zero pos"},
    ]

    validated = _validate_changes(raw, valid_ids)
    assert len(validated) == 9
    assert [c.action for c in validated] == [
        "skip_known",
        "skip_known",
        "adjust_minutes",
        "add_foundation",
        "add_foundation",
        "split_week",
        "reorder_within_week",
        "reorder_within_week",
        "reorder_within_week",
    ]


def test_propose_preserves_valid_numeric_changes_and_falls_back_when_none_remain(
    monkeypatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-live-key")
    inp = _sample_input()

    mixed_payload = {
        "summary": "Mixed response",
        "changes": [
            {"node_id": "n1", "action": "reorder_within_week", "to_value": {"week": 3}, "reason": "Move week"},
            {"node_id": "n2", "action": "adjust_minutes", "to_value": 60, "reason": "Trimmed to 60 min"},
        ],
    }
    mixed_prop = propose_personalization(
        inp, llm=_StubLiveClient(text=json.dumps(mixed_payload))
    )
    assert mixed_prop.provider == "llm"
    assert len(mixed_prop.changes) == 1
    assert mixed_prop.changes[0].action == "adjust_minutes"
    assert mixed_prop.changes[0].to_value == 60

    all_invalid_payload = {
        "summary": "All unusable",
        "changes": [
            {"node_id": "n1", "action": "skip_known", "to_value": False, "reason": "Nope"},
            {"node_id": "n2", "action": "adjust_minutes", "to_value": 5, "reason": "Too small"},
        ],
    }
    fallback_prop = propose_personalization(
        inp, llm=_StubLiveClient(text=json.dumps(all_invalid_payload))
    )
    assert fallback_prop.provider == "offline"
    assert fallback_prop.fallback_reason == "invalid_llm_output"
    assert fallback_prop.changes


def test_offline_week_adjustment_fits_multi_topic_week_or_marks_partial() -> None:
    # Case 1: Two topics (120 + 90 = 210 min) with 2h (120 min) budget -> both reduced to 60 (total 120)
    fit_inp = _sample_input(
        stages=[
            StageSnapshot("t1", "Arrays", "topic", week=1, duration_minutes=120, known=None),
            StageSnapshot("t2", "Stacks", "topic", week=1, duration_minutes=90, known=None),
        ],
        weekly_hours=2.0,
        current_level="intermediate",
    )
    fit_prop = propose_personalization(fit_inp)
    fit_adj = [c for c in fit_prop.changes if c.action == "adjust_minutes"]
    assert {c.node_id: c.to_value for c in fit_adj} == {"t1": 60, "t2": 60}
    assert all("fits week 1" in c.reason.lower() for c in fit_adj)

    # Case 2: Three 60-min topics (180 min) with 1h (60 min) budget -> floor 25 min each = 75 min > 60
    partial_inp = _sample_input(
        stages=[
            StageSnapshot("t1", "Sets", "topic", week=1, duration_minutes=60, known=None),
            StageSnapshot("t2", "Maps", "topic", week=1, duration_minutes=60, known=None),
            StageSnapshot("t3", "Trees", "topic", week=1, duration_minutes=60, known=None),
        ],
        weekly_hours=1.0,
        current_level="intermediate",
    )
    partial_prop = propose_personalization(partial_inp)
    partial_adj = [c for c in partial_prop.changes if c.action == "adjust_minutes"]
    assert {c.node_id: c.to_value for c in partial_adj} == {"t1": 25, "t2": 25, "t3": 25}
    assert all("partially reduces" in c.reason.lower() for c in partial_adj)
    assert all("still exceeds" in c.reason.lower() for c in partial_adj)
    assert all("fits week" not in c.reason.lower() for c in partial_adj)


def test_sub_hour_budget_preserved_and_reports_partial_when_floors_exceed() -> None:
    half_hour_inp = _sample_input(
        stages=[
            StageSnapshot("t1", "Queues", "topic", week=1, duration_minutes=60, known=None),
        ],
        weekly_hours=0.5,
        current_level="intermediate",
    )
    assert _effective_budget_minutes(half_hour_inp) == 30

    avail_capped_inp = PersonalizeInput(
        course_title="Data Structures & Algorithms",
        stages=half_hour_inp.stages,
        weekly_hours=4.0,
        availability_hours=0.5,
        target_goal="Build fluency",
        current_level="intermediate",
    )
    assert _effective_budget_minutes(avail_capped_inp) == 30

    fit_prop = propose_personalization(half_hour_inp)
    fit_adj = [c for c in fit_prop.changes if c.action == "adjust_minutes"]
    assert len(fit_adj) == 1
    assert fit_adj[0].to_value == 30
    assert "30 min" in fit_adj[0].reason
    assert "fits week 1" in fit_adj[0].reason.lower()

    # Two 60-min topics (120 min) with 0.5h (30 min) budget hit 25-min floor each = 50 min > 30 min
    partial_inp = _sample_input(
        stages=[
            StageSnapshot("t1", "Queues", "topic", week=1, duration_minutes=60, known=None),
            StageSnapshot("t2", "Heaps", "topic", week=1, duration_minutes=60, known=None),
        ],
        weekly_hours=0.5,
        current_level="intermediate",
    )
    partial_prop = propose_personalization(partial_inp)
    partial_adj = [c for c in partial_prop.changes if c.action == "adjust_minutes"]
    assert {c.node_id: c.to_value for c in partial_adj} == {"t1": 25, "t2": 25}
    assert all("partially reduces" in c.reason.lower() for c in partial_adj)
    assert all("still exceeds your 30 min weekly budget" in c.reason.lower() for c in partial_adj)


def test_focus_node_with_pending_split_week_skips_conflicting_adjust_minutes() -> None:
    inp = _sample_input(
        stages=[
            StageSnapshot("t1", "Arrays", "topic", week=1, duration_minutes=60, known=None),
            StageSnapshot("t2", "Trees", "topic", week=2, duration_minutes=120, known=None),
        ],
        weekly_hours=1.5,
        current_level="basic",
        target_goal="Prepare for Midterm Exam",
    )
    prop = propose_personalization(inp)
    t2_changes = [c for c in prop.changes if c.node_id == "t2"]
    assert [c.action for c in t2_changes] == ["split_week"]
    assert t2_changes[0].to_value == {"part_minutes": 60, "next_week": 3}


def test_skip_known_rejects_non_topic_in_validation_and_offline_candidates(
    monkeypatch,
) -> None:
    valid_ids = {"t1", "m1"}
    raw = [
        {"node_id": "t1", "action": "skip_known", "to_value": True, "reason": "Topic mastered"},
        {"node_id": "m1", "action": "skip_known", "to_value": True, "reason": "Milestone mastered"},
        {"node_id": "m1", "action": "adjust_minutes", "to_value": 45, "reason": "Shorter exam prep"},
    ]
    validated = _validate_changes(raw, valid_ids, topic_node_ids={"t1"})
    assert [(c.node_id, c.action) for c in validated] == [
        ("t1", "skip_known"),
        ("m1", "adjust_minutes"),
    ]

    # LLM path rejects skip_known on a milestone node
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-live-key")
    milestone_only_inp = _sample_input(
        stages=[
            StageSnapshot(
                node_id="m1",
                title="Midterm Exam",
                kind="milestone",
                week=1,
                duration_minutes=90,
                known=None,
                mastery=0.95,
            )
        ],
        weekly_hours=4.0,
        current_level="advanced",
    )
    llm_payload = {
        "summary": "Skip milestone",
        "changes": [
            {"node_id": "m1", "action": "skip_known", "to_value": True, "reason": "High mastery"},
        ],
    }
    llm_prop = propose_personalization(
        milestone_only_inp,
        llm=_StubLiveClient(text=json.dumps(llm_payload)),
    )
    assert llm_prop.provider == "offline"
    assert llm_prop.fallback_reason == "invalid_llm_output"
    assert not any(c.action == "skip_known" for c in llm_prop.changes)

    # Offline candidate loop excludes non-topic stages for skip_known
    offline_prop = propose_personalization(
        PersonalizeInput(
            course_title="Data Structures & Algorithms",
            stages=milestone_only_inp.stages,
            weekly_hours=4.0,
            target_goal="High score",
            current_level="advanced",
            diagnostic_known_titles=("Midterm Exam",),
        )
    )
    assert not any(c.action == "skip_known" for c in offline_prop.changes)
