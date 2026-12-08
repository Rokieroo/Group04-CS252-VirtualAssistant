"""All persisted graph writes pass the same transaction boundary (#100).

The no-op UPDATE acquires a row lock on PostgreSQL and the writer lock on SQLite
before reading edges. Unlike a process mutex, it also serializes other workers.
The caller must commit or roll back before handing the connection back.
"""

import math
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from uuid import uuid4

from sqlalchemy import delete, select, text, update

from app.concepts import comparison_key
from app.roadmap.graph import would_create_cycle_adjacency
from app.roadmap.nodes import prerequisites, resolve_week

from .catalog_models import Concept, GraphLayout, RoadmapEdge
from .models import Course, CoursePrereq, Roadmap, RoadmapNode, User, utcnow


class CycleError(ValueError):
    def __init__(self, path):
        self.path = path
        super().__init__("dependency_cycle")


@dataclass(frozen=True, slots=True)
class _EdgeSpec:
    parent_id: str
    child_id: str
    kind: str = "strict"
    origin: str = "user"
    confidence: float = 1.0
    reason: str = ""
    created_by: str | None = None
    skip_cycle: bool = False


def owned_node(db, node_id, user_id):
    node = db.get(RoadmapNode, node_id)
    roadmap = node and db.get(Roadmap, node.roadmap_id)
    course = roadmap and db.get(Course, roadmap.course_id)
    if (
        not node
        or not roadmap
        or roadmap.user_id != user_id
        or not course
        or course.owner_id != user_id
    ):
        raise LookupError("Node not found")
    return node, roadmap, course


def _validate_edge_spec(spec: _EdgeSpec) -> None:
    if spec.kind not in {"strict", "soft"} or spec.origin not in {
        "user",
        "llm",
        "week_order",
    }:
        raise ValueError("invalid_edge_kind_or_origin")
    if (
        not math.isfinite(spec.confidence)
        or not 0 <= spec.confidence <= 1
        or len(spec.reason) > 300
    ):
        raise ValueError("invalid_edge_metadata")


def _add_roadmap_edges(
    db, roadmap_id: str, specs: list[_EdgeSpec]
) -> list[RoadmapEdge]:
    """Validate and persist a batch of edges under a single roadmap write lock (#100)."""
    for spec in specs:
        _validate_edge_spec(spec)
    if not specs:
        return []

    result = db.execute(
        update(Roadmap).where(Roadmap.id == roadmap_id).values(title=Roadmap.title)
    )
    if result.rowcount != 1:
        raise LookupError("Roadmap not found")

    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap_id))
    )
    node_ids = {n.id for n in nodes}
    for spec in specs:
        if spec.parent_id not in node_ids or spec.child_id not in node_ids:
            raise ValueError("edge_crosses_roadmap")

    existing_edges = list(
        db.scalars(
            select(RoadmapEdge)
            .where(RoadmapEdge.roadmap_id == roadmap_id)
            .execution_options(populate_existing=True)
        )
    )
    existing_by_pair: dict[tuple[str, str], RoadmapEdge] = {
        (edge.parent_id, edge.child_id): edge for edge in existing_edges
    }

    # Build adjacency once: persisted edges + milestone coverage links from GET .../graph.
    adjacency: dict[str, list[str]] = {}
    for parent_id, child_id in existing_by_pair:
        adjacency.setdefault(parent_id, []).append(child_id)
    for milestone_id, topic_ids in prerequisites(nodes).items():
        for topic_id in topic_ids:
            adjacency.setdefault(topic_id, []).append(milestone_id)

    # Phase 1: Validate the full batch before mutating any ORM row so CycleError
    # cannot leave partial soft->strict upgrades staged in the active session.
    planned_upgrades: dict[tuple[str, str], tuple[RoadmapEdge, _EdgeSpec]] = {}
    planned_inserts: dict[tuple[str, str], _EdgeSpec] = {}
    ordered_pairs: list[tuple[str, str]] = []
    for spec in specs:
        pair = (spec.parent_id, spec.child_id)
        existing = existing_by_pair.get(pair)
        if existing is not None:
            if existing.kind == "soft" and spec.kind == "strict":
                planned_upgrades[pair] = (existing, spec)
            ordered_pairs.append(pair)
            continue

        if pair in planned_inserts:
            prev_spec = planned_inserts[pair]
            if prev_spec.kind == "soft" and spec.kind == "strict":
                planned_inserts[pair] = spec
            ordered_pairs.append(pair)
            continue

        path = would_create_cycle_adjacency(adjacency, spec.parent_id, spec.child_id)
        if path:
            if spec.skip_cycle:
                continue
            raise CycleError(path)

        adjacency.setdefault(spec.parent_id, []).append(spec.child_id)
        planned_inserts[pair] = spec
        ordered_pairs.append(pair)

    # Phase 2: All specs passed validation; apply upgrades and inserts atomically.
    for existing, spec in planned_upgrades.values():
        existing.kind = "strict"
        existing.origin = spec.origin
        existing.confidence = spec.confidence
        if spec.reason:
            existing.reason = spec.reason
        if spec.created_by is not None:
            existing.created_by = spec.created_by

    created_by_pair: dict[tuple[str, str], RoadmapEdge] = {}
    new_edges: list[RoadmapEdge] = []
    for pair, spec in planned_inserts.items():
        edge = RoadmapEdge(
            roadmap_id=roadmap_id,
            parent_id=spec.parent_id,
            child_id=spec.child_id,
            kind=spec.kind,
            origin=spec.origin,
            confidence=spec.confidence,
            reason=spec.reason,
            created_by=spec.created_by,
        )
        created_by_pair[pair] = edge
        new_edges.append(edge)

    if new_edges:
        db.add_all(new_edges)
    if new_edges or planned_upgrades:
        db.flush()

    return [
        existing_by_pair.get(pair) or created_by_pair[pair] for pair in ordered_pairs
    ]


