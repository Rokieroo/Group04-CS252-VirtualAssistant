"""Google Gemini adapter. The only file allowed to import the google-genai SDK."""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from app.llm.base import LLMClient, LLMResult, ModelNotFoundError, RetryableError
from app.llm.usage import record_usage

log = logging.getLogger("app.llm")

TIMEOUT_MS = 90_000  # a slower call counts as a failure, so the next model gets a turn
INTERACTIVE_TIMEOUT_MS = 25_000  # tighter budget for user-facing interactive calls
RETRY_DELAYS = (1, 3)  # seconds before retry 1 and retry 2
MAX_WAIT = 60  # a longer server-requested wait is a daily quota: retrying now cannot succeed
# USD per 1M tokens (input, output).
# shortcut: unknown models log cost 0, add their price here when the team switches model.
PRICES = {
    "gemini-3.8-flash": (0.75, 3.75),  # standard tier, Oct 2026
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.1-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-flash": (0.075, 0.30),
}

__all__ = ["INTERACTIVE_TIMEOUT_MS", "GeminiClient", "ModelNotFoundError", "RetryableError"]


_ModelNotFound = ModelNotFoundError


def _retry_after(error, *, now: datetime | None = None) -> float | None:
    """Seconds from Gemini RetryInfo details or HTTP Retry-After header (numeric or HTTP-date)."""
    details = error.details.get("error", {}).get("details", []) if isinstance(error.details, dict) else []
    for detail in details:
        if str(detail.get("@type", "")).endswith("RetryInfo"):
            try:
                delay = float(str(detail.get("retryDelay", "")).rstrip("s"))
                return max(0.0, delay) if math.isfinite(delay) else None
            except ValueError:
                return None
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            raw_str = str(raw).strip()
            if not raw_str:
                return None
            try:
                delay = float(raw_str)
                return max(0.0, delay) if math.isfinite(delay) else None
            except ValueError:
                pass
            try:
                dt = parsedate_to_datetime(raw_str)
            except (TypeError, ValueError, IndexError):
                return None
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                current = now if now is not None else datetime.now(UTC)
                return max(0.0, (dt - current).total_seconds())
    return None


