"""The only module that talks to an LLM vendor. Pick one with LLM_PROVIDER (see .env.example)."""
from __future__ import annotations

import os

from app.llm.base import LLMClient, LLMResult, ModelNotFoundError, RetryableError
from app.llm.cached import CachedLLM
from app.llm.fake import FakeLLM
from app.llm.metered import MeteredLLM
from app.llm.telemetry import (
    ProviderKind,
    can_invoke_llm,
    classify_llm_error,
    configured_provider,
    is_live_client,
    live_llm_configured,
    unwrap_client,
    warn_live_fallback,
)

# Tried in order: the next model is used when one is over quota or unavailable.
DEFAULT_GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")  # organise concepts
DEFAULT_VISION_MODELS = ("gemini-3.1-flash-lite",)  # read PDF pages as images

__all__ = [
    "CachedLLM",
    "FakeLLM",
    "LLMClient",
    "LLMResult",
    "MeteredLLM",
    "ModelNotFoundError",
    "ProviderKind",
    "RetryableError",
    "can_invoke_llm",
    "classify_llm_error",
    "configured_provider",
    "get_client",
    "get_vision_client",
    "is_live_client",
    "live_llm_configured",
    "unwrap_client",
    "warn_live_fallback",
]


def get_client() -> LLMClient:
    """Text work (concept organisation and output): LLM_MODEL, a comma list tried in order."""
    return _client("LLM_MODEL", DEFAULT_GEMINI_MODELS)


def get_vision_client() -> LLMClient:
    """Reads PDF pages visually (diagrams, tables, scans): LLM_VISION_MODEL, a comma list."""
    # Minimal thinking: it transcribes what it sees; reasoning is the concept model's job.
    return _client("LLM_VISION_MODEL", DEFAULT_VISION_MODELS, thinking="MINIMAL")


def _client(model_variable: str, default_models: tuple[str, ...],
            thinking: str | None = None) -> LLMClient:
    provider = os.environ.get("LLM_PROVIDER", "fake").strip().lower() or "fake"
    if provider == "fake":
        return FakeLLM()
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(f"Missing LLM_API_KEY (LLM_PROVIDER={provider}). Add the key to .env.")
    if provider == "gemini":
        from app.llm.gemini import GeminiClient

        models = [m.strip() for m in os.environ.get(model_variable, "").split(",") if m.strip()]
        return GeminiClient(api_key, models or list(default_models), thinking)
    raise ValueError(f"Unsupported LLM_PROVIDER: '{provider}'. Use: fake, gemini.")
