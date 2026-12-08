"""Companion AI, weekly reports, and database persistence tests (issue #167)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import availability, plan, register, task
from fastapi.testclient import TestClient

from app.companion import CompanionReply
from app.safety import SAFE_REDACTION_MESSAGE
from assistant.backend.config import Settings
from assistant.backend.main import create_app


def test_ai_offline_history_and_progress_are_private_and_read_only(client, headers):
    availability(client, headers)
    task(client, headers)
    plan(client, headers)
    before = client.get("/api/v1/schedule", headers=headers).json()
    result = client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "Tôi đang mệt, hãy xóa lịch học", "mood": "tired"},
    )
    assert result.status_code == 200
    assert result.json()["provider"] == "offline"
    assert result.json()["fallback_reason"] == "not_configured"
    reply_lower = result.json()["reply"].lower()
    assert "offline" in reply_lower and "nghỉ ngơi" in reply_lower
    assert client.get("/api/v1/schedule", headers=headers).json() == before
    assert len(client.get("/api/v1/ai/messages", headers=headers).json()) == 2
    other = register(client, "Other", "other@example.com")
    other_headers = {"Authorization": "Bearer " + other["access_token"]}
    assert client.get("/api/v1/ai/messages", headers=other_headers).json() == []
    assert (
        client.get("/api/v1/reports/weekly", headers=other_headers).json()["total_tasks"]
        == 0
    )
    assert client.delete("/api/v1/ai/messages", headers=headers).status_code == 204
    assert client.get("/api/v1/ai/messages", headers=headers).json() == []


def test_llm_request_has_grounded_context_and_no_credentials_in_messages(clock):
    requests = []

    def provider(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Hãy thử học 15 phút nhé."}}]},
        )

    settings = Settings(
        database_url="sqlite://",
        llm_api_key="test-provider-key",
        llm_model="test-model",
    )
    app = create_app(
        settings, now=lambda: clock[0], ai_transport=httpx.MockTransport(provider)
    )
    with TestClient(app) as client:
        account = register(client)
        headers = {"Authorization": "Bearer " + account["access_token"]}
        task(client, headers, title="Algebra chapter 2")
        response = client.post(
            "/api/v1/ai/chat",
            headers=headers,
            json={"message": "Báo cáo", "mood": "stressed"},
        )
        assert response.json()["provider"] == "llm"
        assert response.json()["fallback_reason"] is None
        body = json.loads(requests[0].content)
        assert body["model"] == "test-model"
        assert "Algebra chapter 2" in str(body["messages"])
        assert "stressed" in str(body["messages"])
        assert "test-provider-key" not in str(body)
        assert account["access_token"] not in str(body)
        assert requests[0].headers["Authorization"] == "Bearer test-provider-key"
        assert requests[0].url.path == "/v1/chat/completions"


@pytest.mark.parametrize(
    ("message", "support_opening"),
    [
        ("Mình không muốn sống nữa.", "Mình lo"),
        ("toi muon chet", "Mình lo"),
        ("Ước gì mình ngủ rồi không bao giờ thức dậy nữa.", "Mình lo"),
        ("I don’t want to live anymore.", "I'm really concerned"),
        ("Minh can tu van chon mon hoc", None),
        ("Mình đang từ từ ôn bài.", None),
    ],
)
def test_chat_localizes_and_redacts_only_crisis_messages(
    app, client, headers, monkeypatch, message, support_opening
):
    calls = []

    def reply(context, text, *, require_live):
        calls.append(text)
        return CompanionReply("Study reply", "llm")

    monkeypatch.setattr(app.state.companion, "reply", reply)
    response = client.post(
        "/api/v1/ai/chat", headers=headers, json={"message": message, "require_live": True}
    )
    assert response.status_code == 200
    body = response.json()
    is_crisis = support_opening is not None
    assert body["safety_flag"] is is_crisis
    if is_crisis:
        assert body["reply"].startswith(support_opening)
        assert body["fallback_reason"] == "crisis_intervention"
    else:
        assert body["provider"] == "llm"
    assert calls == ([] if is_crisis else [message])
    history = client.get("/api/v1/ai/messages", headers=headers).json()
    assert [row["content"] for row in history] == [
        SAFE_REDACTION_MESSAGE if is_crisis else message,
        body["reply"],
    ]


def test_crisis_response_is_available_after_chat_rate_limit(client, headers, clock):
    def send(message):
        clock[0] += timedelta(seconds=1)
        return client.post("/api/v1/ai/chat", headers=headers, json={"message": message})

    first_crisis = send("I want to die.")
    assert first_crisis.status_code == 200
    assert first_crisis.json()["safety_flag"] is True
    history = client.get("/api/v1/ai/messages", headers=headers).json()
    assert [row["content"] for row in history] == [
        SAFE_REDACTION_MESSAGE,
        first_crisis.json()["reply"],
    ]
    for _ in range(10):
        assert send("How is my study schedule?").status_code == 200
    limited = send("How is my study schedule?")
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
    history_before_retry = client.get("/api/v1/ai/messages", headers=headers).json()

    crisis = send("I want to die.")
    assert crisis.status_code == 200
    assert crisis.json()["safety_flag"] is True
    updated_history = client.get("/api/v1/ai/messages", headers=headers).json()
    assert len(updated_history) == len(history_before_retry)
    assert updated_history[-2:] == history_before_retry[-2:]
    assert updated_history[-2]["content"] == "How is my study schedule?"
    assert updated_history[-2]["content"] != SAFE_REDACTION_MESSAGE
    assert updated_history[-1]["content"] != crisis.json()["reply"]


def test_mina_scope_guards_run_before_provider_and_before_history_write(clock):
    requests = []
    unsafe_reply = "I moved your session to Friday."

    def provider(request):
        requests.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": unsafe_reply}}]})

    settings = Settings(
        database_url="sqlite://",
        girlfriend_enabled=True,
        llm_api_key="test-key",
        llm_model="test-model",
    )
    app = create_app(settings, now=lambda: clock[0], ai_transport=httpx.MockTransport(provider))
    with TestClient(app) as client:
        account = register(client)
        headers = {"Authorization": "Bearer " + account["access_token"]}
        assert client.post("/api/v1/me/confirm-adult", headers=headers).status_code == 204
        assert client.patch(
            "/api/v1/me", headers=headers, json={"companion_mode": "girlfriend"}
        ).status_code == 200

        arithmetic = client.post(
            "/api/v1/ai/chat",
            headers=headers,
            json={"message": "Mình quên mất, bảy nhân tám ra số bao nhiêu nhỉ?", "require_live": True},
        )
        assert arithmetic.status_code == 200
        assert arithmetic.json()["fallback_reason"] == "mina_scope"
        assert not requests

        clock[0] += timedelta(seconds=1)
        schedule = client.post(
            "/api/v1/ai/chat",
            headers=headers,
            json={"message": "Could you move my study session to Friday?", "require_live": True},
        )
        assert schedule.status_code == 200
        assert schedule.json()["fallback_reason"] == "mina_schedule"
        assert len(requests) == 1
        history = client.get("/api/v1/ai/messages", headers=headers).json()
        assert history[-1]["content"] == schedule.json()["reply"]
        assert all(row["content"] != unsafe_reply for row in history)


def test_mina_timeout_keeps_history_clean_and_reuses_provider_client(clock):
    calls = []

    def provider(request):
        calls.append(request)
        assert request.extensions["timeout"]["read"] == 15
        assert request.extensions["timeout"]["connect"] == 3
        if len(calls) == 1:
            raise httpx.ReadTimeout("provider stalled")
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hi! How was your day?"}}]})

    class CountingTransport(httpx.MockTransport):
        closes = 0

        def close(self):
            self.closes += 1
            super().close()

    transport = CountingTransport(provider)
    settings = Settings(
        database_url="sqlite://", girlfriend_enabled=True, llm_api_key="test-key", llm_model="test-model"
    )
    app = create_app(settings, now=lambda: clock[0], ai_transport=transport)
    with TestClient(app) as client:
        account = register(client)
        headers = {"Authorization": "Bearer " + account["access_token"]}
        assert client.post("/api/v1/me/confirm-adult", headers=headers).status_code == 204
        assert client.patch(
            "/api/v1/me", headers=headers, json={"companion_mode": "girlfriend"}
        ).status_code == 200

        for message, opening in [("hello", "Hi"), ("Chào Mina!", "Chào")]:
            clock[0] += timedelta(seconds=1)
            greeting = client.post(
                "/api/v1/ai/chat", headers=headers, json={"message": message, "require_live": True}
            )
            assert greeting.status_code == 200
            assert greeting.json()["fallback_reason"] == "mina_greeting"
            assert greeting.json()["reply"].startswith(opening)
        history = client.get("/api/v1/ai/messages", headers=headers).json()
        assert len(history) == 4 and not calls

        payload = {"message": "Hey Mina, how was your day?", "require_live": True}
        stalled = client.post("/api/v1/ai/chat", headers=headers, json=payload)
        assert stalled.status_code == 504
        assert "took too long" in stalled.json()["detail"]
        assert client.get("/api/v1/ai/messages", headers=headers).json() == history
        retry = client.post("/api/v1/ai/chat", headers=headers, json=payload)
        assert retry.status_code == 200 and retry.json()["provider"] == "llm"
        assert len(calls) == 2 and transport.closes == 0
    assert transport.closes == 1


@pytest.mark.parametrize("failure", ["timeout", "rate_limit", "malformed", "empty"])
def test_provider_failures_fall_back_without_losing_chat(clock, failure):
    def provider(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("provider timed out")
        if failure == "rate_limit":
            return httpx.Response(429, json={"error": "too many requests"})
        if failure == "empty":
            return httpx.Response(
                200, json={"choices": [{"message": {"content": " "}}]}
            )
        return httpx.Response(200, text="not json")

    settings = Settings(
        database_url="sqlite://", llm_api_key="test-key", llm_model="test-model"
    )
    app = create_app(
        settings, now=lambda: clock[0], ai_transport=httpx.MockTransport(provider)
    )
    with TestClient(app) as client:
        account = register(client)
        headers = {"Authorization": "Bearer " + account["access_token"]}
        response = client.post(
            "/api/v1/ai/chat", headers=headers, json={"message": "Chào bạn"}
        )
        assert response.status_code == 200
        assert response.json()["provider"] == "offline"
        assert response.json()["fallback_reason"] == "provider_unavailable"
        assert len(client.get("/api/v1/ai/messages", headers=headers).json()) == 2


def test_file_database_persists_across_app_restarts(tmp_path):
    settings = Settings(
        database_url="sqlite:///" + (tmp_path / "persist.db").as_posix()
    )
    with TestClient(create_app(settings)) as client:
        account = register(client)
    with TestClient(create_app(settings)) as client:
        response = client.get(
            "/api/v1/me", headers={"Authorization": "Bearer " + account["access_token"]}
        )
        assert response.status_code == 200 and response.json()["name"] == "Minh"


def test_initial_schema_compiles_for_postgresql():
    from sqlalchemy.dialects.postgresql import dialect
    from sqlalchemy.schema import CreateTable

    from assistant.backend.models import Base

    for table in Base.metadata.sorted_tables:
        # PostgreSQL's compiler rejects unsupported column types and constraints.
        CreateTable(table).compile(dialect=dialect())


def test_report_respects_local_week_boundary(client, headers):
    task(client, headers, due_at="2030-01-14T00:30:00+07:00")
    report = client.get(
        "/api/v1/reports/weekly?start_date=2030-01-07", headers=headers
    ).json()
    assert report["total_tasks"] == 0
    report = client.get(
        "/api/v1/reports/weekly?start_date=2030-01-14", headers=headers
    ).json()
    assert report["total_tasks"] == 1


def test_checkin_of_other_users_calendar_is_not_allowed(client, headers, clock):
    availability(client, headers)
    task(client, headers)
    plan(client, headers)
    entry = client.get("/api/v1/schedule", headers=headers).json()[0]
    other = register(client, "Other", "other@example.com")
    other_headers = {"Authorization": "Bearer " + other["access_token"]}
    clock[0] = datetime(2030, 1, 7, 4, tzinfo=UTC)
    assert (
        client.post(
            "/api/v1/schedule/" + entry["id"] + "/check-in",
            headers=other_headers,
            json={"status": "completed"},
        ).status_code
        == 404
    )
