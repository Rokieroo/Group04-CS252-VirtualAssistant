"""Build a roadmap graph from normalized topics and syllabus milestones (spec 10.1).

The builder is deliberately pure: it accepts plain values, an optional LLM client and
an injectable ``now``. That keeps the API, CLI and tests on one code path while no
network call happens unless a client is passed in.

Strict prerequisite edges come from ``prompts/prereq_v1.txt``. The prompt answer is
validated, filtered at ``confidence >= 0.6`` and repaired with Tarjan SCC before the
Kahn order is returned, so a bad LLM answer can never make the roadmap unusable.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

from app.concepts import TopicIn, comparison_key, normalize_topics, slugify
from app.llm import LLMClient, RetryableError
from app.llm.blocks import BLOCKS
from app.roadmap.duration import (
    BLOOM_WEIGHT,
    allocate_durations,
    weekly_minutes,
    within_term,
)
from app.roadmap.graph import Edge, find_cycles, node_key, topological_sort
from app.roadmap.nodes import NodeSpec, decode_covers, link_outcomes, resolve_week
from app.roadmap.prereq_rules import infer_prerequisites, week_sort_key
from app.syllabus import AssessmentItem
from app.syllabus.parse import integer, text

log = logging.getLogger("app.roadmap")

PROMPTS = Path(__file__).parent / "prompts"
PREREQ_PROMPT = "prereq_v1"
STRICT_CONFIDENCE = 0.6
WEEK = timedelta(days=7)

PREREQ_SCHEMA = {
    "type": "object",
    "properties": {
        "prerequisites": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "parent_slug": {"type": "string"},
                    "child_slug": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "reason": {"type": "string"},
                },
                "required": ["parent_slug", "child_slug", "confidence"],
            },
        }
    },
    "required": ["prerequisites"],
}


@dataclass(frozen=True)
class Roadmap:
    """A built roadmap: nodes, accepted edges and the repair history."""

    nodes: list[NodeSpec]
    edges: list[Edge]
    order: list[str]
    errors: list[str]
    cycles: list[Edge]
    removed_edges: list[Edge]
    # Strict edges below STRICT_CONFIDENCE: shown as suggestions, never enforced.
    suggested_edges: list[Edge] = field(default_factory=list)
    prereq_fallback_reason: str | None = None

    @property
    def topics(self) -> list[NodeSpec]:
        return [node for node in self.nodes if node.kind == "topic"]

    @property
    def milestones(self) -> list[NodeSpec]:
        return [node for node in self.nodes if node.kind == "milestone"]

    def edges_of(self, kind: str) -> list[Edge]:
        return [edge for edge in self.edges if edge.kind == kind]


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}.txt").read_text(encoding="utf-8")


def _as_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day)
    else:
        try:
            moment = datetime.fromisoformat(str(value).strip())
        except ValueError:
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _topic_value(topic: Any, key: str, default: Any = None) -> Any:
    if isinstance(topic, dict):
        return topic.get(key, default)
    return getattr(topic, key, default)


def _topic_rows(topics: Iterable[Any]) -> list[dict[str, Any]]:
    """Normalize topics through #50, keeping the builder-only metadata."""
    pending: list[TopicIn] = []
    extras: list[dict[str, Any]] = []
    for topic in topics:
        if isinstance(topic, TopicIn):
            title, week = topic.title, topic.week
            source_page, summary = topic.source_page, topic.summary
            slug = ""
        else:
            title = text(
                _topic_value(topic, "title")
                or _topic_value(topic, "description")
                or _topic_value(topic, "name")
            ) or "Untitled"
            week = integer(_topic_value(topic, "week"))
            source_page = _topic_value(topic, "source_page")
            summary = text(_topic_value(topic, "summary")) or ""
            slug = text(_topic_value(topic, "slug")) or ""
        pending.append(TopicIn(title, week, source_page, summary))
        extras.append(
            {
                "slug": slug,
                "week": week,
                "difficulty": integer(_topic_value(topic, "difficulty")) or 1,
                "bloom_level": text(_topic_value(topic, "bloom_level")) or "understand",
                "due_at": _as_datetime(_topic_value(topic, "due_at")),
                "aliases": list(_topic_value(topic, "aliases", ()) or ()),
                "clo_codes": list(_topic_value(topic, "clo_codes", ()) or ()),
            }
        )

    normalized = normalize_topics(pending)
    title_extras: dict[str, dict[str, Any]] = {}
    for item, extra in zip(pending, extras, strict=True):
        key = comparison_key(item.title)
        current = title_extras.get(key)
        # Normalization keeps the earliest duplicate, so keep its metadata too.
        if current is None or (
            extra["week"] is not None
            and (current["week"] is None or int(extra["week"]) < int(current["week"]))
        ):
            title_extras[key] = extra

    used: set[str] = set()
    rows = []
    for item in normalized:
        extra = title_extras.get(comparison_key(item["title"]), {})
        slug = extra.get("slug") or item["slug"]
        if slug in used:
            slug = item["slug"]
        base, suffix = slug, 2
        while slug in used:
            slug = f"{base}-{suffix}"
            suffix += 1
        used.add(slug)
        rows.append(
            {
                **item,
                "slug": slug,
                "difficulty": min(3, max(1, int(extra.get("difficulty") or 1))),
                "bloom_level": extra.get("bloom_level") or "understand",
                "due_at": extra.get("due_at"),
                "aliases": extra.get("aliases") or [],
                "clo_codes": extra.get("clo_codes") or [],
            }
        )
    return rows


