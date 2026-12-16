"""The learner's language setting: stored on the account, used for Mina's replies."""

from types import SimpleNamespace

import pytest
from conftest import register

from app.companion import Companion, CompanionContext
from app.companion.chat import resolve_reply_language
from app.language import detect_language
from assistant.backend.companion_service import _proposal_reply_language


def auth(token):
    return {"Authorization": "Bearer " + token}


def test_new_accounts_have_no_language_and_follow_their_level(client):
    user = register(client)["user"]
    assert user["language"] is None


def test_learner_can_choose_and_change_the_language(client):
    token = register(client)["access_token"]
    chosen = client.patch("/api/v1/me", headers=auth(token), json={"language": "vi"})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["language"] == "vi"
    assert client.get("/api/v1/me", headers=auth(token)).json()["language"] == "vi"

    back = client.patch("/api/v1/me", headers=auth(token), json={"language": "en"})
    assert back.json()["language"] == "en"
    exported = client.get("/api/v1/me/export", headers=auth(token)).json()
    assert exported["user"]["language"] == "en"


@pytest.mark.parametrize("value", ["fr", "", None, "VI"])
def test_only_vietnamese_or_english_is_accepted(client, value):
    token = register(client)["access_token"]
    response = client.patch("/api/v1/me", headers=auth(token), json={"language": value})
    assert response.status_code == 422


def test_reply_language_prefers_the_chosen_language_when_the_message_is_unclear():
    # Unclear message: the chosen language wins over the account level.
    assert resolve_reply_language("?", "university", "vi") == "vi"
    assert resolve_reply_language("?", "k12", "en") == "en"
    # Nothing chosen: the old default (Vietnamese for K-12 only).
    assert resolve_reply_language("?", "university", None) == "en"
    assert resolve_reply_language("?", "k12", None) == "vi"
    # A clear message keeps Mina in the learner's own language.
    assert resolve_reply_language("Explain recursion", "university", "vi") == "en"
    assert resolve_reply_language("Giải thích đệ quy giúp mình", "university", "en") == "vi"


def _context(language, *, mode="buddy"):
    return CompanionContext(
        name="An",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode=mode,
        personality="warm",
        weekly_progress={"completed_minutes": 0, "completed_tasks": 0, "total_tasks": 0},
        language=language,
    )


def test_offline_mina_answers_in_the_chosen_language():
    assert detect_language(Companion().reply(_context("vi"), "?").text) == "vi"
    assert detect_language(Companion().reply(_context("en"), "?").text) == "en"


def test_girlfriend_mode_honors_chosen_language_on_neutral_messages():
    class StubProvider:
        def __init__(self, reply: str):
            self.reply = reply
            self.messages: list[dict] = []

        def complete(self, messages: list[dict]) -> str:
            self.messages = messages
            return self.reply

    vi_provider = StubProvider("Mình ở đây nghe bạn nè.")
    vi_reply = Companion(vi_provider).reply(_context("vi", mode="girlfriend"), "...")
    assert "Reply entirely in Vietnamese for this turn" in vi_provider.messages[0]["content"]
    assert vi_reply.fallback_reason is None

    en_provider = StubProvider("Hey, how was your day?")
    en_reply = Companion(en_provider).reply(_context("vi", mode="girlfriend"), "hey babe")
    assert "Reply entirely in English for this turn" in en_provider.messages[0]["content"]
    assert en_reply.fallback_reason is None


def test_proposal_reply_language_prefers_user_choice_over_account_level():
    uni_vi = SimpleNamespace(account_level="university", language="vi")
    k12_en = SimpleNamespace(account_level="k12", language="en")
    assert _proposal_reply_language("?", uni_vi, None) == "vi"
    assert _proposal_reply_language("?", k12_en, None) == "en"


def test_chat_uses_the_account_language(client):
    token = register(client)["access_token"]
    client.patch("/api/v1/me", headers=auth(token), json={"language": "vi"})
    reply = client.post(
        "/api/v1/ai/chat", headers=auth(token), json={"message": "?", "mood": "neutral"}
    )
    assert reply.status_code == 200, reply.text
    assert detect_language(reply.json()["reply"]) == "vi"


def test_daily_limit_reply_uses_the_account_language(client, monkeypatch):
    from assistant.backend import routes_ai

    token = register(client)["access_token"]
    client.patch("/api/v1/me", headers=auth(token), json={"language": "vi"})
    monkeypatch.setattr(routes_ai, "companion_daily_minutes", lambda *_args: 999)
    reply = client.post(
        "/api/v1/ai/chat", headers=auth(token), json={"message": "?", "mood": "neutral"}
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["fallback_reason"] == "daily_limit_reached"
    assert detect_language(reply.json()["reply"]) == "vi"
