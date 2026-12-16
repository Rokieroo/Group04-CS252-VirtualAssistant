from types import SimpleNamespace

import pytest
from google.genai.errors import ClientError

from app.llm import FakeLLM, get_client, get_vision_client
from app.llm.gemini import GeminiClient, RetryableError, _retry_after


def test_fake_returns_first_match_and_counts_calls():
    llm = FakeLLM({"concept": '{"concepts": []}', "question": "Q1"})
    assert llm.complete("extract concept from page 3").text == '{"concepts": []}'
    assert llm.complete("no match here").text == "{}"
    assert llm.calls == 2


def test_get_client_fake(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    assert isinstance(get_client(), FakeLLM)


def test_get_client_missing_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="Missing LLM_API_KEY"):
        get_client()


def test_get_client_gemini(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    client = get_client()
    assert isinstance(client, GeminiClient)
    assert client.models == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]


def test_get_client_unknown_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    with pytest.raises(ValueError):
        get_client()


def _gemini(monkeypatch, *outcomes, models=("gemini-3.8-flash",)):
    """GeminiClient whose vendor call returns/raises the given outcomes in order, no network."""
    client = GeminiClient("test-key", list(models))
    client.called = []
    pending = list(outcomes)

    def fake_generate(model, *args):
        client.called.append(model)
        outcome = pending.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(client, "_generate", fake_generate)
    monkeypatch.setattr("app.llm.gemini.time.sleep", lambda s: None)
    return client


def test_gemini_bad_json_is_caught(monkeypatch):
    client = _gemini(monkeypatch, ("not json", 10, 5))
    with pytest.raises(ValueError, match="JSON"):
        client.complete("p", json_schema={"type": "object"})


def test_gemini_retries_then_succeeds(monkeypatch):
    client = _gemini(monkeypatch, RetryableError("429"), RetryableError("429"), ('{"ok": 1}', 1_000_000, 0))
    result = client.complete("p", json_schema={"type": "object"})
    assert result.text == '{"ok": 1}' and result.cost_usd == pytest.approx(0.75)


def test_gemini_gives_up_after_two_retries(monkeypatch):
    client = _gemini(monkeypatch, *[RetryableError("429")] * 3)
    with pytest.raises(RetryableError):
        client.complete("p")


def test_gemini_waits_as_long_as_the_server_asks(monkeypatch):
    client = _gemini(monkeypatch, RetryableError("429", retry_after=20), ("{}", 0, 0))
    slept = []
    monkeypatch.setattr("app.llm.gemini.time.sleep", slept.append)
    client.complete("p")
    assert slept == [20]


def test_gemini_does_not_retry_a_daily_quota(monkeypatch):
    client = _gemini(monkeypatch, RetryableError("429", retry_after=62322), ("{}", 0, 0))
    with pytest.raises(RetryableError):
        client.complete("p")


def test_retry_after_is_read_from_retry_info():
    info = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "62322s"}
    assert _retry_after(SimpleNamespace(details={"error": {"details": [info]}})) == 62322
    assert _retry_after(SimpleNamespace(details={"error": {"details": []}})) is None
    assert _retry_after(SimpleNamespace(details=None)) is None


