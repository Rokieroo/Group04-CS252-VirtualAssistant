"""Regression tests for the AI audit fixes in issue #526."""

from types import SimpleNamespace

import pytest

import app.llm.embeddings as embeddings
from app.companion import CompanionContext
from app.db import get_database_url, psycopg_url
from app.llm import LLMClient
from app.llm.embeddings import GeminiEmbeddingEncoder
from app.llm.gemini import GeminiClient
from app.vetting.judge import FAILED, judge_outcome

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
