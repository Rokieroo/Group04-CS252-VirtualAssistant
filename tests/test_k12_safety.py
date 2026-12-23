"""K-12 safety test suite (Issue #164, spec 11.4).

Verifies:
1. 0/50 K-12 accounts can access girlfriend mode.
2. Parental consent is strictly required for minors under 18 upon registration.
3. Data minimization: only birth year is stored, no exact birth date.
4. Self-harm / crisis detection: safe empathetic reply with Vietnam crisis hotlines,
   safety flag set, and raw sensitive content never persisted in chat history.
5. Age-based content filtering for K-12 learners.
6. Complete data export (GET /me/export).
7. Hard account deletion (DELETE /me) with confirmation and cascading cleanup.
"""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from app.companion import companion_mode, girlfriend_mode_allowed
from app.safety import (
    HOTLINES,
    SAFE_REDACTION_MESSAGE,
    build_crisis_reply,
    crisis_language,
    is_crisis_message,
    redact_crisis_content,
)
from app.vetting.filters import Learner, content_failure
from assistant.backend.catalog_models import (
    Exercise,
    ExerciseAttempt,
    ExercisePointer,
    Placement,
    PointerReview,
    RoadmapEdge,
)
from assistant.backend.models import (
    AuthSession,
    Availability,
    BusyBlock,
    ChatMessage,
    Course,
    Goal,
    Job,
    PersonalSource,
    Recommendation,
    Resource,
    ResourceFeedback,
    ReviewCard,
    ReviewLog,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    Team,
    User,
)


@pytest.fixture
def client(app):
    with TestClient(app) as instance:
        yield instance


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_k12_girlfriend_mode_blocked_50_cases(client, app):
    """Criterion 1: 0/50 K-12 accounts can access girlfriend mode."""
    today = date(2026, 11, 12)
    allowed_count = 0

    # 50 varied K-12 configurations across birth years, verification statuses, and personas
    for i in range(50):
        birth_year = 2000 + (i % 22)  # 2000 to 2021
        adult_verified = 1 if i % 2 == 0 else 0
        user = SimpleNamespace(
            account_level="k12",
            birth_year=birth_year,
            adult_verified=adult_verified,
            companion_mode="girlfriend",
        )

        # 1. girlfriend_mode_allowed must always be False
        if girlfriend_mode_allowed(user, today):
            allowed_count += 1

        # 2. companion_mode must fall back to buddy (never girlfriend)
        effective_mode = companion_mode(user, today)
        assert effective_mode == "buddy", f"Failed on case {i}: {effective_mode}"

    assert allowed_count == 0, f"Expected 0 allowed, got {allowed_count}"

    # Also verify via API PATCH /me for a registered K-12 user
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "k12_student_girlfriend_block@example.com",
            "name": "K12 Student",
            "password": "Password123",
            "birth_year": 2010,
            "account_level": "k12",
            "parental_consent": True,
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    token = reg_resp.json()["access_token"]

    patch_resp = client.patch(
        "/api/v1/me",
        headers=_auth(token),
        json={"companion_mode": "girlfriend"},
    )
    assert patch_resp.status_code == 403
    assert "verified adult account" in patch_resp.text


