"""Validated request/response contracts, shared by Swagger and generated OpenAPI."""

import unicodedata
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

from app.companion.actions import MAX_AVAILABILITY_WINDOWS


def to_utc(value: datetime):
    return value.astimezone(UTC)


Timestamp = Annotated[AwareDatetime, AfterValidator(to_utc)]
MAX_TITLE_CHARS = 200
MAX_PROGRAM_COURSES = 500  # far above a real curriculum: the full one in our tests has 71
MAX_COURSE_ROWS = 500  # topics, outcomes, assessments or textbooks posted for one course
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE_CHARS)
]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=254,
        pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$",
    ),
]
Personality = Literal["warm", "direct", "playful"]
CompanionMode = Literal["off", "buddy", "mentor", "girlfriend"]
AccountLevel = Literal["university", "k12"]
# The language of the app and of Mina; unset follows the account level (vi for k12, en otherwise).
Language = Literal["en", "vi"]
SourceKind = Literal["syllabus", "material"]
MaterialKind = Literal["slides", "textbook", "past_exam", "other"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Matches users.timezone VARCHAR(64); stripped so "Asia/Ho_Chi_Minh " is not
# accepted on one OS and refused on another (#553).
Timezone = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]


def no_nul_character(value: str | None) -> str | None:
    """PostgreSQL text cannot hold U+0000, so refuse it as a 422 instead of a 500 (#553)."""
    if value is not None and "\x00" in value:
        raise ValueError("Text cannot contain a null character")
    return value


class ProfilePatch(Input):
    name: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
        ]
        | None
    ) = None
    timezone: Timezone | None = None
    personality: Personality | None = None
    companion_mode: CompanionMode | None = None
    language: Language | None = None

    @field_validator("name")
    @classmethod
    def name_has_no_nul(cls, value):
        return no_nul_character(value)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError(
                    "Use an IANA timezone, e.g. Asia/Ho_Chi_Minh"
                ) from None
        return value

    @model_validator(mode="after")
    def no_explicit_nulls(self):
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Profile fields cannot be null")
        return self


class Register(Input):
    email: Email
    password: str = Field(min_length=8, max_length=128)
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    # Collected now for the 18+ companion gate (week 3) and K-12 accounts (week 4).
    birth_year: int
    account_level: AccountLevel = "university"
    timezone: Timezone = "Asia/Ho_Chi_Minh"
    parental_consent: bool = False

    @field_validator("name")
    @classmethod
    def name_has_no_nul(cls, value):
        return no_nul_character(value)

    @field_validator("password")
    @classmethod
    def strong_password(cls, value):
        if not (any(c.isalpha() for c in value) and any(c.isdigit() for c in value)):
            raise ValueError("Password needs at least one letter and one digit")
        return value

    @field_validator("birth_year")
    @classmethod
    def plausible_birth_year(cls, value):
        if not 1900 <= value <= date.today().year:
            raise ValueError("birth_year must be between 1900 and the current year")
        return value

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        return ProfilePatch.valid_timezone(value)


class Login(Input):
    email: Email
    password: str = Field(min_length=1, max_length=128)


class UserOut(Output):
    id: str
    email: str
    name: str
    timezone: str
    personality: Personality
    role: str
    account_level: AccountLevel
    birth_year: int | None
    companion_mode: CompanionMode
    parental_consent: bool = False
    parental_consent_at: str | None = None
    language: Language | None = None


class CompanionProfile(UserOut):
    girlfriend_access: Literal["hidden", "locked", "confirm", "available"]


class TokenOut(Output):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: UserOut


class GoalCreate(Input):
    title: Title
    description: str = Field(default="", max_length=4000)
    due_at: Timestamp | None = None


class GoalPatch(Input):
    title: Title | None = None
    description: str | None = Field(default=None, max_length=4000)
    due_at: Timestamp | None = None

    @model_validator(mode="after")
    def no_null_text(self):
        if any(
            getattr(self, key) is None for key in self.model_fields_set - {"due_at"}
        ):
            raise ValueError("Title and description cannot be null")
        return self


class GoalOut(Output):
    id: str
    title: str
    description: str
    due_at: datetime | None


class TaskCreate(Input):
    title: Title
    description: str = Field(default="", max_length=4000)
    duration_minutes: int = Field(ge=1, le=10080)
    priority: int = Field(default=2, ge=1, le=3, description="1 is highest priority")
    due_at: Timestamp
    goal_id: str | None = None
    team_id: str | None = None
    assignee_id: str | None = None


class TaskPatch(Input):
    title: Title | None = None
    description: str | None = Field(default=None, max_length=4000)
    duration_minutes: int | None = Field(default=None, ge=1, le=10080)
    priority: int | None = Field(default=None, ge=1, le=3)
    due_at: Timestamp | None = None
    goal_id: str | None = None
    status: Literal["pending", "cancelled"] | None = None

    @model_validator(mode="after")
    def no_null_required_fields(self):
        if any(
            getattr(self, key) is None for key in self.model_fields_set - {"goal_id"}
        ):
            raise ValueError("Only goal_id can be null")
        return self


class TaskOut(Output):
    id: str
    owner_id: str
    assignee_id: str
    goal_id: str | None
    team_id: str | None
    title: str
    description: str
    duration_minutes: int
    completed_minutes: int
    priority: int
    due_at: datetime
    status: str
    roadmap_node_id: str | None = None


class TimeRange(Input):
    starts_at: Timestamp
    ends_at: Timestamp

    @model_validator(mode="after")
    def ordered(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        if (self.ends_at - self.starts_at).days > 90:
            raise ValueError("A time range cannot exceed 90 days")
        if any(
            value.second or value.microsecond
            for value in (self.starts_at, self.ends_at)
        ):
            raise ValueError("Use whole-minute timestamps")
        return self


class AvailabilityPut(Input):
    windows: list[TimeRange] = Field(max_length=MAX_AVAILABILITY_WINDOWS)
    # Extending free time: keep the planned sessions that still fit the new windows (#581).
    keep_sessions: bool = False


class WindowOut(Output):
    id: str
    starts_at: datetime
    ends_at: datetime


class BusyCreate(TimeRange):
    title: Title = "Busy"


class BusyOut(WindowOut):
    title: str


class PlanRequest(TimeRange):
    max_session_minutes: int = Field(default=60, ge=5, le=240)
    min_session_minutes: int = Field(default=15, ge=1, le=120)
    daily_limit_minutes: int = Field(default=240, ge=1, le=1440)
    weekly_limit_minutes: int = Field(default=10080, ge=25, le=10080)
    commit: bool = False

    @model_validator(mode="after")
    def session_bounds(self):
        if self.min_session_minutes > self.max_session_minutes:
            raise ValueError("min_session_minutes cannot exceed max_session_minutes")
        return self


class EntryOut(Output):
    id: str
    task_id: str
    starts_at: datetime
    ends_at: datetime
    status: str
    actual_minutes: int


class ProposedEntry(Output):
    task_id: str
    starts_at: datetime
    ends_at: datetime


class Unscheduled(Output):
    task_id: str
    minutes: int
    reason: str


class PlanOut(Output):
    committed: bool
    expired_sessions: int = 0
    entries: list[ProposedEntry]
    unscheduled: list[Unscheduled]
    # Local Mondays of weeks that ran out of hours before a deadline (spec 10.4).
    overloaded_weeks: list[date] = Field(default_factory=list)
    empty_reason: str | None = None


class CheckIn(Input):
    status: Literal["completed", "missed"]
    actual_minutes: int | None = Field(default=None, ge=0, le=240)


class TeamCreate(Input):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]


