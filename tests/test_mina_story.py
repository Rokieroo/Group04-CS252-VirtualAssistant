"""Tests for companion Mina's deterministic visual-novel story module and API."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.companion.engagement import SCENES
from app.companion.mina import companion_safety_violation
from app.companion.story import (
    StoryError,
    build_story_state,
    count_finished_chapters,
    get_chapters,
    get_endings,
    max_affection,
    reached_best_ending,
    resolve_ending,
    resolve_story_route,
    validate_choice_submission,
)
from assistant.backend.config import Settings
from assistant.backend.main import create_app
from assistant.backend.models import (
    ChatMessage,
    Course,
    MinaAchievement,
    MinaStoryChoice,
    Roadmap,
    RoadmapNode,
    User,
)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register_user(
    client: TestClient,
    *,
    email: str,
    name: str = "Learner",
    birth_year: int = 2004,
    account_level: str = "university",
    parental_consent: bool = False,
) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "name": name,
            "password": "Password123!",
            "birth_year": birth_year,
            "account_level": account_level,
            "parental_consent": parental_consent,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _unlock_all_scenes(app, user_id: str) -> None:
    """Seed 4 completed study milestones so all 5 scenes unlock via compute_unlocks."""
    with app.state.database.sessions() as db:
        course = Course(owner_id=user_id, title="CS Fundamentals", level="university")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="Main Roadmap")
        db.add(roadmap)
        db.flush()
        for idx in range(4):
            db.add(
                RoadmapNode(
                    roadmap_id=roadmap.id,
                    type="milestone",
                    title=f"Milestone {idx + 1}",
                    week=idx + 1,
                    status="verified_passed",
                )
            )
        db.commit()


def _enable_romance_for_user(client: TestClient, token: str) -> None:
    confirm = client.post("/api/v1/me/confirm-adult", headers=_auth(token))
    assert confirm.status_code == 204, confirm.text
    patch = client.patch(
        "/api/v1/me",
        headers=_auth(token),
        json={"companion_mode": "girlfriend"},
    )
    assert patch.status_code == 200, patch.text


def _assert_no_points_key(obj) -> None:
    if isinstance(obj, dict):
        assert "points" not in obj, f"Leaked 'points' field in {obj!r}"
        for value in obj.values():
            _assert_no_points_key(value)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_points_key(item)


def test_story_completeness_bilingual_and_safety():
    """Both routes have 5 chapters matching SCENES, 3 beats, 3 choices (0..3 pts), 3 endings, safe bilingual text."""
    scene_ids = [scene.id for scene in SCENES]
    for route in ("friendship", "romance"):
        chapters = get_chapters(route)
        assert len(chapters) == 5
        assert [ch.scene_id for ch in chapters] == scene_ids
        endings = get_endings(route)
        assert len(endings) == 3
        assert sum(1 for e in endings if e.is_best) == 1
        assert max_affection(route) == 45

        # Endings cover low, middle, and best affection tiers.
        assert resolve_ending(route, 0).tier == "warm"
        assert resolve_ending(route, 25).tier == "close"
        assert resolve_ending(route, 45).tier == "best"
        assert resolve_ending(route, 45).is_best is True

        all_en_texts: list[str] = []
        all_vi_texts: list[str] = []
        for ch in chapters:
            assert len(ch.beats) == 3
            for lang in ("en", "vi"):
                assert ch.title.for_lang(lang).strip()
                assert ch.setting.for_lang(lang).strip()
                assert ch.unlock_hint.for_lang(lang).strip()
            all_en_texts.extend([ch.title.en, ch.setting.en])
            all_vi_texts.extend([ch.title.vi, ch.setting.vi])
            for beat in ch.beats:
                assert len(beat.choices) == 3
                assert beat.text.en.strip() and beat.text.vi.strip()
                all_en_texts.append(beat.text.en)
                all_vi_texts.append(beat.text.vi)
                for choice in beat.choices:
                    assert 0 <= choice.points <= 3
                    assert choice.text.en.strip() and choice.text.vi.strip()
                    assert choice.reaction.en.strip() and choice.reaction.vi.strip()
                    all_en_texts.extend([choice.text.en, choice.reaction.en])
                    all_vi_texts.extend([choice.text.vi, choice.reaction.vi])

        for ending in endings:
            assert ending.title.en.strip() and ending.title.vi.strip()
            assert ending.summary.en.strip() and ending.summary.vi.strip()
            assert ending.message.en.strip() and ending.message.vi.strip()
            all_en_texts.extend([ending.title.en, ending.summary.en, ending.message.en])
            all_vi_texts.extend([ending.title.vi, ending.summary.vi, ending.message.vi])
            # Every ending openly mentions AI and real-world friends.
            assert "AI" in ending.message.en
            assert "AI" in ending.message.vi
            assert "friend" in ending.message.en.lower()
            assert "bạn" in ending.message.vi.lower()

        for text in (*all_en_texts, *all_vi_texts):
            assert companion_safety_violation(text) is None, f"Safety violation in {route}: {text!r}"

        # Friendship route must never leak romance / girlfriend / date wording.
        if route == "friendship":
            joined = " ".join(all_en_texts + all_vi_texts).lower()
            for forbidden in ("romance", "girlfriend", "coffee date", "bạn gái", "hẹn cà phê"):
                assert forbidden not in joined


def test_route_gate_blocks_k12_under18_unverified_and_disabled():
    """Only verified adult university accounts in girlfriend mode with flag enabled get romance."""
    today = date(2030, 1, 7)
    cases = [
        # K-12 even if adult_verified=1 and companion_mode=girlfriend
        SimpleNamespace(account_level="k12", birth_year=2000, adult_verified=1, companion_mode="girlfriend"),
        # Under 18 university
        SimpleNamespace(account_level="university", birth_year=2013, adult_verified=1, companion_mode="girlfriend"),
        # Unverified 18+ university
        SimpleNamespace(account_level="university", birth_year=2004, adult_verified=0, companion_mode="girlfriend"),
        # Verified 18+ university in buddy mode
        SimpleNamespace(account_level="university", birth_year=2004, adult_verified=1, companion_mode="buddy"),
        # Verified 18+ university in mentor mode
        SimpleNamespace(account_level="university", birth_year=2004, adult_verified=1, companion_mode="mentor"),
    ]
    for user in cases:
        assert resolve_story_route(user, today, girlfriend_enabled=True) == "friendship"

    eligible = SimpleNamespace(
        account_level="university", birth_year=2004, adult_verified=1, companion_mode="girlfriend"
    )
    assert resolve_story_route(eligible, today, girlfriend_enabled=True) == "romance"
    assert resolve_story_route(eligible, today, girlfriend_enabled=False) == "friendship"


def test_k12_and_unverified_api_never_get_or_see_romance(client, app, clock):
    """K-12 and unverified adult users always get friendship and never see romance mentioned."""
    k12_acc = _register_user(
        client,
        email="k12_story@example.com",
        birth_year=clock[0].year - 16,
        account_level="k12",
        parental_consent=True,
    )
    unverified_acc = _register_user(
        client,
        email="unverified_story@example.com",
        birth_year=2004,
        account_level="university",
    )
    # Even if DB rows were tampered to girlfriend, server gate still forces friendship.
    with app.state.database.sessions() as db:
        for uid in (k12_acc["user"]["id"], unverified_acc["user"]["id"]):
            user = db.get(User, uid)
            user.companion_mode = "girlfriend"
        db.commit()

    for token, expected_lang in (
        (k12_acc["access_token"], "vi"),
        (unverified_acc["access_token"], "en"),
    ):
        resp = client.get("/api/v1/ai/companion/story", headers=_auth(token))
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["route"] == "friendship"
        assert data["language"] == expected_lang
        raw = resp.text.lower()
        assert "romance" not in raw
        assert "girlfriend" not in raw
        _assert_no_points_key(data)


def test_girlfriend_disabled_setting_forces_friendship(clock):
    """When girlfriend_enabled=False in Settings, even verified adults only get friendship."""
    app = create_app(
        Settings(database_url="sqlite://", session_minutes=43200, girlfriend_enabled=False),
        now=lambda: clock[0],
    )
    with TestClient(app) as client:
        acc = _register_user(client, email="disabled_gf@example.com", birth_year=2004)
        with app.state.database.sessions() as db:
            user = db.get(User, acc["user"]["id"])
            user.adult_verified = 1
            user.companion_mode = "girlfriend"
            db.commit()
        resp = client.get("/api/v1/ai/companion/story", headers=_auth(acc["access_token"]))
        assert resp.status_code == 200
        assert resp.json()["route"] == "friendship"
        assert "romance" not in resp.text.lower()


def test_story_locks_out_of_order_unknown_and_idempotency(client, app, account, headers):
    """Enforce chapter locks, beat ordering, unknown IDs, idempotent repeats, and conflict 409."""
    # Initially only chapter 1 (desk) is available; chapters 2-5 are locked.
    initial = client.get("/api/v1/ai/companion/story", headers=headers)
    assert initial.status_code == 200
    body = initial.json()
    assert body["route"] == "friendship"
    assert [c["status"] for c in body["chapters"]] == [
        "available",
        "locked",
        "locked",
        "locked",
        "locked",
    ]
    assert body["current_beat"]["id"] == "desk_1"
    _assert_no_points_key(body)

    # Unknown beat -> 404
    assert (
        client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "nonexistent_beat", "choice_id": "a"},
        ).status_code
        == 404
    )
    # Invalid choice on valid beat -> 422
    assert (
        client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "desk_1", "choice_id": "z"},
        ).status_code
        == 422
    )
    # Out-of-order beat in unlocked chapter -> 409
    assert (
        client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "desk_2", "choice_id": "b"},
        ).status_code
        == 409
    )
    # Locked chapter (scene not unlocked yet) -> 409
    assert (
        client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "cafe_1", "choice_id": "a"},
        ).status_code
        == 409
    )

    # Answer desk_1 with choice "a" (3 points, computed on server)
    first = client.post(
        "/api/v1/ai/companion/story/choices",
        headers=headers,
        json={"beat_id": "desk_1", "choice_id": "a"},
    )
    assert first.status_code == 200, first.text
    first_data = first.json()
    assert first_data["idempotent"] is False
    assert first_data["story"]["affection"] == 3
    assert first_data["story"]["current_beat"]["id"] == "desk_2"
    _assert_no_points_key(first_data)

    # Repeating the exact same choice is idempotent (200, no duplicate points/rows)
    repeat = client.post(
        "/api/v1/ai/companion/story/choices",
        headers=headers,
        json={"beat_id": "desk_1", "choice_id": "a"},
    )
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["idempotent"] is True
    assert repeat.json()["story"]["affection"] == 3

    # Submitting a DIFFERENT choice for an already answered beat -> 409
    conflict = client.post(
        "/api/v1/ai/companion/story/choices",
        headers=headers,
        json={"beat_id": "desk_1", "choice_id": "b"},
    )
    assert conflict.status_code == 409

    # Finish chapter 1 (desk_2, desk_3) -> chapter 2 is STILL locked without study progress!
    assert (
        client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "desk_2", "choice_id": "b"},
        ).status_code
        == 200
    )
    ch1_done = client.post(
        "/api/v1/ai/companion/story/choices",
        headers=headers,
        json={"beat_id": "desk_3", "choice_id": "b"},
    )
    assert ch1_done.status_code == 200
    assert ch1_done.json()["story"]["chapters"][0]["status"] == "finished"
    assert ch1_done.json()["story"]["chapters"][1]["status"] == "locked"
    assert any(n["id"] == "first_chapter" for n in ch1_done.json()["newly_unlocked"])

    # Still cannot play chapter 2 before unlocking scene 2 via study progress
    assert (
        client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "cafe_1", "choice_id": "a"},
        ).status_code
        == 409
    )

    # Unlock scenes via study milestones -> now chapter 2 is available, chapter 3 still locked until ch 2 done
    _unlock_all_scenes(app, account["user"]["id"])
    after_unlock = client.get("/api/v1/ai/companion/story", headers=headers).json()
    assert [c["status"] for c in after_unlock["chapters"]] == [
        "finished",
        "available",
        "locked",
        "locked",
        "locked",
    ]
    assert (
        client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "picnic_1", "choice_id": "a"},
        ).status_code
        == 409
    )


def test_concurrent_duplicate_choice_is_safe(client, app, account, headers, monkeypatch):
    """If two concurrent requests race to insert the same beat, IntegrityError resolves cleanly."""
    from sqlalchemy.orm import Session

    real_commit = Session.commit
    triggered = {"done": False}

    def racy_commit(self):
        if not triggered["done"]:
            pending = [obj for obj in self.new if isinstance(obj, MinaStoryChoice)]
            if pending:
                triggered["done"] = True
                # Simulate another worker committing the exact same row right before us.
                with app.state.database.sessions() as other_db:
                    other_db.add(
                        MinaStoryChoice(
                            user_id=pending[0].user_id,
                            route=pending[0].route,
                            chapter_id=pending[0].chapter_id,
                            beat_id=pending[0].beat_id,
                            choice_id=pending[0].choice_id,
                            points=pending[0].points,
                            created_at=pending[0].created_at,
                        )
                    )
                    other_db.commit()
                raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
        return real_commit(self)

    monkeypatch.setattr(Session, "commit", racy_commit)
    resp = client.post(
        "/api/v1/ai/companion/story/choices",
        headers=headers,
        json={"beat_id": "desk_1", "choice_id": "a"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["idempotent"] is True
    assert resp.json()["story"]["affection"] == 3


def test_full_playthrough_endings_restart_and_route_isolation(clock, database_url):
    """Verified adults can play both routes independently; restart clears only the current route."""
    app = create_app(
        Settings(database_url=database_url, session_minutes=43200, girlfriend_enabled=True),
        now=lambda: clock[0],
    )
    with TestClient(app) as client:
        account = _register_user(client, email="romance_play@example.com", birth_year=2004)
        headers = _auth(account["access_token"])
        user_id = account["user"]["id"]
        _unlock_all_scenes(app, user_id)

        # Play friendship route to best ending by picking the 3-point choice on every beat.
        for chapter in get_chapters("friendship"):
            for beat in chapter.beats:
                best_choice = max(beat.choices, key=lambda c: c.points)
                resp = client.post(
                    "/api/v1/ai/companion/story/choices",
                    headers=headers,
                    json={"beat_id": beat.id, "choice_id": best_choice.id},
                )
                assert resp.status_code == 200, resp.text

        finished = client.get("/api/v1/ai/companion/story", headers=headers).json()
        assert finished["all_finished"] is True
        assert finished["affection"] == 45
        assert finished["ending"]["tier"] == "best"
        assert finished["ending"]["is_best"] is True

        # Enable romance route -> starts fresh at 0 affection, friendship progress stays intact!
        _enable_romance_for_user(client, account["access_token"])
        romance_state = client.get("/api/v1/ai/companion/story", headers=headers).json()
        assert romance_state["route"] == "romance"
        assert romance_state["affection"] == 0
        assert romance_state["chapters"][0]["title"] == "Cozy Desk"
        assert romance_state["current_beat"]["id"] == "desk_1"

        # Pick one choice on romance route
        pick = client.post(
            "/api/v1/ai/companion/story/choices",
            headers=headers,
            json={"beat_id": "desk_1", "choice_id": "a"},
        )
        assert pick.status_code == 200
        assert pick.json()["story"]["affection"] == 3

        # Restart romance route -> clears ONLY romance choices, NOT friendship choices or achievements!
        restarted = client.post("/api/v1/ai/companion/story/restart", headers=headers)
        assert restarted.status_code == 200
        assert restarted.json()["route"] == "romance"
        assert restarted.json()["affection"] == 0

        # Switch back to buddy mode -> friendship choices are STILL preserved!
        client.patch("/api/v1/me", headers=headers, json={"companion_mode": "buddy"})
        friendship_again = client.get("/api/v1/ai/companion/story", headers=headers).json()
        assert friendship_again["route"] == "friendship"
        assert friendship_again["all_finished"] is True
        assert friendship_again["affection"] == 45


def test_story_user_isolation_and_daily_limit_and_export_delete(
    client, app, clock, user_a, headers_a, user_b, headers_b
):
    """User A's story data is isolated from User B, respects daily limit, exports, and deletes cleanly."""
    # User A makes a choice
    resp_a = client.post(
        "/api/v1/ai/companion/story/choices",
        headers=headers_a,
        json={"beat_id": "desk_1", "choice_id": "a"},
    )
    assert resp_a.status_code == 200
    assert resp_a.json()["story"]["affection"] == 3

    # Story choice must NOT create ChatMessage rows.
    with app.state.database.sessions() as db:
        chat_count = db.query(ChatMessage).filter(ChatMessage.user_id == user_a["user"]["id"]).count()
        assert chat_count == 0

    # User B sees completely clean state
    resp_b = client.get("/api/v1/ai/companion/story", headers=headers_b)
    assert resp_b.status_code == 200
    assert resp_b.json()["affection"] == 0
    assert resp_b.json()["current_beat"]["id"] == "desk_1"

    # Seed 16 minutes of user chat messages today for user B -> daily limit blocks new story choices with 429
    with app.state.database.sessions() as db:
        base = clock[0] + timedelta(hours=1)
        for minute in range(0, 17, 2):
            db.add(
                ChatMessage(
                    user_id=user_b["user"]["id"],
                    mode="buddy",
                    role="user",
                    content=f"Hi {minute}",
                    safety_flag=0,
                    created_at=base + timedelta(minutes=minute),
                )
            )
        db.commit()
    clock[0] = clock[0] + timedelta(hours=2)

    limited_get = client.get("/api/v1/ai/companion/story", headers=headers_b)
    assert limited_get.status_code == 200
    assert limited_get.json()["daily_limit_reached"] is True

    limited_post = client.post(
        "/api/v1/ai/companion/story/choices",
        headers=headers_b,
        json={"beat_id": "desk_1", "choice_id": "a"},
    )
    assert limited_post.status_code == 429

    # Export for user A includes mina_story_choices and mina_achievements
    client.get("/api/v1/ai/companion/achievements", headers=headers_a)
    export_resp = client.get("/api/v1/me/export", headers=headers_a)
    assert export_resp.status_code == 200
    exported = export_resp.json()
    assert len(exported["mina_story_choices"]) == 1
    assert exported["mina_story_choices"][0]["beat_id"] == "desk_1"
    assert "mina_achievements" in exported

    # Account deletion cascades and removes user A's story choices and achievements
    del_resp = client.delete("/api/v1/me?confirm=true", headers=headers_a)
    assert del_resp.status_code == 204
    with app.state.database.sessions() as db:
        assert (
            db.scalars(
                select(MinaStoryChoice).where(MinaStoryChoice.user_id == user_a["user"]["id"])
            ).all()
            == []
        )
        assert (
            db.scalars(
                select(MinaAchievement).where(MinaAchievement.user_id == user_a["user"]["id"])
            ).all()
            == []
        )