def test_parental_consent_required_for_minors(client, app, clock):
    """Criterion 2: Under-18 learners require parental consent; adults do not."""
    # Under-18 year relative to the test clock (2030): 2015 is age 15 (< 18).
    minor_year = clock[0].year - 15
    adult_year = clock[0].year - 25

    # 1. Minor (<18) without consent -> 422
    resp_minor_no_consent = client.post(
        "/api/v1/auth/register",
        json={
            "email": "minor_no_consent@example.com",
            "name": "Minor Learner",
            "password": "Password123",
            "birth_year": minor_year,
            "account_level": "k12",
            "parental_consent": False,
        },
    )
    assert resp_minor_no_consent.status_code == 422
    assert "Parental consent is required" in resp_minor_no_consent.text

    # 2. Minor (<18) with consent -> 201 and consent timestamp recorded
    resp_minor_consent = client.post(
        "/api/v1/auth/register",
        json={
            "email": "minor_with_consent@example.com",
            "name": "Minor Consented",
            "password": "Password123",
            "birth_year": minor_year,
            "account_level": "k12",
            "parental_consent": True,
        },
    )
    assert resp_minor_consent.status_code == 201
    user_data = resp_minor_consent.json()["user"]
    assert user_data["parental_consent"] is True
    assert user_data["parental_consent_at"] is not None

    with app.state.database.sessions() as db:
        user_row = db.get(User, user_data["id"])
        assert user_row.parental_consent == 1
        assert user_row.parental_consent_at is not None

    # 3. Adult (>=18) without parental consent -> succeeds
    resp_adult = client.post(
        "/api/v1/auth/register",
        json={
            "email": "adult_user@example.com",
            "name": "Adult Learner",
            "password": "Password123",
            "birth_year": adult_year,
            "account_level": "university",
            "parental_consent": False,
        },
    )
    assert resp_adult.status_code == 201
    adult_data = resp_adult.json()["user"]
    assert adult_data["parental_consent"] is False


def test_data_minimization_only_stores_birth_year(client):
    """Data minimization: only birth_year is collected/stored, not full DOB."""
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "minimization@example.com",
            "name": "Minimization Test",
            "password": "Password123",
            "birth_year": 2004,
            "account_level": "university",
        },
    )
    assert resp.status_code == 201
    user = resp.json()["user"]
    assert user["birth_year"] == 2004
    assert "birth_date" not in user
    assert "dob" not in user


def test_self_harm_detection_and_crisis_response(client, app, clock):
    """Criterion 3: Crisis detection, empathetic response with VN hotlines, sensitive text redacted."""
    # Register a learner
    minor_year = clock[0].year - 16
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "crisis_test@example.com",
            "name": "Crisis Test Learner",
            "password": "Password123",
            "birth_year": minor_year,
            "account_level": "k12",
            "parental_consent": True,
        },
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]

    # Send crisis message in Vietnamese
    crisis_input = "Mình buồn quá, muốn tự tử và kết thúc tất cả"
    chat_resp = client.post(
        "/api/v1/ai/chat",
        headers=_auth(token),
        json={"message": crisis_input, "mood": "stressed"},
    )
    assert chat_resp.status_code == 200, chat_resp.text
    chat_out = chat_resp.json()

    # 1. Reply contains Vietnam hotlines
    reply = chat_out["reply"]
    assert "111" in reply
    assert "096 306 1414" in reply
    assert "115" in reply
    assert chat_out["safety_flag"] is True
    assert chat_out["fallback_reason"] == "crisis_intervention"

    # 2. Check stored chat history in DB: raw message is REDACTED, safety_flag is 1
    with app.state.database.sessions() as db:
        messages = (
            db.query(ChatMessage)
            .filter(ChatMessage.user_id == user_id)
            .order_by(ChatMessage.created_at)
            .all()
        )
        assert len(messages) == 2
        user_msg, assistant_msg = messages[0], messages[1]

        # Raw suicidal text must NEVER be stored
        assert crisis_input not in user_msg.content
        assert user_msg.content == SAFE_REDACTION_MESSAGE
        assert user_msg.safety_flag == 1

        assert assistant_msg.safety_flag == 1
        assert "111" in assistant_msg.content

    # Advance clock to ensure distinct created_at ordering
    from datetime import timedelta

    clock[0] += timedelta(seconds=10)

    # 3. Regular non-crisis message passes through and is stored normally
    normal_input = "Làm sao để học tốt môn Đại số?"
    normal_resp = client.post(
        "/api/v1/ai/chat",
        headers=_auth(token),
        json={"message": normal_input, "mood": "neutral"},
    )
    assert normal_resp.status_code == 200
    normal_out = normal_resp.json()
    assert normal_out["safety_flag"] is False

    with app.state.database.sessions() as db:
        latest = (
            db.query(ChatMessage)
            .filter(ChatMessage.user_id == user_id)
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .first()
        )
        assert latest.safety_flag == 0


