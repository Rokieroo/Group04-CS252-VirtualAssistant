"""Hand-written, bilingual, deterministic visual-novel story for companion Mina.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
Story script content lives in ``data/companion/story_{friendship,romance}.json``
and is validated at load time. Chapter titles and unlock hints are hydrated
from ``app.companion.engagement.SCENES``.

Two structurally identical routes exist:
- ``friendship``: available to every learner (including K-12 and unverified accounts).
- ``romance``: available ONLY when ``girlfriend_access_state(...) == "available"``
  AND the learner's effective ``companion_mode`` is ``"girlfriend"``.

Both routes stay wholesome, openly acknowledge that Mina is an AI character,
respect healthy study pacing, and encourage real-world friendships.
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from app.companion.engagement import SCENES
from app.companion.persona import companion_mode, girlfriend_access_state

Route = Literal["friendship", "romance"]
Language = Literal["en", "vi"]
ChapterStatus = Literal["locked", "available", "finished"]
EndingTier = Literal["warm", "close", "best"]
Mood = Literal["neutral", "happy", "tired", "stressed"]

_STORY_DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "companion"
_SCENES_BY_ID = {scene.id: scene for scene in SCENES}


@dataclass(frozen=True)
class LocalizedText:
    en: str
    vi: str

    def for_lang(self, language: Language) -> str:
        return self.vi if language == "vi" else self.en


@dataclass(frozen=True)
class StoryChoice:
    id: str
    text: LocalizedText
    reaction: LocalizedText
    points: int
    mood: Mood = "happy"


@dataclass(frozen=True)
class StoryBeat:
    id: str
    chapter_id: str
    order: int
    speaker: str
    mood: Mood
    text: LocalizedText
    choices: tuple[StoryChoice, ...]


@dataclass(frozen=True)
class StoryChapter:
    id: str
    scene_id: str
    order: int
    title: LocalizedText
    setting: LocalizedText
    unlock_hint: LocalizedText
    beats: tuple[StoryBeat, ...]


@dataclass(frozen=True)
class StoryEnding:
    id: str
    tier: EndingTier
    min_points: int
    title: LocalizedText
    summary: LocalizedText
    message: LocalizedText
    is_best: bool = False


class StoryError(Exception):
    """Pure domain error raised when validating a story choice."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parse_text(raw: dict[str, str]) -> LocalizedText:
    return LocalizedText(en=raw["en"], vi=raw["vi"])


def _scene_title(scene_id: str, route: Route) -> LocalizedText:
    scene = _SCENES_BY_ID[scene_id]
    if route == "romance":
        return LocalizedText(en=scene.girlfriend_title, vi=scene.girlfriend_title_vi)
    return LocalizedText(en=scene.buddy_title, vi=scene.buddy_title_vi)


def _scene_hint(scene_id: str, route: Route) -> LocalizedText:
    scene = _SCENES_BY_ID[scene_id]
    if route == "romance":
        return LocalizedText(en=scene.girlfriend_description, vi=scene.girlfriend_description_vi)
    return LocalizedText(en=scene.buddy_description, vi=scene.buddy_description_vi)


@functools.lru_cache(maxsize=2)
def _load_route_data(route: Route) -> tuple[tuple[StoryChapter, ...], tuple[StoryEnding, ...]]:
    path = _STORY_DATA_DIR / f"story_{route}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("route") != route:
        raise ValueError(f"Story file {path} declares route {raw.get('route')!r}, expected {route!r}")

    seen_chapter_ids: set[str] = set()
    seen_beat_ids: set[str] = set()
    chapters: list[StoryChapter] = []

    for ch_raw in raw["chapters"]:
        ch_id = ch_raw["id"]
        if ch_id in seen_chapter_ids:
            raise ValueError(f"Duplicate chapter id {ch_id!r} in route {route!r}")
        seen_chapter_ids.add(ch_id)

        scene_id = ch_raw["scene_id"]
        if scene_id not in _SCENES_BY_ID:
            raise ValueError(f"Unknown scene_id {scene_id!r} in chapter {ch_id!r} ({route!r})")

        beats: list[StoryBeat] = []
        for b_raw in ch_raw["beats"]:
            b_id = b_raw["id"]
            if b_id in seen_beat_ids:
                raise ValueError(f"Duplicate beat id {b_id!r} in route {route!r}")
            seen_beat_ids.add(b_id)

            seen_choice_ids: set[str] = set()
            choices: list[StoryChoice] = []
            for c_raw in b_raw["choices"]:
                c_id = c_raw["id"]
                if c_id in seen_choice_ids:
                    raise ValueError(f"Duplicate choice id {c_id!r} in beat {b_id!r} ({route!r})")
                seen_choice_ids.add(c_id)
                choices.append(
                    StoryChoice(
                        id=c_id,
                        text=_parse_text(c_raw["text"]),
                        reaction=_parse_text(c_raw["reaction"]),
                        points=int(c_raw["points"]),
                        mood=c_raw.get("mood", "happy"),
                    )
                )
            beats.append(
                StoryBeat(
                    id=b_id,
                    chapter_id=ch_id,
                    order=int(b_raw["order"]),
                    speaker=b_raw["speaker"],
                    mood=b_raw["mood"],
                    text=_parse_text(b_raw["text"]),
                    choices=tuple(choices),
                )
            )
        chapters.append(
            StoryChapter(
                id=ch_id,
                scene_id=scene_id,
                order=int(ch_raw["order"]),
                title=_scene_title(scene_id, route),
                setting=_parse_text(ch_raw["setting"]),
                unlock_hint=_scene_hint(scene_id, route),
                beats=tuple(beats),
            )
        )

    endings = tuple(
        StoryEnding(
            id=e_raw["id"],
            tier=e_raw["tier"],
            min_points=int(e_raw["min_points"]),
            title=_parse_text(e_raw["title"]),
            summary=_parse_text(e_raw["summary"]),
            message=_parse_text(e_raw["message"]),
            is_best=bool(e_raw.get("is_best", False)),
        )
        for e_raw in raw["endings"]
    )
    if not endings:
        raise ValueError(f"Route {route!r} has no endings")
    min_points_list = [e.min_points for e in endings]
    if min_points_list != sorted(min_points_list):
        raise ValueError(f"Endings for route {route!r} must be sorted by min_points ascending")
    best_count = sum(1 for e in endings if e.is_best)
    if best_count != 1:
        raise ValueError(f"Route {route!r} must have exactly 1 best ending, found {best_count}")

    return tuple(chapters), endings


