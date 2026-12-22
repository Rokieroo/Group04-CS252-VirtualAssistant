"""Regression tests for AI/domain root-cause fixes in issue #641."""

from types import SimpleNamespace

import httpx
import pytest

from app.companion.offline import _progress_summary
from app.roadmap.builder import _drop_strict_cycles, allocate_linked_durations
from app.roadmap.nodes import Edge, NodeSpec
from app.syllabus.classifier import ClassificationResult
from app.syllabus.extract import _resolve_classification
from app.vetting.fetch import DomainThrottle, send_pinned


def test_nan_confidence_falls_back_instead_of_clamping_to_one():
    fallback = ClassificationResult(
        input_type="detailed_weekly",
        confidence=0.42,
        guidance_message="ok",
        reason="fallback",
    )
    _, conf, _, _ = _resolve_classification(
        {"_document_kind": "syllabus", "_input_type": "detailed_weekly", "_confidence": float("nan")},
        ["Week 1: Intro"],
        fallback,
    )
    assert conf == 0.42


def test_allocate_linked_durations_respects_within_term_cap():
    specs = [
        NodeSpec(id=f"t-{i}", kind="topic", title=f"Topic {i}", week=(i % 10) + 1)
        for i in range(150)
    ]
    updated = allocate_linked_durations(specs, credits=1.0, weekly_budget=180)
    total = sum(s.duration_minutes or 0 for s in updated)
    assert total <= 1800


def test_drop_strict_cycles_respects_min_confidence():
    edges = [
        Edge("a", "b", "strict", 0.5, "ab"),
        Edge("b", "a", "strict", 0.55, "ba"),
    ]
    result = _drop_strict_cycles(edges, ["a", "b"], min_confidence=0.4)
    assert len(result) == 1
    assert (result[0].parent, result[0].child) == ("b", "a")


def test_send_pinned_strips_userinfo_from_host_header():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["host"] = request.headers.get("Host")
        return httpx.Response(200, text="ok")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = send_pinned(
            client,
            "GET",
            httpx.URL("https://user:secret@example.com/page"),
            timeout=5.0,
            address="93.184.216.34",
        )
        resp.close()
    assert captured["host"] == "example.com"


def test_domain_throttle_evicts_expired_and_honors_deadline():
    now = [100.0]
    throttle = DomainThrottle(default=1.0, clock=lambda: now[0], sleep=lambda s: None)
    for i in range(4100):
        throttle._next[f"old-{i}.example"] = 50.0
    throttle.wait("fresh.example")
    assert len(throttle._next) == 1

    throttle.wait("slow.example")
    with pytest.raises(Exception, match="timeout"):
        throttle.wait("slow.example", deadline=now[0] + 0.1)


def test_offline_progress_summary_tolerates_missing_today_keys():
    summary = _progress_summary(
        SimpleNamespace(
            snapshot={"today": [{"status": "planned"}]},
        ),
        "en",
    )
    assert "Today:" in summary
