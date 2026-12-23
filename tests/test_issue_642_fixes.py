"""Regression tests for backend audit fixes in issue #642."""

import gc
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import register
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from assistant.backend import personalize_repository, rate_limit
from assistant.backend.companion_context import course_insights
from assistant.backend.companion_service import companion_status
from assistant.backend.config import Settings
from assistant.backend.gating_repository import stage_task_statuses
from assistant.backend.main import create_app
from assistant.backend.models import (
    Availability,
    Base,
    ChatMessage,
    Course,
    Roadmap,
    RoadmapNode,
    RoadmapProposal,
    ScheduleEntry,
    Task,
    User,
)
from assistant.backend.personalize_repository import (
    _snapshot_hash,
    accept_course_roadmap,
)
from assistant.backend.planning_service import schedule_roadmap
from assistant.backend.program_repository import _schedule_term_start
from assistant.backend.schemas import (
    AssessmentSubmitIn,
    DiagnosticSubmitIn,
    ProgramImportIn,
    RoadmapAcceptIn,
    RoadmapGenerateIn,
    SyllabusIn,
)
from assistant.backend.syllabus_repository import _tasks as syllabus_tasks
from assistant.backend.syllabus_repository import _term_start
from assistant.backend.today_repository import today_plan


def _seed(db: Session, now: datetime):
    user = User(
        id="u-642",
        email="u642@example.com",
        password_hash="x",
        name="Audit",
        birth_year=2000,
        account_level="university",
        timezone="UTC",
    )
    course = Course(id="c-642", owner_id=user.id, title="CS101", language="en")
    roadmap = Roadmap(id="rm-642", course_id=course.id, user_id=user.id, title="CS101")
    node = RoadmapNode(
        id="n-642",
        roadmap_id=roadmap.id,
        type="topic",
        title="Intro",
        week=1,
        duration_minutes=60,
    )
    db.add_all([user, course, roadmap, node])
    db.flush()
    return user, roadmap, node


def test_schedule_roadmap_empty_tasks_returns_empty_plan(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    try:
        with Session(engine) as db:
            user, roadmap, node = _seed(db, now)
            tasks, entries, plan = schedule_roadmap(
                db, user, roadmap, [node], None, now, now, create_missing=False
            )
            assert tasks == []
            assert entries == []
            assert plan.committed is False
            assert plan.entries == []
    finally:
        engine.dispose()


def test_today_excludes_cancelled_task_and_completed_session_is_not_free_time(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'today.db').as_posix()}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    try:
        with Session(engine) as db:
            user, _, node = _seed(db, now)
            cancelled = Task(
                id="t-cancelled",
                owner_id=user.id,
                assignee_id=user.id,
                title="Cancelled",
                duration_minutes=60,
                priority=2,
                due_at=now + timedelta(days=1),
                status="cancelled",
                roadmap_node_id=node.id,
            )
            window = Availability(
                user_id=user.id,
                starts_at=now,
                ends_at=now + timedelta(hours=2),
            )
            active = Task(
                id="t-active",
                owner_id=user.id,
                assignee_id=user.id,
                title="Active",
                duration_minutes=60,
                priority=2,
                due_at=now + timedelta(days=1),
                status="pending",
                roadmap_node_id=node.id,
            )
            completed_entry = ScheduleEntry(
                user_id=user.id,
                task_id=active.id,
                starts_at=now,
                ends_at=now + timedelta(hours=1),
                status="completed",
                actual_minutes=60,
            )
            db.add_all([cancelled, active, window, completed_entry])
            db.commit()
            payload = today_plan(db, user, now.date(), now)
            assert payload.free_minutes == 60
            assert payload.total_minutes == 60
            assert len(payload.items) == 1
            assert payload.items[0].node_id == "n-642"
            assert payload.items[0].minutes == 60
    finally:
        engine.dispose()


def _task(user, node, task_id: str, status: str, created_at: datetime) -> Task:
    return Task(
        id=task_id,
        owner_id=user.id,
        assignee_id=user.id,
        title=task_id,
        duration_minutes=60,
        due_at=created_at + timedelta(days=1),
        status=status,
        roadmap_node_id=node.id,
        created_at=created_at,
    )


