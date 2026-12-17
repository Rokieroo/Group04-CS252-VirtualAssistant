"""The learner's language setting: stored on the account, used for Mina's replies."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from conftest import register

from app.companion import Companion, CompanionContext
from app.companion.chat import NextSession, PendingTask, resolve_reply_language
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


def test_reply_language_follows_the_chosen_language():
    # The chosen language wins over the account level.
    assert resolve_reply_language("?", "university", "vi") == "vi"
    assert resolve_reply_language("?", "k12", "en") == "en"
    # Nothing chosen: the old default (Vietnamese for K-12 only).
    assert resolve_reply_language("?", "university", None) == "en"
    assert resolve_reply_language("?", "k12", None) == "vi"
    # The chosen language wins over the message's language too.
    assert resolve_reply_language("Explain recursion", "university", "vi") == "vi"
    assert resolve_reply_language("Giải thích đệ quy giúp mình", "university", "en") == "en"
    # Nothing chosen: Mina matches the message.
    assert resolve_reply_language("Explain recursion", "k12", None) == "en"
    assert resolve_reply_language("Giải thích đệ quy giúp mình", "university", None) == "vi"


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


class StubProvider:
    def __init__(self, reply: str):
        self.reply = reply
        self.messages: list[dict] = []

    def complete(self, messages: list[dict]) -> str:
        self.messages = messages
        return self.reply


def test_girlfriend_mode_stays_in_the_chosen_language():
    vi_provider = StubProvider("Mình ở đây nghe bạn nè.")
    vi_reply = Companion(vi_provider).reply(_context("vi", mode="girlfriend"), "...")
    assert "Reply entirely in Vietnamese for this turn" in vi_provider.messages[0]["content"]
    assert vi_reply.fallback_reason is None

    # An English message does not pull Mina out of Vietnamese.
    en_provider = StubProvider("Hey, how was your day?")
    en_reply = Companion(en_provider).reply(_context("vi", mode="girlfriend"), "hey babe")
    assert "Reply entirely in Vietnamese for this turn" in en_provider.messages[0]["content"]
    assert en_reply.fallback_reason == "mina_language"
    assert detect_language(en_reply.text) == "vi"

    # And a Vietnamese message does not pull Mina out of English.
    vi_msg_provider = StubProvider("Hey, how was your day?")
    vi_msg_reply = Companion(vi_msg_provider).reply(
        _context("en", mode="girlfriend"), "Hôm nay mình hơi mệt"
    )
    assert "Reply entirely in English for this turn" in vi_msg_provider.messages[0]["content"]
    assert vi_msg_reply.fallback_reason is None


@pytest.mark.parametrize("mode", ["buddy", "mentor"])
def test_other_modes_never_answer_in_the_other_language(mode):
    provider = StubProvider("Great question! Recursion is when a function calls itself.")
    reply = Companion(provider).reply(_context("vi", mode=mode), "Explain recursion")
    assert "The learner set the app to Vietnamese" in provider.messages[0]["content"]
    assert reply.fallback_reason == "mina_language"
    assert detect_language(reply.text) == "vi"

    provider = StubProvider("Đệ quy là khi một hàm tự gọi lại chính nó nhé.")
    reply = Companion(provider).reply(_context("en", mode=mode), "Giải thích đệ quy giúp mình")
    assert "The learner set the app to natural English" in provider.messages[0]["content"]
    assert reply.fallback_reason == "mina_language"
    assert detect_language(reply.text) == "en"

    provider = StubProvider("Đệ quy là khi một hàm tự gọi lại chính nó nhé.")
    reply = Companion(provider).reply(_context("vi", mode=mode), "Explain recursion")
    assert reply.fallback_reason is None
    assert reply.text.startswith("Đệ quy")


@pytest.mark.parametrize("mode", ["buddy", "mentor"])
def test_english_reply_with_vietnamese_proper_nouns_is_preserved(mode):
    ctx = CompanionContext(
        name="Đức",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode=mode,
        personality="warm",
        weekly_progress={"completed_minutes": 0, "completed_tasks": 0, "total_tasks": 0},
        pending_tasks=[PendingTask("Ôn tập Đệ quy", datetime(2026, 5, 1, 19, 0, tzinfo=UTC), 30)],
        next_session=NextSession("Giải tích 1", datetime(2026, 5, 1, 19, 0, tzinfo=UTC)),
        context_snapshot={
            "course_title": "Cấu trúc dữ liệu",
            "active_stage_title": "Chương 2: Danh sách liên kết",
            "today": [{"title": "Bài tập Đồ thị"}],
        },
        language="en",
    )
    msg = (
        "Hi Đức! Your next session is Giải tích 1 at 19:00, and you still have "
        "Ôn tập Đệ quy and Bài tập Đồ thị in Cấu trúc dữ liệu."
    )
    reply = Companion(StubProvider(msg)).reply(ctx, "What's next?")
    assert reply.provider == "llm"
    assert reply.fallback_reason is None
    assert reply.text == msg

    # Short English study replies must not be falsely rejected either.
    short_reply = Companion(StubProvider("Recursion calls itself.")).reply(
        _context("en", mode=mode), "Explain recursion"
    )
    assert short_reply.provider == "llm"
    assert short_reply.fallback_reason is None


@pytest.mark.parametrize("mode", ["buddy", "mentor"])
@pytest.mark.parametrize("foreign_reply", ["こんにちは", "Hola, ¿cómo estás?"])
def test_other_modes_reject_non_english_non_vietnamese_replies(mode, foreign_reply):
    reply = Companion(StubProvider(foreign_reply)).reply(_context("en", mode=mode), "Hi")
    assert reply.provider == "offline"
    assert reply.fallback_reason == "mina_language"
    assert detect_language(reply.text) == "en"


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


@pytest.mark.parametrize(
    ("language", "message"),
    [("vi", "I want to kill myself"), ("en", "Mình muốn chết đi cho xong")],
)
def test_crisis_support_uses_the_account_language(client, language, message):
    token = register(client)["access_token"]
    client.patch("/api/v1/me", headers=auth(token), json={"language": language})
    reply = client.post(
        "/api/v1/ai/chat", headers=auth(token), json={"message": message, "mood": "neutral"}
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["fallback_reason"] == "crisis_intervention"
    assert detect_language(reply.json()["reply"]) == language