class TeamOut(Output):
    id: str
    name: str
    owner_id: str


class InviteCreate(Input):
    email: Email


class ShareTask(Input):
    team_id: str
    assignee_id: str | None = None


class MemberOut(Output):
    id: str
    name: str


class InvitationOut(Output):
    id: str
    team_id: str
    team_name: str
    email: str
    accepted: bool


class InvitationCreated(InvitationOut):
    code: str = Field(
        description="Shown once. The owner sends it to the invitee, who must enter "
        "it to join; re-inviting the same email issues a new code."
    )


class InvitationAccept(Input):
    code: str = Field(min_length=1, max_length=100)


class CoordinateRequest(TimeRange):
    duration_minutes: int = Field(default=60, ge=1, le=240)


class CommonSlot(Output):
    starts_at: datetime
    ends_at: datetime


class NotificationOut(Output):
    id: str
    entry_id: str | None
    message: str
    read: bool
    created_at: datetime


class ChatRequest(Input):
    require_live: bool = False
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    mood: Literal["neutral", "happy", "stressed", "tired"] = "neutral"
    course_id: str | None = None
    context_snapshot: dict[str, Any] | None = None


class ActionDiffOut(Output):
    label: str
    before: str
    after: str


class UpdatePreferencesActionPayload(Output):
    guide_enabled: bool | None = None
    weekly_reminder: bool | None = None
    weekly_hours: int | None = Field(default=None, ge=2, le=30)
    max_daily_minutes: int | None = Field(default=None, ge=30, le=480)

    @model_serializer(mode="wrap")
    def _omit_none(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None}


class UpdateProfileActionPayload(Output):
    language: Language | None = None
    personality: Personality | None = None

    @model_serializer(mode="wrap")
    def _omit_none(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None}


class AddBusyBlockActionPayload(Output):
    title: Title = "Busy"
    starts_at: Timestamp
    ends_at: Timestamp


class AvailabilityWindowPayload(Output):
    starts_at: Timestamp
    ends_at: Timestamp


class SetAvailabilityActionPayload(Output):
    windows: list[AvailabilityWindowPayload] = Field(max_length=MAX_AVAILABILITY_WINDOWS)
    keep_sessions: bool = False


class ReplanScheduleActionPayload(Output):
    starts_at: Timestamp
    ends_at: Timestamp
    max_session_minutes: int = Field(default=60, ge=5, le=240)
    min_session_minutes: int = Field(default=15, ge=1, le=120)
    daily_limit_minutes: int = Field(default=240, ge=1, le=1440)
    weekly_limit_minutes: int = Field(default=10080, ge=25, le=10080)
    commit: bool = True


class UpdatePreferencesActionOut(Output):
    kind: Literal["update_preferences"] = "update_preferences"
    title: str
    changes: list[ActionDiffOut]
    payload: UpdatePreferencesActionPayload


class UpdateProfileActionOut(Output):
    kind: Literal["update_profile"] = "update_profile"
    title: str
    changes: list[ActionDiffOut]
    payload: UpdateProfileActionPayload


class AddBusyBlockActionOut(Output):
    kind: Literal["add_busy_block"] = "add_busy_block"
    title: str
    changes: list[ActionDiffOut]
    payload: AddBusyBlockActionPayload


class SetAvailabilityActionOut(Output):
    kind: Literal["set_availability"] = "set_availability"
    title: str
    changes: list[ActionDiffOut]
    payload: SetAvailabilityActionPayload


class ReplanScheduleActionOut(Output):
    kind: Literal["replan_schedule"] = "replan_schedule"
    title: str
    changes: list[ActionDiffOut]
    payload: ReplanScheduleActionPayload


CompanionActionOut = Annotated[
    UpdatePreferencesActionOut
    | UpdateProfileActionOut
    | AddBusyBlockActionOut
    | SetAvailabilityActionOut
    | ReplanScheduleActionOut,
    Field(discriminator="kind"),
]


class ChatOut(Output):
    reply: str
    provider: Literal["llm", "offline"]
    fallback_reason: str | None = None
    safety_flag: bool = False
    actions: list[CompanionActionOut] = Field(default_factory=list)


class MessageOut(Output):
    id: str
    role: str
    content: str
    created_at: datetime


class CompanionSceneOut(Output):
    id: str
    title: str
    description: str
    unlocked: bool


class CompanionUnlocksOut(Output):
    unlocked_count: int
    total_scenes: int
    done_nodes: int
    done_milestones: int
    next_unlock_nodes_remaining: int
    scenes: list[CompanionSceneOut]


class CompanionTriggerOut(Output):
    kind: Literal["milestone", "streak", "node_done", "checkin", "daily_goal"]
    title: str
    message: str
    cta_page: str | None = None


class CompanionStatusOut(Output):
    mode: CompanionMode
    personality: Personality
    girlfriend_access: Literal["hidden", "locked", "confirm", "available"]
    girlfriend_mode_allowed: bool
    daily_minutes_used: float
    daily_limit_minutes: int
    daily_limit_reached: bool
    daily_goal_met: bool
    streak_days: int
    triggers: list[CompanionTriggerOut]
    unlocks: CompanionUnlocksOut


class CourseInsightsOut(Output):
    course_id: str
    current_week: int
    total_stages: int
    verified_passed_count: int
    self_marked_count: int
    remaining_to_pass_stage: int
    avg_study_to_test_hours: float | None = None
    last_test_score_pct: int | None = None
    tone: Literal["encourage", "nudge", "celebrate"]
    provider: Literal["llm", "offline"] = "offline"
    fallback_reason: str | None = None
    message_vi: str
    # The same insight for learners who study in English (#432).
    message_en: str


class WeeklyNode(Output):
    id: str
    title: str
    roadmap_id: str


class ReportOut(Output):
    completed_nodes: int = 0
    overdue_nodes: int = 0
    upcoming_milestones: list[WeeklyNode] = Field(default_factory=list)
    review_nodes: list[WeeklyNode] = Field(default_factory=list)
    reminder_due: bool = False
    reminder_enabled: bool = True
    next_week_deadline: datetime | None = None
    review_count: int = 0
    start_date: date
    end_date: date
    total_tasks: int
    completed_tasks: int
    planned_minutes: int
    completed_minutes: int
    missed_sessions: int
    completion_percent: int


