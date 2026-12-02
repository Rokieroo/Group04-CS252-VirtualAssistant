"""Companion chat with private, persisted per-user history."""

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import delete, func, select

from app.companion import companion_mode

from .dependencies import DB, CurrentUser
from .models import ChatMessage
from .schemas import ChatOut, ChatRequest, MessageOut
from .services import companion_reply

router = APIRouter(prefix="/ai", tags=["AI companion"])


CHAT_PER_MINUTE = 10


@router.post(
    "/chat",
    response_model=ChatOut,
    responses={429: {"description": "Chat rate limit reached"}},
)
def chat(data: ChatRequest, request: Request, db: DB, user: CurrentUser):
    now = request.app.state.now()
    mode = companion_mode(
        user, now.date(), request.app.state.settings.girlfriend_enabled
    )
    if mode == "off":
        raise HTTPException(403, "The companion is turned off in your profile")
    # Counted from stored messages, so the limit holds across workers; each call may
    # hit the paid LLM. Concurrent bursts can overshoot by a few requests.
    recent = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(
            ChatMessage.user_id == user.id,
            ChatMessage.role == "user",
            ChatMessage.created_at > now - timedelta(minutes=1),
        )
    )
    if recent >= CHAT_PER_MINUTE:
        raise HTTPException(
            429, "You are sending messages too fast", headers={"Retry-After": "60"}
        )
    return companion_reply(db, user, data, request.app.state.companion, now, mode)


@router.get("/messages", response_model=list[MessageOut])
def history(
    request: Request,
    db: DB,
    user: CurrentUser,
    legacy: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
):
    mode = (
        "legacy"
        if legacy
        else companion_mode(
            user,
            request.app.state.now().date(),
            request.app.state.settings.girlfriend_enabled,
        )
    )
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == user.id, ChatMessage.mode == mode)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


@router.delete("/messages", status_code=204)
def clear_history(
    db: DB,
    user: CurrentUser,
    mode: Literal["buddy", "mentor", "girlfriend", "legacy"] | None = None,
):
    statement = delete(ChatMessage).where(ChatMessage.user_id == user.id)
    if mode:
        statement = statement.where(ChatMessage.mode == mode)
    db.execute(statement)
    db.commit()
    return Response(status_code=204)