def _coerce_milestone(milestone: Any) -> dict[str, Any]:
    if isinstance(milestone, AssessmentItem):
        title, week = milestone.name, milestone.due_week
        due_at, covers = None, None
    else:
        title = text(
            _topic_value(milestone, "title")
            or _topic_value(milestone, "name")
            or _topic_value(milestone, "description")
        ) or "Milestone"
        week = integer(
            _topic_value(milestone, "week") or _topic_value(milestone, "due_week")
        )
        due_at = _as_datetime(_topic_value(milestone, "due_at"))
        covers = _topic_value(milestone, "covers")
        if isinstance(covers, str):
            covers = decode_covers(covers)
    return {
        "title": title,
        "week": week,
        "due_at": due_at,
        "covers": list(covers) if covers else None,
    }


def _milestone_id(title: str, week: int | None) -> str:
    slug = slugify(title) or "milestone"
    return f"milestone-{week}-{slug}" if week else f"milestone-{slug}"


def _unique_id(base: str, used: set[str]) -> str:
    candidate, suffix = base, 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _resolve_topic(value: Any, by_id: dict[str, NodeSpec]) -> list[str]:
    """Resolve an explicit cover value to one or more topic ids."""
    raw = str(value).strip()
    candidates = [raw, raw.strip('"').strip("'")]
    for candidate in candidates:
        if candidate in by_id:
            return [candidate]
    slug = slugify(raw)
    if slug in by_id:
        return [slug]
    for node in by_id.values():
        if node.slug == raw or node.slug == slug:
            return [node.id]
    return [
        node.id
        for node in by_id.values()
        if comparison_key(node.title) == comparison_key(raw)
    ]


def _milestone_sort_key(item: dict[str, Any]) -> tuple[int, int, float, int]:
    """Chronological milestone order: pre-term dated -> weeked/resolved -> truly undated."""
    eff_week = item.get("week") if item.get("week") is not None else item.get("resolved_week")
    if eff_week is not None:
        return (1, int(eff_week), 0.0, int(item["index"]))
    due_at = item.get("due_at")
    if due_at is not None:
        return (0, 0, due_at.timestamp(), int(item["index"]))
    return (2, 0, 0.0, int(item["index"]))


def _assign_covers(
    topics: list[NodeSpec], milestones: list[dict[str, Any]]
) -> dict[str, list[str]]:
    by_id = {topic.id: topic for topic in topics}
    ids = list(by_id)
    covered: dict[str, list[str]] = {}
    assigned: set[str] = set()
    previous_week = 0

    for milestone in sorted(milestones, key=_milestone_sort_key):
        explicit = milestone["covers"]
        eff_week = (
            milestone.get("week")
            if milestone.get("week") is not None
            else milestone.get("resolved_week")
        )
        if explicit:
            found: list[str] = []
            for value in explicit:
                for topic_id in _resolve_topic(value, by_id):
                    if topic_id not in found:
                        found.append(topic_id)
            covered[milestone["id"]] = found
            assigned.update(found)
        elif eff_week is None and milestone.get("due_at") is not None:
            found = [
                topic.id
                for topic in topics
                if topic.id not in assigned
                and topic.due_at is not None
                and topic.due_at <= milestone["due_at"]
            ]
            covered[milestone["id"]] = found
            assigned.update(found)
        elif eff_week is None:
            if previous_week > 0:
                found = [
                    topic.id for topic in topics
                    if topic.id not in assigned
                    and (topic.week is None or topic.week > previous_week)
                ]
            else:
                found = [topic_id for topic_id in ids if topic_id not in assigned]
            covered[milestone["id"]] = found
        else:
            found = [
                topic.id for topic in topics
                if topic.id not in assigned
                and previous_week < (topic.week or 1) <= eff_week
            ]
            covered[milestone["id"]] = found
            assigned.update(found)
            previous_week = max(previous_week, eff_week)
        if eff_week is not None:
            previous_week = max(previous_week, eff_week)
    return covered


