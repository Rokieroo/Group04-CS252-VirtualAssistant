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
    ):
        self.inner = inner
        self.load = load
        self.save = save

    def complete(self, prompt: str, **options) -> LLMResult:
        key = self.key(prompt, options)
        if (text := self.load(key)) is not None:
            return LLMResult(text, 0, 0, 0.0)
        result = self.inner.complete(prompt, **options)
        if _is_json(result.text):  # a cut-off or malformed answer is asked for again
            self.save(key, result.text)
        return result

    def key(self, prompt: str, options: dict) -> str:
        pdf = options.get("pdf")
        request = {
            "client": type(self.inner).__name__,
            "prompt": prompt,
            "options": {k: v for k, v in options.items() if k not in {"pdf", "timeout_ms"}},
            "pdf": hashlib.sha256(pdf).hexdigest() if pdf else None,
        }
        return hashlib.sha256(json.dumps(request, sort_keys=True, default=str).encode()).hexdigest()