class GeminiClient(LLMClient):
    def __init__(
        self,
        api_key: str,
        models: list[str],
        thinking: str | None = None,
        *,
        timeout_ms: int = TIMEOUT_MS,
    ):
        if not models:
            raise ValueError("GeminiClient needs at least one model")
        self.api_key = api_key
        self.models = list(models)  # in priority order; the next one is used when one fails
        self.thinking = thinking  # e.g. "MINIMAL" for plain extraction; None = model default
        self.timeout_ms = timeout_ms if timeout_ms > 0 else TIMEOUT_MS
        self._client = None  # created on first call so tests never need the SDK
        self._lock = threading.Lock()  # callers may share one client across threads
        self._cooldown_until: dict[str, float] = {}

    def complete(self, prompt: str, *, system: str = "", json_schema: dict | None = None,
                 max_tokens: int = 1024, temperature: float = 0.2,
                 pdf: bytes | None = None, timeout_ms: int | None = None) -> LLMResult:
        if timeout_ms is not None and timeout_ms <= 0:
            timeout_ms = None
        start = time.monotonic()
        with self._lock:
            all_models = list(self.models)
            models = [m for m in all_models if start >= self._cooldown_until.get(m, 0.0)]
            if not models:
                models = sorted(all_models, key=lambda m: self._cooldown_until.get(m, 0.0))
        last_transient: RetryableError | None = None
        for model in models:
            last = model == models[-1]
            try:
                # Only the last model retries: any other hands over at once (overload, timeout).
                args = (prompt, system, json_schema, max_tokens, temperature, pdf)
                if timeout_ms is not None:
                    args = (*args, timeout_ms)
                text, input_tokens, output_tokens = self._with_retries(model, last, *args)
                break
            except RetryableError as e:
                if isinstance(e, ModelNotFoundError):  # missing model: skip permanently
                    with self._lock:
                        if model in self.models and len(self.models) > 1:
                            self.models.remove(model)
                        now_mono = time.monotonic()
                        cooling = [
                            self._cooldown_until[m] - now_mono
                            for m in self.models
                            if m != model and self._cooldown_until.get(m, 0.0) > now_mono
                        ]
                    remaining_cooldown = max(0.0, min(cooling)) if cooling else None
                    if last:
                        if last_transient is not None:
                            raise last_transient from e
                        if remaining_cooldown is not None:
                            raise RetryableError(
                                f"Gemini model {model} not found; other models cooling down",
                                retry_after=remaining_cooldown,
                            ) from e
                        raise
                else:
                    last_transient = e
                    if last:
                        raise
                    if (e.retry_after or 0) > MAX_WAIT:  # temporary quota/backoff: cool down
                        with self._lock:
                            self._cooldown_until[model] = time.monotonic() + float(e.retry_after)
                log.warning("provider=gemini model=%s unavailable (%s), trying the next model",
                            model, e)
        in_price, out_price = PRICES.get(model, (0.0, 0.0))
        result = LLMResult(text, input_tokens, output_tokens,
                           (input_tokens * in_price + output_tokens * out_price) / 1_000_000)
        # Never log prompt or answer: they may contain student work.
        log.info("provider=gemini model=%s input_tokens=%d output_tokens=%d cost_usd=%.6f duration_ms=%d",
                 model, input_tokens, output_tokens, result.cost_usd,
                 (time.monotonic() - start) * 1000)
        recorded = record_usage(result)
        if json_schema is not None:
            try:
                json.loads(text)
            except json.JSONDecodeError as e:
                raise ValueError(f"Gemini returned invalid JSON: {e}") from e
        return recorded

    def _with_retries(self, model: str, retry: bool, *args) -> tuple[str, int, int]:
        for delay in ((*RETRY_DELAYS, None) if retry else (None,)):
            try:
                return self._generate(model, *args)
            except _ModelNotFound:
                raise
            except RetryableError as e:
                wait = max(delay or 0, e.retry_after or 0)
                if delay is None or wait > MAX_WAIT:
                    raise
                time.sleep(wait)
        raise AssertionError("unreachable")  # the last attempt returns or raises

    def _generate(self, model: str, prompt: str, system: str, json_schema: dict | None,
                  max_tokens: int, temperature: float, pdf: bytes | None,
                  timeout_ms: int | None = None) -> tuple[str, int, int]:
        import ssl

        import httpx
        import truststore
        from google import genai
        from google.genai import errors, types

        with self._lock:
            if self._client is None:
                # OS trust store, not certifi: antivirus/proxy TLS inspection on Windows
                # otherwise fails every call with CERTIFICATE_VERIFY_FAILED.
                verify = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                self._client = genai.Client(api_key=self.api_key, http_options=types.HttpOptions(
                    timeout=self.timeout_ms, client_args={"verify": verify}))
        effective_max_tokens = (
            min(max_tokens, 8192) if model.startswith(("gemini-1.5-", "gemini-2.0-")) else max_tokens
        )
        effective_timeout = self.timeout_ms if timeout_ms is None else timeout_ms
        config = types.GenerateContentConfig(
            system_instruction=system or None,
            max_output_tokens=effective_max_tokens,
            temperature=temperature,
            response_mime_type="application/json" if json_schema is not None else None,
            response_json_schema=json_schema,
            thinking_config=(types.ThinkingConfig(thinking_level=self.thinking)
                             if self.thinking else None),
            http_options=(
                types.HttpOptions(timeout=effective_timeout)
                if timeout_ms is not None
                else None
            ),
        )
        contents = ([types.Part.from_bytes(data=pdf, mime_type="application/pdf"), prompt]
                    if pdf is not None else prompt)
        try:
            resp = self._client.models.generate_content(model=model, contents=contents, config=config)
        except errors.APIError as e:
            if e.code == 404:
                raise _ModelNotFound("Gemini model unavailable (HTTP 404)") from e
            if e.code == 429 or (e.code is not None and e.code >= 500):
                raise RetryableError(f"Gemini HTTP {e.code}", _retry_after(e)) from e
            raise
        except httpx.TransportError as e:
            raise RetryableError(f"Gemini network error: {type(e).__name__}: {e}") from e
        usage = getattr(resp, "usage_metadata", None)
        # Thinking tokens are billed as output.
        output_tokens = (
            (getattr(usage, "candidates_token_count", 0) or 0)
            + (getattr(usage, "thoughts_token_count", 0) or 0)
        ) if usage else 0
        prompt_tokens = (getattr(usage, "prompt_token_count", 0) or 0) if usage else 0
        return (resp.text or "", prompt_tokens, output_tokens)
