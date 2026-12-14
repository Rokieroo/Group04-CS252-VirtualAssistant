"""Roadmap nodes (spec 8.3): normalize, derive from a syllabus, and link milestones.

A node is a topic to study or a milestone (an assessment) covering earlier topics.
No web or ORM types: callers pass plain values and store the returned specs.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

from app.catalog.matching import FUNCTION_WORDS, stem
from app.catalog.taxonomy import normalize
from app.syllabus.parse import integer, text

KINDS = ("topic", "milestone")
DEFAULT_MINUTES = {"topic": 60, "milestone": 30}
# Covered topics finish this many days before their milestone (spec 10.3.2).
MILESTONE_BUFFER_DAYS = 3
WEEK = timedelta(days=7)
MIN_SHARED_TERMS = 2  # one shared word ("design", "data") is too weak to tie a topic to an outcome
MIN_TERM_LETTERS = 4  # shorter words ("set", "use") tie unrelated topics together
_WEEK_LINE = re.compile(r"(?:week|tuần)\s*(\d+)\s*[:\-–—]\s*(.+)", re.IGNORECASE)


@dataclass(frozen=True)
class NodeSpec:
    kind: str
    title: str
    week: int | None = None
    duration_minutes: int | None = None
    due_at: datetime | None = None
    covers: list[str] | None = None  # None: a milestone covers every topic before it
    id: str = ""
    # Roadmap-builder metadata (issues #50 and #60). Defaults keep old callers valid.
    slug: str = ""
    difficulty: int = 1
    bloom_level: str = "understand"
    origin: str = "syllabus"  # "user_custom": a topic the learner added during review


def node_spec(raw: dict[str, Any]) -> NodeSpec:
    """One client node, accepting the spec's aliases (kind, est_minutes, duration)."""
    kind = text(raw.get("type") or raw.get("kind")) or "topic"
    covers = raw.get("covers")
    due_at = raw.get("due_at")
    if isinstance(due_at, datetime) and due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=UTC)
    difficulty = integer(raw.get("difficulty")) or 1
    return NodeSpec(
        kind=kind if kind in KINDS else "topic",
        title=text(raw.get("title") or raw.get("description")) or "Untitled",
        week=integer(raw.get("week")),
        duration_minutes=integer(
            raw.get("duration_minutes") or raw.get("est_minutes") or raw.get("duration")),
        due_at=due_at,
        covers=decode_covers(covers) if isinstance(covers, str) else covers,
        slug=text(raw.get("slug")) or "",
        difficulty=min(3, max(1, difficulty)),
        bloom_level=text(raw.get("bloom_level")) or "understand",
    )


def derive_nodes(outcomes: list[str], assessments: list[tuple[str, int | None]],
                 raw_text: str) -> list[NodeSpec]:
    """Topics from the syllabus's weekly schedule, else one per learning outcome, and a
    milestone per (name, due_week) assessment.

    Scheduled nodes are ordered by week, so a milestone covers the topics taught by its
    week (``link``); a milestone without a week comes last and covers every topic.
    """
    milestones = [NodeSpec("milestone", name, week=week) for name, week in assessments]
    exam_weeks = {node.week for node in milestones if node.week is not None}
    # A schedule row that only names the exam of a week with its own milestone ("Week 6:
    # Midterm Exam (SQL)") is that milestone, not a topic to study.
    scheduled = [
        node for node in week_topics(raw_text)
        if not (node.week in exam_weeks and node.origin == "syllabus" and is_exam_title(node.title))
    ]
    if not scheduled:
        # A reviewed schedule whose every topic the learner hid is still a schedule, not a gap.
        if _reviewed_weeks(raw_text, keep_hidden=True):
            return milestones
        return [NodeSpec("topic", title) for title in outcomes] + milestones
    return sorted(
        scheduled + milestones,
        key=lambda node: (node.week is None, node.week or 0, node.kind == "milestone"),
    )