def add_roadmap_edge(
    db,
    roadmap_id,
    parent_id,
    child_id,
    *,
    kind="strict",
    origin="user",
    confidence=1.0,
    reason="",
    created_by=None,
):
    return _add_roadmap_edges(
        db,
        roadmap_id,
        [
            _EdgeSpec(
                parent_id=parent_id,
                child_id=child_id,
                kind=kind,
                origin=origin,
                confidence=confidence,
                reason=reason,
                created_by=created_by,
            )
        ],
    )[0]


def persist_generated_edges(db, roadmap, nodes):
    """Link existing course concepts and store strict prerequisites + week order.

    Strict edges take precedence. Inconsistent optional week edges are skipped;
    strict cycles abort the transaction instead of persisting a broken graph.
    """
    concepts = {
        comparison_key(c.title): c
        for c in db.scalars(
            select(Concept).where(Concept.course_id == roadmap.course_id)
        )
    }
    by_concept = {}
    for node in nodes:
        concept = concepts.get(comparison_key(node.title))
        if concept:
            node.concept_id = concept.id
            by_concept[concept.id] = node.id
    db.flush()

    specs: list[_EdgeSpec] = []
    if by_concept:
        rows = db.execute(
            text(
                "SELECT p.parent_id, p.child_id, p.kind, p.confidence "
                "FROM prereqs p "
                "JOIN concepts c ON c.id = p.parent_id "
                "WHERE c.course_id = :course_id"
            ),
            {"course_id": roadmap.course_id},
        )
        for row in rows:
            if row.parent_id in by_concept and row.child_id in by_concept:
                specs.append(
                    _EdgeSpec(
                        parent_id=by_concept[row.parent_id],
                        child_id=by_concept[row.child_id],
                        kind=row.kind,
                        origin="llm",
                        confidence=row.confidence,
                        created_by=roadmap.user_id,
                        skip_cycle=False,
                    )
                )

    _add_roadmap_edges(db, roadmap.id, specs + _week_order_specs(roadmap, nodes))


def _week_order_specs(roadmap, nodes) -> list[_EdgeSpec]:
    weeks: dict[int, list[str]] = {}
    for node in sorted(nodes, key=lambda n: (n.week is None, n.week or 0, n.id)):
        if node.type == "topic" and node.week:
            weeks.setdefault(node.week, []).append(node.id)
    return [
        _EdgeSpec(
            parent_id=parent,
            child_id=child,
            kind="soft",
            origin="week_order",
            created_by=roadmap.user_id,
            skip_cycle=True,
        )
        for before, after in pairwise(sorted(weeks))
        for parent in weeks[before]
        for child in weeks[after]
    ]