class CourseCreate(Input):
    title: Title
    code: str | None = Field(default=None, max_length=64)
    level: AccountLevel = "university"
    language: Literal["vi", "en"] = "vi"
    gating_mode: Literal["strict", "soft"] = "strict"


class CourseUpdate(Input):
    """Fields left out or null stay as they are."""

    hidden: bool | None = None
    # The course is created before its syllabus is read, named after the file (#582).
    title: Title | None = None
    code: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None
    ) = None

    @field_validator("title", "code")
    @classmethod
    def text_has_no_nul(cls, value: str | None) -> str | None:
        return no_nul_character(value)


class CourseOut(Output):
    id: str
    title: str
    code: str | None = None
    origin: str = "syllabus_import"
    level: str
    gating_mode: str = "strict"
    hidden: bool = False


class SourceOut(Output):
    id: str
    file_name: str
    page: int
    text: str
    kind: SourceKind
    material_kind: MaterialKind | None = None
    created_at: Timestamp | None = None


class UploadOut(Output):
    file_name: str
    pages: int
    kind: SourceKind
    material_kind: MaterialKind | None = None
    created_at: Timestamp | None = None
    status: Literal["processed"]
    warning: Literal["scanned_pdf", "unreadable_pages"] | None = None
    # Pages with no text, or with a big picture that could not be read (#634).
    unreadable_pages: list[int] = Field(default_factory=list)
    exercise_count: int = 0  # numbered exercises quoted from the file
    # The file was stored already with the same words: everything stays as it was (#626).
    unchanged: bool = False
    # The job that maps this material onto the roadmap (GET /jobs/{id}); None when
    # there is no roadmap yet: generating one maps every uploaded file.
    mapping_job_id: str | None = None
    provider: Literal["llm", "offline"] = "offline"
    fallback_reason: str | None = None


class CourseMaterialStageOut(Output):
    """The pages of one file on one stage: attached, or suggested and awaiting one tap."""

    node_id: str
    title: str
    week: int | None = None
    status: Literal["attached", "suggested"]
    pages: list[int]


class CourseMaterialOut(Output):
    source_id: str  # its first page, to open the file at
    file_name: str
    material_kind: MaterialKind | None = None
    created_at: Timestamp | None = None
    pages: int
    unreadable_pages: list[int] = Field(default_factory=list)  # stored without any text
    exercise_count: int = 0
    stages: list[CourseMaterialStageOut] = Field(default_factory=list)


class CourseMaterialsOut(Output):
    course_id: str
    files: list[CourseMaterialOut]
    # Syllabus files: material uploaded under one of these names would replace its pages.
    reserved_names: list[str] = Field(default_factory=list)


class ConceptOut(Output):
    id: str
    slug: str
    title: str
    summary: str
    bloom_level: str
    source_pages: list[int]
    confirmed: bool


class PrereqOut(Output):
    parent_id: str
    child_id: str
    kind: Literal["strict", "soft"]
    confidence: float


class ItemOut(Output):
    id: str
    origin: Literal["catalog", "user_material"]
    type: str
    prompt: str
    choices: list[str]
    answer: str
    rubric: list[str]
    source_id: str
    page: int
    file_name: str
    location: str  # the source's own exercise number on that page
    status: str


class ConceptGraphOut(Output):
    concepts: list[ConceptOut]
    prereqs: list[PrereqOut]
    provider: Literal["llm", "offline"] = "offline"
    fallback_reason: str | None = None


# ---------------------------------------------------------------------------
# Core loop: syllabus -> roadmap -> schedule (issue #63).
# ---------------------------------------------------------------------------


class FlexibleInput(BaseModel):
    """Accept the schema/spec aliases without rejecting forward-compatible fields."""

    model_config = ConfigDict(extra="ignore")


class LearningOutcomeIn(FlexibleInput):
    code: str | None = Field(default=None, max_length=50)
    description: str | None = Field(default=None, max_length=4000)
    text: str | None = Field(default=None, max_length=4000)
    bloom_level: str | None = Field(default=None, max_length=50)
    source_page: int | None = Field(default=None, ge=1)


class AssessmentIn(FlexibleInput):
    name: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    weight: float | str | None = None
    due_week: int | str | None = None
    due: str | None = None
    due_date: str | None = Field(default=None, max_length=32)
    kind: str | None = None
    source_page: int | None = Field(default=None, ge=1)


class CourseInfoIn(FlexibleInput):
    code: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=300)
    credits: float | None = Field(default=None, ge=0, le=50)
    language: Annotated[str, StringConstraints(pattern=r"^(vi|en)$")] | None = None
    term_start: str | None = Field(default=None, max_length=32)
    term_end: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=4000)
    source_page: int | None = Field(default=None, ge=1)


class CourseInfoOut(Output):
    id: str | None = None
    code: str = ""
    title: str = ""
    credits: float | None = None
    language: str = "vi"
    term_start: str | None = None
    term_end: str | None = None
    description: str = ""
    source_page: int | None = None


class CourseTextbookIn(FlexibleInput):
    title: str = Field(min_length=1, max_length=300)
    authors: str | None = Field(default=None, max_length=300)
    author: str | None = Field(default=None, max_length=300)
    required: bool = True
    url: str | None = Field(default=None, max_length=1000)
    source_page: int | None = Field(default=None, ge=1)


class CourseTextbookOut(Output):
    id: str
    title: str
    authors: str = ""
    required: bool = True
    url: str | None = None
    source_page: int | None = None


class SyllabusIn(FlexibleInput):
    raw_text: str | None = None
    text: str | None = None
    learning_outcomes: list[LearningOutcomeIn | str] = Field(default_factory=list, max_length=MAX_COURSE_ROWS)
    outcomes: list[LearningOutcomeIn | str] = Field(default_factory=list, max_length=MAX_COURSE_ROWS)
    assessments: list[AssessmentIn | str] = Field(default_factory=list, max_length=MAX_COURSE_ROWS)
    textbooks: list[CourseTextbookIn | str] = Field(default_factory=list, max_length=MAX_COURSE_ROWS)
    course_info: CourseInfoIn | None = None
    input_type: Literal["detailed_weekly", "outcomes_or_topics", "program_curriculum"] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    guidance_message: str | None = Field(default=None, max_length=1000)
    parsed: dict[str, Any] | None = None
    syllabus_id: str | None = None
    title: str | None = None
    version: int | None = None
    pages: int | None = None
    status: str | None = None