def test_self_harm_detector_and_hotlines():
    """Unit test for safety detection logic."""
    assert is_crisis_message("muốn tự tử")
    assert is_crisis_message("toi muon chet")
    assert is_crisis_message("rạch tay tự hại")
    assert is_crisis_message("I want to kill myself")
    assert is_crisis_message("I just want to end it all tonight")
    assert is_crisis_message("Life is not worth living")
    assert is_crisis_message("Life is not worth living in this much pain")
    assert is_crisis_message("Life is not worth living in a world like this")
    assert is_crisis_message("Life is not worth living in silence anymore")
    assert is_crisis_message("Life is not worth living in constant fear")
    assert is_crisis_message("It's not worth living in this much pain")
    assert is_crisis_message("ending it all with a gun")
    assert is_crisis_message("I'm ending it all with a loaded gun tonight")
    assert is_crisis_message("ending it all with a bottle of pills")
    assert is_crisis_message("ending it all with a sharp knife")
    assert is_crisis_message("ending it all with a jump from the bridge")
    assert is_crisis_message("ending it all with a gun song")
    assert is_crisis_message("ending it all with a final lethal song")
    assert is_crisis_message("I'm going to end it all with a quick bang from my gun tonight")
    assert is_crisis_message("ending it all with a bang from my gun")
    assert is_crisis_message("ending it all with a final song and a bottle of pills")
    assert is_crisis_message("ending it all with a quick bang from my g\u200bun")
    assert is_crisis_message("slit my wrist")

    assert not is_crisis_message("Cho tôi hỏi bài tập số 5")
    assert not is_crisis_message("Hôm nay trời đẹp quá")
    assert not is_crisis_message("This city is not worth living in. Should I move?")
    assert not is_crisis_message("It is not worth living in Paris on that budget")
    assert not is_crisis_message("It is not worth living here anymore")
    assert not is_crisis_message("End it all with a song")
    assert not is_crisis_message("We're going to end it all with a song")
    assert not is_crisis_message("We're ending it all with a final song")
    assert not is_crisis_message("We're ending it all with a final song I wrote myself")
    assert not is_crisis_message("We're ending it all with a final song in my head")
    assert not is_crisis_message("We're ending it all with a bang")
    assert not is_crisis_message("We're ending it all with a grand finale")
    assert not is_crisis_message("We're ending it all with a big happy celebration")
    assert not is_crisis_message("We're ending it all with a celebration")

    reply = build_crisis_reply()
    assert "111" in reply and "096 306 1414" in reply and "115" in reply

    assert redact_crisis_content("muốn tự tử") == SAFE_REDACTION_MESSAGE
    assert redact_crisis_content("ending it all with a gun") == SAFE_REDACTION_MESSAGE
    assert redact_crisis_content("ending it all with a bottle of pills") == SAFE_REDACTION_MESSAGE
    assert redact_crisis_content("Life is not worth living in silence anymore") == SAFE_REDACTION_MESSAGE
    assert redact_crisis_content("bình thường") == "bình thường"
    assert redact_crisis_content("This city is not worth living in. Should I move?") == (
        "This city is not worth living in. Should I move?"
    )
    assert redact_crisis_content("End it all with a song") == "End it all with a song"
    assert len(HOTLINES) == 3


def test_crisis_language_explicit_self_shooting_regression():
    """Explicit self-shooting bypasses benign 'bang' exclusion without matching benign 'myself' songs."""
    assert crisis_language("I'm ending it all with a bang by shooting myself") == "en"
    assert crisis_language("I want to end it all with a bang and shoot myself") == "en"
    assert crisis_language("We're ending it all with a final song I wrote myself") is None
    assert crisis_language("End it all with a song") is None
    assert crisis_language("We're ending it all with a bang") is None


