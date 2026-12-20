"""Replay a stored answer to the same request, so retrying costs no provider quota."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable

from app.llm.base import LLMClient, LLMResult


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (TypeError, ValueError):
        return False
    return True


class CachedLLM(LLMClient):
    """Wraps a client; an identical request (provider, prompt, options, PDF) is answered from
    ``load`` instead of the provider, and every new answer is handed to ``save``.

    The free Gemini tier allows about 20 calls a day, so re-parsing the same syllabus
    after a failed confirm must not spend another one (#556).
    """

    def __init__(
        self,
        inner: LLMClient,
        load: Callable[[str], str | None],
        save: Callable[[str, str], None],
        *,
        before_miss: Callable[[], None] | None = None,
    ):
        self.inner = inner
        self.load = load
        self.save = save
        self.before_miss = before_miss

    def complete(self, prompt: str, **options) -> LLMResult:
        key = self.key(prompt, options)
        text = self.load(key)
        if isinstance(text, str):
            return LLMResult(text, 0, 0, 0.0)
        if self.before_miss is not None:
            self.before_miss()
        result = self.inner.complete(prompt, **options)
        if _is_json(result.text):  # a cut-off or malformed answer is asked for again
            self.save(key, result.text)
        return result

    def key(self, prompt: str, options: dict) -> str:
        from app.llm.telemetry import unwrap_client

        base = unwrap_client(self.inner)
        pdf = options.get("pdf")
        request = {
            "kind": "llm_cache_v1",
            "client": type(base).__name__,
            "models": tuple(getattr(base, "models", ()) or ()),
            "thinking": getattr(base, "thinking", None),
            "prompt": prompt,
            "options": {k: v for k, v in options.items() if k not in {"pdf", "timeout_ms"}},
            "pdf": hashlib.sha256(pdf).hexdigest() if pdf else None,
        }
        return hashlib.sha256(json.dumps(request, sort_keys=True, default=str).encode()).hexdigest()