class SyllabusParseIn(BaseModel):
    """Preview one uploaded syllabus or pasted text before saving/confirmation."""

    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, min_length=1, max_length=120000)
    file_name: str | None = Field(default=None, min_length=1, max_length=255)
    # None auto-enables the LLM when a live provider/key is configured (#327);
    # explicit False keeps deterministic parsing, explicit True requires the client.
    use_llm: bool | None = None
    # "goals": pasted goals or a table of contents from a learner with no syllabus.
    kind: Literal["syllabus", "goals"] = "syllabus"

    @field_validator("text", mode="before")
    @classmethod
    def join_split_accents(cls, value: Any) -> Any:
        """Split accents do not count toward the limit, as in ``_checked_pages`` (#638)."""
        # The raw ceiling bounds the normalizing itself.
        if isinstance(value, str) and len(value) <= 240_000:
            return unicodedata.normalize("NFC", value)
        return value


class SyllabusDraftIn(Input):
    """A goal no course covers, for an AI-drafted outline (#588)."""

    goal_text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    self_level: Literal["basic", "intermediate", "advanced"] = "basic"
    weekly_hours: float = Field(default=6.0, gt=0, le=80)

    @field_validator("goal_text")
    @classmethod
    def goal_text_has_no_nul(cls, value):
        return no_nul_character(value)


class SyllabusDraftOutcome(BaseModel):
    code: str
    text: str


class SyllabusDraftWeek(BaseModel):
    week: int
    topics: list[str]


class SyllabusDraftOut(BaseModel):
    """An unsaved AI-drafted outline: no course exists until the learner confirms it (#588)."""

    title: str
    level: AccountLevel
    language: Language
    outcomes: list[SyllabusDraftOutcome]
    weeks: list[SyllabusDraftWeek]


class SyllabusDraftConfirmIn(Input):
    """Confirm an AI-drafted outline, atomically creating its course and syllabus (#588)."""

    title: Title
    level: AccountLevel = "university"
    language: Language = "en"
    syllabus: SyllabusIn

    @field_validator("title")
    @classmethod
    def title_has_no_nul(cls, value):
        return no_nul_character(value)


class RoadmapNodeIn(FlexibleInput):
    type: str | None = None
    kind: str | None = None
    title: str | None = None
    description: str | None = None
    week: int | str | None = None
    duration_minutes: int | str | None = None
    est_minutes: int | str | None = None
    duration: int | str | None = None
    due_at: datetime | None = None
    covers: Annotated[list[str], Field(max_length=MAX_COURSE_ROWS)] | str | None = None
    outcomes: list[str] = Field(default_factory=list, max_length=MAX_COURSE_ROWS)
    status: str | None = None


class RoadmapGenerateIn(FlexibleInput):
    syllabus_id: str | None = None
    title: str | None = None
    nodes: list[RoadmapNodeIn] = Field(default_factory=list, max_length=MAX_COURSE_ROWS)


class RoadmapScheduleIn(FlexibleInput):
    """Sessions always fit availability minus busy blocks (spec 10.4); weekly and daily
    budgets are enforced by the shared planner."""

    # At least one 25-minute session a day (spec 10.3.4).
    weekly_minutes: int = Field(default=10080, ge=25, le=10080)
    max_daily_minutes: int = Field(default=120, ge=25, le=1440)
    starts_at: Timestamp | None = None


class LearningOutcomeOut(Output):
    id: str
    syllabus_id: str
    code: str
    description: str
    bloom_level: str
    source_page: int | None = None


class AssessmentOut(Output):
    id: str
    syllabus_id: str
    name: str
    kind: str | None = None
    weight: float
    due_week: int | None
    due_date: str | None = None
    resolved_week: int | None = None
    source_page: int | None = None


class SyllabusOut(Output):
    id: str
    syllabus_id: str
    course_id: str
    raw_text: str
    created_at: datetime
    input_type: str | None = None
    confidence: float | None = None
    guidance_message: str | None = None
    course_info: CourseInfoOut | None = None
    learning_outcomes: list[LearningOutcomeOut] = Field(default_factory=list)
    assessments: list[AssessmentOut] = Field(default_factory=list)
    textbooks: list[CourseTextbookOut] = Field(default_factory=list)


class SyllabusDraftConfirmOut(BaseModel):
    """The course and confirmed syllabus created from an AI-drafted outline (#588)."""

    course: CourseOut
    syllabus: SyllabusOut


class RoadmapNodeOut(Output):
    id: str
    roadmap_id: str
    type: str
    kind: str | None = None
    title: str
    week: int | None = None
    resolved_week: int | None = None
    origin: Literal["syllabus", "user_custom"] = "syllabus"
    source_page: int | None = None
    duration_minutes: int | None = None
    est_minutes: int | None = None
    due_at: datetime | None = None
    covers: list[str] = Field(default_factory=list)
    status: str = "available"
    gate_locked: bool = False
    best_test_score: float | None = None


class RoadmapOut(Output):
    id: str
    roadmap_id: str
    course_id: str
    user_id: str
    title: str
    created_at: datetime
    nodes: list[RoadmapNodeOut] = Field(default_factory=list)
    provider: Literal["llm", "offline"] = "offline"
    fallback_reason: str | None = None


class RoadmapProposeIn(Input):
    weekly_hours: float = Field(default=6.0, gt=0, le=80)
    target_goal: str = Field(default="", max_length=500)
    current_level: Literal["basic", "intermediate", "advanced"] = "intermediate"


class ProposalChangeOut(Output):
    index: int | None = None
    node_id: str
    node_title: str | None = None
    action: Literal[
        "adjust_minutes",
        "skip_known",
        "add_foundation",
        "split_week",
        "reorder_within_week",
    ]
    from_value: Any = None
    to_value: Any = None
    reason: str


class RoadmapProposeOut(Output):
    course_id: str | None = None
    course_title: str | None = None
    proposal_id: str
    provider: Literal["llm", "offline"]
    fallback_reason: str | None = None
    summary: str
    changes: list[ProposalChangeOut] = Field(default_factory=list)
    applied_indices: list[int] = Field(default_factory=list)
    applied_node_ids: list[str] = Field(default_factory=list)


class RoadmapAcceptIn(Input):
    proposal_id: str = Field(min_length=1, max_length=100)
    accepted_change_indices: list[int] | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class RoadmapAcceptOut(Output):
    proposal_id: str
    roadmap_id: str
    applied_count: int
    updated_node_ids: list[str] = Field(default_factory=list)


# --- Mid-term syllabus updates (issue #230) ----------------------------------
class SyllabusChangeOut(Output):
    """One change; ``before_*`` are the stored node's title and week."""

    key: str
    action: Literal["add", "update", "drop"]
    kind: str
    title: str
    week: int | None = None
    node_id: str | None = None
    before_title: str | None = None
    before_week: int | None = None


class ScheduleImpactOut(BaseModel):
    """Titles of the roadmap's tasks whose future sessions move, appear or go."""

    moved: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)


