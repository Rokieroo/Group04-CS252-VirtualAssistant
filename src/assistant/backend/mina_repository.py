"""Persistence and orchestration helpers for Mina's story and achievements."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.companion.achievements import AchievementFacts, evaluate_achievements
from app.companion.story import (
    Language,
    Route,
    StoryError,
    build_story_state,
    count_finished_chapters,
    get_chapters,
    reached_best_ending,
    validate_choice_submission,
)

from .companion_service import _user_zone, companion_status
from .models import ChatMessage, MinaAchievement, MinaStoryChoice, User
from .schemas import (
    AchievementItemOut,
    AchievementsOut,
    CompanionStatusOut,
    StoryChoiceIn,
    StoryChoiceResultOut,
    StoryStateOut,
    UnlockedAchievementNoticeOut,
)

_CHAT_ACHIEVEMENT_IDS = frozenset({"first_message", "fifty_messages", "seven_chat_days"})


resolve_user_zone = _user_zone


def load_answered_choices_by_route(
    db: Session,
    user_id: str,
    routes: tuple[Route, ...],
) -> dict[Route, dict[str, tuple[str, int]]]:
    """Fetch persisted story choices for one or more routes in a single query."""
    grouped: dict[Route, dict[str, tuple[str, int]]] = {r: {} for r in routes}
    rows = db.scalars(
        select(MinaStoryChoice).where(
            MinaStoryChoice.user_id == user_id,
            MinaStoryChoice.route.in_(routes),
        )
    ).all()
    for row in rows:
        grouped.setdefault(row.route, {})[row.beat_id] = (row.choice_id, row.points)
    return grouped


def evaluate_and_store_achievements(
    db: Session,
    user: User,
    *,
    now: datetime,
    zone: ZoneInfo | type[UTC],
    route: Route,
    language: Language,
    gf_enabled: bool,
    status: CompanionStatusOut | None = None,
    answered_by_route: dict[Route, dict[str, tuple[str, int]]] | None = None,
    persist: bool = True,
) -> AchievementsOut:
    """Evaluate Mina achievements; skip scanning chat_messages once chat badges are earned."""
    status_obj = status or companion_status(db, user, now, gf_enabled)

    persisted: dict[str, datetime] = {
        row.achievement_id: row.unlocked_at
        for row in db.scalars(
            select(MinaAchievement).where(MinaAchievement.user_id == user.id)
        )
    }

    if _CHAT_ACHIEVEMENT_IDS.issubset(persisted.keys()):
        # Avoid scanning lifetime chat_messages once all chat-based badges are unlocked.
        user_message_count = 50
        chat_local_days = 7
    else:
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
    if answered_by_route is None or not all(
        r in answered_by_route for r in allowed_routes
    ):
        missing = tuple(
            r
            for r in allowed_routes
            if answered_by_route is None or r not in answered_by_route
        )
        loaded = load_answered_choices_by_route(db, user.id, missing)
        merged_answers: dict[Route, dict[str, tuple[str, int]]] = dict(
            answered_by_route or {}
        )
        merged_answers.update(loaded)
    else:
        merged_answers = answered_by_route

    max_finished_chapters = 0
    best_ending_earned = False
    for candidate_route in allowed_routes:
        answered = merged_answers.get(candidate_route, {})
        finished_count, _ = count_finished_chapters(candidate_route, set(answered))
        max_finished_chapters = max(max_finished_chapters, finished_count)
        if reached_best_ending(candidate_route, answered):
            best_ending_earned = True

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
    if persist and candidate_new:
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


def get_story_state(
    db: Session,
    user: User,
    *,
    now: datetime,
    route: Route,
    language: Language,
    gf_enabled: bool,
) -> StoryStateOut:
    """Return the learner's current Mina story state for the resolved route."""
    status = companion_status(db, user, now, gf_enabled)
    unlocked_scene_ids = {s.id for s in status.unlocks.scenes if s.unlocked}
    answered = load_answered_choices_by_route(db, user.id, (route,))[route]
    payload = build_story_state(
        route=route,
        language=language,
        unlocked_scene_ids=unlocked_scene_ids,
        answered_choices=answered,
        daily_limit_reached=status.daily_limit_reached,
    )
    return StoryStateOut(**payload)


def record_story_choice(
    db: Session,
    user: User,
    data: StoryChoiceIn,
    *,
    now: datetime,
    zone: ZoneInfo | type[UTC],
    route: Route,
    language: Language,
    gf_enabled: bool,
) -> StoryChoiceResultOut:
    """Validate and persist a Mina story choice, returning updated state & new badges."""
    status = companion_status(db, user, now, gf_enabled)
    unlocked_scene_ids = {s.id for s in status.unlocks.scenes if s.unlocked}
    allowed_routes: tuple[Route, ...] = (
        ("friendship", "romance") if route == "romance" else ("friendship",)
    )
    answered_by_route = load_answered_choices_by_route(db, user.id, allowed_routes)
    answered = answered_by_route[route]

    chapter, beat, choice, is_idempotent = validate_choice_submission(
        route=route,
        unlocked_scene_ids=unlocked_scene_ids,
        answered_choices=answered,
        beat_id=data.beat_id,
        choice_id=data.choice_id,
    )

    newly_unlocked_notices: list[UnlockedAchievementNoticeOut] = []
    if not is_idempotent:
        if status.daily_limit_reached:
            raise StoryError(
                "daily_limit_reached",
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
            answered[beat.id] = (choice.id, choice.points)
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
                answered[beat.id] = (existing.choice_id, existing.points)
            else:
                raise StoryError(
                    "conflict",
                    "This beat was already answered with a different choice",
                ) from None

    if not is_idempotent:
        ach = evaluate_and_store_achievements(
            db,
            user,
            now=now,
            zone=zone,
            route=route,
            language=language,
            gf_enabled=gf_enabled,
            status=status,
            answered_by_route=answered_by_route,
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


def reset_story_route(
    db: Session,
    user: User,
    *,
    now: datetime,
    route: Route,
    language: Language,
    gf_enabled: bool,
) -> StoryStateOut:
    """Clear choices for the user's active story route and return fresh state."""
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
