"""Companion chat with private, persisted per-user history."""

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import delete, func, select

from app.companion import DAILY_CHAT_LIMIT_MINUTES, companion_mode, daily_limit_reply
from app.companion.chat import resolve_reply_language
from app.safety import crisis_language

from .companion_service import learner_today
from .dependencies import DB, CurrentUser
from .llm_usage import track_llm_usage
from .models import ChatMessage
from .schemas import ChatOut, ChatRequest, CompanionStatusOut, MessageOut
from .services import (
    companion_daily_minutes,
    companion_reply,
    companion_status,
    crisis_chat_reply,
)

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
        user, learner_today(user, now), request.app.state.settings.girlfriend_enabled
    )
    if mode == "off":
        raise HTTPException(403, "The companion is turned off in your profile")
    language = crisis_language(data.message)
    if language is not None:
        # Crisis support comes in the language chosen in Settings, else the message's.
        if user.language in ("vi", "en"):
            language = user.language
        return crisis_chat_reply(db, user, now, mode, vietnamese=language == "vi")
    if companion_daily_minutes(db, user, now) >= DAILY_CHAT_LIMIT_MINUTES:
        return ChatOut(
            reply=daily_limit_reply(
                resolve_reply_language(data.message, user.account_level, user.language)
            ),
            provider="offline",
            fallback_reason="daily_limit_reached",
            safety_flag=False,
        )
    # Count ordinary turns across workers because they may hit the paid LLM.
    # Concurrent bursts can overshoot by a few requests.
    recent = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(
            ChatMessage.user_id == user.id,
            ChatMessage.role == "user",
            ChatMessage.safety_flag == 0,
            ChatMessage.created_at > now - timedelta(minutes=1),
        )
    )
    if recent >= CHAT_PER_MINUTE:
        raise HTTPException(
            429, "You are sending messages too fast", headers={"Retry-After": "60"}
        )
    with track_llm_usage(db, "companion", now):
        reply = companion_reply(
            db, user, data, request.app.state.companion, now, mode, now_fn=request.app.state.now
        )
    return reply


@router.get("/status", response_model=CompanionStatusOut)
def status(request: Request, db: DB, user: CurrentUser):
    return companion_status(
        db,
        user,
        request.app.state.now(),
        request.app.state.settings.girlfriend_enabled,
    )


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
            learner_today(user, request.app.state.now()),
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