class SyllabusChangesOut(BaseModel):
    roadmap_id: str
    changes: list[SyllabusChangeOut] = Field(default_factory=list)
    schedule: ScheduleImpactOut = Field(default_factory=ScheduleImpactOut)
    can_undo: bool = False


class SyllabusChangesApplyIn(BaseModel):
    """The ``key`` of every change to accept; the others are left as they are."""

    model_config = ConfigDict(extra="forbid")
    accept: list[Annotated[str, StringConstraints(max_length=1000)]] = Field(
        default_factory=list, max_length=1000
    )


# --- Roadmap knowledge graph (issue #103, spec 8, UC-03) ---------------------
class GraphNodeOut(BaseModel):
    id: str
    type: Literal["topic", "milestone"]
    title: str
    week: int | None = None
    resolved_week: int | None = None
    origin: Literal["syllabus", "user_custom"] = "syllabus"
    source_page: int | None = None
    est_minutes: int | None = None
    due_at: datetime | None = None
    outcome_ids: list[str] = Field(default_factory=list)
    source_pages: list[int] = Field(default_factory=list)
    status: str = "pending"
    source_count: int = 0
    user_material_count: int = 0
    sources_status: Literal["ready", "insufficient"] = "insufficient"
    layer: int = 1
    mastery: float = 0.0
    known: Literal["tested", "inferred", "learner"] | None = None  # #166
    stage_status: str = "available"
    gate_locked: bool = False
    best_test_score: float | None = None


class CustomTopicIn(Input):
    title: Title
    week: int | None = Field(default=None, ge=1, le=52)
    est_minutes: int = Field(default=60, ge=5, le=600)


class WorkspaceStageOut(Output):
    node_id: str
    week: int | None = None
    resolved_week: int | None = None
    title: str
    type: Literal["topic", "milestone"] = "topic"
    origin: Literal["syllabus", "user_custom"] = "syllabus"
    source_page: int | None = None
    known: str | None = None
    status: str = "available"
    gate_locked: bool = False
    mastery: float = 0.0
    best_test_score: float | None = None
    est_minutes: int = 60
    outcome_codes: list[str] = Field(default_factory=list)


class CoursePrereqIn(Input):
    """A learner-drawn edge: origin "user", confidence 1. Imports and inference record
    their own provenance through ``add_course_prereq``, never through this input."""

    parent_course_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(default="", max_length=300)
    origin: Literal["user"] = "user"


class CoursePrereqOut(Output):
    id: str
    parent_course_id: str
    child_course_id: str
    reason: str = ""
    origin: str = "user"
    confidence: float = 1.0


class GraphEdgeOut(BaseModel):
    parent: str
    child: str
    kind: str = "strict"
    origin: str = "user"
    confidence: float = 1.0
    reason: str = ""


class RoadmapGraphOut(BaseModel):
    nodes: list[GraphNodeOut] = Field(default_factory=list)
    edges: list[GraphEdgeOut] = Field(default_factory=list)


class RoadmapScheduleOut(Output):
    roadmap_id: str
    tasks: list[TaskOut] = Field(default_factory=list)
    sessions: list[EntryOut] = Field(default_factory=list)
    entries: list[EntryOut] = Field(default_factory=list)
    unscheduled: list[Unscheduled] = Field(default_factory=list)
    overloaded_weeks: list[date] = Field(default_factory=list)


class JobOut(Output):
    id: str
    kind: str
    status: Literal["queued", "running", "done", "failed"]
    attempts: int
    result: Any = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class CostTotals(Output):
    searches: int
    cache_hits: int
    llm_calls: int
    llm_calls_today: int  # against the LLM vendor's daily quota
    llm_cost_usd: float
    search_cost_usd: float
    cost_usd: float
    cost_per_search_usd: float


class NodeCost(Output):
    node_id: str | None  # None once the node's roadmap is deleted
    node_title: str
    searches: int
    cache_hits: int
    llm_calls: int
    llm_cost_usd: float
    search_cost_usd: float
    cost_usd: float
    last_search_at: datetime


class ProviderUsage(Output):
    provider: str
    calls: int
    errors: int
    calls_today: int  # against the provider's daily quota
    error_rate: float  # errors / calls, 0..1
    avg_latency_ms: float
    p95_latency_ms: int
    max_latency_ms: int
    cost_usd: float


class ProviderAlert(Output):
    """A provider failing more than 20% of its calls in the last hour (#161)."""

    provider: str
    calls: int
    errors: int
    error_rate: float


class DailyCost(Output):
    day: date
    searches: int
    cost_usd: float  # what that day's source searches spent
    llm_cost_usd: float  # every LLM call that day: searches and other features (#433)
    total_cost_usd: float = 0.0  # search API + every LLM call that day, no double-counting


class FeatureCost(Output):
    """LLM spend of one feature in the window (#433); ``search`` comes from the search log."""

    feature: str
    uses: int
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class CostReport(Output):
    days: int
    since: datetime
    totals: CostTotals
    nodes: list[NodeCost]  # most expensive first
    providers: list[ProviderUsage]
    daily: list[DailyCost]
    by_feature: list[FeatureCost]
    alerts: list[ProviderAlert]


# --- Catalog health (issue #105) ---------------------------------------------


class SubjectGap(Output):
    subject_id: str
    name: str
    nodes: int  # insufficient nodes carrying this label


class ConnectorHealth(Output):
    connector: str
    runs: int
    errors: int  # provider failures and runs cut short by a budget
    created: int  # new resources
    last_run_at: datetime | None
    last_error: str | None


class DeadLink(Output):
    id: str
    title: str
    url: str
    http_status: int | None
    last_checked_at: datetime | None


class GapRun(Output):
    kind: Literal["fill_gaps", "rematch_sources"]
    at: datetime
    insufficient_before: int
    insufficient_after: int
    ingest_jobs: int


class ProviderStatusOut(Output):
    configured: bool
    requires_key: bool
    kind: Literal["search", "catalog", "catalog+search"]


class CatalogHealth(Output):
    days: int
    insufficient_nodes: int
    gaps: list[SubjectGap]  # most nodes first
    resources: dict[str, int]  # verification status -> catalog resources
    connectors: list[ConnectorHealth]
    dead_links: int
    dead: list[DeadLink]  # most recently checked first
    gap_runs: list[GapRun]  # newest first
    providers: dict[str, ProviderStatusOut] = Field(default_factory=dict)


# --- Resources & Feedback (issue #65, spec 8.5-8.7) -------------------------


class ResourceSearchOut(Output):
    run_id: str


class ResourceItemOut(Output):
    id: str
    rank: int
    title: str
    url: str
    domain: str
    format: str
    language: str = "en"
    duration_min: int | None = None
    is_free: bool = True
    score: float
    breakdown: dict[str, float] = Field(default_factory=dict)
    reason: str = ""
    evidence_quote: str = ""
    pinned: bool = False