def _coerce_edge(edge: Any) -> Edge | None:
    if isinstance(edge, Edge):
        return edge
    if isinstance(edge, dict):
        parent = edge.get("parent_slug") or edge.get("parent") or edge.get("source")
        child = edge.get("child_slug") or edge.get("child") or edge.get("target")
        if not parent or not child:
            return None
        kind = str(edge.get("kind") or edge.get("type") or "strict")
        return Edge(
            parent=str(parent),
            child=str(child),
            kind=kind,
            confidence=_confidence(edge.get("confidence", 1.0)),
            reason=str(edge.get("reason") or ""),
        )
    if isinstance(edge, (tuple, list)):
        if len(edge) < 2:
            return None
        kind, confidence = "strict", 1.0
        if len(edge) > 2 and isinstance(edge[2], (int, float)):
            confidence = _confidence(edge[2])
        elif len(edge) > 2:
            kind = str(edge[2])
            if len(edge) > 3:
                confidence = _confidence(edge[3])
        return Edge(str(edge[0]), str(edge[1]), kind, confidence)
    parent = getattr(edge, "parent", None) or getattr(edge, "source", None)
    child = getattr(edge, "child", None) or getattr(edge, "target", None)
    if not parent or not child:
        return None
    return Edge(
        parent=str(parent),
        child=str(child),
        kind=str(getattr(edge, "kind", "strict") or "strict"),
        confidence=_confidence(getattr(edge, "confidence", 1.0)),
        reason=str(getattr(edge, "reason", "") or ""),
    )


def _confidence(value: Any) -> float:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def _parse_prerequisites_checked(
    answer: str,
    valid_slugs: Iterable[str],
    *,
    aliases: dict[str, str] | None = None,
) -> tuple[list[Edge], bool]:
    """Validate an LLM answer, returning ``(edges, valid_json)``."""
    try:
        data = json.loads(answer)
    except (TypeError, ValueError):
        return [], False
    if isinstance(data, dict):
        rows = next(
            (data[key] for key in ("prerequisites", "relationships", "edges") if data.get(key) is not None),
            None,
        )
        if not isinstance(rows, list):
            return [], False
    elif isinstance(data, list):
        rows = data
    else:
        return [], False

    valid = set(valid_slugs)
    canonical = {slug: slug for slug in valid}
    canonical.update({slugify(slug): slug for slug in valid})
    by_key = {comparison_key(slug): slug for slug in valid if comparison_key(slug)}
    if aliases:
        for raw_alias, target_slug in aliases.items():
            if target_slug not in valid:
                continue
            alias_slug = slugify(raw_alias)
            if alias_slug and alias_slug not in canonical:
                canonical[alias_slug] = target_slug
            alias_key = comparison_key(raw_alias)
            if alias_key and alias_key not in by_key:
                by_key[alias_key] = target_slug

    def _resolve_slug(raw: str) -> str:
        return (
            canonical.get(raw)
            or by_key.get(comparison_key(raw))
            or canonical.get(slugify(raw))
            or ""
        )

    found: dict[tuple[str, str], Edge] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        parent = _resolve_slug(str(row.get("parent_slug") or row.get("parent") or "").strip())
        child = _resolve_slug(str(row.get("child_slug") or row.get("child") or "").strip())
        if not parent or not child or parent == child:
            continue
        confidence = _confidence(row.get("confidence", 0.0))
        edge = Edge(
            parent=parent,
            child=child,
            kind="strict",
            confidence=confidence,
            reason=str(row.get("reason") or "").strip()[:240],
        )
        pair = (parent, child)
        if pair not in found or confidence > found[pair].confidence:
            found[pair] = edge
    return list(found.values()), True


def parse_prerequisites(
    answer: str,
    valid_slugs: Iterable[str],
    *,
    aliases: dict[str, str] | None = None,
) -> list[Edge]:
    """Validate an LLM answer, dropping unknown topics, self-loops, and bidirectional ties.

    Confidence is clamped to 0..1 here; the 0.6 threshold is a builder decision so
    callers can inspect weaker proposals during review. ``aliases`` optionally maps
    normalized titles/aliases to canonical slugs so edges referencing topic titles
    instead of slugs are recovered cleanly.
    """
    return _parse_prerequisites_checked(answer, valid_slugs, aliases=aliases)[0]