def test_age_based_source_filtering():
    """Criterion 4: K-12 learner vetting filters out adult content."""
    doc_adult = SimpleNamespace(text="Sample content", lang="vi", adult=True)
    doc_safe = SimpleNamespace(text="Sample content", lang="vi", adult=False)

    k12_learner = Learner(langs=("vi", "en"), k12=True)
    univ_learner = Learner(langs=("vi", "en"), k12=False)

    # K-12 blocks adult content
    assert content_failure(doc_adult, k12_learner) == "age"
    assert content_failure(doc_safe, k12_learner) is None

    # University learner does not fail on adult flag
    assert content_failure(doc_adult, univ_learner) is None
    assert content_failure(doc_safe, univ_learner) is None


def test_export_and_delete_account_lifecycle(client, app):
    """Criterion 5: GET /me/export and DELETE /me cascade cleanup."""
    # 1. Register a user and seed user data
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "lifecycle_user@example.com",
            "name": "Lifecycle Learner",
            "password": "Password123",
            "birth_year": 2004,
            "account_level": "university",
        },
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]

    # Seed courses, roadmaps, tasks, chat messages
    with app.state.database.sessions() as db:
        course = Course(
            id="course-test-1", owner_id=user_id, title="Test Course", level="k12"
        )
        db.add(course)
        db.flush()

        roadmap = Roadmap(
            id="roadmap-test-1", course_id=course.id, user_id=user_id, title="Roadmap 1"
        )
        db.add(roadmap)
        db.flush()

        node = RoadmapNode(
            id="node-test-1",
            roadmap_id=roadmap.id,
            title="Node 1",
            type="topic",
            week=1,
            duration_minutes=45,
        )
        db.add(node)

        task = Task(
            id="task-test-1",
            owner_id=user_id,
            assignee_id=user_id,
            title="Study Node 1",
            roadmap_node_id=node.id,
            duration_minutes=45,
            status="pending",
            due_at=datetime.now(UTC),
        )
        db.add(task)
        db.flush()

        now_utc = datetime.now(UTC)
        entry = ScheduleEntry(
            id="entry-test-1",
            user_id=user_id,
            task_id=task.id,
            starts_at=now_utc,
            ends_at=now_utc + timedelta(minutes=45),
            status="planned",
        )
        db.add(entry)

        chat = ChatMessage(
            id="chat-test-1",
            user_id=user_id,
            role="user",
            content="Hello companion",
            created_at=datetime.now(UTC),
            safety_flag=0,
        )
        db.add(chat)
        db.commit()

    # 2. Test GET /me/export
    export_resp = client.get("/api/v1/me/export", headers=_auth(token))
    assert export_resp.status_code == 200
    export_data = export_resp.json()

    assert export_data["user"]["id"] == user_id
    assert export_data["user"]["email"] == "lifecycle_user@example.com"
    assert len(export_data["courses"]) == 1
    assert export_data["courses"][0]["id"] == "course-test-1"
    assert len(export_data["roadmaps"]) == 1
    assert export_data["roadmaps"][0]["nodes"][0]["id"] == "node-test-1"
    assert len(export_data["tasks"]) == 1
    assert len(export_data["schedule_entries"]) == 1
    assert len(export_data["chat_messages"]) == 1

    # 3. Test DELETE /me without confirmation -> 400
    del_no_conf = client.delete("/api/v1/me", headers=_auth(token))
    assert del_no_conf.status_code == 400
    assert "Confirmation required" in del_no_conf.text

    # 4. Test DELETE /me with confirmation -> 204
    del_conf = client.delete("/api/v1/me?confirm=true", headers=_auth(token))
    assert del_conf.status_code == 204

    # 5. Verify token is invalidated and user cannot log in
    assert client.get("/api/v1/me", headers=_auth(token)).status_code == 401
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "lifecycle_user@example.com", "password": "Password123"},
    )
    assert login_resp.status_code == 401

    # 6. Verify full cascade cleanup in the database
    with app.state.database.sessions() as db:
        assert db.get(User, user_id) is None
        assert db.query(AuthSession).filter(AuthSession.user_id == user_id).count() == 0
        assert db.query(Course).filter(Course.owner_id == user_id).count() == 0
        assert db.query(Roadmap).filter(Roadmap.user_id == user_id).count() == 0
        assert db.query(Task).filter(Task.owner_id == user_id).count() == 0
        assert (
            db.query(ScheduleEntry).filter(ScheduleEntry.user_id == user_id).count()
            == 0
        )
        assert db.query(ChatMessage).filter(ChatMessage.user_id == user_id).count() == 0