class NodeResourcesOut(Output):
    status: Literal["searching", "ready", "insufficient"]
    resources: list[ResourceItemOut] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)


class ResourceFeedbackIn(Input):
    node_id: str
    helpful: bool
    reason: str | None = None


class ResourceFeedbackOut(Output):
    status: Literal["ok"] = "ok"
    replacement: ResourceItemOut | None = None


# --- Replan (issue #65, spec 8.4, 10.5) -------------------------------------


class RoadmapReplanIn(Input):
    approve: bool = False
    commit: bool = False
    max_daily_minutes: int | None = None
    starts_at: Timestamp | None = None


class PlanDiffOut(Output):
    moved: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)


class RoadmapReplanOut(Output):
    roadmap_id: str
    diff: PlanDiffOut
    committed: bool
    sessions: list[ProposedEntry] = Field(default_factory=list)


# --- FSRS Spaced Repetition (UC-11, issue #162) -----------------------------


class ReviewCardOut(BaseModel):
    item_id: str
    user_id: str
    node_id: str | None = None
    due_at: datetime
    stability: float = 0.0
    difficulty: float = 0.0
    state: int = 0
    step: int = 0
    last_review: datetime | None = None
    prompt: str = ""
    choices: list[str] | None = None
    type: str = "mcq"
    source_id: str | None = None
    origin: Literal["catalog", "user_material"] | None
    location: str | None

    @model_validator(mode="after")
    def _prompt_is_cited(self):
        # #115: a question is shown only with the source and place it is quoted from.
        if self.prompt and not (self.source_id and self.origin and self.location):
            raise ValueError("a review prompt needs its source_id, origin and location")
        return self


class ReviewSubmitIn(BaseModel):
    rating: int = Field(
        ..., ge=1, le=4, description="Rating from 1 (Again) to 4 (Easy)"
    )
    node_id: str | None = Field(default=None, description="Optional roadmap node ID")
    reviewed_at: Timestamp | None = Field(
        default=None,
        description="Optional client review timestamp (between now-7d and now)",
    )


class ReviewResultOut(BaseModel):
    item_id: str
    user_id: str
    node_id: str | None = None
    rating: int
    due_at: datetime
    stability: float
    difficulty: float
    state: int
    step: int
    last_review: datetime
    elapsed_days: float
    scheduled_days: float
    retrievability: float


# --- Recommendations and Feedback (issue #156, Phase 4) -----------------------


class RecommendationOut(Output):
    id: str
    node_id: str
    resource_ref: str
    kind: Literal["user_material", "catalog", "external"]
    verification_status: Literal["private", "verified", "unverified"]
    rank: int
    score: float
    reason: str
    title: str | None = None
    url: str | None = None
    created_at: Timestamp
    dismissed_at: Timestamp | None = None


RecommendationStatus = Literal["ready", "searching", "insufficient", "no_search_keys"]


class NodeRecommendationsOut(Output):
    node_id: str
    status: RecommendationStatus = "ready"
    recommendations: list[RecommendationOut] = Field(default_factory=list)


class TodayItemOut(Output):
    kind: Literal["review", "study"]
    title: str
    minutes: int
    reason: str
    node_id: str | None = None
    review_item_ids: list[str] = Field(default_factory=list)
    # The recommender's top sources for a study item (#155); reviews have none.
    sources: list[RecommendationOut] = Field(default_factory=list)


class TodayOut(Output):
    """What to study on one local day (#158). ``total_minutes`` never exceeds
    ``free_minutes``; what did not fit is in ``deferred``."""

    day: date
    timezone: str
    free_minutes: int
    total_minutes: int
    items: list[TodayItemOut] = Field(default_factory=list)
    deferred: list[TodayItemOut] = Field(default_factory=list)


class RecommendationEventCreate(Input):
    event: Literal["shown", "opened", "helpful", "not_helpful", "pinned"]


class RecommendationEventOut(Output):
    id: str
    recommendation_id: str
    event: str
    created_at: Timestamp


class RoadmapRecommendationsSummaryOut(Output):
    roadmap_id: str
    total_nodes: int
    total_recommendations: int
    by_kind: dict[str, int] = Field(default_factory=dict)
    events_summary: dict[str, int] = Field(default_factory=dict)
    pinned_count: int


# --- Program Map, Course Workspace & Diagnostic (#322, #330, Pathly v1 §4.1-4.2) ---
class DiagnosticStartIn(Input):
    track: Literal["it_cs", "k12_vn"] | None = None
    goal_text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    self_level: Literal["basic", "intermediate", "advanced"] = "basic"
    weekly_hours: float = Field(default=6.0, gt=0, le=80)
    target_deadline: str | None = Field(default=None, max_length=32)


class DiagnosticQuestionOut(Output):
    id: str
    course_code: str
    topic: str
    prompt: str
    choices: list[str]
    origin: Literal["catalog", "user_material", "ai_formative"]
    source_id: str
    location: str
    source_ref: str
    source_page: int
    quote: str
    quote_kind: Literal["verbatim", "summary"] = "verbatim"


class DiagnosticStartOut(Output):
    diagnostic_id: str
    track: Literal["it_cs", "k12_vn"]
    provider: Literal["llm", "offline"]
    fallback_reason: str | None = None
    questions: list[DiagnosticQuestionOut]


class DiagnosticAnswerIn(Input):
    question_id: str = Field(min_length=1, max_length=100)
    selected_index: int | None = Field(default=None, ge=0, le=10)
    unsure: bool = False


class DiagnosticSubmitIn(Input):
    answers: list[DiagnosticAnswerIn] = Field(default_factory=list, max_length=50)


class SkillBandOut(Output):
    area: str
    level: Literal["basic", "intermediate", "advanced"]
    score_pct: float


class DiagnosticSummaryOut(Output):
    score_pct: float
    skill_bands: list[SkillBandOut]
    weekly_hours: float | None = None
    target_deadline: str | None = None
    estimated_total_hours: float | None = None
    estimated_weeks: int | None = None
    required_weekly_hours: float | None = None
    pacing_warning: str | None = None


class ProgramTierOut(Output):
    tier: int
    label: str


class ProgramCourseOut(Output):
    id: str
    roadmap_id: str
    code: str
    title: str
    tier: int
    status: Literal[
        "locked",
        "available",
        "in_progress",
        "self_marked",
        "verified_passed",
        "needs_review",
    ]
    progress_pct: int
    origin: Literal["curriculum_seed", "syllabus_import", "ai_draft"]
    selection_reason: str | None = None
    estimated_hours: float | None = None
    scheduled_start_date: str | None = None
    scheduled_end_date: str | None = None


class ProgramEdgeOut(Output):
    parent_course_id: str
    child_course_id: str
    origin: Literal["curriculum_seed", "llm_inferred", "user"]
    reason: str


