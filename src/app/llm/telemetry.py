"""Shared LLM provider telemetry and live-key fallback diagnostics (#327).

Pure domain helpers (ADR 003: no FastAPI/Starlette imports). Keeps `provider`
("llm" | "offline") and granular `fallback_reason` codes consistent across the
AI pipeline and emits a structured WARNING whenever a live LLM key is configured
but execution degrades to an offline path.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Literal

from app.llm.base import LLMClient, RetryableError
from app.llm.cached import CachedLLM
from app.llm.fake import FakeLLM
from app.llm.metered import MeteredLLM

log = logging.getLogger("app.llm")

ProviderKind = Literal["llm", "offline"]

__all__ = [
    "ProviderKind",
    "can_invoke_llm",
    "classify_llm_error",
    "configured_provider",
    "is_live_client",
    "live_llm_configured",
    "unwrap_client",
    "warn_live_fallback",
]


def configured_provider() -> str:
    """Normalized LLM_PROVIDER env value (defaults to 'fake')."""
    return os.environ.get("LLM_PROVIDER", "fake").strip().lower() or "fake"


def live_llm_configured() -> bool:
    """True when a non-fake LLM provider and non-empty LLM_API_KEY are set."""
    return configured_provider() != "fake" and bool(
        os.environ.get("LLM_API_KEY", "").strip()
    )


def unwrap_client(llm: LLMClient | None) -> LLMClient | None:
    """Peel MeteredLLM and CachedLLM wrappers to inspect the underlying client."""
    current = llm
    while isinstance(current, MeteredLLM | CachedLLM):
        current = current.inner
    return current


def is_live_client(llm: LLMClient | None) -> bool:
    """True when ``llm`` is a real provider adapter (or non-FakeLLM test stub)."""
    inner = unwrap_client(llm)
    return inner is not None and not isinstance(inner, FakeLLM)


def can_invoke_llm(llm: LLMClient | None) -> bool:
    """True for live clients and explicitly scripted/subclassed FakeLLM test doubles.

    Plain ``FakeLLM()`` (the default when ``LLM_PROVIDER=fake``) returns empty ``"{}"``
    and is skipped on optional enrichment paths to avoid wasted offline calls.
    """
    inner = unwrap_client(llm)
    if inner is None:
        return False
    return not (type(inner) is FakeLLM and not inner.responses)


def classify_llm_error(exc: Exception) -> str:
    """Map an LLM/parsing exception into a stable machine-readable fallback_reason."""
    if isinstance(exc, RetryableError):
        message = str(exc).lower()
        if "429" in message or "quota" in message or "rate limit" in message or "rate_limit" in message:
            return "provider_rate_limit"
        if "timeout" in message or "timed out" in message:
            return "provider_timeout"
        return "provider_unavailable"
    if isinstance(exc, json.JSONDecodeError) or (
        isinstance(exc, ValueError) and "json" in str(exc).lower()
    ):
        return "invalid_json"
    return "provider_unavailable"


def warn_live_fallback(step: str, reason: str, **meta: object) -> None:
    """Log a structured warning when a live key is configured yet a step runs offline."""
    if not live_llm_configured():
        return
    extra = "".join(f" {key}={value}" for key, value in sorted(meta.items()) if value is not None)
    log.warning(
        "llm_fallback step=%s reason=%s configured_provider=%s%s",
        step,
        reason,
        configured_provider(),
        extra,
    )
