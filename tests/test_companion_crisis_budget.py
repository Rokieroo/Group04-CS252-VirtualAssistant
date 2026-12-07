from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from assistant.backend import services
from assistant.backend.models import ChatMessage


def _exhaust_daily_chat_budget(app, user_id, now):
    with app.state.database.sessions() as db:
        db.add_all(
            ChatMessage(
                user_id=user_id,
                mode="buddy",
                role="user",
                content=f"ordinary chat {index}",
                created_at=now - timedelta(minutes=10 * (index + 1)),
            )
            for index in range(15)
        )
        db.commit()


def _chat_rows(app, user_id):
    with app.state.database.sessions() as db:
        return list(
            db.scalars(
                select(ChatMessage).where(ChatMessage.user_id == user_id)
            ).all()
        )


def test_crisis_reply_is_immediate_after_daily_limit_is_exhausted(
    client, app, account, headers, clock
):
    _exhaust_daily_chat_budget(app, account["user"]["id"], clock[0])

    response = client.post(
        "/api/v1/ai/chat", headers=headers, json={"message": "I want to die"}
    )

    assert response.status_code == 200
    assert "111" in response.json()["reply"]
    assert response.json()["fallback_reason"] == "crisis_intervention"
    assert len(_chat_rows(app, account["user"]["id"])) == 15


def test_retried_crisis_reply_does_not_duplicate_history(client, app, account, headers):
    for _ in range(5):
        response = client.post(
            "/api/v1/ai/chat", headers=headers, json={"message": "I want to die"}
        )
        assert response.status_code == 200
        assert "111" in response.json()["reply"]

    rows = _chat_rows(app, account["user"]["id"])
    assert len(rows) == 2
    assert all(row.safety_flag == 1 for row in rows)


def test_crisis_reply_survives_history_read_failure(monkeypatch, clock):
    class FailingHistoryDB:
        rolled_back = False

        def scalars(self, statement):
            raise RuntimeError("history database unavailable")

        def rollback(self):
            self.rolled_back = True

    db = FailingHistoryDB()
    reply = services.crisis_chat_reply(
        db,
        SimpleNamespace(id="user-1", timezone="UTC"),
        clock[0],
        "buddy",
        vietnamese=False,
    )

    assert reply.safety_flag is True
    assert reply.fallback_reason == "crisis_intervention"
    assert "111" in reply.reply
    assert db.rolled_back is True


def test_crisis_reply_skips_recent_crisis_query_over_budget(monkeypatch, clock):
    class QueryTrackingDB:
        scalar_calls = 0

        def scalar(self, statement):
            self.scalar_calls += 1
            raise AssertionError("recent crisis history should not be queried")

        def add(self, row):
            raise AssertionError("over-budget crisis history should not be written")

        def commit(self):
            raise AssertionError("over-budget crisis history should not be committed")

        def rollback(self):
            pass

    monkeypatch.setattr(
        services,
        "companion_daily_minutes",
        lambda db, user, now: services.DAILY_CHAT_LIMIT_MINUTES,
    )
    db = QueryTrackingDB()
    reply = services.crisis_chat_reply(
        db,
        SimpleNamespace(id="user-1", timezone="UTC"),
        clock[0],
        "buddy",
        vietnamese=False,
    )

    assert reply.safety_flag is True
    assert "111" in reply.reply
    assert db.scalar_calls == 0