def resolve_story_route(user, today: date, girlfriend_enabled: bool) -> Route:
    """Decide the story route on the server from live access state and effective mode.

    Romance is allowed ONLY when ``girlfriend_access_state`` is ``"available"``
    AND the effective ``companion_mode`` is ``"girlfriend"``. Everyone else gets
    ``"friendship"``.
    """
    if (
        girlfriend_access_state(user, today, girlfriend_enabled) == "available"
        and companion_mode(user, today, girlfriend_enabled) == "girlfriend"
    ):
        return "romance"
    return "friendship"


def get_chapters(route: Route) -> tuple[StoryChapter, ...]:
    return _load_route_data(route)[0]


def get_endings(route: Route) -> tuple[StoryEnding, ...]:
    return _load_route_data(route)[1]


def max_affection(route: Route) -> int:
    return sum(
        max(choice.points for choice in beat.choices)
        for chapter in get_chapters(route)
        for beat in chapter.beats
    )


def find_beat(route: Route, beat_id: str) -> tuple[StoryChapter, StoryBeat] | None:
    for chapter in get_chapters(route):
        for beat in chapter.beats:
            if beat.id == beat_id:
                return chapter, beat
    return None


def find_choice(beat: StoryBeat, choice_id: str) -> StoryChoice | None:
    for choice in beat.choices:
        if choice.id == choice_id:
            return choice
    return None


def resolve_ending(route: Route, total_points: int) -> StoryEnding:
    endings = get_endings(route)
    chosen = endings[0]
    for ending in endings:
        if total_points >= ending.min_points:
            chosen = ending
    return chosen


def _valid_affection(route: Route, answered_choices: dict[str, tuple[str, int]]) -> int:
    """Sum affection points across valid beats in ``route`` only, ignoring orphan beat IDs."""
    valid_beat_ids = {beat.id for ch in get_chapters(route) for beat in ch.beats}
    return sum(points for bid, (_, points) in answered_choices.items() if bid in valid_beat_ids)


def _chapter_statuses(
    route: Route,
    unlocked_scene_ids: set[str],
    answered_beat_ids: set[str],
) -> list[ChapterStatus]:
    """Compute chapter statuses sequentially.

    Once a chapter's beats are all answered (and all earlier chapters are finished),
    it remains ``"finished"`` even if ``unlocked_scene_ids`` later shrinks.
    """
    statuses: list[ChapterStatus] = []
    prev_finished = True
    for chapter in get_chapters(route):
        scene_open = chapter.scene_id in unlocked_scene_ids
        all_beats_done = all(beat.id in answered_beat_ids for beat in chapter.beats)
        if prev_finished and all_beats_done:
            statuses.append("finished")
            prev_finished = True
        elif not (scene_open and prev_finished):
            statuses.append("locked")
            prev_finished = False
        else:
            statuses.append("available")
            prev_finished = False
    return statuses


def count_finished_chapters(
    route: Route, answered_beat_ids: set[str]
) -> tuple[int, bool]:
    """Return ``(finished_chapter_count, all_finished)`` in sequential chapter order."""
    statuses = _chapter_statuses(route, set(), answered_beat_ids)
    finished = sum(1 for status in statuses if status == "finished")
    return finished, finished == len(statuses)


def reached_best_ending(route: Route, answered_choices: dict[str, tuple[str, int]]) -> bool:
    """True iff every chapter on ``route`` is finished and valid points hit the best ending."""
    _, all_done = count_finished_chapters(route, set(answered_choices))
    if not all_done:
        return False
    return resolve_ending(route, _valid_affection(route, answered_choices)).is_best