def test_get_client_reads_a_model_priority_list(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", " a , b ")
    assert get_client().models == ["a", "b"]


def test_gemini_falls_back_and_skips_a_model_out_of_daily_quota(monkeypatch):
    quota = RetryableError("429", retry_after=62322)
    client = _gemini(monkeypatch, quota, ("{}", 0, 0), ("{}", 0, 0), models=("first", "second"))
    client.complete("p")
    client.complete("p")
    assert client.called == ["first", "second", "second"]


def test_gemini_hands_over_at_once_but_retries_the_last_model(monkeypatch):
    overloaded = RetryableError("503")
    client = _gemini(monkeypatch, *[overloaded] * 4, models=("first", "second"))
    with pytest.raises(RetryableError):
        client.complete("p")
    assert client.called == ["first"] + ["second"] * 3


@pytest.mark.parametrize("fallback_available", [True, False])
def test_gemini_skips_missing_models_without_retrying(monkeypatch, fallback_available):
    called = []

    def generate_content(*, model, **kwargs):
        called.append(model)
        if model == "first" or not fallback_available:
            raise ClientError(404, {"error": {"message": "Model not found"}})
        return SimpleNamespace(text="{}", usage_metadata=None)

    client = GeminiClient("test-key", ["first", "second"])
    client._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr("app.llm.gemini.time.sleep", lambda _: pytest.fail("unexpected retry"))
    if fallback_available:
        assert client.complete("p", json_schema={"type": "object"}).text == "{}"
    else:
        with pytest.raises(RetryableError, match="HTTP 404"):
            client.complete("p")
    assert called == ["first", "second"]


def test_vision_and_text_roles_use_their_own_models(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_VISION_MODEL", raising=False)
    vision, text = get_vision_client(), get_client()
    assert (vision.models, vision.thinking) == (["gemini-3.1-flash-lite"], "MINIMAL")
    assert (text.models, text.thinking) == (["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"], None)


def test_gemini_prices_support_flash_lite(monkeypatch):
    client = _gemini(monkeypatch, ('{"ok": 1}', 1_000_000, 1_000_000), models=("gemini-3.5-flash-lite",))
    res = client.complete("p", json_schema={"type": "object"})
    # 1.0M in * 0.10 + 1.0M out * 0.40 = 0.50
    assert res.cost_usd == pytest.approx(0.50)


def test_gemini_generate_handles_api_errors_transport_errors_and_usage(monkeypatch):
    import httpx
    from google.genai import errors

    from app.llm.gemini import GeminiClient

    calls = []

    class FakeModels:
        def __init__(self, outcome):
            self.outcome = outcome

        def generate_content(self, *, model, contents, config):
            calls.append((model, contents, config))
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    client = GeminiClient(api_key="test-key", models=("gemini-2.5-flash",), thinking="LOW")

    # Happy path with PDF + thinking tokens + prompt tokens
    usage = SimpleNamespace(prompt_token_count=12, candidates_token_count=8, thoughts_token_count=5)
    client._client = SimpleNamespace(models=FakeModels(SimpleNamespace(text="ok", usage_metadata=usage)))
    text, inp, out = client._generate("gemini-2.5-flash", "read", "sys", {"type": "object"}, 100, 0.2, b"%PDF")
    assert (text, inp, out) == ("ok", 12, 13)
    assert isinstance(calls[-1][1], list) and len(calls[-1][1]) == 2

    # 429 / 503 APIError becomes RetryableError; 400 APIError re-raises directly
    err_429 = errors.APIError(429, {"error": {"message": "quota"}}, None)
    client._client = SimpleNamespace(models=FakeModels(err_429))
    with pytest.raises(RetryableError, match="Gemini HTTP 429"):
        client._generate("gemini-2.5-flash", "p", "", None, 100, 0.0, None)

    err_400 = errors.APIError(400, {"error": {"message": "bad"}}, None)
    client._client = SimpleNamespace(models=FakeModels(err_400))
    with pytest.raises(errors.APIError):
        client._generate("gemini-2.5-flash", "p", "", None, 100, 0.0, None)

    # TransportError becomes RetryableError
    client._client = SimpleNamespace(models=FakeModels(httpx.ReadTimeout("timed out")))
    with pytest.raises(RetryableError, match="Gemini network error"):
        client._generate("gemini-2.5-flash", "p", "", None, 100, 0.0, None)


def test_retry_after_falls_back_to_http_header(monkeypatch):
    from datetime import UTC, datetime

    fixed_now = datetime(2026, 12, 10, 0, 0, 0, tzinfo=UTC)
    err = SimpleNamespace(details=None, response=SimpleNamespace(headers={"Retry-After": "12.5"}))
    assert _retry_after(err, now=fixed_now) == 12.5

    future_http_date = SimpleNamespace(
        details=None,
        response=SimpleNamespace(headers={"Retry-After": "Thu, 10 Dec 2026 00:00:30 GMT"}),
    )
    assert _retry_after(future_http_date, now=fixed_now) == 30.0

    past_http_date = SimpleNamespace(
        details=None,
        response=SimpleNamespace(headers={"Retry-After": "Wed, 09 Dec 2026 23:59:50 GMT"}),
    )
    assert _retry_after(past_http_date, now=fixed_now) == 0.0

    bad = SimpleNamespace(details=None, response=SimpleNamespace(headers={"retry-after": "not-a-number"}))
    assert _retry_after(bad, now=fixed_now) is None

    slept: list[float] = []
    client = GeminiClient("test-key", ["gemini-2.5-flash"])
    attempts = 0

    def fake_generate(*args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RetryableError("503", retry_after=_retry_after(future_http_date, now=fixed_now))
        return "{}", 0, 0

    monkeypatch.setattr(client, "_generate", fake_generate)
    monkeypatch.setattr("app.llm.gemini.time.sleep", slept.append)
    assert client.complete("p").text == "{}"
    assert slept == [30.0]


def test_gemini_temporary_cooldown_reinstates_model_after_expiry(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("app.llm.gemini.time.monotonic", lambda: clock[0])

    backoff = RetryableError("503", retry_after=120.0)
    client = _gemini(
        monkeypatch,
        backoff,
        ("{}", 0, 0),
        ("{}", 0, 0),
        ("{}", 0, 0),
        models=("first", "second"),
    )
    client.complete("p")
    clock[0] = 150.0  # still inside 120s cooldown (expires at 220.0)
    client.complete("p")
    clock[0] = 225.0  # cooldown expired -> "first" is tried again
    client.complete("p")
    assert client.called == ["first", "second", "second", "first"]


def test_gemini_generate_uses_32k_for_gemini3_and_clamps_legacy_models():
    configs = []

    class RecordingModels:
        def generate_content(self, *, model, contents, config):
            configs.append((model, config.max_output_tokens))
            return SimpleNamespace(text="{}", usage_metadata=None)

    client = GeminiClient("test-key", ["gemini-3.5-flash-lite", "gemini-2.0-flash"])
    client._client = SimpleNamespace(models=RecordingModels())
    client._generate("gemini-3.5-flash-lite", "p", "", None, 32768, 0.1, None)
    client._generate("gemini-2.0-flash", "p", "", None, 32768, 0.1, None)
    assert configs == [("gemini-3.5-flash-lite", 32768), ("gemini-2.0-flash", 8192)]


def test_gemini_mixed_transient_and_404_preserves_retryability(monkeypatch):
    from app.llm import ModelNotFoundError

    client = _gemini(
        monkeypatch,
        RetryableError("Gemini HTTP 503"),
        ModelNotFoundError("Gemini model unavailable (HTTP 404)"),
        ('{"ok": 1}', 10, 5),
        models=("transient", "missing"),
    )
    with pytest.raises(RetryableError, match="Gemini HTTP 503") as exc_info:
        client.complete("p", json_schema={"type": "object"})
    assert not isinstance(exc_info.value, ModelNotFoundError)
    assert client.models == ["transient"]

    res = client.complete("p", json_schema={"type": "object"})
    assert res.text == '{"ok": 1}'
    assert client.called == ["transient", "missing", "transient"]


def test_gemini_404_raises_retryable_while_another_model_cools_down(monkeypatch):
    from app.llm import ModelNotFoundError

    clock = [100.0]
    monkeypatch.setattr("app.llm.gemini.time.monotonic", lambda: clock[0])

    client = _gemini(
        monkeypatch,
        RetryableError("503", retry_after=120.0),
        ('{"ok": 1}', 1, 1),
        ModelNotFoundError("Gemini model unavailable (HTTP 404)"),
        ('{"ok": 2}', 1, 1),
        models=("cooling", "failing404"),
    )
    # First call puts "cooling" into a 120s cooldown and succeeds on "failing404".
    assert client.complete("p").text == '{"ok": 1}'

    # At t=219s "cooling" still has 1s left; "failing404" is the sole non-cooling candidate and 404s.
    clock[0] = 219.0
    with pytest.raises(RetryableError) as exc_info:
        client.complete("p")
    assert not isinstance(exc_info.value, ModelNotFoundError)
    assert exc_info.value.retry_after == pytest.approx(1.0)
    assert client.models == ["cooling"]

    # After cooldown expires, "cooling" recovers on the next call.
    clock[0] = 221.0
    assert client.complete("p").text == '{"ok": 2}'

    # Without any retained cooling model, a 404 still raises ModelNotFoundError.
    terminal = _gemini(
        monkeypatch,
        ModelNotFoundError("Gemini model unavailable (HTTP 404)"),
        models=("only404",),
    )
    with pytest.raises(ModelNotFoundError):
        terminal.complete("p")


def test_gemini_supports_shorter_interactive_timeout_while_preserving_default():
    from app.llm.gemini import INTERACTIVE_TIMEOUT_MS, TIMEOUT_MS

    seen_timeouts = []

    class RecordingModels:
        def generate_content(self, *, model, contents, config):
            seen_timeouts.append(config.http_options.timeout if config.http_options else None)
            return SimpleNamespace(text="{}", usage_metadata=None)

    default_client = GeminiClient("test-key", ["gemini-2.5-flash"])
    assert default_client.timeout_ms == TIMEOUT_MS
    default_client._client = SimpleNamespace(models=RecordingModels())
    default_client.complete("p")
    default_client.complete("p", timeout_ms=INTERACTIVE_TIMEOUT_MS)
    default_client.complete("p", timeout_ms=0)
    default_client.complete("p", timeout_ms=-100)

    interactive_client = GeminiClient("test-key", ["gemini-2.5-flash"], timeout_ms=20_000)
    assert interactive_client.timeout_ms == 20_000
    interactive_client._client = SimpleNamespace(models=RecordingModels())
    interactive_client.complete("p")

    non_positive_init = GeminiClient("test-key", ["gemini-2.5-flash"], timeout_ms=0)
    assert non_positive_init.timeout_ms == TIMEOUT_MS

    assert seen_timeouts == [None, INTERACTIVE_TIMEOUT_MS, None, None, None]

    fake = FakeLLM({"p": '{"ok": true}'})
    assert fake.complete("p", timeout_ms=25_000).text == '{"ok": true}'





