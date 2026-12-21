"""Companion Mina visual-novel story and achievements endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.companion.achievements import AchievementFacts, evaluate_achievements
from app.companion.engagement import DAILY_CHAT_LIMIT_MINUTES
from app.companion.persona import companion_mode
from app.companion.story import (
    Language,
    Route,
    StoryError,
    build_story_state,
    count_finished_chapters,
    get_chapters,
    reached_best_ending,
    resolve_story_route,
    validate_choice_submission,
)

from .companion_service import companion_daily_minutes, companion_status
from .dependencies import DB, CurrentUser
from .models import ChatMessage, MinaAchievement, MinaStoryChoice, User

router = APIRouter(prefix="/ai", tags=["AI companion"])


class StoryChoiceOptionOut(BaseModel):
    id: str
    text: str


class StoryBeatOut(BaseModel):
    id: str
    chapter_id: str
    order: int
    speaker: str
    mood: str
    text: str
    choices: list[StoryChoiceOptionOut]


class CompletedBeatOut(BaseModel):
    beat_id: str
    speaker: str
    mood: str
    text: str
    choice_id: str
    choice_text: str
    reaction: str


class StoryChapterOut(BaseModel):
    id: str
    scene_id: str
    order: int
    title: str
    setting: str
    unlock_hint: str
    status: Literal["locked", "available", "finished"]
    beats_completed: int
    beats_total: int
    completed_beats: list[CompletedBeatOut]


class StoryEndingOut(BaseModel):
    id: str
    tier: Literal["warm", "close", "best"]
    title: str
    summary: str
    message: str
    is_best: bool


class StoryStateOut(BaseModel):
    route: Literal["friendship", "romance"]
    language: Literal["en", "vi"]
    affection: int
    max_affection: int
    completed_chapters: int
    total_chapters: int
    all_finished: bool
    daily_limit_reached: bool
    chapters: list[StoryChapterOut]
    current_chapter_id: str | None
    current_beat: StoryBeatOut | None
    ending: StoryEndingOut | None


class StoryChoiceIn(BaseModel):
    beat_id: str = Field(min_length=1, max_length=64)
    choice_id: str = Field(min_length=1, max_length=64)


class UnlockedAchievementNoticeOut(BaseModel):
    id: str
    title: str
    description: str


class StoryChoiceResultOut(BaseModel):
    beat_id: str
    choice_id: str
    reaction: str
    mood: str
    idempotent: bool
    story: StoryStateOut
    newly_unlocked: list[UnlockedAchievementNoticeOut]


class AchievementItemOut(BaseModel):
    id: str
    category: Literal["chat", "study", "story"]
    title: str
    description: str
    current: int
    target: int
    unlocked: bool
    unlocked_at: datetime | None


class AchievementsOut(BaseModel):
    language: Literal["en", "vi"]
    items: list[AchievementItemOut]
    newly_unlocked: list[str]
    unlocked_count: int
    total_count: int


def _user_zone(user: User) -> ZoneInfo | type[UTC]:
    try:
        return ZoneInfo(user.timezone)
    except ZoneInfoNotFoundError:
        return UTC


def _resolve_context(
    request: Request, user: User
) -> tuple[datetime, ZoneInfo | type[UTC], str, Route, Language]:
    now = request.app.state.now()
    zone = _user_zone(user)
    local_date = now.astimezone(zone).date()
    gf_enabled = bool(request.app.state.settings.girlfriend_enabled)
    mode = companion_mode(user, local_date, gf_enabled)
    route = resolve_story_route(user, local_date, gf_enabled)
    language: Language = (
        user.language
        if user.language in ("en", "vi")
        else ("vi" if user.account_level == "k12" else "en")
    )
    return now, zone, mode, route, language


def _load_answered_choices(
    db: DB, user_id: str, route: Route
) -> dict[str, tuple[str, int]]:
    rows = db.scalars(
        select(MinaStoryChoice).where(
            MinaStoryChoice.user_id == user_id,
            MinaStoryChoice.route == route,
        )
    ).all()
    return {row.beat_id: (row.choice_id, row.points) for row in rows}


def _evaluate_and_store_achievements(
    db: DB,
    user: User,
    *,
    now: datetime,
    zone: ZoneInfo | type[UTC],
    route: Route,
    language: Language,
    gf_enabled: bool,
    status=None,
) -> AchievementsOut:
    status_obj = status or companion_status(db, user, now, gf_enabled)

    chat_timestamps = list(
        db.scalars(
            select(ChatMessage.created_at).where(
                ChatMessage.user_id == user.id,
                ChatMessage.role == "user",
                ChatMessage.safety_flag == 0,
            )
        ).all()
    )
    user_message_count = len(chat_timestamps)
    chat_local_days = len({ts.astimezone(zone).date() for ts in chat_timestamps})

    # Non-romance users only ever evaluate friendship rows; verified romance users
    # keep progress across either route while never exposing romance to others.
    allowed_routes: tuple[Route, ...] = (
        ("friendship", "romance") if route == "romance" else ("friendship",)
    )
    max_finished_chapters = 0
    best_ending_earned = False
    for candidate_route in allowed_routes:
        answered = _load_answered_choices(db, user.id, candidate_route)
        finished_count, _ = count_finished_chapters(candidate_route, set(answered))
        max_finished_chapters = max(max_finished_chapters, finished_count)
        if reached_best_ending(candidate_route, answered):
            best_ending_earned = True

    persisted: dict[str, datetime] = {
        row.achievement_id: row.unlocked_at
        for row in db.scalars(
            select(MinaAchievement).where(MinaAchievement.user_id == user.id)
        )
    }

    facts = AchievementFacts(
        user_message_count=user_message_count,
        chat_local_days=chat_local_days,
        study_streak_days=status_obj.streak_days,
        finished_chapters=max_finished_chapters,
        total_chapters=len(get_chapters(route)),
        reached_best_ending=best_ending_earned,
        done_milestones=status_obj.unlocks.done_milestones,
    )
    items, candidate_new = evaluate_achievements(
        facts, persisted=persisted, language=language
    )

    newly_unlocked: list[str] = []
    if candidate_new:
        for ach_id in candidate_new:
            try:
                with db.begin_nested():
                    db.add(
                        MinaAchievement(
                            user_id=user.id,
                            achievement_id=ach_id,
                            unlocked_at=now,
                        )
                    )
                    db.flush()
                persisted[ach_id] = now
                newly_unlocked.append(ach_id)
            except IntegrityError:
                existing = db.get(MinaAchievement, (user.id, ach_id))
                if existing is not None:
                    persisted[ach_id] = existing.unlocked_at
        db.commit()

    out_items = [
        AchievementItemOut(
            id=item["id"],
            category=item["category"],
            title=item["title"],
            description=item["description"],
            current=item["current"],
            target=item["target"],
            unlocked=item["unlocked"],
            unlocked_at=persisted.get(item["id"], item["unlocked_at"]),
        )
        for item in items
    ]
    return AchievementsOut(
        language=language,
        items=out_items,
        newly_unlocked=newly_unlocked,
        unlocked_count=sum(1 for item in out_items if item.unlocked),
        total_count=len(out_items),
    )


@router.get("/companion/achievements", response_model=AchievementsOut)
def get_achievements(request: Request, db: DB, user: CurrentUser):
    now, zone, _mode, route, language = _resolve_context(request, user)
    gf_enabled = bool(request.app.state.settings.girlfriend_enabled)
    return _evaluate_and_store_achievements(
        db,
        user,
        now=now,
        zone=zone,
        route=route,
        language=language,
        gf_enabled=gf_enabled,
    )


@router.get("/companion/story", response_model=StoryStateOut)
def get_story(request: Request, db: DB, user: CurrentUser):
    now, _zone, mode, route, language = _resolve_context(request, user)
    if mode == "off":
        raise HTTPException(403, "The companion is turned off in your profile")
    gf_enabled = bool(request.app.state.settings.girlfriend_enabled)
    status = companion_status(db, user, now, gf_enabled)
    unlocked_scene_ids = {s.id for s in status.unlocks.scenes if s.unlocked}
    answered = _load_answered_choices(db, user.id, route)
    payload = build_story_state(
        route=route,
        language=language,
        unlocked_scene_ids=unlocked_scene_ids,
        answered_choices=answered,
        daily_limit_reached=status.daily_limit_reached,
    )
    return StoryStateOut(**payload)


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
    now, zone, mode, route, language = _resolve_context(request, user)
    if mode == "off":
        raise HTTPException(403, "The companion is turned off in your profile")
    gf_enabled = bool(request.app.state.settings.girlfriend_enabled)
    status = companion_status(db, user, now, gf_enabled)
    unlocked_scene_ids = {s.id for s in status.unlocks.scenes if s.unlocked}
    answered = _load_answered_choices(db, user.id, route)

    try:
        chapter, beat, choice, is_idempotent = validate_choice_submission(
            route=route,
            unlocked_scene_ids=unlocked_scene_ids,
            answered_choices=answered,
            beat_id=data.beat_id,
            choice_id=data.choice_id,
        )
    except StoryError as exc:
        raise HTTPException(exc.http_status, exc.message) from None

    newly_unlocked_notices: list[UnlockedAchievementNoticeOut] = []
    if not is_idempotent:
        if companion_daily_minutes(db, user, now) >= DAILY_CHAT_LIMIT_MINUTES:
            raise HTTPException(
                429,
                "Daily companion limit reached. Take a breather and come back tomorrow.",
            )
        db.add(
            MinaStoryChoice(
                user_id=user.id,
                route=route,
                chapter_id=chapter.id,
                beat_id=beat.id,
                choice_id=choice.id,
                points=choice.points,
                created_at=now,
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.scalar(
                select(MinaStoryChoice).where(
                    MinaStoryChoice.user_id == user.id,
                    MinaStoryChoice.route == route,
                    MinaStoryChoice.beat_id == beat.id,
                )
            )
            if existing is not None and existing.choice_id == choice.id:
                is_idempotent = True
            else:
                raise HTTPException(
                    409, "This beat was already answered with a different choice"
                ) from None

    answered = _load_answered_choices(db, user.id, route)
    if not is_idempotent:
        ach = _evaluate_and_store_achievements(
            db,
            user,
            now=now,
            zone=zone,
            route=route,
            language=language,
            gf_enabled=gf_enabled,
            status=status,
        )
        new_set = set(ach.newly_unlocked)
        newly_unlocked_notices = [
            UnlockedAchievementNoticeOut(
                id=item.id, title=item.title, description=item.description
            )
            for item in ach.items
            if item.id in new_set
        ]

    payload = build_story_state(
        route=route,
        language=language,
        unlocked_scene_ids=unlocked_scene_ids,
        answered_choices=answered,
        daily_limit_reached=status.daily_limit_reached,
    )
    return StoryChoiceResultOut(
        beat_id=beat.id,
        choice_id=choice.id,
        reaction=choice.reaction.for_lang(language),
        mood=choice.mood,
        idempotent=is_idempotent,
        story=StoryStateOut(**payload),
        newly_unlocked=newly_unlocked_notices,
    )


@router.post("/companion/story/restart", response_model=StoryStateOut)
def restart_story(request: Request, db: DB, user: CurrentUser):
    now, _zone, mode, route, language = _resolve_context(request, user)
    if mode == "off":
        raise HTTPException(403, "The companion is turned off in your profile")
    gf_enabled = bool(request.app.state.settings.girlfriend_enabled)
    db.execute(
        delete(MinaStoryChoice).where(
            MinaStoryChoice.user_id == user.id,
            MinaStoryChoice.route == route,
        )
    )
    db.commit()
    status = companion_status(db, user, now, gf_enabled)
    unlocked_scene_ids = {s.id for s in status.unlocks.scenes if s.unlocked}
    payload = build_story_state(
        route=route,
        language=language,
        unlocked_scene_ids=unlocked_scene_ids,
        answered_choices={},
        daily_limit_reached=status.daily_limit_reached,
    )
    return StoryStateOut(**payload)