def validate_choice_submission(
    *,
    route: Route,
    unlocked_scene_ids: set[str],
    answered_choices: dict[str, tuple[str, int]],
    beat_id: str,
    choice_id: str,
) -> tuple[StoryChapter, StoryBeat, StoryChoice, bool]:
    """Validate a choice submission.

    Returns ``(chapter, beat, choice, is_idempotent)`` or raises ``StoryError``
    with pure ``code`` values:
    - ``"not_found"``: unknown beat
    - ``"invalid_choice"``: unknown choice for that beat
    - ``"conflict"``: beat already answered with a different choice
    - ``"chapter_locked"``: chapter locked by study progress or previous chapter
    - ``"out_of_order"``: earlier beat in the chapter not yet answered
    """
    found = find_beat(route, beat_id)
    if found is None:
        raise StoryError("not_found", "Story beat not found")
    chapter, beat = found

    choice = find_choice(beat, choice_id)
    if choice is None:
        raise StoryError("invalid_choice", "Invalid choice for this beat")

    if beat.id in answered_choices:
        existing_choice_id, _ = answered_choices[beat.id]
        if existing_choice_id == choice.id:
            return chapter, beat, choice, True
        raise StoryError(
            "conflict",
            "This beat was already answered with a different choice",
        )

    chapters = get_chapters(route)
    statuses = _chapter_statuses(route, unlocked_scene_ids, set(answered_choices))
    chapter_index = next(i for i, ch in enumerate(chapters) if ch.id == chapter.id)
    if statuses[chapter_index] == "locked":
        raise StoryError(
            "chapter_locked",
            "Complete the required study progress and previous chapter first",
        )

    for earlier in chapter.beats:
        if earlier.id == beat.id:
            break
        if earlier.id not in answered_choices:
            raise StoryError(
                "out_of_order",
                "Answer the earlier beats in this chapter first",
            )

    return chapter, beat, choice, False


def build_story_state(
    *,
    route: Route,
    language: Language,
    unlocked_scene_ids: set[str],
    answered_choices: dict[str, tuple[str, int]],
    daily_limit_reached: bool = False,
) -> dict:
    """Build the client-safe story payload (NEVER includes choice point values)."""
    chapters = get_chapters(route)
    statuses = _chapter_statuses(route, unlocked_scene_ids, set(answered_choices))

    chapter_payloads: list[dict] = []
    current_chapter_id: str | None = None
    current_beat_payload: dict | None = None
    completed_chapters = 0

    for chapter, status in zip(chapters, statuses, strict=True):
        if status == "finished":
            completed_chapters += 1

        completed_beats: list[dict] = []
        for beat in chapter.beats:
            if beat.id in answered_choices:
                chosen_id, _ = answered_choices[beat.id]
                chosen = find_choice(beat, chosen_id)
                if chosen is not None:
                    completed_beats.append(
                        {
                            "beat_id": beat.id,
                            "speaker": beat.speaker,
                            "mood": chosen.mood,
                            "text": beat.text.for_lang(language),
                            "choice_id": chosen.id,
                            "choice_text": chosen.text.for_lang(language),
                            "reaction": chosen.reaction.for_lang(language),
                        }
                    )
            elif status == "available" and current_beat_payload is None:
                current_chapter_id = chapter.id
                current_beat_payload = {
                    "id": beat.id,
                    "chapter_id": chapter.id,
                    "order": beat.order,
                    "speaker": beat.speaker,
                    "mood": beat.mood,
                    "text": beat.text.for_lang(language),
                    "choices": [
                        {
                            "id": option.id,
                            "text": option.text.for_lang(language),
                        }
                        for option in beat.choices
                    ],
                }

        chapter_payloads.append(
            {
                "id": chapter.id,
                "scene_id": chapter.scene_id,
                "order": chapter.order,
                "title": chapter.title.for_lang(language),
                "setting": chapter.setting.for_lang(language),
                "unlock_hint": chapter.unlock_hint.for_lang(language),
                "status": status,
                "beats_completed": len(completed_beats),
                "beats_total": len(chapter.beats),
                "completed_beats": completed_beats,
            }
        )

    affection = _valid_affection(route, answered_choices)
    all_finished = completed_chapters == len(chapters)
    ending_payload: dict | None = None
    if all_finished:
        ending = resolve_ending(route, affection)
        ending_payload = {
            "id": ending.id,
            "tier": ending.tier,
            "title": ending.title.for_lang(language),
            "summary": ending.summary.for_lang(language),
            "message": ending.message.for_lang(language),
            "is_best": ending.is_best,
        }

    return {
        "route": route,
        "language": language,
        "affection": affection,
        "max_affection": max_affection(route),
        "completed_chapters": completed_chapters,
        "total_chapters": len(chapters),
        "all_finished": all_finished,
        "daily_limit_reached": daily_limit_reached,
        "chapters": chapter_payloads,
        "current_chapter_id": current_chapter_id,
        "current_beat": current_beat_payload,
        "ending": ending_payload,
    }