def test_orphan_beat_id_ignored_in_reached_best_ending_and_state():
    """Orphan beat IDs must not inflate affection or trigger best ending."""
    # Answer all valid beats with 0 points (lowest choice), plus a huge orphan beat ID
    answered: dict[str, tuple[str, int]] = {}
    expected_points = 0
    for ch in get_chapters("friendship"):
        for beat in ch.beats:
            worst = min(beat.choices, key=lambda c: c.points)
            answered[beat.id] = (worst.id, worst.points)
            expected_points += worst.points
    answered["orphan_removed_beat"] = ("a", 99)

    assert reached_best_ending("friendship", answered) is False
    state = build_story_state(
        route="friendship",
        language="en",
        unlocked_scene_ids={s.id for s in SCENES},
        answered_choices=answered,
    )
    assert state["affection"] == expected_points
    assert state["all_finished"] is True
    assert state["ending"]["is_best"] is False


def test_answered_chapter_remains_finished_when_unlocked_scenes_shrink():
    """A chapter whose beats are all answered stays finished even if unlocked_scene_ids shrinks."""
    chapters = get_chapters("friendship")
    answered = {}
    for ch in chapters[:2]:
        for beat in ch.beats:
            answered[beat.id] = (beat.choices[0].id, beat.choices[0].points)

    # unlocked_scene_ids shrunk to empty set after finishing chapters 1 and 2
    finished_count, all_done = count_finished_chapters("friendship", set(answered))
    assert (finished_count, all_done) == (2, False)

    state = build_story_state(
        route="friendship",
        language="en",
        unlocked_scene_ids=set(),
        answered_choices=answered,
    )
    assert [c["status"] for c in state["chapters"]] == [
        "finished",
        "finished",
        "locked",
        "locked",
        "locked",
    ]
    assert state["completed_chapters"] == finished_count


def test_story_error_uses_pure_domain_codes_without_http_status():
    """StoryError carries pure code + message (no http_status attribute)."""
    import pytest

    chapters = get_chapters("friendship")
    first_beat = chapters[0].beats[0]
    second_beat = chapters[0].beats[1]
    locked_beat = chapters[1].beats[0]

    cases = [
        (set(), {}, "unknown_beat", "a", "not_found"),
        ({"desk"}, {}, first_beat.id, "invalid", "invalid_choice"),
        ({"desk"}, {first_beat.id: ("a", 3)}, first_beat.id, "b", "conflict"),
        ({"desk"}, {}, locked_beat.id, "a", "chapter_locked"),
        ({"desk"}, {}, second_beat.id, "a", "out_of_order"),
    ]
    for unlocked, answered, beat_id, choice_id, expected_code in cases:
        with pytest.raises(StoryError) as exc_info:
            validate_choice_submission(
                route="friendship",
                unlocked_scene_ids=unlocked,
                answered_choices=answered,
                beat_id=beat_id,
                choice_id=choice_id,
            )
        assert exc_info.value.code == expected_code
        assert not hasattr(exc_info.value, "http_status")