def remove_transitive_edges(
    edges: Iterable[Edge],
    *,
    min_confidence: float = STRICT_CONFIDENCE,
) -> list[Edge]:
    """Drop redundant transitive strict edges (``u -> v`` when ``u -> ... -> v`` exists).

    Only strict edges with ``confidence >= min_confidence`` participate in transitive
    reachability, because weaker edges are suggestions rather than enforced prerequisites.
    Soft edges and below-threshold suggestion edges are preserved unchanged.

    The qualifying enforced strict subgraph must be acyclic (a DAG); raises
    ``ValueError`` if a cycle is detected.
    """
    edge_list = list(edges)
    enforced = [e for e in edge_list if e.kind == "strict" and e.confidence >= min_confidence]
    if not enforced:
        return edge_list

    adjacency: dict[str, set[str]] = {}
    indegree: dict[str, int] = {}
    for edge in enforced:
        indegree.setdefault(edge.parent, 0)
        indegree.setdefault(edge.child, 0)
        targets = adjacency.setdefault(edge.parent, set())
        if edge.child not in targets:
            targets.add(edge.child)
            indegree[edge.child] += 1

    # Kahn's algorithm: transitive reduction is only well-defined on a DAG.
    queue = [node for node, deg in indegree.items() if deg == 0]
    visited_count = 0
    while queue:
        node = queue.pop()
        visited_count += 1
        for nxt in adjacency.get(node, ()):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited_count != len(indegree):
        raise ValueError("remove_transitive_edges requires an acyclic enforced strict subgraph")

    if len(enforced) < 3:
        return edge_list

    def _reachable_indirectly(start: str, target: str) -> bool:
        stack = [nxt for nxt in adjacency.get(start, ()) if nxt != target]
        visited = set(stack)
        while stack:
            current = stack.pop()
            if current == target:
                return True
            for nxt in adjacency.get(current, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        return False

    kept: list[Edge] = []
    for edge in edge_list:
        if (
            edge.kind == "strict"
            and edge.confidence >= min_confidence
            and _reachable_indirectly(edge.parent, edge.child)
        ):
            continue
        kept.append(edge)
    return kept


def _resolve_bidirectional_edges(
    edges: list[Edge],
    weeks: dict[str, int],
    order: dict[str, int],
) -> list[Edge]:
    """When both ``(u, v)`` and ``(v, u)`` appear, keep only the stronger/earlier direction."""
    by_pair = {(e.parent, e.child): e for e in edges}
    dropped: set[tuple[str, str]] = set()
    for (u, v), edge_uv in list(by_pair.items()):
        if (u, v) in dropped or (v, u) not in by_pair:
            continue
        edge_vu = by_pair[(v, u)]
        score_uv = (edge_uv.confidence, -weeks[u], -order[u])
        score_vu = (edge_vu.confidence, -weeks[v], -order[v])
        if score_uv >= score_vu:
            dropped.add((v, u))
        else:
            dropped.add((u, v))
    return [e for e in edges if (e.parent, e.child) not in dropped]


def _drop_strict_cycles(
    edges: list[Edge], slugs: list[str], *, min_confidence: float = STRICT_CONFIDENCE
) -> list[Edge]:
    """Remove lowest-confidence edges from any cycle among enforced strict edges."""
    enforced = [e for e in edges if e.kind == "strict" and e.confidence >= min_confidence]
    other = [e for e in edges if not (e.kind == "strict" and e.confidence >= min_confidence)]
    remaining = list(enforced)
    for _ in range(len(remaining) + 1):
        cycle_edges = find_cycles(slugs, remaining)
        if not cycle_edges:
            break
        victim = min(cycle_edges, key=lambda edge: (edge.confidence, edge.parent, edge.child))
        remaining = [
            e for e in remaining if (e.parent, e.child) != (victim.parent, victim.child)
        ]
    return remaining + other


def propose_prerequisites(
    llm: LLMClient,
    topics: Iterable[Any],
    *,
    min_confidence: float = 0.0,
) -> list[Edge]:
    """Ask the configured LLM for strict prerequisite edges and post-process into a clean DAG.

    Bad JSON, network errors and quota failures are logged and become ``[]``. The
    roadmap still works with week-order edges, which is the required fallback.
    """
    return propose_prerequisites_outcome(llm, topics, min_confidence=min_confidence)[0]


def _build_alias_map(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Register topic titles before aliases, dropping aliases shared across topics."""
    alias_map: dict[str, str] = {}
    canonical_keys: dict[str, set[str]] = {}

    def _norm(name: str) -> str:
        return comparison_key(name) or slugify(name)

    for row in rows:
        for name in (row["slug"], row["title"]):
            key = _norm(name) if name else ""
            if key:
                canonical_keys.setdefault(key, set()).add(row["slug"])
    for row in rows:
        title = row["title"]
        if title and len(canonical_keys.get(_norm(title), set())) == 1:
            alias_map.setdefault(title, row["slug"])

    alias_owners: dict[str, set[str]] = {}
    for row in rows:
        for alias in row["aliases"]:
            key = _norm(alias) if alias else ""
            if key:
                alias_owners.setdefault(key, set()).add(row["slug"])

    for row in rows:
        for alias in row["aliases"]:
            if not alias:
                continue
            key = _norm(alias)
            if not key:
                continue
            if len(alias_owners.get(key, set())) > 1 or (canonical_keys.get(key, set()) - {row["slug"]}):
                continue
            alias_map.setdefault(alias, row["slug"])
    return alias_map


def propose_prerequisites_outcome(
    llm: LLMClient,
    topics: Iterable[Any],
    *,
    min_confidence: float = 0.0,
    reconcile_graph: bool = True,
) -> tuple[list[Edge], str | None]:
    """``propose_prerequisites`` plus why it fell back; ``None`` after a completed call.

    When ``reconcile_graph`` is False, opposing same-week directions and transitive
    shortcuts are preserved so a caller with existing persisted edges can run cycle
    and transitive checks against the combined graph first.
    """
    rows = [
        {
            "slug": node_key(topic),
            "title": str(_topic_value(topic, "title", "") or ""),
            "week": integer(_topic_value(topic, "week")) or 1,
            "summary": str(_topic_value(topic, "summary", "") or ""),
            "aliases": list(_topic_value(topic, "aliases", ()) or ()),
            "clo_codes": list(_topic_value(topic, "clo_codes", ()) or ()),
        }
        for topic in topics
    ]
    if not rows:
        return [], "no_topics"

    def _format_row(row: dict[str, Any]) -> str:
        meta: list[str] = []
        if row["clo_codes"]:
            meta.append("CLOs: " + ", ".join(str(c) for c in row["clo_codes"]))
        if row["aliases"]:
            meta.append("aliases: " + ", ".join(str(a) for a in row["aliases"][:4]))
        if row["summary"]:
            meta.append(row["summary"])
        return f"{row['slug']} | {row['title']} | week {row['week']} | {'; '.join(meta)}"

    listing = "\n".join(_format_row(row) for row in rows)
    try:
        answer = llm.complete(
            BLOCKS.wrap("candidates", listing),
            system=_prompt(PREREQ_PROMPT),
            json_schema=PREREQ_SCHEMA,
            max_tokens=4096,
            temperature=0.0,
        ).text
    except (RetryableError, ValueError, TypeError) as exc:
        from app.llm.telemetry import classify_llm_error, warn_live_fallback

        log.warning("roadmap: prerequisite prompt failed: %s", exc)
        reason = classify_llm_error(exc)
        warn_live_fallback("roadmap_edges", reason, error=type(exc).__name__)
        return [], reason

    weeks = {row["slug"]: row["week"] for row in rows}
    order = {row["slug"]: idx for idx, row in enumerate(rows)}
    alias_map = _build_alias_map(rows)

    edges, valid_json = _parse_prerequisites_checked(answer, list(weeks), aliases=alias_map)
    if not valid_json:
        from app.llm.telemetry import warn_live_fallback

        log.warning("roadmap: prerequisite response was invalid JSON")
        warn_live_fallback("roadmap_edges", "invalid_json")
        return [], "invalid_json"
    # 1. Drop backward edges from later weeks to earlier weeks.
    # The caller's cutoff applies first, so a weaker path cannot make a qualifying
    # direct edge look redundant in step 4.
    edges = [
        edge
        for edge in edges
        if weeks[edge.parent] <= weeks[edge.child] and edge.confidence >= min_confidence
    ]
    if not reconcile_graph:
        return edges, None
    # 2. Resolve bidirectional conflicts (same-week A<->B) deterministically.
    edges = _resolve_bidirectional_edges(edges, weeks, order)
    # 3. Guarantee an acyclic strict subgraph before transitive reduction.
    edges = _drop_strict_cycles(edges, list(weeks))
    # 4. Drop redundant transitive shortcuts among enforced strict edges.
    return remove_transitive_edges(edges, min_confidence=STRICT_CONFIDENCE), None


def _soft_edges(topics: list[NodeSpec]) -> list[Edge]:
    """Connect the last topic of a week to the first topic of the next week."""
    weeks = sorted({topic.week for topic in topics if topic.week is not None})
    result = []
    for earlier, later in pairwise(weeks):
        left = [topic for topic in topics if (topic.week or 1) == earlier]
        right = [topic for topic in topics if (topic.week or 1) == later]
        if left and right:
            result.append(
                Edge(
                    parent=left[-1].id,
                    child=right[0].id,
                    kind="soft",
                    confidence=1.0,
                    reason=f"week {earlier} -> week {later}",
                )
            )
    return result


def _dedupe_edges(edges: list[Edge]) -> list[Edge]:
    """Keep one edge per pair; a strict prerequisite wins over the soft week edge."""
    result: dict[tuple[str, str], Edge] = {}
    for edge in edges:
        pair = (edge.parent, edge.child)
        current = result.get(pair)
        if current is None or (current.kind == "soft" and edge.kind == "strict"):
            result[pair] = edge
    return list(result.values())


def _repair_cycles(
    nodes: list[NodeSpec], edges: list[Edge]
) -> tuple[list[Edge], list[Edge], list[Edge], list[str]]:
    """Remove one edge per cycle, preferring the least confident strict edge."""
    cycles: list[Edge] = []
    removed: list[Edge] = []
    errors: list[str] = []
    remaining = list(edges)
    for _ in range(len(edges) + 1):
        found = find_cycles(nodes, remaining)
        if not found:
            break
        for edge in found:
            if edge not in cycles:
                cycles.append(edge)
        candidates = [edge for edge in found if edge.kind == "strict"] or found
        victim = min(candidates, key=lambda edge: (edge.confidence, edge.parent, edge.child))
        remaining = [
            edge
            for edge in remaining
            if (edge.parent, edge.child) != (victim.parent, victim.child)
        ]
        removed.append(victim)
        errors.append(
            f"removed {victim.kind} edge {victim.parent} -> {victim.child} "
            f"to break a dependency cycle"
        )
    if find_cycles(nodes, remaining):
        errors.append("dependency cycle could not be repaired")
    return remaining, cycles, removed, errors


def _due_at_for(
    week: int | None, now: datetime, *, resolved_week: int | None = None
) -> datetime | None:
    effective_week = week if week is not None and week >= 1 else resolved_week
    if effective_week is None or effective_week < 1:
        return None
    return now + WEEK * effective_week


def resolve_weekly_budget(
    *,
    weekly_hours: float | None = None,
    credits: float | None = None,
    default_credits: float = 3.0,
) -> int:
    """Resolve weekly self-study budget in minutes from learner hours or course credits."""
    if weekly_hours is not None and not isinstance(weekly_hours, bool):
        hours = float(weekly_hours)
        if math.isfinite(hours) and hours > 0:
            return max(30, round(hours * 60))
    if credits is not None and not isinstance(credits, bool):
        cred = float(credits)
        if math.isfinite(cred) and cred > 0:
            return weekly_minutes(cred)
    return weekly_minutes(default_credits)


def bloom_by_topic_title(
    topic_titles: Iterable[str],
    outcomes: Iterable[Any],
    bloom_weights: Mapping[str, float] = BLOOM_WEIGHT,
) -> dict[str, str]:
    """Map each linked topic title to the highest Bloom level among its learning outcomes."""
    outcome_list = list(outcomes)
    if not outcome_list:
        return {}
    outcome_by_id = {o.id: o for o in outcome_list}
    linked_outcome_ids = link_outcomes(
        topic_titles,
        {o.id: o.description or o.code for o in outcome_list},
    )
    result: dict[str, str] = {}
    for title, oids in linked_outcome_ids.items():
        best_bloom = max(
            (
                (outcome_by_id[oid].bloom_level or "understand").lower()
                for oid in oids
                if oid in outcome_by_id
            ),
            key=lambda b: bloom_weights.get(b, 1.0),
            default=None,
        )
        if best_bloom is not None:
            result[title] = best_bloom
    return result


def allocate_linked_durations(
    linked_specs: list[NodeSpec],
    *,
    explicit_indices: set[int] | frozenset[int] = frozenset(),
    weekly_hours: float | None = None,
    credits: float | None = None,
    term_start: datetime | date | str | None = None,
    outcome_bloom_by_title: dict[str, str] | None = None,
    review_bonus: float = 0.20,
) -> list[NodeSpec]:
    """Allocate weekly study durations to linked topic specs, within one term of self-study.

    Minutes the caller set (``explicit_indices``) are kept as they are, whatever the total.
    """
    if not linked_specs:
        return []
    budget = resolve_weekly_budget(weekly_hours=weekly_hours, credits=credits)
    topic_weeks = [s.week for s in linked_specs if s.kind == "topic" and s.week is not None]
    bloom_map = outcome_bloom_by_title or {}
    topic_specs = [
        replace(s, bloom_level=bloom_map[s.title])
        if s.bloom_level == "understand" and s.title in bloom_map
        else s
        for s in linked_specs
        if s.kind == "topic"
    ]
    milestone_specs = [
        s
        if s.week is not None
        else replace(
            s,
            week=resolve_week(
                s.week,
                due_date=s.due_at,
                term_start=term_start,
                topic_weeks=topic_weeks,
                is_milestone=True,
            ),
        )
        for s in linked_specs
        if s.kind == "milestone"
    ]
    durations = allocate_durations(
        topic_specs,
        weekly_budget=budget,
        milestones=milestone_specs,
        review_bonus=review_bonus,
    )
    if budget > 0:
        for idx, spec in enumerate(linked_specs):
            if spec.kind == "topic" and idx not in explicit_indices:
                durations[spec.id] = max(15, durations.get(spec.id, spec.duration_minutes or 60))
    durations = within_term(durations, credits)
    updated: list[NodeSpec] = []
    for idx, spec in enumerate(linked_specs):
        if spec.kind == "topic" and idx not in explicit_indices:
            allocated = durations.get(spec.id, spec.duration_minutes or 60)
            updated.append(replace(spec, duration_minutes=allocated))
        else:
            updated.append(spec)
    return updated


def build_roadmap(
    topics: Iterable[Any],
    milestones: Iterable[Any] | None = None,
    llm: LLMClient | None = None,
    *,
    credits: float = 3,
    weekly_hours: float | None = None,
    weekly_budget: int | None = None,
    prereq_edges: Iterable[Any] | None = None,
    use_canonical_rules: bool = True,
    account_level: str | None = None,
    now: datetime | None = None,
    term_start: datetime | None = None,
    review_bonus: float = 0.20,
    milestone_buffer_days: int = 0,
) -> Roadmap:
    """Create topic/milestone nodes, week and prerequisite edges, durations and dates.

    ``topics`` may be the dictionaries returned by ``normalize_topics`` (#50), plain
    ``TopicIn`` objects or ``NodeSpec`` rows. ``milestones`` may be assessments from
    the syllabus, dictionaries or node specs. ``llm`` is optional: without it only
    deterministic week-order edges are created.
    """
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    moment = moment.astimezone(UTC)
    effective_term_start = _as_datetime(term_start) or moment

    rows = _topic_rows(topics)
    used_ids: set[str] = set()
    topic_nodes: list[NodeSpec] = []
    for row in rows:
        due_at = row["due_at"] or _due_at_for(row["week"], moment)
        topic_nodes.append(
            NodeSpec(
                kind="topic",
                title=row["title"],
                week=row["week"],
                due_at=due_at,
                id=_unique_id(row["slug"], used_ids),
                slug=row["slug"],
                difficulty=row["difficulty"],
                bloom_level=row["bloom_level"],
            )
        )
    by_id = {topic.id: topic for topic in topic_nodes}

    topic_weeks = [topic.week for topic in topic_nodes if topic.week is not None]
    milestone_rows = []
    for index, milestone in enumerate(milestones or []):
        item = _coerce_milestone(milestone)
        item["index"] = index
        item["resolved_week"] = resolve_week(
            item["week"],
            due_date=item["due_at"],
            term_start=effective_term_start,
            topic_weeks=topic_weeks,
            is_milestone=True,
        )
        item["id"] = _unique_id(_milestone_id(item["title"], item["week"]), used_ids)
        milestone_rows.append(item)

    covers = _assign_covers(topic_nodes, milestone_rows)
    milestone_nodes: list[NodeSpec] = []

    for item in sorted(milestone_rows, key=_milestone_sort_key):
        due_at = item["due_at"] or _due_at_for(
            item["week"], moment, resolved_week=item["resolved_week"]
        )
        covered = covers.get(item["id"], [])
        if due_at is not None:
            for topic_id in covered:
                topic = by_id.get(topic_id)
                if topic is None or topic.due_at is None:
                    continue
                latest = due_at - timedelta(days=max(0, milestone_buffer_days))
                if topic.due_at > latest:
                    topic = replace(topic, due_at=latest)
                    by_id[topic_id] = topic
                    topic_nodes = [topic if node.id == topic_id else node for node in topic_nodes]
        milestone_nodes.append(
            NodeSpec(
                kind="milestone",
                title=item["title"],
                week=item["week"],
                due_at=due_at,
                covers=covered,
                id=item["id"],
                slug=slugify(item["title"]) or "milestone",
            )
        )

    nodes = topic_nodes + milestone_nodes
    edges = _soft_edges(topic_nodes)
    prereq_fallback_reason: str | None = None
    if prereq_edges is not None:
        proposed = list(prereq_edges)
    else:
        prompt_rows = [
            {
                "id": node.id,
                "title": node.title,
                "week": node.week,
                "summary": row.get("summary") or "",
                "aliases": row["aliases"],
                "clo_codes": row["clo_codes"],
            }
            for node, row in zip(topic_nodes, rows, strict=True)
        ]
        rule_edges = (
            infer_prerequisites(
                prompt_rows,
                min_confidence=STRICT_CONFIDENCE,
                reconcile_graph=False,
                account_level=account_level,
            )
            if use_canonical_rules
            else []
        )
        llm_edges: list[Edge] = []
        if llm is not None:
            # Prompt rows keep the node ids plus the aliases and CLO codes that NodeSpec
            # drops, so an alias-only reply such as "BFS" still resolves.
            llm_edges, prereq_fallback_reason = propose_prerequisites_outcome(
                llm,
                prompt_rows,
                reconcile_graph=False,
            )
        combined: dict[tuple[str, str], Edge] = {}
        for edge in (*rule_edges, *llm_edges):
            pair = (edge.parent, edge.child)
            existing = combined.get(pair)
            if existing is None or edge.confidence > existing.confidence:
                combined[pair] = edge
        if combined:
            weeks_map = {node.id: week_sort_key(node.week) for node in topic_nodes}
            order_map = {node.id: idx for idx, node in enumerate(topic_nodes)}
            reconciled = _resolve_bidirectional_edges(
                list(combined.values()), weeks_map, order_map
            )
            reconciled = _drop_strict_cycles(reconciled, list(weeks_map))
            proposed = remove_transitive_edges(reconciled, min_confidence=STRICT_CONFIDENCE)
        else:
            proposed = []
    suggested_edges: list[Edge] = []
    for raw in proposed:
        edge = _coerce_edge(raw)
        if edge is None or edge.parent not in by_id or edge.child not in by_id                 or edge.parent == edge.child:
            continue
        if edge.kind == "strict" and edge.confidence < STRICT_CONFIDENCE:
            suggested_edges.append(edge)  # the learner confirms it on the graph (#97)
            continue
        edges.append(edge)
    edges = _dedupe_edges(edges)
    edges, cycles, removed, errors = _repair_cycles(nodes, edges)

    # Review time goes to the week before each milestone's effective week, resolved ones included.
    resolved_of = {row["id"]: row["resolved_week"] for row in milestone_rows}
    effective_weekly_budget = (
        weekly_budget
        if weekly_budget is not None
        else (
            resolve_weekly_budget(weekly_hours=weekly_hours, credits=credits)
            if weekly_hours is not None
            else weekly_minutes(credits)
        )
    )
    durations = allocate_durations(
        topic_nodes,
        weekly_budget=effective_weekly_budget,
        milestones=[
            node if node.week is not None else replace(node, week=resolved_of.get(node.id))
            for node in milestone_nodes
        ],
        review_bonus=review_bonus,
    )
    durations = within_term(durations, credits)
    topic_nodes = [
        replace(node, duration_minutes=durations.get(node.id, 0)) for node in topic_nodes
    ]
    milestone_nodes = [
        replace(node, duration_minutes=durations.get(node.id, 0)) for node in milestone_nodes
    ]
    nodes = topic_nodes + milestone_nodes
    return Roadmap(
        nodes=nodes,
        edges=edges,
        order=topological_sort(nodes, edges),
        errors=errors,
        cycles=cycles,
        removed_edges=removed,
        suggested_edges=suggested_edges,
        prereq_fallback_reason=prereq_fallback_reason,
    )


build = build_roadmap
