"""Which feature an LLM call was made for, so its cost can be reported by feature (#433).

A request names its feature with ``metered_feature``; every provider call made while it
is open adds its tokens and cost to that meter. Only the innermost feature counts a call,
and ``untracked`` hides calls that are billed elsewhere (a source search keeps its own
cost on the search log). Pure domain code (ADR 003): the backend stores the meter.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field

from app.llm.base import LLMResult

__all__ = ["UsageMeter", "metered_feature", "metered_worker", "record_usage", "untracked"]


@dataclass
class UsageMeter:
    feature: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, result: LLMResult) -> None:
        with self._lock:
            self.calls += 1
            self.input_tokens += result.input_tokens
            self.output_tokens += result.output_tokens
            self.cost_usd += result.cost_usd


_ACTIVE: ContextVar[UsageMeter | None] = ContextVar("llm_usage_meter", default=None)


@contextmanager
def metered_feature(feature: str) -> Iterator[UsageMeter]:
    meter = UsageMeter(feature)
    token = _ACTIVE.set(meter)
    try:
        yield meter
    finally:
        _ACTIVE.reset(token)


@contextmanager
def untracked() -> Iterator[None]:
    token = _ACTIVE.set(None)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def metered_worker(work: Callable) -> Callable:
    """``work`` for a thread pool: pool threads do not inherit the open meter (#625)."""
    context = copy_context()
    return lambda *args: context.copy().run(work, *args)


def record_usage(result: LLMResult) -> LLMResult:
    """Called by provider adapters once the provider answered, even with an unusable answer."""
    meter = _ACTIVE.get()
    if meter is not None:
        meter.add(result)
    return result