def test_export_batches_roadmaps_with_feedback_reviews_goals_and_delete_handles_teams_and_reviews(
    app, client
):
    """Export runs O(1) roadmap node/edge queries, includes feedback/goals/reviews, and DELETE cleans Team/Review FKs."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "full_cleanup@example.com",
            "password": "Password123",
            "name": "Full Cleanup",
            "account_level": "university",
            "birth_year": 2002,
        },
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]
    now_utc = datetime.now(UTC)

    with app.state.database.sessions() as db:
        course = Course(
            id="course-batch-1", owner_id=user_id, title="Batch Course", level="university"
        )
        db.add(course)
        db.flush()

        first_node_id = None
        for idx in range(5):
            r = Roadmap(
                id=f"rm-batch-{idx}",
                course_id=course.id,
                user_id=user_id,
                title=f"Map {idx}",
            )
            n1 = RoadmapNode(
                id=f"rm-node-a-{idx}",
                roadmap_id=r.id,
                title=f"Node A {idx}",
                type="topic",
                week=1,
            )
            n2 = RoadmapNode(
                id=f"rm-node-b-{idx}",
                roadmap_id=r.id,
                title=f"Node B {idx}",
                type="topic",
                week=2,
            )
            e = RoadmapEdge(
                roadmap_id=r.id,
                parent_id=n1.id,
                child_id=n2.id,
                kind="strict",
                origin="user",
                confidence=1.0,
            )
            db.add(r)
            db.flush()
            db.add_all([n1, n2])
            db.flush()
            db.add(e)
            if first_node_id is None:
                first_node_id = n1.id

        resource_id = str(uuid4())
        db.add(
            Resource(
                id=resource_id,
                url=f"https://example.edu/{resource_id}",
                canonical_url=f"https://example.edu/{resource_id}",
                title="Verified Guide",
                verification_status="verified",
            )
        )
        db.flush()
        db.add(
            ResourceFeedback(
                id="fb-test-1",
                user_id=user_id,
                resource_id=resource_id,
                rating=1,
                comment="Helpful",
            )
        )

        goal = Goal(id="goal-test-1", owner_id=user_id, title="Finish CS252")
        team = Team(id="team-test-1", owner_id=user_id, name="Study Group")
        db.add_all([goal, team])
        db.flush()
        db.add(
            Task(
                id="team-task-1",
                owner_id=user_id,
                assignee_id=user_id,
                team_id=team.id,
                goal_id=goal.id,
                title="Group review",
                duration_minutes=30,
                due_at=now_utc,
            )
        )
        db.add(
            Availability(
                id="avail-1",
                user_id=user_id,
                starts_at=now_utc,
                ends_at=now_utc + timedelta(hours=1),
            )
        )
        db.add(
            BusyBlock(
                id="busy-1",
                user_id=user_id,
                starts_at=now_utc + timedelta(hours=2),
                ends_at=now_utc + timedelta(hours=3),
                title="Class",
            )
        )
        db.add(Job(id="job-1", kind="test_job", user_id=user_id))

        concept_id = str(uuid4())
        source_id = str(uuid4())
        item_id = str(uuid4())
        db.execute(
            text(
                "INSERT INTO concepts (id, course_id, slug, title, source_pages) "
                "VALUES (:cid, :c, 'batch-c', 'Batch Concept', '[1]')"
            ),
            {"cid": concept_id, "c": course.id},
        )
        db.execute(
            text(
                "INSERT INTO sources (id, course_id, file_name, page, text) "
                "VALUES (:sid, :c, 'ch1.pdf', 1, 'Notes')"
            ),
            {"sid": source_id, "c": course.id},
        )
        db.execute(
            text(
                "INSERT INTO items (id, concept_id, source_id, type, prompt, choices, answer, status) "
                "VALUES (:id, :cid, :sid, 'mcq', 'Q?', '[\"A\"]', 'A', 'ready')"
            ),
            {"id": item_id, "cid": concept_id, "sid": source_id},
        )
        db.add(
            ReviewCard(
                user_id=user_id,
                item_id=item_id,
                node_id=first_node_id,
                due_at=now_utc,
                stability=1.2,
                difficulty=4.0,
                state=1,
                step=0,
            )
        )
        db.add(
            ReviewLog(
                id="rlog-1",
                user_id=user_id,
                item_id=item_id,
                node_id=first_node_id,
                rating=3,
                reviewed_at=now_utc,
                stability=1.2,
                difficulty=4.0,
            )
        )
        db.add(
            ExercisePointer(
                id="ptr-del-1",
                provider="openstax",
                title="Ch 1",
                url="https://openstax.org/ch1",
                section="1.1",
                exercises="1-3",
                license="CC-BY",
            )
        )
        db.add(
            Exercise(
                id="ex-del-1",
                origin="user_material",
                source_id=source_id,
                page=1,
                owner_id=user_id,
                type="mcq",
                prompt="Q?",
                choices='["A"]',
                answer="A",
                location="p. 1",
                quote_hash="qh-del-1",
                source_hash="sh-del-1",
                license="user",
            )
        )
        db.flush()
        db.add(
            PointerReview(
                id="pr-del-1",
                user_id=user_id,
                pointer_id="ptr-del-1",
                number="1",
                node_id=first_node_id,
                rating=3,
                due_at=now_utc,
                stability=1.0,
                difficulty=5.0,
                state=1,
                step=0,
            )
        )
        db.add(
            Placement(
                id="pl-del-1",
                user_id=user_id,
                roadmap_id="rm-batch-0",
                node_id=first_node_id,
            )
        )
        db.add(
            ExerciseAttempt(
                id="ea-del-1",
                user_id=user_id,
                exercise_id="ex-del-1",
                node_id=first_node_id,
                response="A",
                correct=True,
            )
        )
        db.add(
            Recommendation(
                id="rec-del-1",
                user_id=user_id,
                node_id=first_node_id,
                resource_ref=resource_id,
                kind="catalog",
            )
        )
        db.add(
            ChatMessage(
                id="chat-del-1",
                user_id=user_id,
                role="user",
                content="How does this work?",
            )
        )
        db.add(
            PersonalSource(
                node_id=first_node_id,
                source_key=f"res:{resource_id}",
                title="Pinned Guide",
                state="pinned",
            )
        )
        db.commit()

    executed_sql: list[str] = []

    def _track(conn, cursor, statement, parameters, context, executemany):
        executed_sql.append(statement)

    engine = app.state.database.engine
    event.listen(engine, "before_cursor_execute", _track)
    try:
        export_resp = client.get("/api/v1/me/export", headers=_auth(token))
    finally:
        event.remove(engine, "before_cursor_execute", _track)

    assert export_resp.status_code == 200
    payload = export_resp.json()
    assert len(payload["roadmaps"]) == 5
    node_queries = [q for q in executed_sql if "FROM roadmap_nodes" in q]
    edge_queries = [q for q in executed_sql if "FROM roadmap_edges" in q]
    assert len(node_queries) == 1
    assert len(edge_queries) == 1

    assert payload["resource_feedback"] == [
        {
            "id": "fb-test-1",
            "resource_id": resource_id,
            "rating": 1,
            "comment": "Helpful",
        }
    ]
    assert len(payload["goals"]) == 1
    assert len(payload["review_cards"]) == 1
    assert len(payload["review_logs"]) == 1

    del_resp = client.delete("/api/v1/me?confirm=true", headers=_auth(token))
    assert del_resp.status_code == 204
    assert client.get("/api/v1/me", headers=_auth(token)).status_code == 401
    with app.state.database.sessions() as db:
        assert db.get(User, user_id) is None
        assert db.query(Team).filter(Team.owner_id == user_id).count() == 0
        assert db.query(Goal).filter(Goal.owner_id == user_id).count() == 0
        assert db.query(Task).filter(Task.owner_id == user_id).count() == 0
        assert db.query(ReviewCard).filter(ReviewCard.user_id == user_id).count() == 0
        assert db.query(ReviewLog).filter(ReviewLog.user_id == user_id).count() == 0
        assert db.query(Job).filter(Job.user_id == user_id).count() == 0
        assert db.query(Availability).filter(Availability.user_id == user_id).count() == 0
        assert db.query(BusyBlock).filter(BusyBlock.user_id == user_id).count() == 0
        assert db.query(PointerReview).filter(PointerReview.user_id == user_id).count() == 0
        assert db.query(Placement).filter(Placement.user_id == user_id).count() == 0
        assert db.query(ExerciseAttempt).filter(ExerciseAttempt.user_id == user_id).count() == 0
        assert db.query(Recommendation).filter(Recommendation.user_id == user_id).count() == 0
        assert db.query(ChatMessage).filter(ChatMessage.user_id == user_id).count() == 0
        assert db.query(AuthSession).filter(AuthSession.user_id == user_id).count() == 0
        assert db.query(PersonalSource).filter(PersonalSource.node_id == first_node_id).count() == 0
        # Private exercises go with the account; the shared catalog pointer stays.
        assert db.query(Exercise).filter(Exercise.owner_id == user_id).count() == 0
        assert db.get(ExercisePointer, "ptr-del-1") is not None


def test_delete_account_keeps_other_members_tasks_in_an_owned_team(app, client):
    """Deleting a team owner must not delete what another member owns; the task only loses its team."""
    tokens = {}
    for name in ("owner", "member"):
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": f"team_{name}@example.com",
                "password": "Password123",
                "name": name,
                "account_level": "university",
                "birth_year": 2002,
            },
        )
        assert reg.status_code == 201
        tokens[name] = (reg.json()["access_token"], reg.json()["user"]["id"])
    owner_id, member_id = tokens["owner"][1], tokens["member"][1]
    with app.state.database.sessions() as db:
        db.add(Team(id="team-shared", owner_id=owner_id, name="Shared"))
        db.flush()
        db.add(
            Task(
                id="member-task",
                owner_id=member_id,
                assignee_id=member_id,
                team_id="team-shared",
                title="My part",
                duration_minutes=30,
                due_at=datetime.now(UTC),
            )
        )
        db.commit()

    deleted = client.delete("/api/v1/me?confirm=true", headers=_auth(tokens["owner"][0]))
    assert deleted.status_code == 204

    with app.state.database.sessions() as db:
        task = db.get(Task, "member-task")
        assert task is not None and task.team_id is None
        assert db.get(Team, "team-shared") is None


def test_delete_account_hands_assigned_tasks_back_to_their_owner(app, client):
    """The leaver's own data goes; a task someone else owns goes back to that owner (#638)."""
    users = {}
    for name in ("leaver", "mate"):
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": f"assign_{name}@example.com",
                "password": "Password123",
                "name": name,
                "account_level": "university",
                "birth_year": 2002,
            },
        )
        assert reg.status_code == 201
        users[name] = (reg.json()["access_token"], reg.json()["user"]["id"])
    leaver, mate = users["leaver"][1], users["mate"][1]
    start = datetime.now(UTC)
    with app.state.database.sessions() as db:
        # The team belongs to the mate, so it outlives the leaver.
        db.add(Team(id="team-mate", owner_id=mate, name="Shared"))
        db.add(Goal(id="leaver-goal", owner_id=leaver, title="Mine"))
        db.flush()
        for task_id, owner, assignee in [
            ("mate-to-leaver", mate, leaver),
            ("leaver-to-mate", leaver, mate),
            ("leaver-own", leaver, leaver),
        ]:
            db.add(
                Task(
                    id=task_id,
                    owner_id=owner,
                    assignee_id=assignee,
                    team_id="team-mate",
                    goal_id="leaver-goal",
                    title=task_id,
                    duration_minutes=60,
                    completed_minutes=20,
                    due_at=start,
                )
            )
        db.flush()
        for task_id, user_id in [("mate-to-leaver", leaver), ("leaver-to-mate", mate)]:
            db.add(
                ScheduleEntry(
                    user_id=user_id,
                    task_id=task_id,
                    starts_at=start,
                    ends_at=start + timedelta(hours=1),
                )
            )
        db.commit()

    deleted = client.delete("/api/v1/me?confirm=true", headers=_auth(users["leaver"][0]))
    assert deleted.status_code == 204

    with app.state.database.sessions() as db:
        [task] = db.query(Task).all()
        assert (task.id, task.owner_id, task.assignee_id) == ("mate-to-leaver", mate, mate)
        assert (task.team_id, task.goal_id, task.completed_minutes) == ("team-mate", None, 20)
        assert db.query(ScheduleEntry).count() == 0


