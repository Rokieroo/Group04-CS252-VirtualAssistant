"""Tests for course insights API, Vietnamese Mina replies, realtime context, and fail-closed age gate (#325)."""

from datetime import timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.companion import (
    Companion,
    CompanionContext,
    companion_mode,
    girlfriend_mode_allowed,
)
from assistant.backend.catalog_models import Exercise, ExerciseAttempt
from assistant.backend.models import (
    Course,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Source,
    Task,
)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(client: TestClient, email: str, **overrides) -> tuple[str, str]:
    payload = {
        "email": email,
        "password": "Password123",
        "name": "Learner",
        "account_level": "university",
        "birth_year": 2002,
        **overrides,
    }
    resp = client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["user"]["id"]


def test_buddy_and_mentor_reply_in_user_language_and_k12_defaults_vi():
    captured: list[list[dict]] = []

    class RecordingProvider:
        def complete(self, messages):
            captured.append(messages)
            return "Mình đang theo dõi tiến độ của bạn đây."

    companion = Companion(RecordingProvider())
    ctx_vi = CompanionContext(
        name="Minh",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode="buddy",
        personality="warm",
        weekly_progress={"completed_minutes": 30, "completed_tasks": 1, "total_tasks": 2},
    )
    reply = companion.reply(ctx_vi, "Hôm nay mình học phần nào tiếp?")
    assert reply.provider == "llm"
    assert "Always reply in natural English" not in captured[0][0]["content"]
    assert "Reply in Vietnamese for this turn" in captured[0][0]["content"]

    k12_ctx = CompanionContext(
        name="An",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode="mentor",
        personality="direct",
        weekly_progress={"completed_minutes": 0, "completed_tasks": 0, "total_tasks": 1},
        account_level="k12",
    )
    offline_k12 = Companion(None).reply(k12_ctx, "?")
    assert offline_k12.provider == "offline"
    assert "[Chế độ offline]" in offline_k12.text


def test_fail_closed_girlfriend_gate_for_null_birth_year_and_k12(app):
    from datetime import date

    today = date(2030, 1, 1)
    null_birth = SimpleNamespace(
        account_level="university",
        birth_year=None,
        adult_verified=1,
        companion_mode="girlfriend",
    )
    assert girlfriend_mode_allowed(null_birth, today) is False
    assert companion_mode(null_birth, today) == "buddy"

    with TestClient(app) as client:
        k12_token, _ = _register(
            client,
            "k12_status@example.com",
            account_level="k12",
            birth_year=2015,
            parental_consent=True,
        )
        status = client.get("/api/v1/ai/status", headers=_auth(k12_token))
        assert status.status_code == 200
        body = status.json()
        assert body["girlfriend_access"] == "hidden"
        assert body["girlfriend_mode_allowed"] is False

        univ_token, _ = _register(
            client,
            "univ_unverified@example.com",
            account_level="university",
            birth_year=2002,
        )
        univ_status = client.get("/api/v1/ai/status", headers=_auth(univ_token))
        assert univ_status.status_code == 200
        assert univ_status.json()["girlfriend_mode_allowed"] is False