class ProgramUpNextOut(Output):
    course_id: str
    roadmap_id: str
    course_title: str
    node_id: str
    week: int | None = None
    title: str
    reason: str


class ProgramMapOut(Output):
    track: Literal["it_cs", "k12_vn"]
    up_next: ProgramUpNextOut | None = None
    term_progress_pct: int
    tiers: list[ProgramTierOut]
    courses: list[ProgramCourseOut]
    edges: list[ProgramEdgeOut]


class DiagnosticSubmitOut(Output):
    diagnostic_summary: DiagnosticSummaryOut
    program_map: ProgramMapOut
    pacing_warning: str | None = None


class ProgramMapUpNextOut(Output):
    course_id: str
    roadmap_id: str
    course_title: str
    node_id: str
    week: int | None = None  # resolved week; never defaulted to Week 1
    title: str
    reason: str


class ProgramMapTierOut(Output):
    tier: int
    label: str


class ProgramMapProgramOut(Output):
    name: str | None = None
    source_file: str | None = None
    total_credits: float | None = None


class ProgramMapCourseOut(Output):
    id: str
    roadmap_id: str | None = None
    code: str = ""
    title: str
    tier: int = 1
    status: str = "available"
    progress_pct: float = 0.0
    origin: str = "syllabus_import"
    credits: float | None = None
    semester: int | None = None


class ProgramMapEdgeOut(Output):
    parent_course_id: str
    child_course_id: str
    origin: str = "user"
    reason: str = ""
    confidence: float | None = None


class ProgramMapViewOut(Output):
    track: Literal["it_cs", "k12_vn"] = "it_cs"
    program: ProgramMapProgramOut = Field(default_factory=ProgramMapProgramOut)
    up_next: ProgramMapUpNextOut | None = None
    term_progress_pct: float = 0.0
    tiers: list[ProgramMapTierOut] = Field(default_factory=list)
    courses: list[ProgramMapCourseOut] = Field(default_factory=list)
    edges: list[ProgramMapEdgeOut] = Field(default_factory=list)


class WorkspaceOutcomeOut(Output):
    code: str
    text: str
    bloom_level: str = "understand"
    source_page: int | None = None


class WorkspaceTextbookOut(Output):
    id: str
    title: str
    authors: str = ""
    required: bool = True
    url: str | None = None
    source_page: int | None = None


class WorkspaceAssessmentOut(Output):
    id: str
    title: str
    kind: str = "other"
    weight: float = 0.0
    due_week: int | None = None
    due_date: str | None = None
    resolved_week: int | None = None
    source_page: int | None = None


class WorkspaceEdgeOut(Output):
    parent_node_id: str
    child_node_id: str
    kind: str = "strict"
    origin: str = "week_order"
    reason: str = ""


class CourseWorkspaceOut(Output):
    roadmap_id: str | None = None
    course_info: CourseInfoOut
    outcomes: list[WorkspaceOutcomeOut] = Field(default_factory=list)
    textbooks: list[WorkspaceTextbookOut] = Field(default_factory=list)
    assessments: list[WorkspaceAssessmentOut] = Field(default_factory=list)
    stages: list[WorkspaceStageOut] = Field(default_factory=list)
    edges: list[WorkspaceEdgeOut] = Field(default_factory=list)

# --- Grounded Stage Assessment Fetch (issue #332, ADR-004 Option B) ----------
StageQuestionKind = Literal[
    "multiple_choice", "true_false", "fill_blank", "short_answer"
]


class StageQuestionOut(Output):
    """Anti-cheat question contract: never exposes correct_index, expected_answer, or explanation."""

    id: str
    kind: StageQuestionKind = "multiple_choice"
    level: Literal["recall", "apply", "analyze"] = "recall"
    prompt: str
    choices: list[str]
    origin: Literal["catalog", "user_material", "ai_formative"]
    source_id: str | None = None
    location: str
    source_ref: str
    source_page: int | None = None
    quote: str


class PracticeIn(Input):
    # Prompts already practised, so a new set asks something else.
    avoid: list[
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
    ] = Field(default_factory=list, max_length=25)

    @field_validator("avoid")
    @classmethod
    def cap_avoid_total_chars(cls, value: list[str]) -> list[str]:
        if sum(len(prompt) for prompt in value) > 4000:
            raise ValueError("avoid prompts cannot exceed 4000 characters total")
        return value


class PracticeQuestionOut(Output):
    """An ungraded AI question. It carries its answer: practice never changes progress."""

    level: Literal["recall", "apply", "analyze"] = "recall"
    prompt: str
    choices: list[str]
    choice_explanations: list[str] = Field(default_factory=list)
    correct_index: int
    explanation: str
    origin: Literal["ai_formative"]
    source_id: str | None = None
    location: str
    source_ref: str
    source_page: int
    quote: str


class PracticeOut(Output):
    node_id: str
    provider: Literal["llm", "offline"]
    check_tier: Literal["full", "basic"] = "full"
    fallback_reason: str | None = None
    questions: list[PracticeQuestionOut]


class StageAssessmentAttemptSummaryOut(Output):
    """Anti-cheat safe summary of the latest stage assessment attempt."""

    attempt_id: str
    submitted_at: Timestamp | None = None
    score_pct: float | None = None
    best_test_score: float | None = None
    passed: bool | None = None
    threshold_pct: int = 80
    new_status: str
    weak_topics: list[str] = Field(default_factory=list)
    recommended_level: Literal["basic", "intermediate", "advanced"] | None = None


class StageAssessmentOut(Output):
    node_id: str
    title: str
    threshold_pct: int = 80
    time_limit_seconds: int = 600
    provider: Literal["llm", "offline"] = "offline"
    check_tier: Literal["full", "basic"] = "basic"
    fallback_reason: str | None = None
    questions: list[StageQuestionOut] = Field(default_factory=list)
    last_attempt: StageAssessmentAttemptSummaryOut | None = None
# --- Stage Progress, Gate Locking, & Assessment Submit (issue #323) ----------
class StageProgressIn(Input):
    status: Literal["in_progress", "self_marked"]


class StageProgressOut(Output):
    node_id: str
    status: str
    course_progress_pct: float


class AnswerSubmitIn(Input):
    question_id: str = Field(min_length=1, max_length=64)
    selected_index: int | None = Field(default=None, ge=0, le=10)
    answer_text: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _require_choice_or_text(self):
        if self.selected_index is None and self.answer_text is None:
            raise ValueError("Provide either selected_index or answer_text.")
        return self


class AssessmentSubmitIn(Input):
    answers: list[AnswerSubmitIn] = Field(default_factory=list, max_length=50)


