"""Catalog, private graph, quoted-exercise and exercise-pointer persistence (#96, #99, #100, #102, #115, #227)."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .models import (
    Base,
    CatalogCourse,
    CatalogUnit,
    Institution,
    NodeSubject,
    ResourceSubject,
    ResourceVerification,
    Subject,
    UTCDateTime,
    _uuid,
    utcnow,
)

__all__ = [
    "CatalogCourse",
    "CatalogUnit",
    "Institution",
    "Item",
    "NodeSubject",
    "ResourceSubject",
    "ResourceVerification",
    "Subject",
]


class Concept(Base):
    __tablename__ = "concepts"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    course_id: Mapped[str] = mapped_column(
        Text, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    bloom_level: Mapped[str] = mapped_column(
        Text, default="understand", server_default="understand"
    )
    source_pages: Mapped[str | None] = mapped_column(Text)
    # JSON [{"file_name", "page"}]: source_pages alone cannot tell two decks apart.
    source_refs: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    confirmed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    __table_args__ = (UniqueConstraint("course_id", "slug"),)


class CatalogEmbedding(Base):
    __tablename__ = "catalog_embeddings"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    vector: Mapped[str] = mapped_column(Text)
    node_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE")
    )
    resource_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("resources.id", ondelete="CASCADE")
    )


class CatalogState(Base):
    """One row whose ``version`` triggers change on every catalog write (migration 0023).

    No row means the database cannot say when its catalog changes, so nothing caches it.
    """

    __tablename__ = "catalog_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[str] = mapped_column(Text)


class NodeSourceStatus(Base):
    __tablename__ = "node_source_status"
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class RoadmapEdge(Base):
    __tablename__ = "roadmap_edges"
    roadmap_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmaps.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )
    child_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column()
    reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    created_by: Mapped[str | None] = mapped_column(
        Text, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    __table_args__ = (
        CheckConstraint("parent_id <> child_id", name="ck_roadmap_edge_self"),
        CheckConstraint("kind IN ('soft','strict')", name="ck_roadmap_edge_kind"),
        CheckConstraint(
            "origin IN ('week_order','llm','user')", name="ck_roadmap_edge_origin"
        ),
        CheckConstraint(
            "confidence BETWEEN 0 AND 1", name="ck_roadmap_edge_confidence"
        ),
        CheckConstraint("length(reason) <= 300", name="ck_roadmap_edge_reason"),
    )


class GraphLayout(Base):
    __tablename__ = "graph_layouts"
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )
    x: Mapped[float] = mapped_column()
    y: Mapped[float] = mapped_column()
    pinned: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class NodeMaterial(Base):
    """One page of the learner's own material attached to a node (#114); never shared
    with the catalog, and gone with the page when the file is deleted.

    ``method`` "auto": the mapper's suggestion, recomputed on every mapping run;
    shown once ``confidence`` reaches review (0.6), otherwise awaiting one tap.
    ``method`` "manual": the learner's decision, never overwritten; confidence 1.0
    means attached or confirmed, 0.0 means rejected.
    """

    __tablename__ = "node_materials"
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    confidence: Mapped[float] = mapped_column(default=1.0)
    method: Mapped[str] = mapped_column(Text, default="manual", server_default="manual")


class SourceSubject(Base):
    """A subject one page of the learner's own material teaches (#102).

    Tagged when the page is mapped or attached, so reading a node's sources never
    re-tags private text; a node's catalog sources skip the subjects it covers.
    """

    __tablename__ = "source_subjects"
    source_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    subject_id: Mapped[str] = mapped_column(
        Text, ForeignKey("subjects.id", ondelete="CASCADE"), primary_key=True
    )
    confidence: Mapped[float] = mapped_column()


class Exercise(Base):
    __tablename__ = "exercises"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    origin: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("resources.id", ondelete="CASCADE")
    )
    source_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("sources.id", ondelete="CASCADE")
    )
    page: Mapped[int | None] = mapped_column(Integer)
    quote_hash: Mapped[str] = mapped_column(Text)
    source_hash: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str | None] = mapped_column(Text)
    choices: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    solution_ref: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    difficulty: Mapped[int] = mapped_column(Integer, default=1)
    bloom_level: Mapped[str] = mapped_column(Text, default="understand")
    license: Mapped[str] = mapped_column(Text)
    # "verified" is shown; a learner removes a wrong quote of their material as "rejected".
    verification_status: Mapped[str] = mapped_column(Text, default="verified")
    # Where a private quote sits in its file (app.catalog.exercises.document_text).
    quote_start: Mapped[int | None] = mapped_column(Integer)
    quote_end: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (
        CheckConstraint(
            "origin IN ('catalog','user_material')", name="ck_exercise_origin"
        ),
        CheckConstraint("difficulty BETWEEN 1 AND 5", name="ck_exercise_difficulty"),
        CheckConstraint(
            "type IN ('mcq','numeric','short','proof','code')", name="ck_exercise_type"
        ),
        CheckConstraint(
            "(origin = 'catalog' AND resource_id IS NOT NULL AND source_id IS NULL AND owner_id IS NULL) OR "
            "(origin = 'user_material' AND source_id IS NOT NULL AND resource_id IS NULL AND "
            "owner_id IS NOT NULL AND page IS NOT NULL AND page >= 1)",
            name="ck_exercise_source",
        ),
        CheckConstraint(
            "prompt IS NOT NULL OR location IS NOT NULL", name="ck_exercise_content"
        ),
    )


class ExerciseSubject(Base):
    __tablename__ = "exercise_subjects"
    exercise_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exercises.id", ondelete="CASCADE"), primary_key=True
    )
    subject_id: Mapped[str] = mapped_column(
        Text, ForeignKey("subjects.id"), primary_key=True
    )


class NodeExercise(Base):
    __tablename__ = "node_exercises"
    node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="CASCADE"), primary_key=True
    )
    exercise_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exercises.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    __table_args__ = (
        CheckConstraint(
            "role IN ('practice','checkpoint')", name="ck_node_exercise_role"
        ),
    )


class ExerciseAttempt(Base):
    """A learner's answer to a quoted exercise and its mark (None: self-checked)."""

    __tablename__ = "exercise_attempts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE")
    )
    exercise_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exercises.id", ondelete="CASCADE")
    )
    node_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("roadmap_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    response: Mapped[str] = mapped_column(Text)
    correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    __table_args__ = (
        Index("ix_exercise_attempts_user_exercise", "user_id", "exercise_id"),
    )


class ExercisePointer(Base):
    """Where a source's own exercises are (#227, ``app.catalog.pointers``): no prompt,
    choice or answer column exists, so none can be stored."""

    __tablename__ = "exercise_pointers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    provider: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    section: Mapped[str] = mapped_column(Text)
    exercises: Mapped[str] = mapped_column(Text)
    license: Mapped[str] = mapped_column(Text)
    no_ai_ingest: Mapped[bool] = mapped_column(Boolean, default=True)
    # The daily HEAD check (maintenance.check_pointer_links), as for Resource links.
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    failed_checks: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str | None] = mapped_column(
        Text, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Removed from the catalog: no longer shown or checked, but learners keep its reviews.
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ExercisePointerSubject(Base):
    __tablename__ = "exercise_pointer_subjects"
    pointer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exercise_pointers.id", ondelete="CASCADE"), primary_key=True
    )
    subject_id: Mapped[str] = mapped_column(
        Text, ForeignKey("subjects.id"), primary_key=True
    )


