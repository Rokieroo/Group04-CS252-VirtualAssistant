"""Deterministic canonical prerequisite rules for roadmap DAGs (Issue #438).

Loads ``data/catalog/prerequisites.yaml`` alongside ``data/catalog/subjects.yaml``
and projects verified curriculum prerequisite edges onto a course's extracted
topics—producing a rich, branching prerequisite DAG offline without requiring
an LLM.

Pure domain logic (ADR 003): no FastAPI, Starlette, or ORM imports.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.catalog.taxonomy import normalize as normalize_text
from app.catalog.taxonomy import subjects as taxonomy_subjects
from app.roadmap.graph import Edge, find_cycles, node_key
from app.syllabus.parse import integer

PATH = Path(__file__).resolve().parents[3] / "data/catalog/prerequisites.yaml"
UNSCHEDULED_WEEK_SORT_KEY = 10**9


def week_sort_key(week: int | None) -> int:
    """Sort dated weeks ascending and place unscheduled (``None``) nodes last."""
    return week if week is not None else UNSCHEDULED_WEEK_SORT_KEY

# Generic schedule/admin aliases from subjects.yaml that should not trigger
# canonical prerequisite matches on their own.
_IGNORED_PHRASES = frozenset(
    {
        "orientation",
        "review",
        "overview",
        "introduction",
        "project",
        "exam",
        "test",
        "quiz",
        "lab",
        "practice",
        "assignment",
    }
)

_CS_ROOTS = frozenset({"ct", "prog", "ds", "db", "os", "net", "se", "ai", "ml", "sec", "cloud"})
_CS_PREFIXES = tuple(f"{root}." for root in sorted(_CS_ROOTS))

# Short single-word aliases that frequently appear inside non-CS or Vietnamese
# K-12 topic titles (e.g. "Hàm bậc hai", "Decision Tree", "Tech Stack").
# Require both an exact normalized topic/alias match and CS roadmap context.
_AMBIGUOUS_CS_PHRASES = frozenset({"ham", "heap", "tree", "stack", "loop"})


def _is_cs_concept(concept_id: str) -> bool:
    return concept_id in _CS_ROOTS or concept_id.startswith(_CS_PREFIXES)


@dataclass(frozen=True)
class CanonicalConcept:
    """One matchable canonical concept or taxonomy subject."""

    id: str
    subject_id: str | None
    name: str
    name_vi: str
    aliases: tuple[str, ...]
    granular: bool  # True for concepts defined in prerequisites.yaml


@dataclass(frozen=True)
class CanonicalRule:
    """One verified directed prerequisite edge between canonical ids."""

    parent: str
    child: str
    confidence: float
    reason: str


@dataclass(frozen=True)
class PrerequisiteRuleSet:
    """Validated canonical concepts, directed DAG edges, and phrase index."""

    concepts: dict[str, CanonicalConcept]
    edges: tuple[CanonicalRule, ...]
    adjacency: dict[str, tuple[CanonicalRule, ...]]
    phrases: tuple[tuple[str, str, bool], ...]  # (padded_phrase, concept_id, granular)


def _phrase(value: str) -> str:
    """Normalize and space-pad ``value`` with simple English plural stripping."""
    split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(value))
    words = normalize_text(split).split()
    if not words:
        return ""
    stemmed = [w[:-1] if len(w) > 3 and w[-1] == "s" else w for w in words]
    return " " + " ".join(stemmed) + " "


def _raw_phrases(name: str, name_vi: str, aliases: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in (name, name_vi, *aliases):
        if not raw:
            continue
        padded = _phrase(raw)
        core = padded.strip()
        if len(core) < 2 or core in _IGNORED_PHRASES or padded in seen:
            continue
        seen.add(padded)
        out.append(padded)
    return out


def load_prerequisite_rules(path: Path = PATH) -> PrerequisiteRuleSet:
    """Load and validate ``prerequisites.yaml`` against ``subjects.yaml``.

    Raises ``ValueError`` if any ``subject_id`` or edge endpoint is unknown, if
    any duplicate id/edge exists, if confidence is out of ``(0, 1]``, or if the
    canonical rule graph contains a cycle.
    """
    subject_rows = taxonomy_subjects()
    known_subjects = {row["id"]: row for row in subject_rows}

    concepts: dict[str, CanonicalConcept] = {}
    for row in subject_rows:
        # Depth-1 umbrella nodes ("computing", "math", "physics", "k12") are too
        # broad for concept-to-concept matching.
        if int(row.get("depth") or 0) < 2:
            continue
        concepts[row["id"]] = CanonicalConcept(
            id=row["id"],
            subject_id=row.get("parent_id"),
            name=str(row.get("name") or ""),
            name_vi=str(row.get("name_vi") or ""),
            aliases=tuple(str(a) for a in row.get("aliases", []) if a),
            granular=False,
        )

    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise TypeError("invalid_prerequisite_rules_root")

    seen_granular: set[str] = set()
    for row in payload.get("concepts", []) or []:
        cid = str(row.get("id") or "").strip()
        if not cid:
            raise ValueError("empty_canonical_concept_id")
        if cid in seen_granular or cid in known_subjects:
            raise ValueError(f"duplicate_canonical_concept_id:{cid}")
        subject_id = row.get("subject_id")
        if subject_id is not None and subject_id not in known_subjects:
            raise ValueError(f"unknown_subject_id:{subject_id}")
        seen_granular.add(cid)
        concepts[cid] = CanonicalConcept(
            id=cid,
            subject_id=subject_id,
            name=str(row.get("name") or ""),
            name_vi=str(row.get("name_vi") or ""),
            aliases=tuple(str(a) for a in row.get("aliases", []) if a),
            granular=True,
        )

    rules: list[CanonicalRule] = []
    seen_pairs: set[tuple[str, str]] = set()
    adjacency_lists: dict[str, list[CanonicalRule]] = {}
    for row in payload.get("edges", []) or []:
        parent = str(row.get("parent") or "").strip()
        child = str(row.get("child") or "").strip()
        if parent not in concepts:
            raise ValueError(f"unknown_prerequisite_parent:{parent}")
        if child not in concepts:
            raise ValueError(f"unknown_prerequisite_child:{child}")
        if parent == child:
            raise ValueError(f"self_loop_prerequisite:{parent}")
        pair = (parent, child)
        if pair in seen_pairs:
            raise ValueError(f"duplicate_prerequisite_edge:{parent}->{child}")
        seen_pairs.add(pair)
        confidence = float(row.get("confidence", 0.0))
        if not (0.0 < confidence <= 1.0):
            raise ValueError(f"invalid_prerequisite_confidence:{parent}->{child}:{confidence}")
        reason = str(row.get("reason") or "").strip()[:240]
        rule = CanonicalRule(parent=parent, child=child, confidence=confidence, reason=reason)
        rules.append(rule)
        adjacency_lists.setdefault(parent, []).append(rule)

    cycle_edges = find_cycles(
        list(concepts),
        [Edge(r.parent, r.child, kind="strict", confidence=r.confidence) for r in rules],
    )
    if cycle_edges:
        sample = ", ".join(f"{e.parent}->{e.child}" for e in cycle_edges[:4])
        raise ValueError(f"prerequisite_rules_cycle:{sample}")

    # Build phrase index: granular concepts take priority over coarse subjects
    # when two entries share an identical normalized phrase.
    phrase_owners: dict[str, tuple[str, bool]] = {}
    for concept in sorted(concepts.values(), key=lambda c: (not c.granular, c.id)):
        for padded in _raw_phrases(concept.name, concept.name_vi, concept.aliases):
            phrase_owners.setdefault(padded, (concept.id, concept.granular))

    phrases = tuple(
        (padded, cid, granular)
        for padded, (cid, granular) in sorted(
            phrase_owners.items(),
            key=lambda item: (-len(item[0]), not item[1][1], item[1][0]),
        )
    )
    adjacency = {k: tuple(v) for k, v in adjacency_lists.items()}
    return PrerequisiteRuleSet(
        concepts=concepts,
        edges=tuple(rules),
        adjacency=adjacency,
        phrases=phrases,
    )


@lru_cache(maxsize=1)
def default_prerequisite_rules() -> PrerequisiteRuleSet:
    """Cached default canonical prerequisite rule set."""
    return load_prerequisite_rules(PATH)


def match_topic_concepts(
    title: str,
    aliases: Iterable[str] = (),
    *,
    ruleset: PrerequisiteRuleSet | None = None,
    account_level: str | None = None,
    include_ambiguous: bool = True,
) -> list[str]:
    """Return canonical concept ids named by ``title`` and ``aliases``.

    Uses longest-phrase-wins suppression so specific phrases (e.g., ``binary
    search tree``) do not also fire shorter substrings (``binary search`` or
    ``tree``). Short ambiguous CS aliases (``ham``, ``heap``, ``tree``,
    ``stack``, ``loops``) only match exact normalized titles/aliases and are
    disabled entirely when ``account_level == "k12"``.
    """
    rules = ruleset or default_prerequisite_rules()
    texts = [title, *aliases]
    keys = [_phrase(t) for t in texts if t and _phrase(t)]
    if not keys:
        return []

    is_k12 = account_level == "k12"
    hits: list[tuple[str, str, bool]] = []
    for padded, cid, granular in rules.phrases:
        if is_k12 and _is_cs_concept(cid):
            continue
        core = padded.strip()
        if _is_cs_concept(cid) and core in _AMBIGUOUS_CS_PHRASES:
            if not include_ambiguous:
                continue
            if any(key == padded for key in keys):
                hits.append((padded, cid, granular))
        elif any(padded in key for key in keys):
            hits.append((padded, cid, granular))
    if not hits:
        return []

    matched_phrases = {padded for padded, _, _ in hits}
    kept: list[str] = []
    seen: set[str] = set()
    for padded, cid, _ in hits:
        if any(padded != other and padded in other for other in matched_phrases):
            continue
        if cid not in seen:
            seen.add(cid)
            kept.append(cid)
    return kept


def _topic_value(topic: Any, name: str, default: Any = None) -> Any:
    if isinstance(topic, Mapping):
        return topic.get(name, default)
    return getattr(topic, name, default)


def infer_prerequisites(
    topics: Iterable[Any],
    *,
    min_confidence: float = 0.6,
    max_hops: int = 2,
    reconcile_graph: bool = True,
    ruleset: PrerequisiteRuleSet | None = None,
    account_level: str | None = None,
) -> list[Edge]:
    """Deterministically infer strict prerequisite edges from canonical rules.

    Matches each topic (by title and aliases) onto canonical concept ids and
    projects direct edges (1 hop) plus optional bridged edges across omitted
    intermediate concepts (up to ``max_hops``). Respects syllabus week order
    (``weeks[parent] <= weeks[child]``), drops self-loops, and optionally
    reconciles bidirectional ties, cycles, and transitive shortcuts.
    """
    rules = ruleset or default_prerequisite_rules()
    rows: list[dict[str, Any]] = []
    for topic in topics:
        slug = node_key(topic)
        title = str(_topic_value(topic, "title", "") or "")
        week = integer(_topic_value(topic, "week"))
        aliases = list(_topic_value(topic, "aliases", ()) or ())
        unambiguous = match_topic_concepts(
            title,
            aliases,
            ruleset=rules,
            account_level=account_level,
            include_ambiguous=False,
        )
        all_matched = match_topic_concepts(
            title,
            aliases,
            ruleset=rules,
            account_level=account_level,
            include_ambiguous=True,
        )
        rows.append(
            {
                "slug": slug,
                "title": title,
                "week": week,
                "unambiguous": unambiguous,
                "all_matched": all_matched,
            }
        )

    if len(rows) < 2:
        return []

    has_cs_context = account_level != "k12" and any(
        _is_cs_concept(cid) for row in rows for cid in row["unambiguous"]
    )
    for row in rows:
        row["concepts"] = row["all_matched"] if has_cs_context else row["unambiguous"]

    weeks = {row["slug"]: row["week"] for row in rows}
    order = {row["slug"]: idx for idx, row in enumerate(rows)}
    present_concepts = {cid for row in rows for cid in row["concepts"]}

    # Reverse index: canonical concept id -> topic slugs that mention it.
    concept_to_slugs: dict[str, list[str]] = {}
    for row in rows:
        for cid in row["concepts"]:
            concept_to_slugs.setdefault(cid, []).append(row["slug"])

    best: dict[tuple[str, str], Edge] = {}

    def _record(parent_slug: str, child_slug: str, confidence: float, reason: str) -> None:
        p_week, c_week = weeks[parent_slug], weeks[child_slug]
        if (
            parent_slug == child_slug
            or confidence < min_confidence
            or (p_week is not None and c_week is not None and p_week > c_week)
        ):
            return
        pair = (parent_slug, child_slug)
        prev = best.get(pair)
        if prev is None or confidence > prev.confidence:
            best[pair] = Edge(
                parent=parent_slug,
                child=child_slug,
                kind="strict",
                confidence=round(min(1.0, max(0.0, confidence)), 4),
                reason=reason[:240],
            )

    # 1. Direct canonical edges (hop = 1).
    for parent_cid, parent_slugs in concept_to_slugs.items():
        for rule in rules.adjacency.get(parent_cid, ()):
            child_slugs = concept_to_slugs.get(rule.child)
            if not child_slugs:
                continue
            for p_slug in parent_slugs:
                for c_slug in child_slugs:
                    _record(p_slug, c_slug, rule.confidence, rule.reason)

    # 2. Bridged edges through omitted intermediate canonical concepts (hop = 2..max_hops).
    if max_hops >= 2:
        for parent_cid, parent_slugs in concept_to_slugs.items():
            # Bounded BFS over omitted canonical concepts only.
            frontier: list[tuple[str, float, str, int]] = [
                (rule.child, rule.confidence, rule.reason, 1)
                for rule in rules.adjacency.get(parent_cid, ())
                if rule.child not in present_concepts
            ]
            visited_best: dict[str, float] = {}
            while frontier:
                mid_cid, conf_so_far, reason_so_far, depth = frontier.pop(0)
                if depth >= max_hops or conf_so_far < min_confidence:
                    continue
                if visited_best.get(mid_cid, -1.0) >= conf_so_far:
                    continue
                visited_best[mid_cid] = conf_so_far
                for nxt_rule in rules.adjacency.get(mid_cid, ()):
                    combined_conf = round(conf_so_far * nxt_rule.confidence, 4)
                    if combined_conf < min_confidence:
                        continue
                    combined_reason = (
                        f"{reason_so_far}; {nxt_rule.reason}"
                        if reason_so_far and nxt_rule.reason
                        else (reason_so_far or nxt_rule.reason)
                    )
                    if nxt_rule.child in concept_to_slugs:
                        for p_slug in parent_slugs:
                            for c_slug in concept_to_slugs[nxt_rule.child]:
                                _record(p_slug, c_slug, combined_conf, combined_reason)
                    elif depth + 1 < max_hops:
                        frontier.append((nxt_rule.child, combined_conf, combined_reason, depth + 1))

    edges = list(best.values())
    if not reconcile_graph or not edges:
        return edges

    # Reconcile bidirectional ties, cycles, and redundant transitive shortcuts.
    from app.roadmap.builder import (
        _drop_strict_cycles,
        _resolve_bidirectional_edges,
        remove_transitive_edges,
    )

    tie_weeks = {slug: week_sort_key(w) for slug, w in weeks.items()}
    edges = _resolve_bidirectional_edges(edges, tie_weeks, order)
    edges = _drop_strict_cycles(edges, list(weeks), min_confidence=min_confidence)
    return remove_transitive_edges(edges, min_confidence=min_confidence)