def test_course_insights_and_realtime_chat_context(app, clock):
    with TestClient(app) as client:
        token, user_id = _register(client, "insight_learner@example.com")
        other_token, _ = _register(client, "other_insight@example.com")

        now = clock[0]
        with app.state.database.sessions() as db:
            course = Course(id="crs-ins-1", owner_id=user_id, title="DSA")
            db.add(course)
            db.flush()
            roadmap = Roadmap(
                id="rm-ins-1", course_id=course.id, user_id=user_id, title="DSA Roadmap"
            )
            db.add(roadmap)
            db.flush()
            n1 = RoadmapNode(
                id="nd-ins-1",
                roadmap_id=roadmap.id,
                type="topic",
                title="Arrays",
                week=1,
                duration_minutes=60,
                known="tested",
            )
            n2 = RoadmapNode(
                id="nd-ins-2",
                roadmap_id=roadmap.id,
                type="topic",
                title="Hash Tables",
                week=2,
                duration_minutes=90,
            )
            db.add_all([n1, n2])
            db.flush()
            task2 = Task(
                id="task-ins-2",
                owner_id=user_id,
                assignee_id=user_id,
                title="Study Hash Tables",
                roadmap_node_id=n2.id,
                duration_minutes=90,
                status="pending",
                due_at=now + timedelta(days=3),
            )
            db.add(task2)
            db.flush()
            db.add(
                ScheduleEntry(
                    id="se-ins-2",
                    user_id=user_id,
                    task_id=task2.id,
                    starts_at=now - timedelta(hours=30),
                    ends_at=now - timedelta(hours=29),
                    status="completed",
                    actual_minutes=60,
                )
            )
            src = Source(
                id="src-ins-1",
                course_id=course.id,
                file_name="notes.pdf",
                page=1,
                text="Hash Tables",
                kind="material",
            )
            db.add(src)
            db.flush()
            ex1 = Exercise(
                id="ex-ins-1",
                origin="user_material",
                source_id=src.id,
                page=1,
                owner_id=user_id,
                type="mcq",
                prompt="Q1",
                choices='["A","B"]',
                answer="A",
                location="p.1",
                quote_hash="qh-1",
                source_hash="sh-1",
                license="user",
            )
            ex2 = Exercise(
                id="ex-ins-2",
                origin="user_material",
                source_id=src.id,
                page=1,
                owner_id=user_id,
                type="mcq",
                prompt="Q2",
                choices='["A","B"]',
                answer="A",
                location="p.1",
                quote_hash="qh-2",
                source_hash="sh-2",
                license="user",
            )
            db.add_all([ex1, ex2])
            db.flush()
            db.add_all(
                [
                    ExerciseAttempt(
                        id="att-1",
                        user_id=user_id,
                        exercise_id=ex1.id,
                        node_id=n2.id,
                        response="A",
                        correct=True,
                        created_at=now - timedelta(hours=1),
                    ),
                    ExerciseAttempt(
                        id="att-2",
                        user_id=user_id,
                        exercise_id=ex2.id,
                        node_id=n2.id,
                        response="B",
                        correct=False,
                        created_at=now,
                    ),
                ]
            )
            db.commit()

        # Ownership check
        assert (
            client.get(
                "/api/v1/courses/crs-ins-1/insights", headers=_auth(other_token)
            ).status_code
            == 404
        )

        ins_resp = client.get("/api/v1/courses/crs-ins-1/insights", headers=_auth(token))
        assert ins_resp.status_code == 200, ins_resp.text
        ins = ins_resp.json()
        assert ins["course_id"] == "crs-ins-1"
        assert ins["current_week"] == 2
        assert ins["total_stages"] == 2
        assert ins["verified_passed_count"] == 1
        assert ins["remaining_to_pass_stage"] == 1
        assert ins["last_test_score_pct"] == 50
        assert ins["avg_study_to_test_hours"] == 29.0
        assert ins["tone"] == "nudge"
        assert "50%" in ins["message_vi"]

        # Mina chat reads the latest score from DB dynamically on every turn
        chat_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(token),
            json={
                "message": "Mình mới làm bài test xong, điểm hơi thấp",
                "mood": "stressed",
                "course_id": "crs-ins-1",
            },
        )
        assert chat_resp.status_code == 200, chat_resp.text
        assert "50%" in chat_resp.json()["reply"]

        # Record a new passing score and verify the very next chat turn sees 100%
        with app.state.database.sessions() as db:
            ex3 = Exercise(
                id="ex-ins-3",
                origin="user_material",
                source_id="src-ins-1",
                page=1,
                owner_id=user_id,
                type="mcq",
                prompt="Q3",
                choices='["A","B"]',
                answer="A",
                location="p.1",
                quote_hash="qh-3",
                source_hash="sh-3",
                license="user",
            )
            db.add(ex3)
            db.flush()
            n3 = RoadmapNode(
                id="nd-ins-3",
                roadmap_id="rm-ins-1",
                type="topic",
                title="Trees",
                week=3,
                duration_minutes=90,
            )
            db.add(n3)
            db.flush()
            db.add(
                ExerciseAttempt(
                    id="att-3",
                    user_id=user_id,
                    exercise_id=ex3.id,
                    node_id=n3.id,
                    response="A",
                    correct=True,
                    created_at=now + timedelta(minutes=5),
                )
            )
            db.commit()

        clock[0] = now + timedelta(minutes=6)
        next_chat = client.post(
            "/api/v1/ai/chat",
            headers=_auth(token),
            json={
                "message": "Mình vừa làm lại bài mới rồi",
                "mood": "happy",
                "course_id": "crs-ins-1",
            },
        )
        assert next_chat.status_code == 200, next_chat.text
        assert "100%" in next_chat.json()["reply"]


