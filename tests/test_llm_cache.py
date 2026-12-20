"""A re-parsed syllabus replays the stored model answer: no provider quota spent (#556)."""

from pathlib import Path

import pytest

from app.language import document_language
from app.llm import CachedLLM, LLMClient, LLMResult, is_live_client
from app.syllabus import parse_five_blocks

ROOT = Path(__file__).resolve().parents[1]


class _Provider(LLMClient):
    """A live-looking provider (not FakeLLM) that counts its calls."""

    def __init__(self, text: str):
        self.text = text
        self.calls = 0

    def complete(self, prompt: str, **options) -> LLMResult:
        self.calls += 1
        return LLMResult(self.text, 10, 5, 0.001)


def test_the_same_request_is_answered_once_and_a_broken_answer_is_asked_again():
    store: dict[str, str] = {}
    provider = _Provider('{"ok": true}')
    llm = CachedLLM(provider, store.get, store.__setitem__)
    assert is_live_client(llm)

    first = llm.complete("prompt", system="s", timeout_ms=10)
    again = llm.complete("prompt", system="s", timeout_ms=99)  # a timeout is not the request
    assert (first.text, again.text, provider.calls) == ('{"ok": true}', '{"ok": true}', 1)
    assert again.input_tokens == again.output_tokens == 0 and again.cost_usd == 0

    llm.complete("prompt", system="other")
    llm.complete("prompt", system="s", pdf=b"%PDF-1")
    assert provider.calls == 3

    provider.text = '{"cut off'
    llm.complete("new prompt")
    llm.complete("new prompt")
    assert provider.calls == 5  # never replayed


def _register(client) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": "cache@example.com", "name": "cache", "password": "Password1",
              "birth_year": 2002, "account_level": "university"},
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_parse_route_replays_a_stored_answer_for_the_same_file(client, monkeypatch):
    answer = ROOT / "tests/fixtures/syllabus_llm/21_apcs_cs201_computer_systems_programming.json"
    provider = _Provider(answer.read_text(encoding="utf-8"))
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: provider)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: provider)
    monkeypatch.setattr("assistant.backend.routes_syllabus.live_llm_configured", lambda: True)
    headers = _register(client)
    course = client.post("/api/v1/courses", json={"title": "CS201"}, headers=headers).json()["id"]
    text = (ROOT / "eval/syllabus/21_apcs_cs201_computer_systems_programming.txt").read_text(
        encoding="utf-8"
    )

    parsed = [
        client.post(
            f"/api/v1/courses/{course}/syllabus:parse",
            json={"text": text, "use_llm": True},
            headers=headers,
        )
        for _ in range(2)
    ]
    assert [r.status_code for r in parsed] == [200, 200]
    assert parsed[0].json()["parsed"] == parsed[1].json()["parsed"]
    assert provider.calls == 1


@pytest.mark.parametrize(
    "text, language",
    [
        ("Course outline: data structures, sorting and searching.", "en"),
        ("Đề cương học phần Cấu trúc dữ liệu và giải thuật.", "vi"),
        ("1.8. Ngôn ngữ giảng dạy: Tiếng Anh\nChương trình Cử nhân Khoa học Máy tính", "en"),
        ("", None),
    ],
)
def test_document_language(text, language):
    assert document_language(text) == language


def test_a_saved_syllabus_without_a_language_takes_the_documents_own():
    payload = {
        "parsed": {
            "course": {"code": {"value": "CS201", "source_page": 1}},
            "weeks": [],
            "source_pages": {"1": "CS201 Computer Systems Programming. Week 1: Bits and bytes."},
        }
    }
    assert parse_five_blocks(payload, {"parsed"}).course_info.language == "en"

    payload["parsed"]["course"]["language"] = {"value": "vi", "source_page": 1}
    assert parse_five_blocks(payload, {"parsed"}).course_info.language == "vi"


def test_empty_course_object_still_infers_document_language():
    payload = {
        "parsed": {
            "course": {},
            "weeks": [],
            "source_pages": {"1": "CS201 Computer Systems Programming. Week 1: Bits and bytes."},
        }
    }
    assert parse_five_blocks(payload, {"parsed"}).course_info.language == "en"

    empty_doc = {"parsed": {"course": {}, "weeks": [], "source_pages": {"1": ""}}}
    assert parse_five_blocks(empty_doc, {"parsed"}).course_info is None