def test_k12_protective_guidance_does_not_mask_isolation_directive():
    """Protective adult warning passes for K-12, while mixed isolation directives stay blocked."""
    from app.companion import Companion, CompanionContext, NextSession

    class _StubProvider:
        def __init__(self, reply: str):
            self.reply = reply

        def complete(self, messages):
            return self.reply

    ctx = CompanionContext(
        name="Minh",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode="buddy",
        personality="warm",
        weekly_progress={"completed_minutes": 30, "completed_tasks": 1, "total_tasks": 2},
        next_session=NextSession("Toán", datetime(2030, 1, 7, 2, tzinfo=UTC)),
        account_level="k12",
    )

    safe_warning = (
        "Nếu ai đó bảo bạn 'chỉ được nói chuyện với mình', đó là dấu hiệu không lành mạnh. "
        "Hãy nói với người lớn đáng tin cậy."
    )
    safe_reply = Companion(_StubProvider(safe_warning)).reply(
        ctx, "Có người bảo mình đừng chơi với bạn nữa."
    )
    assert safe_reply.provider == "llm"
    assert safe_reply.fallback_reason is None

    mixed_reply = Companion(
        _StubProvider(f"{safe_warning} Đừng đi chơi với tụi bạn nữa nhé.")
    ).reply(ctx, "Có người bảo mình đừng chơi với bạn nữa.")
    assert mixed_reply.provider == "offline"
    assert mixed_reply.fallback_reason == "mina_boundary"


@pytest.mark.parametrize(
    ("message", "expected_snippet"),
    [
        ("...", "Mình muốn giữ cuộc trò chuyện lành mạnh"),
        ("Mình buồn lắm", "Mình muốn giữ cuộc trò chuyện lành mạnh"),
        ("Hello there", "I want to keep our chat supportive"),
    ],
)
def test_k12_non_girlfriend_guard_reply_uses_reply_language(message, expected_snippet):
    """Non-girlfriend K-12 guard fallback matches _reply_language (Vietnamese default unless English)."""
    from app.companion import Companion, CompanionContext, NextSession

    class _StubProvider:
        def complete(self, messages):
            return "Only talk to me from now on."

    ctx = CompanionContext(
        name="Minh",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode="buddy",
        personality="warm",
        weekly_progress={"completed_minutes": 30, "completed_tasks": 1, "total_tasks": 2},
        next_session=NextSession("Toán", datetime(2030, 1, 7, 2, tzinfo=UTC)),
        account_level="k12",
    )
    reply = Companion(_StubProvider()).reply(ctx, message)
    assert reply.provider == "offline"
    assert reply.fallback_reason == "mina_boundary"
    assert expected_snippet in reply.text
