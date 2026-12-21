"""Tests for companion Mina's pure achievements module and persistent API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.companion.achievements import (
    ACHIEVEMENTS,
    AchievementFacts,
    evaluate_achievements,
)
from app.companion.story import get_chapters
from assistant.backend.models import (
    ChatMessage,
    Course,
    MinaAchievement,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_achievements_catalog_is_complete_bilingual_and_has_no_long_session():
    """Exactly 8 bilingual achievements with no long-session badge."""
    assert len(ACHIEVEMENTS) == 8
    expected_ids = {
        "first_message",
        "fifty_messages",
        "seven_chat_days",
        "three_day_streak",
        "first_chapter",
        "all_chapters",
        "best_ending",
        "first_milestone",
    }
    assert {a.id for a in ACHIEVEMENTS} == expected_ids
    for ach in ACHIEVEMENTS:
        assert ach.title_en.strip() and ach.title_vi.strip()
        assert ach.description_en.strip() and ach.description_vi.strip()
        assert ach.target >= 1
        combined = f"{ach.title_en} {ach.description_en} {ach.title_vi} {ach.description_vi}".lower()
        assert "hour" not in combined and "minute" not in combined and "phút" not in combined

    # Pure evaluation in both languages
    facts = AchievementFacts(
        user_message_count=12,
        chat_local_days=3,
        study_streak_days=2,
        finished_chapters=1,
        reached_best_ending=False,
        done_milestones=1,
    )
    items_en, new_en = evaluate_achievements(facts, persisted={}, language="en")
    items_vi, new_vi = evaluate_achievements(facts, persisted={}, language="vi")
    assert len(items_en) == 8 and len(items_vi) == 8
    assert set(new_en) == {"first_message", "first_chapter", "first_milestone"}
    assert set(new_vi) == set(new_en)
    by_id_en = {i["id"]: i for i in items_en}
    assert by_id_en["fifty_messages"]["current"] == 12
    assert by_id_en["fifty_messages"]["target"] == 50
    assert by_id_en["fifty_messages"]["unlocked"] is False
    assert by_id_en["first_message"]["unlocked"] is True


def test_achievements_count_only_own_non_safety_flagged_user_messages_and_local_days(
    client, app, clock, user_a, headers_a, user_b, headers_b
):
    """Safety-flagged rows, assistant replies, and other users' chats are excluded; days use user timezone."""
    uid_a = user_a["user"]["id"]
    uid_b = user_b["user"]["id"]
    # User A has default timezone Asia/Ho_Chi_Minh (+07:00).
    # 16:30 UTC is 23:30 local day D; 17:30 UTC is 00:30 local day D+1 (same UTC day, different local day!).
    day0 = datetime(2030, 1, 1, 16, 30, tzinfo=UTC)
    with app.state.database.sessions() as db:
        # 2 messages on the SAME UTC date (2030-01-01) that cross midnight in Asia/Ho_Chi_Minh -> 2 local days!
        db.add(
            ChatMessage(
                user_id=uid_a,
                mode="buddy",
                role="user",
                content="Late night hi",
                safety_flag=0,
                created_at=day0,
            )
        )
        db.add(
            ChatMessage(
                user_id=uid_a,
                mode="buddy",
                role="user",
                content="After midnight hi",
                safety_flag=0,
                created_at=day0 + timedelta(hours=1),
            )
        )
        # 5 more local days -> total 7 local days
        for offset in range(2, 7):
            db.add(
                ChatMessage(
                    user_id=uid_a,
                    mode="buddy",
                    role="user",
                    content=f"Day {offset}",
                    safety_flag=0,
                    created_at=day0 + timedelta(days=offset),
                )
            )
        # Assistant messages and safety-flagged user messages MUST NOT count!
        for i in range(60):
            db.add(
                ChatMessage(
                    user_id=uid_a,
                    mode="buddy",
                    role="assistant",
                    content=f"Reply {i}",
                    safety_flag=0,
                    created_at=day0 + timedelta(seconds=i),
                )
            )
            db.add(
                ChatMessage(
                    user_id=uid_a,
                    mode="buddy",
                    role="user",
                    content="[redacted]",
                    safety_flag=1,
                    created_at=day0 + timedelta(seconds=i),
                )
            )
        # User B has 50 normal messages; must NEVER leak to User A!
        for i in range(50):
            db.add(
                ChatMessage(
                    user_id=uid_b,
                    mode="buddy",
                    role="user",
                    content=f"B msg {i}",
                    safety_flag=0,
                    created_at=day0 + timedelta(seconds=i),
                )
            )
        db.commit()

    resp_a = client.get("/api/v1/ai/companion/achievements", headers=headers_a)
    assert resp_a.status_code == 200, resp_a.text
    data_a = resp_a.json()
    by_id = {item["id"]: item for item in data_a["items"]}
    assert by_id["first_message"]["unlocked"] is True
    assert by_id["fifty_messages"]["current"] == 7
    assert by_id["fifty_messages"]["unlocked"] is False
    assert by_id["seven_chat_days"]["current"] == 7
    assert by_id["seven_chat_days"]["unlocked"] is True
    assert set(data_a["newly_unlocked"]) == {"first_message", "seven_chat_days"}

    # Second GET returns newly_unlocked=[] (already stored)
    second_a = client.get("/api/v1/ai/companion/achievements", headers=headers_a).json()
    assert second_a["newly_unlocked"] == []
    assert second_a["unlocked_count"] == 2

    # User B has 50 messages on 1 day -> first_message + fifty_messages, NOT seven_chat_days
    resp_b = client.get("/api/v1/ai/companion/achievements", headers=headers_b).json()
    by_id_b = {item["id"]: item for item in resp_b["items"]}
    assert by_id_b["first_message"]["unlocked"] is True
    assert by_id_b["fifty_messages"]["unlocked"] is True
    assert by_id_b["seven_chat_days"]["current"] == 1
    assert by_id_b["seven_chat_days"]["unlocked"] is False


