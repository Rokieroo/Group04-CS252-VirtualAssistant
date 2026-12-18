"""Regression tests for the AI audit fixes in issue #526."""

from types import SimpleNamespace

import httpx
import pytest

from app.companion import CompanionContext
from app.db import get_database_url, psycopg_url
from app.llm import LLMClient, embeddings
from app.llm.embeddings import GeminiEmbeddingEncoder
from app.llm.gemini import GeminiClient
from app.vetting.judge import FAILED, judge_outcome
from assistant.backend import config as backend_config
from assistant.backend.config import Settings

LESSON = "Recursion needs a base case. Exercise: trace fib(4) by hand."


class BrokenLLM(LLMClient):
    """A provider that fails with an error the judge did not list before #526."""

    def __init__(self, error):
        self.error = error

    def complete(self, prompt, **kwargs):
        raise self.error


@pytest.mark.parametrize("error", [RuntimeError("safety block"), KeyError("candidates")])
def test_any_llm_error_marks_one_page_failed_instead_of_raising(error):
    verdict, reason = judge_outcome(BrokenLLM(error), LESSON, title="Recursion")
    assert verdict == FAILED
    assert reason == "provider_unavailable"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgres://u:p@db:5432/app", "postgresql+psycopg://u:p@db:5432/app"),
        ("postgresql://u:p@db/app", "postgresql+psycopg://u:p@db/app"),
        ("postgresql+psycopg://u:p@db/app", "postgresql+psycopg://u:p@db/app"),
        ("sqlite:///./local.db", "sqlite:///./local.db"),
    ],
)
def test_postgres_urls_use_psycopg3(monkeypatch, given, expected):
    assert psycopg_url(given) == expected
    monkeypatch.setenv("DATABASE_URL", given)
    assert get_database_url() == expected


def test_gemini_client_needs_a_model():
    with pytest.raises(ValueError, match="at least one model"):
        GeminiClient("test-key", [])


def test_k12_context_cannot_use_girlfriend_mode():
    values = {
        "name": "An",
        "timezone": "Asia/Ho_Chi_Minh",
        "mood": "neutral",
        "personality": "warm",
        "weekly_progress": {},
        "account_level": "k12",
    }
    CompanionContext(mode="buddy", **values)
    with pytest.raises(ValueError, match="k12"):
        CompanionContext(mode="girlfriend", **values)


class SDK:
    def __init__(self):
        self.models = self

    def embed_content(self, **options):
        vectors = [SimpleNamespace(values=[3.0, 4.0]) for _ in options["contents"]]
        return SimpleNamespace(embeddings=vectors)


def test_embedding_cache_stays_bounded_and_keeps_what_the_call_needs(monkeypatch):
    monkeypatch.setattr(embeddings, "MAX_CACHED", 5)
    encoder = GeminiEmbeddingEncoder(client=SDK())
    encoder.prepare([f"old {i}" for i in range(5)])
    encoder.prepare(["old 4", "new 1", "new 2"])
    assert len(encoder.cache) == 5
    assert encoder.encode("old 4") == [0.6, 0.8]
    assert encoder.encode("new 2") == [0.6, 0.8]
    assert "old 0" not in encoder.cache


def test_embedding_cache_is_not_evicted_when_embed_call_fails(monkeypatch):
    class FailingAfterWarmupSDK:
        def __init__(self):
            self.models = self
            self.fail = False

        def embed_content(self, **options):
            if self.fail:
                raise httpx.ReadTimeout("transient error")
            vectors = [SimpleNamespace(values=[3.0, 4.0]) for _ in options["contents"]]
            return SimpleNamespace(embeddings=vectors)

    monkeypatch.setattr(embeddings, "MAX_CACHED", 3)
    sdk = FailingAfterWarmupSDK()
    encoder = GeminiEmbeddingEncoder(client=sdk)
    encoder.prepare(["old 0", "old 1", "old 2"])
    before = dict(encoder.cache)

    sdk.fail = True
    with pytest.raises(RuntimeError, match="embedding_unavailable"):
        encoder.prepare(["new 1", "new 2"])

    assert encoder.cache == before


def test_embedding_cache_uses_lru_recency_when_evicting(monkeypatch):
    monkeypatch.setattr(embeddings, "MAX_CACHED", 3)
    encoder = GeminiEmbeddingEncoder(client=SDK())
    encoder.prepare(["old 0", "old 1", "old 2"])
    # Touch the oldest entry so "old 1" becomes the least-recently-used key.
    encoder.prepare(["old 0"])
    encoder.prepare(["new 1"])

    assert list(encoder.cache) == ["old 2", "old 0", "new 1"]
    assert "old 0" in encoder.cache
    assert "old 1" not in encoder.cache


def test_embedding_inconsistent_dimensions_raises_and_preserves_cache():
    class ChangingDimSDK:
        def __init__(self, responses):
            self.models = self
            self._responses = iter(responses)

        def embed_content(self, **options):
            vectors = [SimpleNamespace(values=v) for v in next(self._responses)]
            return SimpleNamespace(embeddings=vectors)

    # Mismatch within a single initial batch
    in_batch = GeminiEmbeddingEncoder(
        client=ChangingDimSDK([[[3.0, 4.0], [1.0, 0.0, 0.0]]])
    )
    with pytest.raises(ValueError, match="inconsistent_embedding_dimensions"):
        in_batch.prepare(["a", "b"])
    assert in_batch.cache == {}

    # Mismatch against already-cached vectors leaves existing cache untouched
    across_calls = GeminiEmbeddingEncoder(
        client=ChangingDimSDK([[[3.0, 4.0]], [[1.0, 0.0, 0.0]]])
    )
    across_calls.prepare(["cached"])
    with pytest.raises(ValueError, match="inconsistent_embedding_dimensions"):
        across_calls.prepare(["mismatched"])
    assert list(across_calls.cache) == ["cached"]


def test_settings_from_env_normalizes_postgres_url_via_app_db(monkeypatch):
    monkeypatch.setattr(backend_config, "load_dotenv", lambda: None)
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@db:5432/app")
    for suffix in ("API_KEY", "MODEL", "BASE_URL", "TIMEOUT_SECONDS"):
        monkeypatch.delenv("COMPANION_LLM_" + suffix, raising=False)

    assert backend_config.psycopg_url is psycopg_url
    assert Settings.from_env().database_url == "postgresql+psycopg://u:p@db:5432/app"
