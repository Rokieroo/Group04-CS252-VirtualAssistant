"""Pure, deterministic achievements earned through healthy Mina chats, study, and story.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
Intentionally excludes long-session achievements to stay aligned with wellbeing caps.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.companion.story import Language

AchievementCategory = Literal["chat", "study", "story"]


@dataclass(frozen=True)
class AchievementFacts:
    """Caller-supplied facts computed from the user's own non-safety-flagged data."""

    user_message_count: int = 0
    chat_local_days: int = 0
    study_streak_days: int = 0
    finished_chapters: int = 0
    total_chapters: int = 5
    reached_best_ending: bool = False
    done_milestones: int = 0


@dataclass(frozen=True)
class AchievementDefinition:
    id: str
    category: AchievementCategory
    title_en: str
    title_vi: str
    description_en: str
    description_vi: str
    target: int
    measure: Callable[[AchievementFacts], int]
    target_fn: Callable[[AchievementFacts], int] | None = None

    def resolve_target(self, facts: AchievementFacts) -> int:
        return self.target_fn(facts) if self.target_fn is not None else self.target

    def format_description(self, target: int, *, vi: bool) -> str:
        template = self.description_vi if vi else self.description_en
        return template.format(target=target)


ACHIEVEMENTS: tuple[AchievementDefinition, ...] = (
    AchievementDefinition(
        id="first_message",
        category="chat",
        title_en="First Hello",
        title_vi="Lời chào đầu tiên",
        description_en="Send your first message to Mina.",
        description_vi="Gửi tin nhắn đầu tiên cho Mina.",
        target=1,
        measure=lambda f: max(0, f.user_message_count),
    ),
    AchievementDefinition(
        id="fifty_messages",
        category="chat",
        title_en="Regular Check-in",
        title_vi="Trò chuyện gắn bó",
        description_en="Send 50 messages to Mina.",
        description_vi="Gửi 50 tin nhắn trò chuyện cùng Mina.",
        target=50,
        measure=lambda f: max(0, f.user_message_count),
    ),
    AchievementDefinition(
        id="seven_chat_days",
        category="chat",
        title_en="Seven-Day Companion",
        title_vi="7 ngày đồng hành",
        description_en="Chat with Mina on 7 different days.",
        description_vi="Trò chuyện cùng Mina vào 7 ngày khác nhau.",
        target=7,
        measure=lambda f: max(0, f.chat_local_days),
    ),
    AchievementDefinition(
        id="three_day_streak",
        category="study",
        title_en="Three-Day Rhythm",
        title_vi="Nhịp học 3 ngày",
        description_en="Reach a 3-day study streak.",
        description_vi="Đạt chuỗi học 3 ngày liên tiếp.",
        target=3,
        measure=lambda f: max(0, f.study_streak_days),
    ),
    AchievementDefinition(
        id="first_chapter",
        category="story",
        title_en="Chapter One",
        title_vi="Chương đầu tiên",
        description_en="Finish your first story chapter with Mina.",
        description_vi="Hoàn thành chương truyện đầu tiên cùng Mina.",
        target=1,
        measure=lambda f: max(0, f.finished_chapters),
    ),
    AchievementDefinition(
        id="all_chapters",
        category="story",
        title_en="Full Journey",
        title_vi="Trọn vẹn hành trình",
        description_en="Finish all {target} story chapters with Mina.",
        description_vi="Hoàn thành cả {target} chương truyện cùng Mina.",
        target=5,
        measure=lambda f: max(0, f.finished_chapters),
        target_fn=lambda f: max(1, f.total_chapters),
    ),
    AchievementDefinition(
        id="best_ending",
        category="story",
        title_en="Brightest Ending",
        title_vi="Cái kết rực rỡ",
        description_en="Reach the best ending in Mina's story.",
        description_vi="Đạt cái kết đẹp nhất trong câu chuyện của Mina.",
        target=1,
        measure=lambda f: 1 if f.reached_best_ending else 0,
    ),
    AchievementDefinition(
        id="first_milestone",
        category="study",
        title_en="First Milestone",
        title_vi="Cột mốc đầu tiên",
        description_en="Complete your first study milestone.",
        description_vi="Hoàn thành cột mốc học tập đầu tiên.",
        target=1,
        measure=lambda f: max(0, f.done_milestones),
    ),
)

ACHIEVEMENT_BY_ID: dict[str, AchievementDefinition] = {
    item.id: item for item in ACHIEVEMENTS
}


def evaluate_achievements(
    facts: AchievementFacts,
    *,
    persisted: dict[str, datetime] | None = None,
    language: Language = "en",
) -> tuple[list[dict], list[str]]:
    """Compute progress and unlock state for all 8 achievements.

    Once an achievement is in ``persisted``, it remains unlocked even if a later
    metric (like a study streak or restarted story) drops below the target.

    Returns ``(items, newly_unlocked_ids)``.
    """
    existing = persisted or {}
    vi = language == "vi"
    items: list[dict] = []
    newly_unlocked: list[str] = []

    for defn in ACHIEVEMENTS:
        target = defn.resolve_target(facts)
        raw_current = defn.measure(facts)
        earned_now = raw_current >= target
        unlocked_at = existing.get(defn.id)
        unlocked = unlocked_at is not None or earned_now
        if earned_now and unlocked_at is None:
            newly_unlocked.append(defn.id)
        current = target if unlocked else min(max(0, raw_current), target)
        items.append(
            {
                "id": defn.id,
                "category": defn.category,
                "title": defn.title_vi if vi else defn.title_en,
                "description": defn.format_description(target, vi=vi),
                "current": current,
                "target": target,
                "unlocked": unlocked,
                "unlocked_at": unlocked_at,
            }
        )

    return items, newly_unlocked