class PointerReview(Base):
    """A learner's self-assessment after doing a pointer's exercises: a review-log row
    that carries the FSRS card it leaves, so the highest ``number`` is the card."""

    __tablename__ = "pointer_reviews"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE")
    )
    pointer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exercise_pointers.id", ondelete="CASCADE")
    )
    # 1, 2, ... per learner and pointer; unique, so two submits cannot both follow one card.
    number: Mapped[int] = mapped_column(Integer)
    node_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("roadmap_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rating: Mapped[int] = mapped_column(Integer)  # 1 Again .. 4 Easy, the learner's own
    reviewed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime())
    stability: Mapped[float] = mapped_column(Float)
    difficulty: Mapped[float] = mapped_column(Float)
    state: Mapped[int] = mapped_column(Integer)
    step: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 4", name="ck_pointer_review_rating"),
        UniqueConstraint("user_id", "pointer_id", "number", name="uq_pointer_review_number"),
        Index("ix_pointer_reviews_user_reviewed_at", "user_id", "reviewed_at"),
    )

    @property
    def last_review(self) -> datetime:
        """The card's name for it, so app.planner.fsrs reads this row as a card."""
        return self.reviewed_at


class Placement(Base):
    """A learner's placement test on one roadmap (#166): answers so far, open question."""

    __tablename__ = "placements"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE")
    )
    roadmap_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("roadmaps.id", ondelete="CASCADE")
    )
    answers: Mapped[str] = mapped_column(Text, default="{}")  # {node_id: right?}
    skipped: Mapped[str] = mapped_column(Text, default="[]")  # no markable exercise
    node_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("roadmap_nodes.id", ondelete="SET NULL"), nullable=True
    )
    exercise_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exercises.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    __table_args__ = (Index("ix_placements_user_roadmap", "user_id", "roadmap_id"),)


class Item(Base):
    __tablename__ = "items"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    exercise_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exercises.id", ondelete="CASCADE"), nullable=True
    )
    concept_id: Mapped[str] = mapped_column(
        Text, ForeignKey("concepts.id", ondelete="CASCADE")
    )
    source_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sources.id", ondelete="CASCADE")
    )
    type: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text)
    choices: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str] = mapped_column(Text)
    rubric: Mapped[str | None] = mapped_column(Text, nullable=True)
    graded: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(Text, default="draft", server_default="draft")