# Words a schedule row that only names an exam is made of; one of _EXAM_ANCHORS must be there.
_EXAM_WORDS = frozenset({
    "midterm", "midterms", "mid", "term", "final", "finals", "written", "in", "class",
    "exam", "exams", "examination", "test", "quiz", "milestone", "kiểm", "tra", "thi",
    "giữa", "cuối", "kì", "kỳ", "học", "năm", "đánh", "giá", "hk", "hk1", "hk2",
    "gk1", "gk2", "ck1", "ck2", "i", "ii", "1", "2", "3", "4", "the", "and",
})
_EXAM_ANCHORS = frozenset({
    "midterm", "midterms", "finals", "exam", "exams", "examination", "test", "quiz", "kiểm", "thi",
})
_PARENTHESIZED = re.compile(r"\([^)]*\)")


def is_exam_title(title: str) -> bool:
    """True when a schedule row names only an exam ("Midterm Exam (SQL)", "Kiểm tra giữa
    kì I"), not a topic taught alongside it ("Recurrence Relations and Midterm Exam")."""
    normalized = unicodedata.normalize("NFC", title)
    words = set(re.findall(r"\w+", _PARENTHESIZED.sub(" ", normalized).casefold()))
    return bool(words) and words <= _EXAM_WORDS and bool(_EXAM_ANCHORS & words)


def week_topics(raw_text: str) -> list[NodeSpec]:
    """The weekly schedule as topics: the reviewed ``weeks`` of a confirmed syllabus,
    whose text is its parsed JSON, else the "Week N: topic, topic" lines of plain text."""
    reviewed = _reviewed_weeks(raw_text)
    if reviewed is not None:
        return reviewed
    nodes = []
    for line in raw_text.splitlines():
        match = _WEEK_LINE.search(line.strip())
        if not match:
            continue
        week = int(match.group(1))
        for part in re.split(r"[,;|]", match.group(2)):
            title = part.strip(" .")
            if title:
                nodes.append(NodeSpec("topic", title, week=week))
    return nodes


def _reviewed_weeks(raw_text: str, *, keep_hidden: bool = False) -> list[NodeSpec] | None:
    """One topic per reviewed topic, as the learner approved it; None for plain text.

    Confirming a syllabus stores its parsed JSON as the text (``parse_syllabus``), with
    ``weeks`` as ``[{"week": 1, "topics": ["..."]}, ...]``. The text is learner input, so
    malformed entries are skipped rather than trusted.
    """
    if not raw_text.lstrip().startswith("{"):
        return None
    try:
        parsed = json.loads(raw_text)
    except ValueError:
        return None
    weeks = parsed.get("weeks") if isinstance(parsed, dict) else None
    if not isinstance(weeks, list):
        return None
    nodes = []
    for row in weeks:
        week = integer(row.get("week")) if isinstance(row, dict) else None
        topics = row.get("topics") if week and week > 0 else None
        # topic_details[i] belongs to topics[i]; a topic the learner hid gets no study node.
        details = row.get("topic_details") if week and week > 0 else None
        for index, title in enumerate(topics if isinstance(topics, list) else ()):
            detail = details[index] if isinstance(details, list) and index < len(details) else None
            hidden = isinstance(detail, dict) and detail.get("hidden") is True
            if isinstance(title, str) and title.strip() and (keep_hidden or not hidden):
                custom = isinstance(detail, dict) and detail.get("origin") == "user_custom"
                origin = "user_custom" if custom else "syllabus"
                nodes.append(NodeSpec("topic", title.strip(), week=week, origin=origin))
    return nodes


def link_outcomes(titles: Iterable[str], outcomes: Mapping[str, str]) -> dict[str, list[str]]:
    """Topic title -> ids of the learning outcomes (id -> text) it serves.

    A topic named after an outcome (a syllabus without a weekly schedule) serves that
    one. A weekly schedule does not say which outcome each week serves, so a scheduled
    topic serves the outcomes it shares at least ``MIN_SHARED_TERMS`` terms with
    ("Solution Ladder" in both the week and the outcome).
    """
    outcome_terms = {outcome_id: _terms(text) for outcome_id, text in outcomes.items()}
    linked = {}
    for title in titles:
        named = [outcome_id for outcome_id, text in outcomes.items() if text == title]
        terms = _terms(title)
        linked[title] = named or [
            outcome_id
            for outcome_id, shared in outcome_terms.items()
            if len(terms & shared) >= MIN_SHARED_TERMS
        ]
    return linked