def rebuild_week_order(db, roadmap, nodes) -> None:
    """Replace the roadmap's week-order edges with ones for ``nodes``."""
    db.execute(
        delete(RoadmapEdge).where(
            RoadmapEdge.roadmap_id == roadmap.id, RoadmapEdge.origin == "week_order"
        )
    )
    _add_roadmap_edges(db, roadmap.id, _week_order_specs(roadmap, nodes))


def persist_built_edges(db, roadmap_id, edges, *, created_by=None):
    """Adapter for app.roadmap.builder output; never bypasses cycle validation."""
    specs = [
        _EdgeSpec(
            parent_id=edge.parent,
            child_id=edge.child,
            kind=edge.kind,
            origin="week_order" if edge.kind == "soft" else "llm",
            confidence=edge.confidence,
            reason=edge.reason[:300],
            created_by=created_by,
            skip_cycle=False,
        )
        for edge in edges
    ]
    _add_roadmap_edges(db, roadmap_id, specs)


def save_layouts(db, user_id, roadmap_id, positions):
    """Upsert one user's node positions on one roadmap in two queries (#103).

    ``positions`` are dicts with node_id, x, y, pinned; the last one per node wins.
    Raises LookupError with the first node id that is not on the roadmap.
    """
    latest = {p["node_id"]: p for p in positions}
    if not latest:
        return
    if not all(
        math.isfinite(v) and abs(v) <= 1e7 for p in latest.values() for v in (p["x"], p["y"])
    ):
        raise ValueError("invalid_coordinates")
    on_roadmap = set(
        db.scalars(
            select(RoadmapNode.id).where(
                RoadmapNode.roadmap_id == roadmap_id, RoadmapNode.id.in_(latest)
            )
        )
    )
    if missing := [node_id for node_id in latest if node_id not in on_roadmap]:
        raise LookupError(missing[0])
    existing = {
        row.node_id: row
        for row in db.scalars(
            select(GraphLayout).where(
                GraphLayout.user_id == user_id, GraphLayout.node_id.in_(latest)
            )
        )
    }
    now = utcnow()
    for node_id, p in latest.items():
        row = existing.get(node_id)
        if row is None:
            row = GraphLayout(user_id=user_id, node_id=node_id)
            db.add(row)
        row.x, row.y, row.pinned, row.updated_at = p["x"], p["y"], p["pinned"], now


def node_resolved_weeks(
    nodes: list[RoadmapNode], *, term_start: datetime | None = None
) -> dict[str, int | None]:
    """Compute effective week for every node without defaulting unweeked items to Week 1."""
    topic_weeks = [
        node.week
        for node in nodes
        if node.type != "milestone"
        and getattr(node, "origin", "syllabus") != "user_custom"
        and node.week is not None
    ]
    return {
        node.id: resolve_week(
            node.week,
            due_date=node.due_at,
            term_start=term_start,
            topic_weeks=topic_weeks,
            is_milestone=(node.type == "milestone"),
        )
        for node in nodes
    }


def undated_milestone(node: RoadmapNode) -> bool:
    """A milestone with neither a week nor a deadline: its week is only the after-the-topics
    fallback, so it must stay behind every topic, undated ones included."""
    return node.type == "milestone" and node.week is None and node.due_at is None


def ordered_nodes(
    nodes: list[RoadmapNode],
    resolved_weeks: dict[str, int | None] | None = None,
    *,
    dated_node_ids: set[str] | None = None,
) -> list[RoadmapNode]:
    """Sort nodes stably by resolved week (nulls last, milestones after topics in same week);
    undated milestones come after everything else unless explicitly dated (e.g. via assessment)."""
    resolved = resolved_weeks if resolved_weeks is not None else node_resolved_weeks(nodes)
    dated = dated_node_ids or set()
    return sorted(
        nodes,
        key=lambda node: (
            undated_milestone(node) and not (node.id in dated and resolved.get(node.id) is not None),
            resolved.get(node.id) is None,
            resolved.get(node.id) or 0,
            node.type == "milestone",
            node.position is None,
            node.position or 0,
        ),
    )