def test_cached_llm_before_miss_guard_and_key_identity():
    from app.llm.metered import MeteredLLM

    class _ConfiguredProvider(_Provider):
        def __init__(self, text: str, models: list[str], thinking: str | None = None):
            super().__init__(text)
            self.models = models
            self.thinking = thinking

    store: dict[str, object] = {}
    misses = 0

    def on_miss():
        nonlocal misses
        misses += 1

    p1 = _ConfiguredProvider('{"ok": 1}', ["gemini-2.5-flash"], thinking="MINIMAL")
    llm1 = CachedLLM(MeteredLLM(p1), store.get, store.__setitem__, before_miss=on_miss)

    # First call is a miss; second call is a hit (no before_miss, no inner call).
    llm1.complete("prompt")
    llm1.complete("prompt")
    assert (p1.calls, misses) == (1, 1)

    # Non-string cache entry is treated as a miss.
    bad_key = llm1.key("other", {})
    store[bad_key] = {"not": "a string"}
    llm1.complete("other")
    assert (p1.calls, misses) == (2, 2)

    # Wrapping depth does not change key; models/thinking changes DO change key.
    p_same = _ConfiguredProvider('{"ok": 1}', ["gemini-2.5-flash"], thinking="MINIMAL")
    p_model = _ConfiguredProvider('{"ok": 1}', ["gemini-2.5-pro"], thinking="MINIMAL")
    p_think = _ConfiguredProvider('{"ok": 1}', ["gemini-2.5-flash"], thinking="HIGH")
    assert CachedLLM(p_same, store.get, store.__setitem__).key("prompt", {}) == llm1.key(
        "prompt", {}
    )
    assert CachedLLM(p_model, store.get, store.__setitem__).key("prompt", {}) != llm1.key(
        "prompt", {}
    )
    assert CachedLLM(p_think, store.get, store.__setitem__).key("prompt", {}) != llm1.key(
        "prompt", {}
    )


def test_parse_route_cache_hit_spends_no_quota_and_invalid_schema_is_not_cached(
    client, monkeypatch
):
    from assistant.backend.models import SearchCacheEntry

    monkeypatch.setenv("LLM_DAILY_QUOTA", "syllabus_parse=1")
    answer = ROOT / "tests/fixtures/syllabus_llm/21_apcs_cs201_computer_systems_programming.json"
    provider = _Provider(answer.read_text(encoding="utf-8"))
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: provider)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: provider)
    monkeypatch.setattr("assistant.backend.routes_syllabus.live_llm_configured", lambda: True)
    headers = _register(client)
    course = client.post("/api/v1/courses", json={"title": "CS201"}, headers=headers).json()["id"]
    text = (ROOT / "eval/syllabus/21_apcs_cs201_computer_systems_programming.txt").read_text(
        encoding="utf-8"
    )

    first = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        json={"text": text, "use_llm": True},
        headers=headers,
    )
    # Daily quota is 1, so the second call succeeds ONLY because a cache hit skips quota checks.
    second = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        json={"text": text, "use_llm": True},
        headers=headers,
    )
    assert (first.status_code, second.status_code, provider.calls) == (200, 200, 1)

    # Schema-invalid JSON from a distinct client must fail with 502 and leave no new cache entry.
    class _BadProvider(_Provider):
        pass

    monkeypatch.setenv("LLM_DAILY_QUOTA", "syllabus_parse=10")
    bad_provider = _BadProvider('{"valid_json": true}')
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: bad_provider)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: bad_provider)
    bad = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        json={"text": text, "use_llm": True},
        headers=headers,
    )
    assert bad.status_code == 502
    assert bad_provider.calls == 1
    bad_again = client.post(
        f"/api/v1/courses/{course}/syllabus:parse",
        json={"text": text, "use_llm": True},
        headers=headers,
    )
    assert bad_again.status_code == 502
    assert bad_provider.calls == 2  # never cached!

    with client.app.state.database.sessions() as db:
        assert db.query(SearchCacheEntry).count() == 1


def test_parse_route_malformed_quota_config_is_not_swallowed_as_502(client, monkeypatch):
    from assistant.backend.provider_quota import QuotaConfigError

    monkeypatch.setenv("LLM_DAILY_QUOTA", "not-a-valid-quota")
    provider = _Provider('{"ok": true}')
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: provider)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: provider)
    monkeypatch.setattr("assistant.backend.routes_syllabus.live_llm_configured", lambda: True)
    headers = _register(client)
    course = client.post("/api/v1/courses", json={"title": "CS201"}, headers=headers).json()["id"]
    text = (ROOT / "eval/syllabus/21_apcs_cs201_computer_systems_programming.txt").read_text(
        encoding="utf-8"
    )
    with pytest.raises(QuotaConfigError):
        client.post(
            f"/api/v1/courses/{course}/syllabus:parse",
            json={"text": text, "use_llm": True},
            headers=headers,
        )
    assert provider.calls == 0
