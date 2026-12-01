"""Mid-term syllabus updates (#230): what changes when a roadmap is derived again.

Nodes are matched by concept, not by id, so a node the learner has studied keeps its
id, and with it every review, note, pinned source and exercise attached to it.
No web or ORM types: callers pass stored nodes and NodeSpecs and apply the changes.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from app.catalog.matching import FUNCTION_WORDS, stem
from app.catalog.taxonomy import normalize
from app.roadmap.nodes import NodeSpec

# Share of their words (Jaccard) two titles of one kind need to be one topic renamed:
# "Recursion" -> "Recursion and backtracking" shares 1 of 2.
RENAME_OVERLAP = 0.5


class Node(Protocol):
    """A stored roadmap node; the RoadmapNode row satisfies it."""

    @property
    def id(self) -> str: ...
    @property
    def kind(self) -> str: ...
    @property
    def title(self) -> str: ...
    @property
    def week(self) -> int | None: ...


@dataclass(frozen=True)
class NodeChange:
    """One change the learner accepts or not. ``node_id`` is the stored node it acts on;
    an "add" with a ``node_id`` brings an archived node back with its history."""

    action: Literal["add", "update", "drop"]
    kind: str
    title: str
    week: int | None
    node_id: str | None = None
    before_title: str | None = None
    before_week: int | None = None

    @property
    def key(self) -> str:
        """The same for a preview and the apply that follows it, and different once the
        proposal changes, so an apply never writes a change the learner did not see."""
        return f"{self.action}:{self.node_id or 'new'}:{self.kind}:{self.week}:{self.title}"


def propose(
    current: Sequence[Node], archived: Sequence[Node], proposed: Sequence[NodeSpec]
) -> list[NodeChange]:
    """Changes that turn ``current`` into ``proposed``, in week order.

    Titles with the same words (any order, case, accents or plural) are one concept,
    and a proposed node with the words of an archived one restores that node; failing
    both, the pair sharing the most words (at least RENAME_OVERLAP) is one renamed.
    """
    kept = _pair(current, proposed, 1.0)
    restored = _pair(archived, proposed, 1.0, skip=kept.keys())
    paired = {node.id for node in kept.values()}
    kept |= _pair(
        [node for node in current if node.id not in paired],
        proposed,
        RENAME_OVERLAP,
        skip=kept.keys() | restored.keys(),
    )
    changes = []
    for index, spec in enumerate(proposed):
        if node := kept.get(index):
            if (node.title, node.week) != (spec.title, spec.week):
                changes.append(_change("update", spec, node))
        elif node := restored.get(index):
            changes.append(_change("add", spec, node))
        else:
            changes.append(NodeChange("add", spec.kind, spec.title, spec.week))
    matched = {node.id for node in kept.values()}
    changes += [
        NodeChange("drop", node.kind, node.title, node.week, node.id, node.title, node.week)
        for node in current
        if node.id not in matched
    ]
    return sorted(changes, key=lambda c: (c.week is None, c.week or 0))


def milestone_covers(nodes: Sequence[Node]) -> dict[str, list[str]]:
    """Milestone id -> the topics it examines: those taught by its week, as ``link``
    gives a derived roadmap; a milestone without a week examines every topic."""
    topics = [node for node in nodes if node.kind == "topic"]
    return {
        node.id: [
            topic.id
            for topic in topics
            if node.week is None or (topic.week is not None and topic.week <= node.week)
        ]
        for node in nodes
        if node.kind == "milestone"
    }


def _change(action: Literal["add", "update"], spec: NodeSpec, node: Node) -> NodeChange:
    return NodeChange(action, spec.kind, spec.title, spec.week, node.id, node.title, node.week)


def _words(title: str) -> frozenset[str]:
    return frozenset(stem(word) for word in normalize(title).split() if word not in FUNCTION_WORDS)


def _pair(
    nodes: Sequence[Node],
    specs: Sequence[NodeSpec],
    threshold: float,
    skip: Collection[int] = (),
) -> dict[int, Node]:
    """Spec index -> its node: one to one, same kind, most shared words first, then the
    nearest week, then the original order. Spec indexes in ``skip`` are already paired."""
    words = [_words(node.title) for node in nodes]
    scored = []
    for j, spec in enumerate(specs):
        if j in skip:
            continue
        spec_words = _words(spec.title)
        for i, node in enumerate(nodes):
            union = words[i] | spec_words
            overlap = len(words[i] & spec_words) / len(union) if union else 0.0
            if node.kind == spec.kind and overlap >= threshold:
                scored.append((-overlap, abs((node.week or 0) - (spec.week or 0)), i, j))
    pairs: dict[int, Node] = {}
    taken: set[int] = set()
    for *_, i, j in sorted(scored):
        if i not in taken and j not in pairs:
            pairs[j] = nodes[i]
            taken.add(i)
    return pairs
