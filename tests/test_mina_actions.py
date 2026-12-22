"""Parser unit tests and backend integration tests for Mina action proposals."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.companion import (
    AvailabilityWindow,
    Companion,
    CurrentSettings,
    parse_companion_actions,
)
from assistant.backend.models import Availability, BusyBlock, ScheduleEntry, Task, User

TZ = "Asia/Ho_Chi_Minh"
# Monday 2030-01-07 10:00 +07:00 == 03:00 UTC
LOCAL_NOW = datetime(2030, 1, 7, 3, 0, tzinfo=UTC)


def _settings(**overrides) -> CurrentSettings:
    base = {
        "language": None,
        "personality": "warm",
        "weekly_reminder": True,
        "guide_enabled": True,
        "weekly_hours": 10,
        "max_daily_minutes": 120,
        "account_level": "university",
        "availability": (),
    }
    return CurrentSettings(**(base | overrides))


# ---------------------------------------------------------------------------
# Pure parser tests (bilingual, deterministic, offline)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "expected_kind", "expected_payload"),
    [
        (
            "đổi giới hạn học mỗi ngày thành 90 phút",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "giảm thời gian học mỗi ngày còn 1 tiếng rưỡi",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "đổi giới hạn học mỗi ngày thành 1 tiếng 30 phút",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "đổi giới hạn học mỗi ngày thành 1.5 tiếng",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "đổi giới hạn học mỗi ngày thành 2,5 giờ",
            "update_preferences",
            {"max_daily_minutes": 150},
        ),
        (
            "giảm thời gian học mỗi ngày còn nửa tiếng",
            "update_preferences",
            {"max_daily_minutes": 30},
        ),
        (
            "doi gioi han hoc moi ngay thanh 2 tieng",
            "update_preferences",
            {"max_daily_minutes": 120},
        ),
        (
            "đổi giới hạn học mỗi ngày thành 1h30",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "Set my daily study limit to 90 minutes",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "Set my daily study limit to an hour and a half",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "Set my daily study limit to 1.5 hours",
            "update_preferences",
            {"max_daily_minutes": 90},
        ),
        (
            "Set my daily study limit to 2 and a half hours",
            "update_preferences",
            {"max_daily_minutes": 150},
        ),
        (
            "tắt nhắc nhở hằng tuần",
            "update_preferences",
            {"weekly_reminder": False},
        ),
        (
            "tat nhac nho hang tuan",
            "update_preferences",
            {"weekly_reminder": False},
        ),
        (
            "Bạn tắt nhắc nhở hằng tuần giúp mình",
            "update_preferences",
            {"weekly_reminder": False},
        ),
        (
            "Turn off weekly reminders",
            "update_preferences",
            {"weekly_reminder": False},
        ),
        (
            "Turn on the getting started guide",
            "update_preferences",
            {"guide_enabled": True},
        ),
        (
            "Ẩn hướng dẫn bắt đầu giúp mình",
            "update_preferences",
            {"guide_enabled": False},
        ),
        (
            "đổi số giờ học mỗi tuần thành 14 giờ",
            "update_preferences",
            {"weekly_hours": 14},
        ),
        (
            "Update my weekly study hours to 15 hours",
            "update_preferences",
            {"weekly_hours": 15},
        ),
        (
            "chuyển ngôn ngữ sang tiếng Anh",
            "update_profile",
            {"language": "en"},
        ),
        (
            "đổi giao diện sang tiếng Việt",
            "update_profile",
            {"language": "vi"},
        ),
        (
            "chuyen ngon ngu sang tieng viet",
            "update_profile",
            {"language": "vi"},
        ),
        (
            "Switch language to English",
            "update_profile",
            {"language": "en"},
        ),
        (
            "switch to Vietnamese",
            "update_profile",
            {"language": "vi"},
        ),
        (
            "Đổi tính cách của Mina sang thẳng thắn",
            "update_profile",
            {"personality": "direct"},
        ),
        (
            "Change Mina's personality to playful",
            "update_profile",
            {"personality": "playful"},
        ),
    ],
)
def test_parser_settings_and_profile_proposals(message, expected_kind, expected_payload):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.clarification is None
    assert result.settings_redirect is None
    assert len(result.actions) == 1
    action = result.actions[0]
    assert action.kind == expected_kind
    assert action.payload == expected_payload
    assert len(action.changes) >= 1
    assert all(diff.label and diff.before and diff.after for diff in action.changes)


@pytest.mark.parametrize(
    ("message", "expected_start_utc", "expected_end_utc"),
    [
        # Local now is Monday 2030-01-07 10:00 +07:00 -> Tuesday is 2030-01-08
        # 19:00-21:00 +07:00 == 12:00-14:00Z
        (
            "mình bận tối thứ 3 từ 19h đến 21h",
            "2030-01-08T12:00:00Z",
            "2030-01-08T14:00:00Z",
        ),
        (
            "minh ban toi thu 3 tu 7h den 9h",
            "2030-01-08T12:00:00Z",
            "2030-01-08T14:00:00Z",
        ),
        (
            "I'm busy Tuesday evening from 7pm to 9pm",
            "2030-01-08T12:00:00Z",
            "2030-01-08T14:00:00Z",
        ),
        # Tomorrow is 2030-01-08; 19:00-21:00 +07:00 == 12:00-14:00Z
        (
            "Block tomorrow 19:00-21:00 for a meeting",
            "2030-01-08T12:00:00Z",
            "2030-01-08T14:00:00Z",
        ),
        # Homograph test: "Tôi" (I) + "tới" (until) must NOT force evening on 8h-11h!
        # Saturday is 2030-01-12; 08:00-11:00 +07:00 == 01:00-04:00Z
        (
            "Tôi bận sáng thứ 7 từ 8h tới 11h",
            "2030-01-12T01:00:00Z",
            "2030-01-12T04:00:00Z",
        ),
        (
            "mình bận ngày mai từ 14h30 đến 16h",
            "2030-01-08T07:30:00Z",
            "2030-01-08T09:00:00Z",
        ),
    ],
)
def test_parser_busy_block_dates_and_times(message, expected_start_utc, expected_end_utc):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.clarification is None
    assert len(result.actions) == 1
    action = result.actions[0]
    assert action.kind == "add_busy_block"
    assert action.payload["starts_at"] == expected_start_utc
    assert action.payload["ends_at"] == expected_end_utc


def test_parser_availability_add_and_remove_preserve_other_windows():
    w1 = AvailabilityWindow(
        starts_at=datetime(2030, 1, 9, 1, 0, tzinfo=UTC),
        ends_at=datetime(2030, 1, 9, 3, 0, tzinfo=UTC),
    )
    w2 = AvailabilityWindow(
        starts_at=datetime(2030, 1, 10, 2, 0, tzinfo=UTC),  # Thu 09:00-11:00 +07
        ends_at=datetime(2030, 1, 10, 4, 0, tzinfo=UTC),
    )
    settings = _settings(availability=(w1, w2))

    # Add Saturday 8h-11h (2030-01-12 01:00-04:00Z)
    added = parse_companion_actions("thêm giờ rảnh sáng thứ 7 8h-11h", settings, LOCAL_NOW, TZ)
    assert len(added.actions) == 1
    assert added.actions[0].kind == "set_availability"
    windows = added.actions[0].payload["windows"]
    assert windows == [
        {"starts_at": "2030-01-09T01:00:00Z", "ends_at": "2030-01-09T03:00:00Z"},
        {"starts_at": "2030-01-10T02:00:00Z", "ends_at": "2030-01-10T04:00:00Z"},
        {"starts_at": "2030-01-12T01:00:00Z", "ends_at": "2030-01-12T04:00:00Z"},
    ]

    # Remove Thursday 9h-11h -> w1 must remain intact
    removed = parse_companion_actions(
        "Remove my availability Thursday 9am-11am", settings, LOCAL_NOW, TZ
    )
    assert len(removed.actions) == 1
    assert removed.actions[0].kind == "set_availability"
    assert removed.actions[0].payload["windows"] == [
        {"starts_at": "2030-01-09T01:00:00Z", "ends_at": "2030-01-09T03:00:00Z"},
    ]


@pytest.mark.parametrize(
    "message",
    [
        "xếp lại lịch học tuần này giúp mình",
        "Replan my study schedule for this week",
        "Please reschedule my study plan",
    ],
)
def test_parser_replan_schedule(message):
    result = parse_companion_actions(message, _settings(max_daily_minutes=90, weekly_hours=12), LOCAL_NOW, TZ)
    assert len(result.actions) == 1
    action = result.actions[0]
    assert action.kind == "replan_schedule"
    assert action.payload["commit"] is True
    assert action.payload["daily_limit_minutes"] == 90
    assert action.payload["weekly_limit_minutes"] == 720
    assert action.payload["ends_at"] > action.payload["starts_at"]


@pytest.mark.parametrize(
    "message",
    [
        # Questions
        "làm sao để đổi ngôn ngữ?",
        "đổi giới hạn học mỗi ngày ở đâu?",
        "có đổi được ngôn ngữ không?",
        "How do I change my daily study limit?",
        "Where can I turn off weekly reminders?",
        "What is my weekly study hours?",
        "How to replan my schedule?",
        # Negations
        "đừng đổi lịch",
        "không cần tắt nhắc nhở hằng tuần",
        "mình không bận tối thứ 3 từ 19h đến 21h",
        "chưa muốn đổi ngôn ngữ sang tiếng Anh",
        "don't change my language",
        "do not replan my schedule",
        "never turn off weekly reminders",
        "I'm not busy Tuesday evening from 7pm to 9pm",
        # Quoted text
        'Bạn mình nhắn "chuyển ngôn ngữ sang tiếng Anh"',
        'The docs say "turn off weekly reminders"',
        "Check `replan schedule` in the guide",
        "Mình thấy câu 'đổi giới hạn học mỗi ngày thành 90 phút'",
        # Hypothetical text
        "nếu mình đổi giới hạn học mỗi ngày thành 90 phút thì sao?",
        "giả sử mình bận tối thứ 3 từ 19h đến 21h",
        "What if I switched language to English?",
        "Suppose I'm busy Tuesday 7pm to 9pm",
    ],
)
def test_parser_rejects_questions_negations_quotes_and_hypotheticals(message):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.actions == ()
    assert result.clarification is None
    assert result.settings_redirect is None


@pytest.mark.parametrize(
    "message",
    [
        # Missing values
        "đổi giới hạn học mỗi ngày",
        "change my daily study limit",
        "chuyển ngôn ngữ",
        "switch my language",
        "chuyển ngôn ngữ sang tiếng Nhật",
        "đổi tính cách của Mina",
        "change Mina's personality",
        "đổi nhắc nhở hằng tuần",
        "mình bận tối thứ 3",
        "I'm busy Tuesday evening",
        "mình bận từ 19h đến 21h",
        "thêm giờ rảnh sáng thứ 7",
        # Ambiguous AM/PM in English
        "I'm busy tomorrow 7 to 9",
        # Invalid ranges
        "đổi giới hạn học mỗi ngày thành 9999 phút",
        "set daily study limit to 10 minutes",
        "đổi số giờ học mỗi tuần thành 1 giờ",
        "set weekly study hours to 50 hours",
        # End before start
        "mình bận tối thứ 3 từ 21h đến 19h",
        "I'm busy Tuesday from 9pm to 7pm",
        "thêm giờ rảnh sáng thứ 7 11h-8h",
        "Add availability Saturday 11am to 11am",
    ],
)
def test_parser_returns_clarification_for_missing_ambiguous_or_invalid_values(message):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.actions == ()
    assert result.clarification is not None and len(result.clarification) > 10


@pytest.mark.parametrize(
    "message",
    [
        "đổi mật khẩu thành Password999",
        "change my password to NewPass123",
        "change my email to other@example.com",
        "chuyển sang chế độ bạn gái",
        "switch to girlfriend mode",
        "turn off Mina",
        "đổi cấp học sang đại học",
        "change account level to university",
        "verify I am an adult",
        "xác nhận mình đủ 18 tuổi",
        "delete my account",
        "xóa tài khoản của mình",
    ],
)
def test_parser_never_proposes_forbidden_settings_and_redirects_to_settings(message):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.actions == ()
    assert result.settings_redirect is not None
    assert "Settings" in result.settings_redirect


def test_parser_past_windows_return_no_action_and_explicit_commands_ask_for_future_time():
    # Monday 2030-01-07 20:00 +07:00 == 13:00 UTC
    evening_now = datetime(2030, 1, 7, 13, 0, tzinfo=UTC)

    # Declarative past statements must return no action and no clarification.
    for declarative in (
        "hôm nay mình bận học bài giải tích từ 8h đến 10h",
        "hôm nay mình rảnh từ 8h đến 10h",
    ):
        result = parse_companion_actions(declarative, _settings(), evening_now, TZ)
        assert result.actions == ()
        assert result.clarification is None

    # Explicit commands targeting an already-ended window must return no action + ask for a future time.
    for cmd in (
        "thêm lịch bận hôm nay từ 8h đến 10h",
        "add busy block today from 8am to 10am",
        "thêm giờ rảnh hôm nay từ 8h đến 10h",
        "add availability today from 8am to 10am",
    ):
        result = parse_companion_actions(cmd, _settings(), evening_now, TZ)
        assert result.actions == ()
        assert result.clarification is not None
        assert any(
            kw in result.clarification.casefold()
            for kw in ("tương lai", "đã qua", "future", "already ended")
        )


def test_parser_uses_message_language_over_profile_language_for_titles():
    vi_profile = _settings(language="vi")
    en_busy = parse_companion_actions(
        "I'm busy Tuesday evening from 7pm to 9pm", vi_profile, LOCAL_NOW, TZ
    )
    assert len(en_busy.actions) == 1
    assert en_busy.actions[0].title == "Add busy block"
    assert en_busy.actions[0].payload["title"] == "Busy"
    assert en_busy.actions[0].changes[0].label == "Busy block"

    en_pref = parse_companion_actions(
        "Set my daily study limit to 1.5 hours", vi_profile, LOCAL_NOW, TZ
    )
    assert len(en_pref.actions) == 1
    assert en_pref.actions[0].title == "Update learning preferences"
    assert en_pref.actions[0].payload == {"max_daily_minutes": 90}
    assert en_pref.actions[0].changes[0].after == "90 min"

    en_profile = _settings(language="en")
    vi_busy = parse_companion_actions(
        "mình bận tối thứ 3 từ 19h đến 21h", en_profile, LOCAL_NOW, TZ
    )
    assert len(vi_busy.actions) == 1
    assert vi_busy.actions[0].title == "Thêm khung giờ bận"
    assert vi_busy.actions[0].payload["title"] == "Bận"


@pytest.mark.parametrize(
    "message",
    [
        # Translation / single-item output requests (must NOT trigger language change)
        "dịch câu này sang tiếng Anh giúp mình",
        "translate this to English",
        "trả lời câu này bằng tiếng Anh",
        "viết đoạn này sang tiếng Việt",
        "Rewrite this paragraph in English please",
        "Tóm tắt bài này bằng tiếng Việt giúp mình",
        # Ordinary study questions mentioning busy, schedule, language, hours, reminders, etc.
        "Explain busy waiting in operating systems",
        "Help me understand busy waiting and spinlocks",
        "Giải thích hiện tượng busy waiting trong hệ điều hành",
        "Compare FIFO and Round Robin CPU scheduling algorithm",
        "Update the CPU schedule table for process P1",
        "Help me understand block cipher in cryptography",
        "Add a block to the blockchain diagram",
        "Block the thread until the semaphore is released",
        "Explain high availability in the CAP theorem",
        "Tính khả dụng availability trong hệ phân tán là gì?",
        "Help me improve system availability in distributed databases",
        "Ngôn ngữ lập trình C++ có con trỏ không?",
        "Giúp mình học ngôn ngữ lập trình Python",
        "Chuyển code này sang ngôn ngữ Python giúp mình",
        "Explain formal language and regular language in automata",
        "Đổi số 42 sang hệ nhị phân giúp mình",
        "Chuyển đổi 255 sang hệ thập lục phân",
        "Convert 101010 to decimal",
        "Nhắc lại định nghĩa con trỏ giúp mình",
        "Nhắc lại công thức đạo hàm hằng ngày",
        "Give me a quick reminder of Bayes' theorem",
        "Cho mình hướng dẫn sử dụng con trỏ trong C",
        "Help me create a study guide for my Algorithms midterm",
        "Show me a guide to recursion",
        "Phân tích giọng điệu của bài thơ này giúp mình",
        "Đổi phong cách viết đoạn văn này trang trọng hơn giúp mình",
        "Explain password hashing with Argon2id",
        "Help me write a regex to validate an email address",
        "Delete the middle node from a linked list",
        "Find the limit of sin(x)/x as x approaches 0",
        "Sắp xếp lại mảng bằng quicksort giúp mình",
        "I studied 3 hours today, can you quiz me?",
        "Mình bận ôn thi quá, động viên mình chút đi",
        "I'm busy with finals, help me focus",
        "Mình rảnh rồi, giải thích thuật toán Dijkstra giúp mình",
        "I have an exam next week, help me review",
    ],
)
def test_parser_ignores_translation_and_adversarial_study_phrases(message):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.actions == ()
    assert result.clarification is None
    assert result.settings_redirect is None


# ---------------------------------------------------------------------------
# Backend integration tests (TestClient + in-memory SQLite + clock fixture)
# ---------------------------------------------------------------------------


def _register(
    client: TestClient,
    email: str,
    *,
    account_level: str = "university",
    birth_year: int = 2002,
    parental_consent: bool = False,
) -> tuple[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123",
            "name": "Learner",
            "account_level": account_level,
            "birth_year": birth_year,
            "parental_consent": parental_consent,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["user"]["id"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_chat_returns_actions_without_writing_db_and_payloads_apply_cleanly(app, clock):
    with TestClient(app) as client:
        tok, uid = _register(client, "actions_readonly@example.com")
        # 1. Preferences proposal
        resp = client.post(
            "/api/v1/ai/chat",
            headers=_headers(tok),
            json={"message": "đổi giới hạn học mỗi ngày thành 90 phút"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert len(data["actions"]) == 1
        action = data["actions"][0]
        assert action["kind"] == "update_preferences"
        assert action["payload"] == {"max_daily_minutes": 90}
        # Reply must say prepared + needs confirmation, never claim already saved
        assert "chưa được lưu" in data["reply"]
        assert "Áp dụng" in data["reply"]

        # DB must NOT have been mutated by the chat turn
        with app.state.database.sessions() as db:
            user = db.get(User, uid)
            assert user.max_daily_minutes is None

        # Applying the payload via the existing endpoint succeeds
        applied = client.patch(
            "/api/v1/me/learning-preferences",
            headers=_headers(tok),
            json=action["payload"],
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["max_daily_minutes"] == 90

        # 2. Profile proposal (verifies payload omits None fields so ProfilePatch accepts it!)
        resp2 = client.post(
            "/api/v1/ai/chat",
            headers=_headers(tok),
            json={"message": "chuyển ngôn ngữ sang tiếng Anh"},
        )
        assert resp2.status_code == 200, resp2.text
        action2 = resp2.json()["actions"][0]
        assert action2["kind"] == "update_profile"
        assert action2["payload"] == {"language": "en"}
        assert "personality" not in action2["payload"]

        applied2 = client.patch("/api/v1/me", headers=_headers(tok), json=action2["payload"])
        assert applied2.status_code == 200, applied2.text
        assert applied2.json()["language"] == "en"

        # Stored history never carries actions
        hist = client.get("/api/v1/ai/messages", headers=_headers(tok))
        assert hist.status_code == 200
        for row in hist.json():
            assert "actions" not in row


def test_availability_action_keeps_existing_windows_and_busy_and_replan_work(app, clock):
    now = clock[0]
    existing_start = (now + timedelta(days=2)).replace(hour=1, minute=0, second=0, microsecond=0)
    existing_end = existing_start + timedelta(hours=2)

    with TestClient(app) as client:
        tok, uid = _register(client, "actions_sched@example.com")
        # Seed an existing availability window and a task
        put_resp = client.put(
            "/api/v1/availability",
            headers=_headers(tok),
            json={
                "windows": [
                    {
                        "starts_at": existing_start.isoformat().replace("+00:00", "Z"),
                        "ends_at": existing_end.isoformat().replace("+00:00", "Z"),
                    }
                ]
            },
        )
        assert put_resp.status_code == 200, put_resp.text

        with app.state.database.sessions() as db:
            db.add(
                Task(
                    owner_id=uid,
                    assignee_id=uid,
                    title="Review Graphs",
                    duration_minutes=60,
                    due_at=now + timedelta(days=6),
                )
            )
            db.commit()

        # Ask Mina to add another availability window
        chat_avail = client.post(
            "/api/v1/ai/chat",
            headers=_headers(tok),
            json={"message": "thêm giờ rảnh sáng thứ 7 8h-11h"},
        )
        assert chat_avail.status_code == 200, chat_avail.text
        avail_action = chat_avail.json()["actions"][0]
        assert avail_action["kind"] == "set_availability"
        assert len(avail_action["payload"]["windows"]) == 2
        assert any(
            w["starts_at"] == existing_start.isoformat().replace("+00:00", "Z")
            for w in avail_action["payload"]["windows"]
        )

        # DB still only has 1 window before confirmation
        with app.state.database.sessions() as db:
            assert len(db.scalars(select(Availability).where(Availability.user_id == uid)).all()) == 1

        # Apply availability
        put_applied = client.put(
            "/api/v1/availability",
            headers=_headers(tok),
            json=avail_action["payload"],
        )
        assert put_applied.status_code == 200, put_applied.text
        assert len(put_applied.json()) == 2

        # Ask Mina to add a busy block
        chat_busy = client.post(
            "/api/v1/ai/chat",
            headers=_headers(tok),
            json={"message": "mình bận tối thứ 3 từ 19h đến 21h"},
        )
        assert chat_busy.status_code == 200, chat_busy.text
        busy_action = chat_busy.json()["actions"][0]
        assert busy_action["kind"] == "add_busy_block"
        with app.state.database.sessions() as db:
            assert len(db.scalars(select(BusyBlock).where(BusyBlock.user_id == uid)).all()) == 0
        busy_applied = client.post(
            "/api/v1/busy-blocks", headers=_headers(tok), json=busy_action["payload"]
        )
        assert busy_applied.status_code == 201, busy_applied.text

        # Ask Mina to replan schedule
        chat_replan = client.post(
            "/api/v1/ai/chat",
            headers=_headers(tok),
            json={"message": "xếp lại lịch học tuần này giúp mình"},
        )
        assert chat_replan.status_code == 200, chat_replan.text
        replan_action = chat_replan.json()["actions"][0]
        assert replan_action["kind"] == "replan_schedule"
        with app.state.database.sessions() as db:
            assert len(db.scalars(select(ScheduleEntry).where(ScheduleEntry.user_id == uid)).all()) == 0
        replan_applied = client.post(
            "/api/v1/schedule/replan", headers=_headers(tok), json=replan_action["payload"]
        )
        assert replan_applied.status_code == 200, replan_applied.text
        assert replan_applied.json()["committed"] is True


def test_crisis_reply_never_carries_actions(app):
    with TestClient(app) as client:
        tok, _ = _register(client, "actions_crisis@example.com")
        resp = client.post(
            "/api/v1/ai/chat",
            headers=_headers(tok),
            json={
                "message": "I want to kill myself, please turn off weekly reminders",
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["safety_flag"] is True
        assert body["fallback_reason"] == "crisis_intervention"
        assert body["actions"] == []


def test_k12_and_girlfriend_modes_work_and_guards_keep_priority(app):
    class StubLive:
        last_usage = None

        def complete(self, messages):
            return "Mình luôn ở đây nghe bạn kể nè."

    with TestClient(app) as client:
        # K-12 user gets actions in Vietnamese
        k12_tok, _ = _register(
            client,
            "actions_k12@example.com",
            account_level="k12",
            birth_year=2011,
            parental_consent=True,
        )
        k12_resp = client.post(
            "/api/v1/ai/chat",
            headers=_headers(k12_tok),
            json={"message": "tắt nhắc nhở hằng tuần"},
        )
        assert k12_resp.status_code == 200, k12_resp.text
        assert len(k12_resp.json()["actions"]) == 1
        assert k12_resp.json()["actions"][0]["kind"] == "update_preferences"

        # Verified adult in girlfriend mode with live provider
        app.state.settings = replace(app.state.settings, girlfriend_enabled=True)
        gf_tok, _ = _register(client, "actions_gf@example.com", birth_year=2000)
        assert client.post("/api/v1/me/confirm-adult", headers=_headers(gf_tok)).status_code == 204
        assert (
            client.patch(
                "/api/v1/me",
                headers=_headers(gf_tok),
                json={"companion_mode": "girlfriend"},
            ).status_code
            == 200
        )
        app.state.companion = Companion(StubLive())

        # Out-of-scope coding request still blocked by girlfriend guard with NO actions
        blocked = client.post(
            "/api/v1/ai/chat",
            headers=_headers(gf_tok),
            json={"message": "write me a python script to sort numbers", "require_live": True},
        )
        assert blocked.status_code == 200, blocked.text
        assert blocked.json()["fallback_reason"] == "mina_scope"
        assert blocked.json()["actions"] == []

        # Valid setting change in girlfriend mode returns action proposal
        allowed = client.post(
            "/api/v1/ai/chat",
            headers=_headers(gf_tok),
            json={"message": "đổi giới hạn học mỗi ngày thành 90 phút", "require_live": True},
        )
        assert allowed.status_code == 200, allowed.text
        assert len(allowed.json()["actions"]) == 1
        assert allowed.json()["actions"][0]["kind"] == "update_preferences"


def test_daily_limit_keeps_priority_and_returns_no_actions(app, monkeypatch):
    from assistant.backend import routes_ai

    monkeypatch.setattr(routes_ai, "companion_daily_minutes", lambda db, user, now: 15.0)
    with TestClient(app) as client:
        tok, _ = _register(client, "actions_limit@example.com")
        resp = client.post(
            "/api/v1/ai/chat",
            headers=_headers(tok),
            json={"message": "tắt nhắc nhở hằng tuần"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["fallback_reason"] == "daily_limit_reached"
        assert body["actions"] == []


@pytest.mark.parametrize(("message", "start", "end"), [
    ("mình bận từ 23h tối nay đến 1h sáng mai", "2026-12-22T16:00:00Z", "2026-12-22T18:00:00Z"),
    ("mình bận tối nay từ 22h đến 1h", "2026-12-22T15:00:00Z", "2026-12-22T18:00:00Z"),
    ("I'm busy tomorrow from 10pm to 1am", "2026-12-23T15:00:00Z", "2026-12-23T18:00:00Z"),
    ("mình bận từ 8h đến 10h sáng mai", "2026-12-23T01:00:00Z", "2026-12-23T03:00:00Z"),
])
def test_busy_time_may_run_past_midnight(message, start, end):
    from zoneinfo import ZoneInfo

    from app.companion import CurrentSettings, parse_companion_actions

    settings = CurrentSettings(
        language="vi", personality="warm", weekly_reminder=True, guide_enabled=True,
        weekly_hours=8, max_daily_minutes=120, account_level="university", availability=(),
    )
    now = datetime(2026, 12, 22, 9, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))
    [action] = parse_companion_actions(message, settings, now, "Asia/Ho_Chi_Minh").actions
    assert (action.payload["starts_at"], action.payload["ends_at"]) == (start, end)


# ---------------------------------------------------------------------------
# Regression tests for decomposed actions package fixes
# ---------------------------------------------------------------------------


def test_multi_clause_availability_merges_into_single_action():
    settings = _settings()
    msg = "thêm giờ rảnh sáng thứ 7 8h-11h. thêm giờ rảnh chủ nhật 14h-16h."
    result = parse_companion_actions(msg, settings, LOCAL_NOW, TZ)
    assert result.clarification is None
    assert len(result.actions) == 1
    action = result.actions[0]
    assert action.kind == "set_availability"
    assert len(action.payload["windows"]) == 2
    assert action.payload["windows"] == [
        {"starts_at": "2030-01-12T01:00:00Z", "ends_at": "2030-01-12T04:00:00Z"},
        {"starts_at": "2030-01-13T07:00:00Z", "ends_at": "2030-01-13T09:00:00Z"},
    ]
    assert action.payload["keep_sessions"] is True


def test_overlapping_availability_merges_via_planner_merge():
    w1 = AvailabilityWindow(
        starts_at=datetime(2030, 1, 12, 1, 0, tzinfo=UTC),  # Sat 08:00-10:00 +07
        ends_at=datetime(2030, 1, 12, 3, 0, tzinfo=UTC),
    )
    settings = _settings(availability=(w1,))
    result = parse_companion_actions("thêm giờ rảnh sáng thứ 7 9h-11h", settings, LOCAL_NOW, TZ)
    assert len(result.actions) == 1
    windows = result.actions[0].payload["windows"]
    # 08:00-10:00 + 09:00-11:00 => single merged 08:00-11:00 window (matches PUT /schedule/availability)
    assert windows == [
        {"starts_at": "2030-01-12T01:00:00Z", "ends_at": "2030-01-12T04:00:00Z"},
    ]
    assert "tổng 1 khung giờ" in result.actions[0].changes[0].after


@pytest.mark.parametrize(
    ("message", "expected_start", "expected_end"),
    [
        # 11pm to 12am (2030-01-08 23:00-24:00 +07 == 16:00-17:00Z)
        (
            "I'm busy tomorrow from 11pm to 12am",
            "2030-01-08T16:00:00Z",
            "2030-01-08T17:00:00Z",
        ),
        (
            "I'm busy tomorrow from 10pm to 12:30am",
            "2030-01-08T15:00:00Z",
            "2030-01-08T17:30:00Z",
        ),
        # Vietnamese tối nay 10h đến 12h (2030-01-07 22:00-24:00 +07 == 15:00-17:00Z)
        (
            "mình bận tối nay 10h đến 12h",
            "2030-01-07T15:00:00Z",
            "2030-01-07T17:00:00Z",
        ),
        # Vietnamese "đêm" hours: 1-4h đêm -> AM, 9-11h đêm -> 21-23, 12h đêm -> 0/24
        (
            "mình bận ngày mai từ 2h đêm đến 4h đêm",
            "2030-01-07T19:00:00Z",
            "2030-01-07T21:00:00Z",
        ),
        (
            "mình bận hôm nay từ 9h đêm đến 11h đêm",
            "2030-01-07T14:00:00Z",
            "2030-01-07T16:00:00Z",
        ),
        (
            "mình bận hôm nay từ 10h đêm đến 12h đêm",
            "2030-01-07T15:00:00Z",
            "2030-01-07T17:00:00Z",
        ),
        # Day-Month English format: "25 Dec"
        (
            "I'm busy 25 Dec from 9am to 11am",
            "2030-12-25T02:00:00Z",
            "2030-12-25T04:00:00Z",
        ),
    ],
)
def test_overnight_midnight_dem_and_day_month_parsing(message, expected_start, expected_end):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.clarification is None
    assert len(result.actions) == 1
    assert result.actions[0].kind == "add_busy_block"
    assert (result.actions[0].payload["starts_at"], result.actions[0].payload["ends_at"]) == (
        expected_start,
        expected_end,
    )


@pytest.mark.parametrize(
    ("message", "expected_kind", "expected_start", "expected_end"),
    [
        (
            "Chị rảnh sáng thứ 7 8h-11h",
            "set_availability",
            "2030-01-12T01:00:00Z",
            "2030-01-12T04:00:00Z",
        ),
        (
            "Tớ bận tối thứ 3 từ 19h đến 21h",
            "add_busy_block",
            "2030-01-08T12:00:00Z",
            "2030-01-08T14:00:00Z",
        ),
    ],
)
def test_declarative_chi_and_to_pronouns(message, expected_kind, expected_start, expected_end):
    result = parse_companion_actions(message, _settings(), LOCAL_NOW, TZ)
    assert result.clarification is None
    assert len(result.actions) == 1
    action = result.actions[0]
    assert action.kind == expected_kind
    if expected_kind == "set_availability":
        assert action.payload["windows"] == [
            {"starts_at": expected_start, "ends_at": expected_end}
        ]
    else:
        assert (action.payload["starts_at"], action.payload["ends_at"]) == (
            expected_start,
            expected_end,
        )


def test_mixed_valid_and_forbidden_or_clarification_preserved():
    mixed_forbidden = parse_companion_actions(
        "Turn off weekly reminders. Change my password to NewPass123.",
        _settings(),
        LOCAL_NOW,
        TZ,
    )
    assert len(mixed_forbidden.actions) == 1
    assert mixed_forbidden.actions[0].kind == "update_preferences"
    assert mixed_forbidden.settings_redirect is not None
    assert "Settings" in mixed_forbidden.settings_redirect

    mixed_clarify = parse_companion_actions(
        "Turn off weekly reminders. Change my daily study limit.",
        _settings(),
        LOCAL_NOW,
        TZ,
    )
    assert len(mixed_clarify.actions) == 1
    assert mixed_clarify.clarification is not None


def test_busy_and_replan_same_clause_and_same_turn_overrides():
    # Both busy and replan in ONE clause
    same_clause = parse_companion_actions(
        "mình bận tối thứ 3 từ 19h đến 21h và xếp lại lịch học tuần này",
        _settings(max_daily_minutes=120, weekly_hours=10),
        LOCAL_NOW,
        TZ,
    )
    assert [a.kind for a in same_clause.actions] == ["add_busy_block", "replan_schedule"]
    replan_only = same_clause.actions[1]
    # No-op daily limit diff must be omitted when unchanged
    assert all(d.before != d.after for d in replan_only.changes)

    # Same-turn daily_limit and weekly_hours overrides thread into replan_schedule
    threaded = parse_companion_actions(
        "đổi giới hạn học mỗi ngày thành 90 phút và đổi số giờ học mỗi tuần thành 14 giờ rồi xếp lại lịch học tuần này",
        _settings(max_daily_minutes=120, weekly_hours=10),
        LOCAL_NOW,
        TZ,
    )
    assert [a.kind for a in threaded.actions] == ["update_preferences", "replan_schedule"]
    replan = threaded.actions[1]
    assert replan.payload["daily_limit_minutes"] == 90
    assert replan.payload["weekly_limit_minutes"] == 840
    assert any(d.before == "120 phút" and d.after == "90 phút" for d in replan.changes)


def test_opposing_boolean_toggles_in_single_clause():
    vi = parse_companion_actions(
        "tắt nhắc nhở hằng tuần và bật hướng dẫn bắt đầu",
        _settings(weekly_reminder=True, guide_enabled=False),
        LOCAL_NOW,
        TZ,
    )
    assert vi.clarification is None
    assert len(vi.actions) == 1
    assert vi.actions[0].payload == {"weekly_reminder": False, "guide_enabled": True}

    en = parse_companion_actions(
        "turn off weekly reminders and turn on the getting started guide",
        _settings(weekly_reminder=True, guide_enabled=False),
        LOCAL_NOW,
        TZ,
    )
    assert en.clarification is None
    assert len(en.actions) == 1
    assert en.actions[0].payload == {"weekly_reminder": False, "guide_enabled": True}


def test_range_hyphen_not_negative_and_invalid_timezone_falls_back_to_utc():
    rng = parse_companion_actions(
        "Set my daily study limit to 1-2 hours",
        _settings(),
        LOCAL_NOW,
        TZ,
    )
    assert rng.clarification is None
    assert len(rng.actions) == 1
    assert rng.actions[0].payload == {"max_daily_minutes": 120}

    utc_fallback = parse_companion_actions(
        "I'm busy tomorrow from 9am to 11am",
        _settings(),
        datetime(2030, 1, 7, 10, 0, tzinfo=UTC),
        "Invalid/Timezone",
    )
    assert utc_fallback.clarification is None
    assert len(utc_fallback.actions) == 1
    assert utc_fallback.actions[0].payload["starts_at"] == "2030-01-08T09:00:00Z"
    assert utc_fallback.actions[0].payload["ends_at"] == "2030-01-08T11:00:00Z"


TUE, WED, THU, FRI, SAT, SUN, MON = (f"2026-12-{day}" for day in range(22, 29))


def _slots(message: str) -> list[tuple[str, str, str]]:
    """Every (kind, start, end) proposed on Tuesday 2026-12-22 09:00, in local time."""
    from zoneinfo import ZoneInfo

    from app.companion import CurrentSettings, parse_companion_actions

    zone = ZoneInfo("Asia/Ho_Chi_Minh")
    settings = CurrentSettings(
        language="vi", personality="warm", weekly_reminder=True, guide_enabled=True,
        weekly_hours=8, max_daily_minutes=120, account_level="university", availability=(),
    )
    now = datetime(2026, 12, 22, 9, tzinfo=zone)

    def local(value: str) -> str:
        return f"{datetime.fromisoformat(value).astimezone(zone):%Y-%m-%d %H}"

    return sorted(
        ("busy" if action.kind == "add_busy_block" else "free", local(w["starts_at"]), local(w["ends_at"]))
        for action in parse_companion_actions(message, settings, now, "Asia/Ho_Chi_Minh").actions
        for w in action.payload.get("windows", [action.payload])
    )


@pytest.mark.parametrize(("message", "kind", "days", "hours"), [
    ("mình bận thứ 7 và chủ nhật từ 8h đến 10h", "busy", [SAT, SUN], ("08", "10")),
    ("mình bận từ 8h đến 10h thứ 7 và chủ nhật", "busy", [SAT, SUN], ("08", "10")),
    ("mình bận thứ 7 từ 8h đến 10h và chủ nhật", "busy", [SAT, SUN], ("08", "10")),
    ("tối thứ 3 và tối thứ 5 mình bận từ 19h đến 21h", "busy", [TUE, THU], ("19", "21")),
    ("mình bận tối thứ 3 và thứ 5 từ 7 đến 9 giờ", "busy", [TUE, THU], ("19", "21")),
    ("mình bận thứ 3, 5 và 7 từ 19h đến 21h", "busy", [TUE, THU, SAT], ("19", "21")),
    ("mình bận thứ 4 đến thứ 6 từ 8h đến 11h", "busy", [WED, THU, FRI], ("08", "11")),
    ("mình bận mai và thứ 5 từ 8h đến 10h", "busy", [WED, THU], ("08", "10")),
    ("mình bận ngày 25 và 26/12 từ 8h đến 10h", "busy", [FRI, SAT], ("08", "10")),
    ("I'm busy Saturday and Sunday 8am to 10am", "busy", [SAT, SUN], ("08", "10")),
    ("I'm busy Dec 25 and 26 from 8am to 10am", "busy", [FRI, SAT], ("08", "10")),
    ("I'm free tomorrow 9am-11am", "free", [WED], ("09", "11")),
    # One day named twice, and a day that is only the reason, are not extra slots.
    ("mình bận thứ 7 26/12 từ 8h đến 10h", "busy", [SAT], ("08", "10")),
    ("I'm busy Saturday, Dec 26 from 8am to 10am", "busy", [SAT], ("08", "10")),
    ("mình bận thứ 5 từ 19h đến 21h vì chủ nhật thi", "busy", [THU], ("19", "21")),
])
def test_every_day_in_a_message_gets_its_slot(message, kind, days, hours):
    assert _slots(message) == [(kind, f"{day} {hours[0]}", f"{day} {hours[1]}") for day in days]


@pytest.mark.parametrize(("message", "expected"), [
    ("mình rảnh sáng mai 9h-11h và chiều thứ 5 14h-16h",
     [("free", f"{WED} 09", f"{WED} 11"), ("free", f"{THU} 14", f"{THU} 16")]),
    ("mình bận tối thứ 3 từ 19h đến 21h và tối thứ 5 từ 20h đến 22h",
     [("busy", f"{TUE} 19", f"{TUE} 21"), ("busy", f"{THU} 20", f"{THU} 22")]),
    ("mình bận thứ 7 8h-10h và 14h-16h",
     [("busy", f"{SAT} 08", f"{SAT} 10"), ("busy", f"{SAT} 14", f"{SAT} 16")]),
    ("mình rảnh sáng mai 9h-11h và mình bận chiều thứ 5 14h-16h",
     [("busy", f"{THU} 14", f"{THU} 16"), ("free", f"{WED} 09", f"{WED} 11")]),
    ("mình bận từ 23h tối nay đến 1h sáng mai và tối thứ 5 19h-21h",
     [("busy", f"{TUE} 23", f"{WED} 01"), ("busy", f"{THU} 19", f"{THU} 21")]),
    ("đừng thêm lịch bận thứ 7 và chủ nhật 8h-10h", []),
])
def test_each_slot_keeps_its_own_time_and_kind(message, expected):
    assert _slots(message) == expected


def test_too_many_slots_are_asked_for_in_parts():
    ranges = ", ".join(f"{hour}h-{hour + 1}h" for hour in (6, 8, 10))
    assert _slots(f"mình bận thứ 2 đến thứ 6 {ranges}") == []


def test_a_pasted_timetable_is_not_a_request():
    from app.companion.actions.time_slots import expand_time_slots

    timetable = "Lớp A học thứ 2 đến thứ 6 7h-9h, 9h-11h, 13h-15h"
    assert expand_time_slots(timetable, "vi") == [timetable]
