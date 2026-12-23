"""Portable SQLAlchemy schema. All timestamps are normalized to UTC.

Alembic (``alembic/versions``) and ``db/schema.sql`` own the DDL; these mappings
must match them, which ``tests/test_schema_sync.py`` enforces.
"""

import uuid
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
    func,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    declared_attr,
    mapped_column,
    with_loader_criteria,
)
from sqlalchemy.types import TypeDecorator


def utcnow():
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamps must include a UTC offset")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(DeclarativeBase):
    pass


class Entity:
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


def _uuid():
    return str(uuid4())


class User(Base):
    """The canonical ``users`` table from migration 0001, extended by 0002."""

    __tablename__ = "users"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text, default="student", server_default="student")
    account_level: Mapped[str] = mapped_column(
        Text, default="university", server_default="university"
    )
    birth_year: Mapped[int | None] = mapped_column(Integer)
    companion_mode: Mapped[str] = mapped_column(
        Text, default="buddy", server_default="buddy"
    )
    adult_verified: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    # ISO-8601 UTC text, matching the TEXT column of migration 0001.
    locked_until: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(
        Text, server_default=func.current_timestamp()
    )
    name: Mapped[str] = mapped_column(String(80), server_default="")
    timezone: Mapped[str] = mapped_column(
        String(64), default="Asia/Ho_Chi_Minh", server_default="Asia/Ho_Chi_Minh"
    )
    personality: Mapped[str] = mapped_column(
        String(16), default="warm", server_default="warm"
    )
    parental_consent: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    parental_consent_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    guide_enabled: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    weekly_reminder: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    program_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    program_source_file: Mapped[str | None] = mapped_column(Text, nullable=True)
    weekly_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_daily_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # "vi" or "en" for the app and Mina; NULL follows the account level.
    language: Mapped[str | None] = mapped_column(Text, nullable=True)


class Course(Base):
    __tablename__ = "courses"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    owner_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(
        Text, default="university", server_default="university"
    )
    language: Mapped[str] = mapped_column(Text, default="vi", server_default="vi")
    created_at: Mapped[str] = mapped_column(
        Text, server_default=func.current_timestamp()
    )
    code: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(
        Text, default="syllabus_import", server_default="syllabus_import"
    )
    gating_mode: Mapped[str] = mapped_column(
        Text, default="strict", server_default="strict"
    )
    hidden: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )


class Source(Base):
    """One row per document page (PDF, DOCX or text): the unit every citation points to."""

    __tablename__ = "sources"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    course_id: Mapped[str] = mapped_column(
        Text, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    file_name: Mapped[str] = mapped_column(Text)
    page: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    # A vision model's notes on what text extraction misses; never cited (issue #9).
    visual_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(
        Text, default="material", server_default="material"
    )  # syllabus | material
    material_kind: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )  # slides | textbook | past_exam | other
    created_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True, default=utcnow
    )
    __table_args__ = (
        CheckConstraint("page >= 1", name="ck_sources_page"),
        UniqueConstraint("course_id", "file_name", "page"),
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class UnknownLoginLockout(Base):
    """Cross-worker failed-login lockout tracker for unregistered emails (#488)."""

    __tablename__ = "unknown_login_lockouts"
    email_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    failed_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    locked_until: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        index=True,
    )


class Goal(Entity, Base):
    __tablename__ = "goals"
    owner_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Team(Entity, Base):
    __tablename__ = "teams"
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))


class Membership(Base):
    __tablename__ = "memberships"
    team_id: Mapped[str] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )


class Task(Entity, Base):
    __tablename__ = "tasks"
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    assignee_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    goal_id: Mapped[str | None] = mapped_column(
        ForeignKey("goals.id", ondelete="SET NULL")
    )
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    duration_minutes: Mapped[int] = mapped_column()
    completed_minutes: Mapped[int] = mapped_column(default=0)
    priority: Mapped[int] = mapped_column(default=2)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(16), default="pending")
    roadmap_node_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("roadmap_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # The deadline the planner last gave this task; PATCH never writes it, so a task
    # whose due_at still equals it keeps a planner-owned deadline (#388).
    planned_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    __table_args__ = (
        CheckConstraint("duration_minutes > 0"),
        CheckConstraint(
            "completed_minutes >= 0 AND completed_minutes <= duration_minutes"
        ),
        CheckConstraint("priority BETWEEN 1 AND 3"),
        Index("ix_tasks_assignee_status_due", "assignee_id", "status", "due_at"),
    )


# For ``{task.roadmap_node_id: task}`` lookups, where the last row wins: a live task beats
# a cancelled one, then the newest beats older ones (#642).
NODE_TASK_ORDER = (Task.status != "cancelled", Task.created_at, Task.id)


class Availability(Entity, Base):
    __tablename__ = "availability"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (CheckConstraint("ends_at > starts_at"),)


class BusyBlock(Entity, Base):
    __tablename__ = "busy_blocks"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime())
    title: Mapped[str] = mapped_column(String(200), default="Busy")
    __table_args__ = (CheckConstraint("ends_at > starts_at"),)


class ScheduleEntry(Entity, Base):
    __tablename__ = "schedule_entries"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True
    )
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(16), default="planned")
    actual_minutes: Mapped[int] = mapped_column(default=0)
    __table_args__ = (
        CheckConstraint("ends_at > starts_at"),
        Index("ix_schedule_user_status_start", "user_id", "status", "starts_at"),
    )


class Notification(Entity, Base):
    __tablename__ = "notifications"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("schedule_entries.id", ondelete="CASCADE"), unique=True
    )
    # The roadmap a nudge is about, so deleting the course removes it too (#490).
    roadmap_id: Mapped[str | None] = mapped_column(
        ForeignKey("roadmaps.id", ondelete="CASCADE"), index=True
    )
    message: Mapped[str] = mapped_column(String(500))
    read: Mapped[bool] = mapped_column(default=False)


class ChatMessage(Entity, Base):
    __tablename__ = "chat_messages"
    mode: Mapped[str] = mapped_column(String(16), server_default="legacy")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    safety_flag: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )


class Syllabus(Base):
    __tablename__ = "syllabi"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    course_id: Mapped[str] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    raw_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.current_timestamp()
    )
    input_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    guidance_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    @property
    def syllabus_id(self) -> str:
        return self.id


class LearningOutcome(Base):
    __tablename__ = "learning_outcomes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    syllabus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("syllabi.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    bloom_level: Mapped[str] = mapped_column(
        Text, default="understand", server_default="understand"
    )
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Assessment(Base):
    __tablename__ = "assessments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    syllabus_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("syllabi.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(Text)
    weight: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    due_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Roadmap(Base):
    __tablename__ = "roadmaps"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    course_id: Mapped[str] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.current_timestamp()
    )
    # Client key for POST roadmap:generate (#436): a retry replays this roadmap.
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    __table_args__ = (
        Index(
            "ux_roadmaps_user_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
        ),
    )

    @property
    def roadmap_id(self) -> str:
        return self.id


class RoadmapNode(Base):
    __tablename__ = "roadmap_nodes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    roadmap_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmaps.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    covers: Mapped[str | None] = mapped_column(Text, nullable=True)
    concept_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("concepts.id", ondelete="SET NULL")
    )
    # Already known, so the planner skips it (#166): "tested", "inferred" or "learner".
    known: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Dropped by a syllabus update (#230): hidden, but its reviews and notes stay.
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    origin: Mapped[str] = mapped_column(
        Text, default="syllabus", server_default="syllabus"
    )
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        Text, default="available", server_default="available"
    )
    best_test_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    material_opened_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True
    )

    @property
    def kind(self) -> str:
        return self.type


class RoadmapProposal(Base):
    __tablename__ = "roadmap_proposals"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    course_id: Mapped[str] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    proposal_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    roadmap_id: Mapped[str] = mapped_column(ForeignKey("roadmaps.id", ondelete="CASCADE"))
    proposal: Mapped[str] = mapped_column(Text)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    applied_indices: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class DiagnosticSessionRow(Base):
    """A started onboarding diagnostic, shared by every worker (#407): the generated
    questions with their answer keys, then the submitted answers and the result that
    makes a repeated submit idempotent."""

    __tablename__ = "diagnostic_sessions"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    diagnostic_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    track: Mapped[str] = mapped_column(Text)
    session: Mapped[str] = mapped_column(Text)
    answers: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class PreparedCourseEnrollment(Base):
    """A learner's choice to enroll in or leave a Library prepared course (#430).
    No row: not chosen yet, and the course counts as enrolled."""

    __tablename__ = "prepared_course_enrollments"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    prepared_course_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    enrolled: Mapped[bool] = mapped_column(Boolean)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())