def _terms(text: str) -> set[str]:
    """Content words as catalog matching sees them: normalized, plurals folded."""
    return {
        stem(word)
        for word in normalize(text).split()
        if word.isalpha() and len(word) >= MIN_TERM_LETTERS and word not in FUNCTION_WORDS
    }


def link(specs: list[NodeSpec]) -> list[NodeSpec]:
    """Give every node a new id and a duration; a milestone without ``covers`` covers
    all topics before it. Ids are never taken from the client."""
    linked: list[NodeSpec] = []
    topics: list[str] = []
    for spec in specs:
        covers = spec.covers
        if covers is None and spec.kind == "milestone":
            covers = list(topics)
        node = replace(spec, id=str(uuid4()), covers=covers,
                       duration_minutes=spec.duration_minutes or DEFAULT_MINUTES[spec.kind])
        linked.append(node)
        if node.kind == "topic":
            topics.append(node.id)
    return linked


def decode_covers(value: str | None) -> list[str]:
    """Stored covers are a JSON list; a client may also send "n1, n2"."""
    raw = (value or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return [part.strip() for part in raw.split(",") if part.strip()]
    return [str(item) for item in parsed] if isinstance(parsed, list) else [str(parsed)]


def _to_date(value: datetime | date | str | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            if len(text) == 10 and text[4] == "-" and text[7] == "-":
                return date.fromisoformat(text)
            dt = datetime.fromisoformat(text)
            return dt.astimezone(UTC).date() if dt.tzinfo else dt.date()
        except ValueError:
            return None
    return None


def resolve_week(
    week: int | None,
    *,
    due_date: datetime | date | str | None = None,
    term_start: datetime | date | str | None = None,
    topic_weeks: Iterable[int | None] = (),
    is_milestone: bool = True,
) -> int | None:
    """Resolve an effective study week without ever defaulting unweeked nodes to Week 1."""
    if week is not None and week >= 1:
        return int(week)
    due = _to_date(due_date)
    start = _to_date(term_start)
    if due is not None and start is not None:
        if due < start:
            return None
        return ((due - start).days // 7) + 1
    if is_milestone:
        last_topic = max((int(w) for w in topic_weeks if w is not None and w >= 1), default=None)
        if last_topic is not None:
            return last_topic + 1
    return None


def task_due_at(
    due_at: datetime | None,
    week: int | None,
    now: datetime,
    *,
    resolved_week: int | None = None,
    fallback_week: int | None = None,
) -> datetime | None:
    """A node's own deadline, else the end of its week (or resolved_week) counted from ``now``."""
    if due_at is not None:
        return due_at
    effective_week = (
        week
        if week is not None and week >= 1
        else (
            resolved_week
            if resolved_week is not None and resolved_week >= 1
            else fallback_week
        )
    )
    if effective_week is None or effective_week < 1:
        return None
    return now + WEEK * effective_week


def task_release_at(
    week: int | None,
    due_at: datetime | None,
    *,
    resolved_week: int | None = None,
) -> datetime | None:
    """A node with a week opens at the start of that week, one week before its
    deadline (spec 10.3.1); a node without a week can start at once."""
    if due_at is None:
        return None
    effective_week = week if week is not None and week >= 1 else resolved_week
    return due_at - WEEK if effective_week else None


def prerequisites(nodes: list[Any]) -> dict[str, list[str]]:
    """Milestone id -> the topic ids it covers, which must be studied first.

    Accepts NodeSpec or stored rows (``covers`` as JSON text). Only topics count, so
    a milestone never waits on another milestone and the graph cannot have a cycle.
    """
    topics = {node.id for node in nodes if node.kind == "topic"}
    needs = {}
    for node in nodes:
        if node.kind != "milestone":
            continue
        covers = node.covers
        if isinstance(covers, str):
            covers = decode_covers(covers)
        needs[node.id] = [topic for topic in covers or [] if topic in topics]
    return needs