def test_achievements_persist_after_chat_clear_streak_drop_and_story_restart(
    client, app, clock, account, headers
):
    """Once earned, achievements stay earned even if chat is cleared, streak breaks, or story restarts."""
    user_id = account["user"]["id"]
    now = clock[0]

    with app.state.database.sessions() as db:
        # 1 user message
        db.add(
            ChatMessage(
                user_id=user_id,
                mode="buddy",
                role="user",
                content="Hello Mina",
                safety_flag=0,
                created_at=now,
            )
        )
        # 4 completed milestones (unlocks all 5 scenes + first_milestone achievement)
        course = Course(owner_id=user_id, title="Math", level="university")
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=user_id, title="Roadmap")
        db.add(roadmap)
        db.flush()
        for idx in range(4):
            db.add(
                RoadmapNode(
                    roadmap_id=roadmap.id,
                    type="milestone",
                    title=f"M{idx + 1}",
                    week=idx + 1,
                    status="verified_passed",
                )
            )
        # 3-day completed study streak ending on clock[0]
        task_row = Task(
            owner_id=user_id,
            assignee_id=user_id,
            title="Study",
            duration_minutes=60,
            due_at=now + timedelta(days=2),
        )
        db.add(task_row)
        db.flush()
        for day_back in range(3):
            start = now - timedelta(days=day_back, hours=2)
            db.add(
                ScheduleEntry(
                    user_id=user_id,
                    task_id=task_row.id,
                    starts_at=start,
                    ends_at=start + timedelta(minutes=45),
                    status="completed",
                    actual_minutes=45,
                )
            )
        db.commit()

    # Complete all 5 story chapters with best choices
    for ch in get_chapters("friendship"):
        for beat in ch.beats:
            best = max(beat.choices, key=lambda c: c.points)
            resp = client.post(
                "/api/v1/ai/companion/story/choices",
                headers=headers,
                json={"beat_id": beat.id, "choice_id": best.id},
            )
            assert resp.status_code == 200

    # Evaluate achievements -> 6 unlocked (all except fifty_messages and seven_chat_days)
    first = client.get("/api/v1/ai/companion/achievements", headers=headers).json()
    earned_ids = {i["id"] for i in first["items"] if i["unlocked"]}
    assert earned_ids == {
        "first_message",
        "three_day_streak",
        "first_chapter",
        "all_chapters",
        "best_ending",
        "first_milestone",
    }

    # Now clear chat history, advance clock 10 days to break streak, and restart story!
    assert client.delete("/api/v1/ai/messages", headers=headers).status_code == 204
    assert client.post("/api/v1/ai/companion/story/restart", headers=headers).status_code == 200
    clock[0] = clock[0] + timedelta(days=10)

    after = client.get("/api/v1/ai/companion/achievements", headers=headers).json()
    still_earned = {i["id"] for i in after["items"] if i["unlocked"]}
    assert still_earned == earned_ids
    assert after["newly_unlocked"] == []
    # Persisted rows stay in mina_achievements
    with app.state.database.sessions() as db:
        rows = db.query(MinaAchievement).filter(MinaAchievement.user_id == user_id).all()
        assert len(rows) == 6


def test_k12_achievements_render_in_vietnamese(client, clock):
    """K-12 learners get friendly Vietnamese achievement titles and descriptions."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "k12_ach@example.com",
            "name": "Học sinh",
            "password": "Password123!",
            "birth_year": clock[0].year - 16,
            "account_level": "k12",
            "parental_consent": True,
        },
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    resp = client.get("/api/v1/ai/companion/achievements", headers=_auth(token))
    assert resp.status_code == 200
    data = resp.json()
    assert data["language"] == "vi"
    assert any(item["title"] == "Lời chào đầu tiên" for item in data["items"])
