from datetime import timedelta

from sqlalchemy import select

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
