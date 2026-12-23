"""Regression tests for AI/domain root-cause fixes in issue #641."""

import unicodedata
from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors

from app.companion.chat import ChatProvider, ProviderUnavailable
from app.companion.offline import _progress_note
from app.llm.gemini import GeminiClient
from app.llm.usage import metered_feature
from app.roadmap import Edge
from app.roadmap.builder import _drop_strict_cycles, allocate_linked_durations
from app.roadmap.nodes import NodeSpec
from app.roadmap.prereq_rules import infer_prerequisites
from app.syllabus import SyllabusTooLong, preview_syllabus, validate_syllabus
from app.syllabus.extract import _classification_from_parsed
from app.vetting.fetch import (
    DomainThrottle,
    FetchError,
    RateBudgetExceeded,
    SafeFetcher,
    send_pinned,
)


def test_nan_confidence_falls_back_instead_of_clamping_to_one():
    _, conf, _, _ = _classification_from_parsed(
        {
            "_document_kind": "syllabus",
            "_input_type": "detailed_weekly",
            "_confidence": float("nan"),
            "weeks": [{"week": 1, "topic": "Intro"}],
            "program_courses": [],
        },
        ["Week 1: Intro"],
    )
    assert conf != 1.0


def test_allocate_linked_durations_respects_within_term_cap():
    specs = [
        NodeSpec(id=f"t-{i}", kind="topic", title=f"Topic {i}", week=(i % 10) + 1)
        for i in range(150)
    ]
    updated = allocate_linked_durations(specs, credits=1.0, weekly_hours=3.0)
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


def test_send_pinned_sends_no_userinfo():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["host"] = request.headers.get("Host")
        captured["authorization"] = request.headers.get("Authorization")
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
    # Without the strip, httpx turns the userinfo into a Basic login.
    assert captured == {"host": "example.com", "authorization": None}


def test_domain_throttle_evicts_expired_and_honors_deadline():
    now = [100.0]
    throttle = DomainThrottle(default=1.0, clock=lambda: now[0], sleep=lambda s: None)
    for i in range(4100):
        throttle._next[f"old-{i}.example"] = 50.0
    throttle.wait("fresh.example")
    assert len(throttle._next) == 1

    throttle.wait("slow.example")
    with pytest.raises(FetchError, match="timeout"):
        throttle.wait("slow.example", deadline=now[0] + 0.1)


def test_a_wait_past_the_deadline_uses_no_slot_and_a_spent_budget_is_still_reported():
    throttle = DomainThrottle(default=0.1, per_hour=2, clock=lambda: 100.0, sleep=lambda s: None)
    throttle.wait("slow.example")
    for _ in range(3):
        with pytest.raises(FetchError, match="timeout"):
            throttle.wait("slow.example", deadline=101.0)
    throttle.wait("slow.example", deadline=110.0)  # the second slot is still free
    with pytest.raises(RateBudgetExceeded):
        throttle.wait("slow.example", deadline=101.0)


def _fetcher(robots_status, seen, **options):
    def reply(request):
        seen.append((request.headers["host"], request.url.path))
        if request.url.path == "/robots.txt":
            return httpx.Response(robots_status)
        return httpx.Response(200, html="<p>Lesson</p>")

    return SafeFetcher(
        resolver=lambda host, port: ["93.184.216.34"],
        transport=httpx.MockTransport(reply),
        **options,
    )


def test_a_fetch_does_not_sleep_past_its_deadline():
    slept = []
    throttle = DomainThrottle(default=0.01, sleep=slept.append)
    with _fetcher(404, [], throttle=throttle, respect_robots=False) as fetcher:
        assert fetcher.fetch("https://example.org/a").ok
        assert fetcher.fetch("https://example.org/b").error == "timeout"
    assert slept == []


def test_robots_429_disallows_the_page_and_is_asked_again():
    seen = []
    with _fetcher(429, seen) as fetcher:
        assert [fetcher.fetch("https://example.org/a").error for _ in range(2)] == ["robots"] * 2
    assert seen == [("example.org", "/robots.txt")] * 2


def test_robots_cache_and_host_ignore_userinfo():
    seen = []
    with _fetcher(404, seen) as fetcher:
        assert fetcher.fetch("https://user:secret@example.org/a").ok
        assert fetcher.fetch("https://example.org/a").ok
        assert list(fetcher._robots) == ["https://example.org"]
    assert seen == [("example.org", "/robots.txt"), ("example.org", "/a"), ("example.org", "/a")]


def test_robots_rules_apply_to_a_url_with_encoded_userinfo():
    def reply(request):
        assert request.url.path == "/robots.txt"
        return httpx.Response(200, text="User-agent: *\nDisallow: /private")

    with SafeFetcher(
        resolver=lambda host, port: ["93.184.216.34"], transport=httpx.MockTransport(reply)
    ) as fetcher:
        assert fetcher.fetch("https://user%2Fx@example.org/private").error == "robots"


WORDS = {"alpha": "a", "beta": "b", "gamma": "c"}


