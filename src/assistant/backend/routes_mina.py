"""Companion Mina visual-novel story and achievements endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request

from app.companion.persona import companion_mode
from app.companion.story import Language, Route, StoryError, resolve_story_route

from .companion_service import learner_today
from .dependencies import DB, CurrentUser
from .mina_repository import (
    evaluate_and_store_achievements,
    get_story_state,
    record_story_choice,
    reset_story_route,
    resolve_user_zone,
)
from .models import User
from .schemas import (
    AchievementsOut,
    StoryChoiceIn,
    StoryChoiceResultOut,
    StoryStateOut,
)

router = APIRouter(prefix="/ai", tags=["AI companion"])

_STORY_ERROR_STATUS: dict[str, int] = {
    "not_found": 404,
    "invalid_choice": 422,
    "chapter_locked": 409,
    "out_of_order": 409,
    "conflict": 409,
    "daily_limit_reached": 429,
}


def _resolve_context(
    request: Request, user: User
) -> tuple[datetime, ZoneInfo | type[UTC], str, Route, Language, bool]:
    now = request.app.state.now()
    zone = resolve_user_zone(user.timezone)
    local_date = learner_today(user, now)
    gf_enabled = bool(request.app.state.settings.girlfriend_enabled)
    mode = companion_mode(user, local_date, gf_enabled)
    route = resolve_story_route(user, local_date, gf_enabled)
    language: Language = (
        user.language
        if user.language in ("en", "vi")
        else ("vi" if user.account_level == "k12" else "en")
    )
    return now, zone, mode, route, language, gf_enabled


def _require_companion_enabled(mode: str) -> None:
    if mode == "off":
        raise HTTPException(403, "The companion is turned off in your profile")


@router.get("/companion/achievements", response_model=AchievementsOut)
def get_achievements(request: Request, db: DB, user: CurrentUser):
    now, zone, mode, route, language, gf_enabled = _resolve_context(request, user)
    _require_companion_enabled(mode)
    return evaluate_and_store_achievements(
        db,
        user,
        now=now,
        zone=zone,
        route=route,
        language=language,
        gf_enabled=gf_enabled,
        persist=True,
    )


@router.get("/companion/story", response_model=StoryStateOut)
def get_story(request: Request, db: DB, user: CurrentUser):
    now, _zone, mode, route, language, gf_enabled = _resolve_context(request, user)
    _require_companion_enabled(mode)
    return get_story_state(
        db,
        user,
        now=now,
        route=route,
        language=language,
        gf_enabled=gf_enabled,
    )


@router.post(
    "/companion/story/choices",
    response_model=StoryChoiceResultOut,
    responses={
        404: {"description": "Unknown story beat"},
        409: {"description": "Chapter locked, out-of-order beat, or conflicting choice"},
        422: {"description": "Invalid choice"},
        429: {"description": "Daily companion limit reached"},
    },
)
def submit_story_choice(
    data: StoryChoiceIn, request: Request, db: DB, user: CurrentUser
):
    now, zone, mode, route, language, gf_enabled = _resolve_context(request, user)
    _require_companion_enabled(mode)
    try:
        return record_story_choice(
            db,
            user,
            data,
            now=now,
            zone=zone,
            route=route,
            language=language,
            gf_enabled=gf_enabled,
        )
    except StoryError as exc:
        raise HTTPException(
            _STORY_ERROR_STATUS.get(exc.code, 409), exc.message
        ) from None


@router.post("/companion/story/restart", response_model=StoryStateOut)
def restart_story(request: Request, db: DB, user: CurrentUser):
    now, _zone, mode, route, language, gf_enabled = _resolve_context(request, user)
    _require_companion_enabled(mode)
    return reset_story_route(
        db,
        user,
        now=now,
        route=route,
        language=language,
        gf_enabled=gf_enabled,
    )