def _log_id() -> str:
    # Not _uuid: no response shows these rows, so the demo export's fixed id sequence
    # (scripts/export_demo_course.py) skips them and the sample's ids stay the same.
    return str(uuid.uuid4())


class LLMUsage(Base):
    """LLM calls, tokens and cost of one feature invocation (#433); no prompt or user."""

    __tablename__ = "llm_usage"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_log_id)
    feature: Mapped[str] = mapped_column(String(40))
    calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        index=True,
    )


class RateLimitEvent(Base):
    """Admission timestamp for per-user rate limiting of heavy LLM endpoints (#550)."""

    __tablename__ = "rate_limit_events"
    __table_args__ = (
        Index(
            "ix_rate_limit_events_user_bucket_created",
            "user_id",
            "bucket",
            "created_at",
        ),
        # Shared LLM_DAILY_QUOTA counts and the 24 h prune (#553).
        Index("ix_rate_limit_events_bucket_created", "bucket", "created_at"),
        Index("ix_rate_limit_events_created", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_log_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    bucket: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
    )


@event.listens_for(Session, "do_orm_execute")
def _hide_archived_nodes(state):
    """Every ORM read skips archived nodes, so no query has to remember to; a
    syllabus update opts in with ``execution_options(include_archived=True)``."""
    if (
        state.is_select
        and not state.is_column_load
        and not state.is_relationship_load
        and not state.execution_options.get("include_archived", False)
    ):
        state.statement = state.statement.options(
            with_loader_criteria(
                RoadmapNode, RoadmapNode.archived_at.is_(None), include_aliases=True
            )
        )


class RoadmapUndo(Base):
    """The roadmap, graph and schedule before its latest syllabus update (#230)."""

    __tablename__ = "roadmap_undo"
    roadmap_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmaps.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    snapshot: Mapped[str] = mapped_column(Text)  # JSON, see syllabus_update_repository


class Resource(Base):
    __tablename__ = "resources"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text, default="web", server_default="web")
    kind: Mapped[str] = mapped_column(Text, default="article", server_default="article")
    lang: Mapped[str] = mapped_column(Text, default="vi", server_default="vi")
    # Link maintenance (spec 11.7): the daily check updates these three.
    last_checked_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    failed_checks: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    catalog_course_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("catalog_courses.id", ondelete="SET NULL")
    )
    # Verified catalog (migration 0008). One row per canonical_url; url is what the user opens.
    canonical_url: Mapped[str] = mapped_column(Text)
    domain: Mapped[str | None] = mapped_column(Text, nullable=True)
    format: Mapped[str | None] = mapped_column(Text, nullable=True)
    license: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_free: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    duration_min: Mapped[int | None] = mapped_column(
        Integer, CheckConstraint("duration_min >= 0"), nullable=True
    )
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_connector: Mapped[str | None] = mapped_column(Text, nullable=True)
    ingested_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(16),
        CheckConstraint(
            "verification_status IN ('pending', 'verified', 'rejected', 'stale')"
        ),
        default="pending",
        server_default="pending",
        index=True,
    )
    proficiency_level: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (
        Index("ux_resources_canonical_url", "canonical_url", unique=True),
        Index("ix_resources_domain", "domain"),
    )


class NodeResource(Base):
    __tablename__ = "node_resources"
    node_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("roadmap_nodes.id", ondelete="CASCADE"),
        primary_key=True,
    )
    resource_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("resources.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    relevance_score: Mapped[float] = mapped_column(
        Float, default=0.0, server_default="0"
    )
    status: Mapped[str] = mapped_column(  # shown | replaced | removed (spec 7.1)
        Text, default="shown", server_default="shown"
    )


class PersonalSource(Base):
    """A learner's pin, hide or note on one source of their own node (UC-15)."""

    __tablename__ = "personal_sources"
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )
    source_key: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)  # pinned | hidden | none (note only)
    note: Mapped[str] = mapped_column(Text, default="", server_default="")