def test_infer_prerequisites_breaks_low_confidence_cycles():
    def rule(child, confidence):
        return (SimpleNamespace(child=child, confidence=confidence, reason="r"),)

    rules = SimpleNamespace(
        adjacency={"a": rule("b", 0.5), "b": rule("c", 0.45), "c": rule("a", 0.4)},
        phrases=tuple((f" {word} ", cid, False) for word, cid in WORDS.items()),
    )
    topics = [{"slug": cid, "title": word, "week": 1} for word, cid in WORDS.items()]
    edges = infer_prerequisites(topics, min_confidence=0.3, max_hops=1, ruleset=rules)
    assert {(e.parent, e.child) for e in edges} == {("a", "b"), ("b", "c")}


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"title": "Math", "local_time": "08:00"}, " Today: Math at 08:00."),
        ({"title": "Math", "local_time": None, "status": "completed"}, " Today: Math (done)."),
        ({"local_time": "08:00"}, " Today: 08:00."),
        ({"status": "planned"}, ""),
    ],
)
def test_offline_progress_note_leaves_out_missing_today_fields(item, expected):
    assert _progress_note({"today": [item]}, "en") == expected


def test_gemini_meters_tokens_of_an_answer_that_is_not_json(monkeypatch):
    client = GeminiClient(api_key="test-key", models=("gemini-2.5-flash",))
    monkeypatch.setattr(client, "_generate", lambda *args: ("not json", 10, 5))
    with metered_feature("test") as meter, pytest.raises(ValueError, match="invalid JSON"):
        client.complete("p", json_schema={"type": "object"})
    assert (meter.input_tokens, meter.output_tokens) == (10, 5)


def test_gemini_api_error_without_a_code_is_raised_as_it_is():
    class Models:
        def generate_content(self, **_):
            raise errors.APIError(None, {"error": {"message": "stream broke"}}, None)

    client = GeminiClient(api_key="test-key", models=("gemini-2.5-flash",))
    client._client = SimpleNamespace(models=Models())
    with pytest.raises(errors.APIError):
        client._generate("gemini-2.5-flash", "p", "", None, 100, 0.0, None)


def test_overlapping_connection_pools_share_a_client_until_the_last_one_ends():
    reply = httpx.Response(200, json={"choices": [{"message": {"content": "Hi"}}]})
    provider = ChatProvider(
        "https://example.invalid/v1", "k", "m", 5.0, httpx.MockTransport(lambda request: reply)
    )
    first, second = provider.connection_pool(), provider.connection_pool()
    first.__enter__()
    client = provider._client
    second.__enter__()
    first.__exit__(None, None, None)
    assert provider._client is client and not client.is_closed
    assert provider.complete([{"role": "user", "content": "Hi"}]) == "Hi"
    second.__exit__(None, None, None)
    assert provider._client is None and client.is_closed


def test_a_chat_retry_survives_the_end_of_the_pool_it_started_in():
    answers = [
        httpx.Response(503),
        httpx.Response(200, json={"choices": [{"message": {"content": "Hi"}}]}),
    ]

    def reply(request):
        if len(answers) == 2:
            pool.__exit__(None, None, None)
        return answers.pop(0)

    provider = ChatProvider(
        "https://example.invalid/v1", "k", "m", 5.0, httpx.MockTransport(reply)
    )
    pool = provider.connection_pool()
    pool.__enter__()
    assert provider.complete([{"role": "user", "content": "Hi"}]) == "Hi"
    assert provider._client is None


@pytest.mark.parametrize("choices", [[], [{"message": {"content": ""}}]])
def test_chat_meters_tokens_of_an_unusable_answer(choices):
    body = {"choices": choices, "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    provider = ChatProvider(
        "https://example.invalid/v1", "k", "m", 5.0,
        httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
    )
    with metered_feature("test") as meter, pytest.raises(ProviderUnavailable):
        provider.complete([{"role": "user", "content": "Hi"}])
    assert (meter.calls, meter.input_tokens, meter.output_tokens) == (1, 10, 5)


def test_split_accents_do_not_count_toward_the_syllabus_length_limit():
    page = "Đề cương môn học\nTuần 1: Đệ quy\nThi cuối kỳ: tỉ trọng 50%\n"
    page += "ệ" * (100_000 - len(page))
    split = [unicodedata.normalize("NFD", page[:60_000]), page[60_000:]]
    assert 120_000 < sum(map(len, split)) <= 240_000
    draft = preview_syllabus(split)
    assert draft.parsed["weeks"]
    assert validate_syllabus(draft.parsed, split).parsed == draft.parsed
    with pytest.raises(SyllabusTooLong):
        validate_syllabus(draft.parsed, ["x" * 120_001])


def test_split_accents_do_not_count_toward_the_pasted_text_limit(client, headers):
    course = client.post("/api/v1/courses", headers=headers, json={"title": "Toán"}).json()["id"]
    url = f"/api/v1/courses/{course}/syllabus:parse"
    page = "Đề cương môn học\nTuần 1: Đệ quy\nThi cuối kỳ: tỉ trọng 50%\n"
    page += "ệ\n" * ((95_000 - len(page)) // 2)
    pasted = unicodedata.normalize("NFD", page)
    assert len(page) < 120_000 < len(pasted)
    parsed = client.post(url, headers=headers, json={"text": pasted, "use_llm": False})
    assert parsed.status_code == 200, parsed.text
    assert parsed.json()["parsed"]["weeks"]
    too_long = {"text": "ệ" * 120_001, "use_llm": False}
    assert client.post(url, headers=headers, json=too_long).status_code == 422


def test_validate_syllabus_reads_weights_on_pages_with_split_accents():
    page = "Đề cương môn học\nTuần 1: Đệ quy\nThi cuối kỳ: tỉ trọng 50%\n"
    draft = preview_syllabus([page])
    split = [unicodedata.normalize("NFD", page)]
    checked = validate_syllabus(draft.parsed, split)
    assert checked.parsed == validate_syllabus(draft.parsed, [page]).parsed
    assert checked.warnings == validate_syllabus(draft.parsed, [page]).warnings