def test_k12_english_turns_and_offline_score_note():
    from app.companion import Companion, CompanionContext
    from app.companion.chat import _reply_language

    assert _reply_language("Good morning", "k12") == "en"
    assert _reply_language("Explain recursion", "k12") == "en"
    assert _reply_language("?", "k12") == "vi"

    ctx = CompanionContext(
        name="An",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode="buddy",
        personality="warm",
        weekly_progress={"completed_minutes": 0, "completed_tasks": 0, "total_tasks": 0},
        context_snapshot={"last_test_score_pct": 0},
    )
    reply = Companion._offline(ctx, "unavailable", language="en")
    assert "Latest test score: 0%." in reply.text


def test_course_insights_excludes_practice_and_uses_latest_retake_attempt(app, clock):
    from assistant.backend.catalog_models import Exercise, ExerciseAttempt, NodeExercise
    from assistant.backend.models import Course, Roadmap, RoadmapNode, Source

    now = clock[0]
    with TestClient(app) as client:
        token, user_id = _register(client, "retake@example.com")
        with app.state.database.sessions() as db:
            course = Course(
                id="crs-retake-1",
                owner_id=user_id,
                title="DSA",
                level="university",
                language="en",
            )
            rm = Roadmap(
                id="rm-retake-1",
                course_id=course.id,
                user_id=user_id,
                title="DSA roadmap",
            )
            node = RoadmapNode(
                id="nd-retake-1",
                roadmap_id=rm.id,
                type="topic",
                title="Graphs",
                week=1,
                duration_minutes=60,
            )
            src = Source(
                id="src-retake-1",
                course_id=course.id,
                file_name="graphs.pdf",
                page=1,
                text="BFS",
                kind="material",
            )
            ex_practice = Exercise(
                id="ex-prac-1",
                origin="user_material",
                source_id=src.id,
                page=1,
                owner_id=user_id,
                type="mcq",
                prompt="Practice Q",
                choices='["A","B"]',
                answer="A",
                location="p.1",
                quote_hash="qh-p1",
                source_hash="sh-p1",
                license="user",
            )
            ex_check = Exercise(
                id="ex-chk-1",
                origin="user_material",
                source_id=src.id,
                page=2,
                owner_id=user_id,
                type="mcq",
                prompt="Checkpoint Q",
                choices='["A","B"]',
                answer="A",
                location="p.2",
                quote_hash="qh-c1",
                source_hash="sh-c1",
                license="user",
            )
            db.add(course)
            db.flush()
            db.add(rm)
            db.flush()
            db.add(node)
            db.flush()
            db.add(src)
            db.flush()
            db.add_all([ex_practice, ex_check])
            db.flush()
            db.add_all(
                [
                    NodeExercise(node_id=node.id, exercise_id=ex_practice.id, role="practice"),
                    NodeExercise(node_id=node.id, exercise_id=ex_check.id, role="checkpoint"),
                    ExerciseAttempt(
                        id="att-prac-1",
                        user_id=user_id,
                        exercise_id=ex_practice.id,
                        node_id=node.id,
                        response="B",
                        correct=False,
                        created_at=now - timedelta(minutes=10),
                    ),
                    ExerciseAttempt(
                        id="att-chk-old",
                        user_id=user_id,
                        exercise_id=ex_check.id,
                        node_id=node.id,
                        response="B",
                        correct=False,
                        created_at=now - timedelta(minutes=5),
                    ),
                    ExerciseAttempt(
                        id="att-chk-new",
                        user_id=user_id,
                        exercise_id=ex_check.id,
                        node_id=node.id,
                        response="A",
                        correct=True,
                        created_at=now,
                    ),
                ]
            )
            db.commit()

        ins_resp = client.get("/api/v1/courses/crs-retake-1/insights", headers=_auth(token))
        assert ins_resp.status_code == 200, ins_resp.text
        ins = ins_resp.json()
        assert ins["verified_passed_count"] == 1
        assert ins["last_test_score_pct"] == 100