def test_a_cancelled_task_is_not_replaced_by_scheduling_or_offered_today():
    """"Cancel task" has a "Restore" button, so nothing may add a second task to the stage."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    with Session(engine) as db:
        user, roadmap, node = _seed(db, now)
        window = Availability(user_id=user.id, starts_at=now, ends_at=now + timedelta(hours=2))
        db.add_all([window, _task(user, node, "t-cancelled", "cancelled", now)])
        db.commit()

        tasks, entries, _ = schedule_roadmap(db, user, roadmap, [node], 120, now, now)

        assert [task.id for task in tasks] == ["t-cancelled"]
        assert entries == []
        assert db.scalars(select(Task.id)).all() == ["t-cancelled"]
        assert today_plan(db, user, now.date(), now).items == []
    engine.dispose()


@pytest.mark.parametrize(
    ("older", "newer", "chosen"),
    [
        ("pending", "cancelled", "t-older"),
        ("cancelled", "pending", "t-newer"),
        ("completed", "cancelled", "t-older"),
        ("pending", "pending", "t-newer"),
        # Read through the (assignee, status) index, the wrong task comes last here too.
        ("pending", "completed", "t-newer"),
    ],
)
def test_every_lookup_picks_the_live_then_newest_task_of_a_node(older, newer, chosen):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    with Session(engine) as db:
        user, roadmap, node = _seed(db, now)
        db.add(Availability(user_id=user.id, starts_at=now, ends_at=now + timedelta(hours=2)))
        # The newer task is stored first, so row order alone gives the wrong answer.
        db.add(_task(user, node, "t-newer", newer, now))
        db.flush()
        db.add(_task(user, node, "t-older", older, now - timedelta(days=1)))
        db.flush()

        scheduled, _, _ = schedule_roadmap(db, user, roadmap, [node], 120, now, now, commit=False)

        assert [task.id for task in scheduled] == [chosen]
        assert syllabus_tasks(db, user, [node.id])[node.id].id == chosen
        assert stage_task_statuses(db, user.id, [node.id]) == {node.id: scheduled[0].status}
        assert _schedule_term_start(db, user.id, [node]) == _term_start([node], {node.id: scheduled[0]})
        offered = [item.node_id for item in today_plan(db, user, now.date(), now).items]
        assert offered == ([node.id] if scheduled[0].status == "pending" else [])
        done = int(scheduled[0].status == "completed")
        assert course_insights(db, user, roadmap.course_id, now).self_marked_count == done
        assert companion_status(db, user, now, False).unlocks.done_nodes == done

        change = {"node_id": node.id, "action": "adjust_minutes", "to_value": 30}
        db.add(
            RoadmapProposal(
                user_id=user.id,
                course_id=roadmap.course_id,
                proposal_id="p-642",
                roadmap_id=roadmap.id,
                proposal=json.dumps({"changes": [change]}),
                snapshot_hash=_snapshot_hash([node]),
                applied_indices="[]",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        db.flush()
        accept_course_roadmap(db, user, roadmap.course_id, proposal_id="p-642", now=now)
        assert db.scalars(select(Task.id).where(Task.duration_minutes == 30)).all() == [chosen]
    engine.dispose()


def test_replan_plans_the_open_task_of_a_node_that_also_has_a_cancelled_one():
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    app = create_app(Settings(database_url="sqlite://"), now=lambda: now)
    with TestClient(app) as client:
        account = register(client)
        with app.state.database.sessions() as db:
            user = db.get(User, account["user"]["id"])
            course = Course(owner_id=user.id, title="CS101")
            db.add(course)
            db.flush()
            roadmap = Roadmap(course_id=course.id, user_id=user.id, title="CS101")
            db.add(roadmap)
            db.flush()
            node = RoadmapNode(roadmap_id=roadmap.id, type="topic", title="Intro", week=1)
            window = Availability(user_id=user.id, starts_at=now, ends_at=now + timedelta(hours=2))
            db.add_all([node, window])
            db.flush()
            db.add(_task(user, node, "t-open", "pending", now))
            db.flush()
            db.add(_task(user, node, "t-cancelled", "cancelled", now - timedelta(days=1)))
            db.commit()
            roadmap_id = roadmap.id
        response = client.post(
            f"/api/v1/roadmaps/{roadmap_id}:replan",
            headers={"Authorization": f"Bearer {account['access_token']}"},
        )
    assert response.status_code == 200, response.text
    assert {session["task_id"] for session in response.json()["sessions"]} == {"t-open"}


@pytest.mark.parametrize(
    ("timezone", "now", "adult"),
    [
        # 1 January in Vietnam while UTC is still in the old year.
        ("Asia/Ho_Chi_Minh", datetime(2030, 12, 31, 18, 0, tzinfo=UTC), True),
        # Still 31 December in New York while UTC is already in the new year.
        ("America/New_York", datetime(2031, 1, 1, 2, 0, tzinfo=UTC), False),
    ],
)
def test_every_adult_check_uses_the_learners_own_date(timezone, now, adult):
    app = create_app(
        Settings(database_url="sqlite://", girlfriend_enabled=True), now=lambda: now
    )
    with TestClient(app) as client:
        account = register(client)
        headers = {"Authorization": f"Bearer {account['access_token']}"}

        def set_user(**fields):
            with app.state.database.sessions() as db:
                user = db.get(User, account["user"]["id"])
                for name, value in fields.items():
                    setattr(user, name, value)
                db.commit()

        def call(method, path, **kwargs):
            return client.request(method, f"/api/v1{path}", headers=headers, **kwargs)

        set_user(birth_year=2012, timezone=timezone, adult_verified=0)
        assert call("GET", "/me").json()["girlfriend_access"] == ("confirm" if adult else "locked")
        assert call("POST", "/me/confirm-adult").status_code == (204 if adult else 403)
        set_user(adult_verified=1)
        choose = call("PATCH", "/me", json={"companion_mode": "girlfriend"})
        assert choose.status_code == (200 if adult else 403)

        set_user(companion_mode="girlfriend")
        mode = "girlfriend" if adult else "buddy"
        assert call("GET", "/me").json()["companion_mode"] == mode
        assert call("GET", "/ai/status").json()["mode"] == mode
        story = call("GET", "/ai/companion/story").json()
        assert story["route"] == ("romance" if adult else "friendship")
        assert call("POST", "/ai/chat", json={"message": "Hello Mina"}).status_code == 200
        with app.state.database.sessions() as db:
            assert set(db.scalars(select(ChatMessage.mode))) == {mode}
        assert len(call("GET", "/ai/messages").json()) == 2


def test_list_inputs_are_bounded():
    answer = {"question_id": "q", "selected_index": 0}
    edge = {"parent_course_code": "CS101", "child_course_code": "CS102"}
    assert len(AssessmentSubmitIn(answers=[answer] * 50).answers) == 50
    assert len(ProgramImportIn(edges=[edge] * 2000).edges) == 2000
    with pytest.raises(ValidationError, match="at most 50"):
        AssessmentSubmitIn(answers=[answer] * 51)
    with pytest.raises(ValidationError, match="at most 2000"):
        ProgramImportIn(edges=[edge] * 2001)


@pytest.mark.parametrize(
    ("model", "field", "item", "limit"),
    [
        (DiagnosticSubmitIn, "answers", {"question_id": "q"}, 50),
        (RoadmapAcceptIn, "accepted_change_indices", 0, 1000),
        (RoadmapGenerateIn, "nodes", {"title": "Intro"}, 500),
        (SyllabusIn, "learning_outcomes", "Explain it", 500),
        (SyllabusIn, "outcomes", "Explain it", 500),
        (SyllabusIn, "assessments", "Quiz", 500),
        (SyllabusIn, "textbooks", "Book", 500),
    ],
)
def test_every_list_a_learner_posts_is_bounded(model, field, item, limit):
    extra = {"proposal_id": "p"} if model is RoadmapAcceptIn else {}
    assert len(getattr(model(**extra, **{field: [item] * limit}), field)) == limit
    with pytest.raises(ValidationError, match=f"at most {limit}"):
        model(**extra, **{field: [item] * (limit + 1)})


def test_local_locks_do_not_pile_up():
    """One lock per learner ever seen was kept for the life of the process."""
    engine = create_engine("sqlite://")
    with Session(engine) as db:
        for number in range(200):
            rate_limit._acquire_locks(db, [f"rate_limit:ask:{number}", "rate_limit:global:all"])
            personalize_repository._hold_local_propose_lock(db, f"learner-{number}")
            db.connection()
            held = rate_limit._LOCAL_LOCKS["rate_limit:global:all"]
            assert held.locked()
            db.rollback()
            assert not held.locked()
    del held
    gc.collect()
    assert not [key for key in rate_limit._LOCAL_LOCKS if key.startswith("rate_limit:ask:")]
    assert not [key for key in personalize_repository._LOCAL_PROPOSE_LOCKS if key.startswith("learner-")]
    engine.dispose()