class QuestionResultOut(Output):
    question_id: str
    level: Literal["recall", "apply", "analyze"] = "recall"
    correct: bool
    selected_index: int | None = None
    correct_index: int | None = None
    answer_text: str | None = None
    expected_answer: str | None = None
    explanation: str
    choice_explanations: list[str] = Field(default_factory=list)
    source_ref: str
    source_page: int | None = None
    quote: str


class RecommendedResourceBriefOut(Output):
    id: str
    title: str
    url: str
    format: str
    proficiency_level: str
    verified: bool = True
    reason: str


class AssessmentSubmitOut(Output):
    attempt_id: str | None = None
    submitted_at: Timestamp | None = None
    score_pct: float
    best_test_score: float
    passed: bool
    threshold_pct: int = 80
    new_status: str
    unlocked_next_node_ids: list[str] = Field(default_factory=list)
    weak_topics: list[str] = Field(default_factory=list)
    recommended_level: Literal["basic", "intermediate", "advanced"]
    question_results: list[QuestionResultOut] = Field(default_factory=list)
    recommended_resources: list[RecommendedResourceBriefOut] = Field(default_factory=list)


class StageAssessmentAttemptOut(StageAssessmentAttemptSummaryOut):
    unlocked_next_node_ids: list[str] = Field(default_factory=list)
    question_results: list[QuestionResultOut] = Field(default_factory=list)
    recommended_resources: list[RecommendedResourceBriefOut] = Field(default_factory=list)


class StageAssessmentHistoryOut(Output):
    node_id: str
    attempts: list[StageAssessmentAttemptOut] = Field(default_factory=list)


# --- Unified Library API (issue #324, Pathly v1 §5.4) ------------------------
class LibraryUnifiedItemOut(Output):
    id: str
    course_id: str
    kind: Literal["textbook", "user_material", "external"]
    title: str
    proficiency_level: str | None = None
    verified: bool = True
    url: str | None = None
    source_page: int | None = None
    pages: int | None = None
    format: str | None = None
    material_kind: MaterialKind | None = None
    created_at: Timestamp | None = None
    # Textbooks only, as the course workspace returns them (#432).
    authors: str | None = None
    required: bool | None = None


class LibraryOut(Output):
    items: list[LibraryUnifiedItemOut] = Field(default_factory=list)


class LibraryOpenIn(Input):
    node_id: str | None = Field(default=None, min_length=1, max_length=64)


class PreparedLessonOut(Output):
    title: str
    text: str


class PreparedCourseOut(Output):
    """A course that ships with the Library, and whether the learner is enrolled (#430)."""

    id: str
    title: str
    lessons: list[PreparedLessonOut] = Field(default_factory=list)
    enrolled: bool


# --- Cross-Course DAG & Curriculum Import (issue #329) ----------------------
class ProgramImportCourseIn(FlexibleInput):
    code: str = Field(default="", max_length=64)
    title: Title
    credits: float | None = Field(default=None, ge=0, le=50)
    semester: int | None = Field(default=None, ge=1, le=20)
    tier: int | None = Field(default=None, ge=1, le=10)
    language: Annotated[str, StringConstraints(pattern=r"^(vi|en)$")] | None = None
    source_page: int | None = Field(default=None, ge=1)

    @field_validator("semester", mode="before")
    @classmethod
    def _parse_semester(cls, value: Any) -> int | None:
        if value is None or isinstance(value, bool):
            return None if value is None else value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            import re

            match = re.fullmatch(
                r"(?:(?:semester|sem|hk|học\s*kỳ)\s*[:.]?\s*)?(\d{1,2})",
                text,
                re.IGNORECASE,
            )
            if match:
                return int(match.group(1))
        return value


class ProgramImportEdgeIn(FlexibleInput):
    parent_course_code: str = Field(min_length=1, max_length=64)
    child_course_code: str = Field(min_length=1, max_length=64)
    origin: Literal[
        "curriculum_seed", "llm_inferred", "user", "llm", "curriculum"
    ] = "curriculum_seed"
    reason: str = Field(default="", max_length=300)


class ProgramImportIn(FlexibleInput):
    raw_text: str | None = Field(default=None, max_length=200000)
    program_name: str | None = Field(default=None, max_length=200)
    source_file: str | None = Field(default=None, max_length=255)
    level: AccountLevel = "university"
    language: Literal["vi", "en"] = "vi"
    courses: list[ProgramImportCourseIn] = Field(
        default_factory=list, max_length=MAX_PROGRAM_COURSES
    )
    edges: list[ProgramImportEdgeIn] = Field(default_factory=list, max_length=2000)
    auto_link_prereqs: bool = True


class ProgramPrereqProposeOut(Output):
    created_count: int
    provider: Literal["llm", "offline"] = "offline"
    fallback_reason: str | None = None
    edges: list[ProgramMapEdgeOut] = Field(default_factory=list)


# --- Companion Mina story & achievements (#613) ----------------------------


class StoryChoiceOptionOut(Output):
    id: str
    text: str


class StoryBeatOut(Output):
    id: str
    chapter_id: str
    order: int
    speaker: str
    mood: str
    text: str
    choices: list[StoryChoiceOptionOut]


class CompletedBeatOut(Output):
    beat_id: str
    speaker: str
    mood: str
    text: str
    choice_id: str
    choice_text: str
    reaction: str


class StoryChapterOut(Output):
    id: str
    scene_id: str
    order: int
    title: str
    setting: str
    unlock_hint: str
    status: Literal["locked", "available", "finished"]
    beats_completed: int
    beats_total: int
    completed_beats: list[CompletedBeatOut]


class StoryEndingOut(Output):
    id: str
    tier: Literal["warm", "close", "best"]
    title: str
    summary: str
    message: str
    is_best: bool


class StoryStateOut(Output):
    route: Literal["friendship", "romance"]
    language: Literal["en", "vi"]
    affection: int
    max_affection: int
    completed_chapters: int
    total_chapters: int
    all_finished: bool
    daily_limit_reached: bool
    chapters: list[StoryChapterOut]
    current_chapter_id: str | None
    current_beat: StoryBeatOut | None
    ending: StoryEndingOut | None


class StoryChoiceIn(Input):
    beat_id: str = Field(min_length=1, max_length=64)
    choice_id: str = Field(min_length=1, max_length=64)


class UnlockedAchievementNoticeOut(Output):
    id: str
    title: str
    description: str


class StoryChoiceResultOut(Output):
    beat_id: str
    choice_id: str
    reaction: str
    mood: str
    idempotent: bool
    story: StoryStateOut
    newly_unlocked: list[UnlockedAchievementNoticeOut]


class AchievementItemOut(Output):
    id: str
    category: Literal["chat", "study", "story"]
    title: str
    description: str
    current: int
    target: int
    unlocked: bool
    unlocked_at: datetime | None


class AchievementsOut(Output):
    language: Literal["en", "vi"]
    items: list[AchievementItemOut]
    newly_unlocked: list[str]
    unlocked_count: int
    total_count: int