class ResourceFeedback(Base):
    __tablename__ = "resource_feedback"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    resource_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("resources.id", ondelete="CASCADE"), index=True
    )
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)


class ResourceSearch(Base):
    """One resource search of a node: what it found and spent (issue #69)."""

    __tablename__ = "resource_searches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    node_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="SET NULL"), index=True
    )
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    node_title: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)  # ready | insufficient
    cache_hit: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    queries: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    candidates: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    vetted: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    kept: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    llm_calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    llm_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    search_cost_usd: Mapped[float] = mapped_column(
        Float, default=0.0, server_default="0"
    )
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        index=True,
    )


class SearchRun(Base):
    """One provider call; ``search_id`` groups the calls of one resource search."""

    __tablename__ = "search_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    query: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text, default="web", server_default="web")
    status: Mapped[str] = mapped_column(
        Text, default="pending", server_default="pending"
    )
    results_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        index=True,
    )
    search_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "resource_searches.id", name="fk_search_runs_search_id", ondelete="CASCADE"
        ),
        index=True,
    )
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


class Job(Base):
    """A unit of background work (see jobs.py). ``payload`` and ``result`` are JSON."""

    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    status: Mapped[str] = mapped_column(
        String(16), default="queued", server_default="queued"
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    run_after: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    dedupe_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')"),
        Index("ix_jobs_status_run_after", "status", "run_after"),
        Index("ux_jobs_dedupe_key", "dedupe_key", unique=True),
    )


class SearchCacheEntry(Base):
    """Search results shared by every user studying the same node (spec 11.8)."""

    __tablename__ = "search_cache"
    signature: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)


# --- verified catalog (migration 0008, ADR 004) ---------------------------------


class Institution(Base):
    """A university or official K-12 source; ``tier`` is its ``DomainTier`` (#96)."""

    __tablename__ = "institutions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    ror_id: Mapped[str] = mapped_column(Text, unique=True)  # or vn-k12:<slug>
    name: Mapped[str] = mapped_column(Text)
    name_vi: Mapped[str | None] = mapped_column(Text, nullable=True)
    country: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    tier: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    rank_signal: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    __table_args__ = (CheckConstraint("tier BETWEEN 1 AND 3"),)


class CatalogCourse(Base):
    """A course or book of a provider; upserts key on ``(provider, external_id)``."""

    __tablename__ = "catalog_courses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("institutions.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[str] = mapped_column(Text)
    external_id: Mapped[str] = mapped_column(Text)
    code: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text)  # k12 | undergrad | grad
    grade: Mapped[int | None] = mapped_column(Integer, nullable=True)
    language: Mapped[str] = mapped_column(Text)
    license: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __table_args__ = (
        UniqueConstraint("provider", "external_id"),
        CheckConstraint("level IN ('k12', 'undergrad', 'grad')"),
        CheckConstraint("grade BETWEEN 1 AND 12"),
    )


class CatalogUnit(Base):
    """A lecture, chapter or problem set; one resource may serve many courses."""

    __tablename__ = "catalog_units"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    course_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("catalog_courses.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("resources.id", ondelete="SET NULL"), index=True
    )
    __table_args__ = (
        UniqueConstraint("course_id", "position"),
        CheckConstraint("position >= 1"),
    )


class Subject(Base):
    """A node of the subject taxonomy: field -> subject -> topic (#99)."""

    __tablename__ = "subjects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    parent_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("subjects.id"))
    slug: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    name_vi: Mapped[str | None] = mapped_column(Text, nullable=True)


class _Tag:
    """How a subject label was assigned: ``method`` is rule | embedding | llm | manual."""

    subject_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("subjects.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    confidence: Mapped[float] = mapped_column(Float, default=1.0, server_default="1")
    method: Mapped[str] = mapped_column(Text)

    @declared_attr.directive
    def __table_args__(cls):  # a constraint belongs to one table, so one per subclass
        return (CheckConstraint("confidence >= 0 AND confidence <= 1"),)


class ResourceSubject(_Tag, Base):
    __tablename__ = "resource_subjects"
    resource_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )


class NodeSubject(_Tag, Base):
    """Deleted with its roadmap; the shared resources and subjects stay."""

    __tablename__ = "node_subjects"
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )


class ResourceVerification(Base):
    """Append-only: one row per check on a resource (#101). Insert, never update."""

    __tablename__ = "resource_verifications"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    resource_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("resources.id", ondelete="CASCADE")
    )
    # fetch | domain | license | metadata, or admin (a reviewer's rejection)
    check_name: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(
        Text
    )  # pass | fail | review | error (no answer)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    checked_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.current_timestamp()
    )
    checked_by: Mapped[str] = mapped_column(Text)  # job name or admin user id
    __table_args__ = (
        Index(
            "ix_resource_verifications_resource_id_checked_at",
            "resource_id",
            "checked_at",
        ),
    )


class ReviewCard(Base):
    __tablename__ = "review_cards"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("roadmap_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    due_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    stability: Mapped[float] = mapped_column(Float, default=0.0, server_default="0.0")
    difficulty: Mapped[float] = mapped_column(Float, default=0.0, server_default="0.0")
    state: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    step: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_review: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    __table_args__ = (Index("ix_review_cards_user_due", "user_id", "due_at"),)


class ReviewLog(Base):
    __tablename__ = "review_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"))
    node_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("roadmap_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rating: Mapped[int] = mapped_column(Integer)
    reviewed_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.current_timestamp()
    )
    elapsed_days: Mapped[float] = mapped_column(
        Float, default=0.0, server_default="0.0"
    )
    scheduled_days: Mapped[float] = mapped_column(
        Float, default=0.0, server_default="0.0"
    )
    stability: Mapped[float] = mapped_column(Float)
    difficulty: Mapped[float] = mapped_column(Float)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_review_logs_user_item", "user_id", "item_id"),
        Index(
            "ux_review_logs_user_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
        ),
    )


class Recommendation(Base):
    """Recommendations for a roadmap node presented to a learner (issue #156)."""

    __tablename__ = "recommendations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), nullable=False
    )
    resource_ref: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    rank: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    score: Mapped[float] = mapped_column(
        Float, default=0.0, server_default="0.0", nullable=False
    )
    reason: Mapped[str] = mapped_column(
        Text, default="", server_default="", nullable=False
    )
    target_proficiency: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        nullable=False,
    )
    dismissed_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), default=None, nullable=True
    )
    __table_args__ = (
        CheckConstraint(
            "kind IN ('user_material', 'catalog', 'external')",
            name="ck_recommendations_kind",
        ),
        Index("ix_recommendations_user_id", "user_id"),
        Index("ix_recommendations_node_id", "node_id"),
        Index("ix_recommendations_user_node", "user_id", "node_id"),
    )


class RecommendationEvent(Base):
    """Feedback events on recommendations (shown, opened, helpful, not_helpful, pinned)."""

    __tablename__ = "recommendation_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    recommendation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("recommendations.id", ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        nullable=False,
    )
    __table_args__ = (
        CheckConstraint(
            "event IN ('shown', 'opened', 'helpful', 'not_helpful', 'pinned')"
        ),
        Index("ix_recommendation_events_recommendation_id", "recommendation_id"),
    )


class ExternalResult(Base):
    """External provider cache entries with 7-day validity (issue #156)."""

    __tablename__ = "external_results"
    query_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        nullable=False,
    )
    __table_args__ = (
        Index("ix_external_results_fetched_at", "fetched_at"),
    )