def fallback_task_week(node: RoadmapNode, topic_weeks: list[int]) -> int:
    """Task.due_at requires a non-null deadline; undated milestones fall after undated topics."""
    if node.type == "milestone":
        return max((w for w in topic_weeks if w >= 1), default=1) + 1
    return 1


def task_week(node: RoadmapNode, topic_weeks: list[int]) -> int:
    """The week an undated node's task deadline counts from the term start, as scheduling
    sets it (``task_due_at`` with the resolved and fallback weeks)."""
    resolved = resolve_week(
        node.week, topic_weeks=topic_weeks, is_milestone=node.type == "milestone"
    )
    return resolved or fallback_task_week(node, topic_weeks)


def list_course_prereqs(
    db, owner_id: str, course_id: str | None = None
) -> list[CoursePrereq]:
    owned_ids = select(Course.id).where(Course.owner_id == owner_id)
    stmt = select(CoursePrereq).where(
        CoursePrereq.parent_course_id.in_(owned_ids),
        CoursePrereq.child_course_id.in_(owned_ids),
    )
    if course_id is not None:
        stmt = stmt.where(
            (CoursePrereq.child_course_id == course_id)
            | (CoursePrereq.parent_course_id == course_id)
        )
    return list(
        db.scalars(
            stmt.order_by(CoursePrereq.created_at, CoursePrereq.id)
        )
    )


def add_course_prereq(
    db,
    owner_id: str,
    parent_course_id: str,
    child_course_id: str,
    *,
    reason: str = "",
    origin: str = "user",
    confidence: float = 1.0,
) -> tuple[CoursePrereq, bool]:
    """Create or update a directed course prerequisite edge after DAG cycle validation."""
    parent = db.get(Course, parent_course_id)
    child = db.get(Course, child_course_id)
    if parent is None or parent.owner_id != owner_id or child is None or child.owner_id != owner_id:
        raise LookupError("Course not found")

    # One owner's prerequisite writes run one at a time, so each cycle check sees every
    # edge committed before it, disjoint endpoints included (A->B, C->D, then B->C and
    # D->A concurrently). A no-op write locks the owner row on PostgreSQL and takes the
    # database write lock on SQLite, where FOR UPDATE does nothing.
    db.execute(update(User).where(User.id == owner_id).values(id=User.id))

    if parent_course_id == child_course_id:
        raise CycleError([parent_course_id, child_course_id])

    existing = db.scalar(
        select(CoursePrereq).where(
            CoursePrereq.parent_course_id == parent_course_id,
            CoursePrereq.child_course_id == child_course_id,
        )
    )
    if existing is not None:
        if reason:
            existing.reason = reason[:300]
        if origin != "user":
            existing.origin = origin
        existing.confidence = float(confidence)
        return existing, False

    owned_ids = select(Course.id).where(Course.owner_id == owner_id)
    adjacency: dict[str, list[str]] = {}
    for p_id, c_id in db.execute(
        select(CoursePrereq.parent_course_id, CoursePrereq.child_course_id).where(
            CoursePrereq.parent_course_id.in_(owned_ids),
            CoursePrereq.child_course_id.in_(owned_ids),
        )
    ):
        adjacency.setdefault(p_id, []).append(c_id)
    if path := would_create_cycle_adjacency(adjacency, parent_course_id, child_course_id):
        raise CycleError(path)

    row = CoursePrereq(
        id=str(uuid4()),
        parent_course_id=parent_course_id,
        child_course_id=child_course_id,
        reason=reason[:300],
        origin=origin,
        confidence=float(confidence),
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    return row, True


def delete_course_prereq(
    db, owner_id: str, parent_course_id: str, child_course_id: str
) -> bool:
    parent = db.get(Course, parent_course_id)
    child = db.get(Course, child_course_id)
    if parent is None or parent.owner_id != owner_id or child is None or child.owner_id != owner_id:
        return False
    row = db.scalar(
        select(CoursePrereq).where(
            CoursePrereq.parent_course_id == parent_course_id,
            CoursePrereq.child_course_id == child_course_id,
        )
    )
    if row is None:
        return False
    db.delete(row)
    return True