def test_insights_exclude_archived_nodes_and_separate_tested_stage_title(app, clock):
    from app.companion.insights import build_course_insight

    celebrate = build_course_insight(
        course_id="c1",
        current_week=2,
        total_stages=2,
        verified_passed_count=1,
        self_marked_count=0,
        remaining_to_pass_stage=1,
        avg_study_to_test_hours=4.0,
        last_test_score_pct=90,
        active_stage_title="Trees",
        last_test_stage_title="Arrays",
    )
    assert "90% về Arrays" in celebrate["message_vi"] or "gần nhất về Arrays" in celebrate["message_vi"]
    assert "Trees" in celebrate["message_vi"]

    nudge_score = build_course_insight(
        course_id="c1",
        current_week=2,
        total_stages=2,
        verified_passed_count=0,
        self_marked_count=0,
        remaining_to_pass_stage=2,
        avg_study_to_test_hours=3.0,
        last_test_score_pct=50,
        active_stage_title="Trees",
        last_test_stage_title="Arrays",
    )
    assert "gần nhất về Arrays" in nudge_score["message_vi"]
    assert "để đạt 80%" in nudge_score["message_vi"]
    assert "to reach 80%" in nudge_score["message_en"]
    assert "từ lúc mở tài liệu đến lần làm bài đầu tiên" in nudge_score["message_vi"]
    assert "cách đây" not in nudge_score["message_vi"]

    nudge_75 = build_course_insight(
        course_id="c1",
        current_week=2,
        total_stages=2,
        verified_passed_count=0,
        self_marked_count=0,
        remaining_to_pass_stage=2,
        avg_study_to_test_hours=2.0,
        last_test_score_pct=75,
        active_stage_title="Trees",
        last_test_stage_title="Arrays",
    )
    assert nudge_75["tone"] == "nudge"
    assert "80%" in nudge_75["message_vi"]

    celebrate_80 = build_course_insight(
        course_id="c1",
        current_week=2,
        total_stages=2,
        verified_passed_count=1,
        self_marked_count=0,
        remaining_to_pass_stage=1,
        avg_study_to_test_hours=2.0,
        last_test_score_pct=80,
        active_stage_title="Trees",
        last_test_stage_title="Arrays",
    )
    assert celebrate_80["tone"] == "celebrate"

    nudge_delay = build_course_insight(
        course_id="c1",
        current_week=2,
        total_stages=2,
        verified_passed_count=0,
        self_marked_count=0,
        remaining_to_pass_stage=2,
        avg_study_to_test_hours=26.5,
        last_test_score_pct=None,
        active_stage_title="Trees",
    )
    assert "từ lúc mở tài liệu đến lần làm bài đầu tiên" in nudge_delay["message_vi"]

    with TestClient(app) as client:
        token, user_id = _register(client, "archived_node_ins@example.com")
        now = clock[0]
        with app.state.database.sessions() as db:
            db.add(Course(id="crs-arch-1", owner_id=user_id, title="CS201"))
            roadmap = Roadmap(
                id="rm-arch-1", user_id=user_id, course_id="crs-arch-1", title="CS201 Roadmap"
            )
            db.add(roadmap)
            db.flush()
            db.add_all(
                [
                    RoadmapNode(
                        id="nd-arch-live",
                        roadmap_id=roadmap.id,
                        type="topic",
                        title="Graphs",
                        week=1,
                        duration_minutes=60,
                    ),
                    RoadmapNode(
                        id="nd-arch-old",
                        roadmap_id=roadmap.id,
                        type="topic",
                        title="Deprecated Topic",
                        week=2,
                        duration_minutes=60,
                        archived_at=now - timedelta(days=1),
                    ),
                ]
            )
            db.commit()

        ins_resp = client.get("/api/v1/courses/crs-arch-1/insights", headers=_auth(token))
        assert ins_resp.status_code == 200, ins_resp.text
        assert ins_resp.json()["total_stages"] == 1