class CourseInfo(Base):
    """Block 1 of a 5-block syllabus: structured course metadata (#321)."""

    __tablename__ = "course_info"
    course_id: Mapped[str] = mapped_column(
        Text, ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    syllabus_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("syllabi.id", ondelete="SET NULL"), nullable=True
    )
    code: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text, default="", server_default="")
    credits: Mapped[float | None] = mapped_column(Float, nullable=True)
    language: Mapped[str] = mapped_column(Text, default="vi", server_default="vi")
    term_start: Mapped[str | None] = mapped_column(Text, nullable=True)
    term_end: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    semester: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CourseTextbook(Base):
    """Block 5 of a 5-block syllabus: required and reference textbooks (#321)."""

    __tablename__ = "course_textbooks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    course_id: Mapped[str] = mapped_column(
        Text, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    syllabus_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("syllabi.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(Text)
    authors: Mapped[str] = mapped_column(Text, default="", server_default="")
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CoursePrereq(Base):
    """Directed course-to-course prerequisite edge for the program map (#321)."""

    __tablename__ = "course_prereqs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    parent_course_id: Mapped[str] = mapped_column(
        Text, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    child_course_id: Mapped[str] = mapped_column(
        Text, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    origin: Mapped[str] = mapped_column(Text, default="user", server_default="user")
    confidence: Mapped[float] = mapped_column(Float, default=1.0, server_default="1.0")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.current_timestamp()
    )
    __table_args__ = (
        UniqueConstraint("parent_course_id", "child_course_id", name="uq_course_prereqs_pair"),
        CheckConstraint(
            "parent_course_id <> child_course_id", name="ck_course_prereqs_no_self_loop"
        ),
        CheckConstraint(
            "origin IN ('curriculum_seed', 'llm_inferred', 'user', 'llm', 'curriculum')",
            name="ck_course_prereqs_origin",
        ),
    )


class FormativeAssessment(Base):
    """Dedicated ADR-004 Option B formative question lane per stage (#332)."""

    __tablename__ = "formative_assessments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    question_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    kind: Mapped[str] = mapped_column(
        Text, default="multiple_choice", server_default="multiple_choice"
    )
    level: Mapped[str] = mapped_column(
        Text, default="recall", server_default="recall"
    )
    prompt: Mapped[str] = mapped_column(Text)
    choices_json: Mapped[str] = mapped_column(Text)
    choice_explanations_json: Mapped[str] = mapped_column(
        Text, default="[]", server_default="[]"
    )
    correct_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expected_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(
        Text, default="ai_formative", server_default="ai_formative"
    )
    source_ref: Mapped[str] = mapped_column(Text, default="", server_default="")
    source_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text, default="", server_default="")
    provider: Mapped[str] = mapped_column(
        Text, default="offline", server_default="offline"
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.current_timestamp()
    )
    __table_args__ = (
        CheckConstraint(
            "kind IN ('multiple_choice', 'true_false', 'fill_blank', 'short_answer')",
            name="ck_formative_kind",
        ),
        CheckConstraint(
            "level IN ('recall', 'apply', 'analyze')",
            name="ck_formative_level",
        ),
        CheckConstraint(
            "(kind IN ('multiple_choice', 'true_false') AND correct_index IS NOT NULL AND correct_index >= 0) "
            "OR (kind IN ('fill_blank', 'short_answer') AND correct_index IS NULL "
            "AND expected_answer IS NOT NULL AND expected_answer <> '')",
            name="ck_formative_answer_key",
        ),
        CheckConstraint(
            "origin IN ('catalog', 'user_material', 'ai_formative')",
            name="ck_formative_origin",
        ),
        CheckConstraint(
            "(origin = 'catalog' AND source_page IS NULL) OR (source_page IS NOT NULL AND source_page >= 1)",
            name="ck_formative_source_page",
        ),
        CheckConstraint("quote <> '' AND source_ref <> ''", name="ck_formative_citation"),
        Index(
            "ux_formative_assessments_node_user_question",
            "node_id",
            "user_id",
            "question_index",
            unique=True,
        ),
    )


class NodeStatusEvent(Base):
    """Transition log for stage progress, gating unlocks, and quizzes (#323).

    Rows with ``reason="practice_generated"`` are transient anti-cheat records
    (pruned to recent batches, not stage progress transitions).
    """

    __tablename__ = "node_status_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text)
    score_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.current_timestamp()
    )


class MinaStoryChoice(Base):
    """Persisted visual-novel choices for Mina's story, isolated per user and route."""

    __tablename__ = "mina_story_choices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    route: Mapped[str] = mapped_column(String(16), nullable=False)
    chapter_id: Mapped[str] = mapped_column(String(40), nullable=False)
    beat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    choice_id: Mapped[str] = mapped_column(String(64), nullable=False)
    points: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        nullable=False,
    )
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "route",
            "beat_id",
            name="uq_mina_story_choices_user_route_beat",
        ),
    )


class MinaAchievement(Base):
    """Earned companion achievements; once unlocked, a badge stays unlocked."""

    __tablename__ = "mina_achievements"
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    achievement_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    unlocked_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=func.current_timestamp(),
        nullable=False,
    )


# Register graph/exercise extensions on the canonical schema metadata.
from . import catalog_models  # noqa: F401
