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
