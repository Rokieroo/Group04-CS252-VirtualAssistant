"""Roadmap knowledge graph read, prerequisite edge edit, and layout endpoints."""

import hashlib
import json
import re
import sys
import threading
from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update

from app.planner.fsrs import compute_node_mastery
from app.roadmap import (
    layers,
    link_outcomes,
    local_graph,
    prerequisites,
    transitive_reduction,
)

from .catalog_models import Concept, GraphLayout, RoadmapEdge
from .catalog_repository import node_sources
from .dependencies import DB, CurrentUser
from .gating_repository import compute_roadmap_stage_states
from .models import (
    Course,
    LearningOutcome,
    Notification,
    ReviewCard,
    Roadmap,
    RoadmapNode,
    Task,
)
from .pointer_repository import mastery_cards
from .roadmap_repository import (
    CycleError,
    add_roadmap_edge,
    node_resolved_weeks,
    ordered_nodes,
    owned_node,
    save_layouts,
    undated_milestone,
)
from .routes_core import _owned_roadmap
from .schemas import RoadmapGraphOut
from .syllabus_repository import latest_syllabus

# Included into routes_learning.router, which applies the "Node learning and graph" tag.
router = APIRouter()


def _learning_attr(name: str, default):
    mod = sys.modules.get("assistant.backend.routes_learning")
    return getattr(mod, name, default) if mod is not None else default


def _node(db: DB, node_id: str, user_id: str):
    try:
        return owned_node(db, node_id, user_id)
    except LookupError:
        raise HTTPException(404, "Node not found") from None


EDGE_EDITS_PER_MINUTE = 120  # issue #103
_EDGE_EDIT_WINDOW_SECONDS = 60
_EDGE_EDIT_CACHE_CAP = 1024
# shortcut: counted per worker process, so N workers allow N x 120/min and a restart
# forgets; move to a shared store (an edge-edit log table or Redis) if edits get abused.
_edge_edits: dict[str, list[float]] = defaultdict(list)
_edge_edits_lock = threading.Lock()


def _check_edge_rate_limit(user_id: str, now_ts: float):
    cutoff = now_ts - _EDGE_EDIT_WINDOW_SECONDS
    with _edge_edits_lock:
        if len(_edge_edits) > _learning_attr('_EDGE_EDIT_CACHE_CAP', _EDGE_EDIT_CACHE_CAP):
            stale_users = [
                uid
                for uid, timestamps in _edge_edits.items()
                if not any(t > cutoff for t in timestamps)
            ]
            for uid in stale_users:
                del _edge_edits[uid]
        recent = [t for t in _edge_edits.get(user_id, ()) if t > cutoff]
        if len(recent) >= EDGE_EDITS_PER_MINUTE:
            _edge_edits[user_id] = recent
            raise HTTPException(
                429, "Edge edit rate limit reached (120/min)", headers={"Retry-After": "60"}
            )
        _edge_edits[user_id] = [*recent, now_ts]


def _mark_replan_needed(db, user_id: str, roadmap: Roadmap) -> None:
    """Edge edits change what can be studied when: one unread nudge to replan (#65).

    The learner reads it, so it names the roadmap, never its id (#292).
    """
    # Titles are unbounded; Notification.message holds 500 characters.
    title = roadmap.title if len(roadmap.title) <= 200 else roadmap.title[:199] + "…"
    message = f"Prerequisites in “{title}” changed; replan your schedule."
    unread = db.scalar(
        select(Notification.id).where(
            Notification.user_id == user_id,
            Notification.roadmap_id == roadmap.id,
            Notification.message == message,
            Notification.read.is_(False),
        )
    )
    if unread is None:
        db.add(Notification(user_id=user_id, roadmap_id=roadmap.id, message=message))



def _build_roadmap_graph(
    db: DB, roadmap_id: str, user_id: str, now: datetime, *, reduce: bool = False
) -> dict:
    roadmap = _owned_roadmap(db, roadmap_id, user_id)
    course = db.get(Course, roadmap.course_id)
    nodes = list(
        db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap_id)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id)
        )
    )
    if not nodes:
        return {"nodes": [], "edges": []}

    resolved = node_resolved_weeks(nodes, term_start=roadmap.created_at)
    nodes = ordered_nodes(nodes, resolved)
    node_ids = [n.id for n in nodes]
    task_status = dict(
        db.execute(
            select(Task.roadmap_node_id, Task.status)
            .where(
                Task.owner_id == user_id,
                Task.roadmap_node_id.in_(node_ids),
                Task.status != "cancelled",
            )
            .order_by(Task.created_at.asc(), Task.id.asc())
        ).all()
    )

    concept_ids = [n.concept_id for n in nodes if n.concept_id]
    concept_pages = (
        dict(
            db.execute(
                select(Concept.id, Concept.source_pages).where(Concept.id.in_(concept_ids))
            ).all()
        )
        if concept_ids
        else {}
    )

    syllabus = latest_syllabus(db, course.id)
    outcomes = (
        {
            o.id: o.description or o.code
            for o in db.scalars(
                select(LearningOutcome).where(
                    LearningOutcome.syllabus_id == syllabus.id
                )
            )
        }
        if syllabus
        else {}
    )
    outcomes_of = link_outcomes({n.title for n in nodes if n.type == "topic"}, outcomes)

    # One bulk read for every node, the same one GET sources:summary makes (#102).
    sources_by_node = node_sources(db, nodes, roadmap, course, now)

    # Plain dicts: the route's response_model validates them once (300 nodes and ~1.4k
    # edges validated twice took most of the p95 budget, issue #103).
    edges = [
        dict(row)
        for row in db.execute(
            select(
                RoadmapEdge.parent_id.label("parent"),
                RoadmapEdge.child_id.label("child"),
                RoadmapEdge.kind,
                RoadmapEdge.origin,
                RoadmapEdge.confidence,
                RoadmapEdge.reason,
            ).where(RoadmapEdge.roadmap_id == roadmap_id)
        ).mappings()
    ] + [
        {
            "parent": topic_id,
            "child": milestone_id,
            "kind": "covers",
            "origin": "milestone_covers",
            "confidence": 1.0,
            "reason": "Milestone covers topic",
        }
        for milestone_id, topic_ids in prerequisites(nodes).items()
        for topic_id in topic_ids
    ]
    layer_of = layers(
        [
            {
                "id": node.id,
                "type": node.type,
                "week": node.week,
                # An undated milestone goes after every topic layer, not at its fallback week.
                "resolved_week": None if undated_milestone(node) else resolved.get(node.id),
            }
            for node in nodes
        ],
        edges,
    )

    # Calculate mastery per node for the current user (issue #162, UC-11)
    cards = list(
        db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user_id,
                ReviewCard.node_id.in_(node_ids),
            )
        )
    )
    # A self-assessed exercise pointer is a card too (#227): its newest review on each node.
    cards += mastery_cards(db, user_id, node_ids)
    # Only nodes with cards; the rest read as 0.0 below, as compute_node_mastery([]) does.
    cards_by_node: dict[str, list] = defaultdict(list)
    for c in cards:
        cards_by_node[c.node_id].append(c)
    mastery_by_node = {
        nid: compute_node_mastery(node_cards, now)
        for nid, node_cards in cards_by_node.items()
    }

    strict_edges = [
        (edge["parent"], edge["child"])
        for edge in edges
        if edge["kind"] == "strict"
    ]
    _, gate_locks, effective_statuses = compute_roadmap_stage_states(
        nodes,
        strict_edges,
        task_statuses=task_status,
        gating_mode=course.gating_mode if course is not None else "strict",
    )

    graph_nodes = []
    for node in nodes:
        summary = sources_by_node.get(node.id, {})
        unified_mastery = max(
            mastery_by_node.get(node.id, 0.0),
            round((node.best_test_score or 0.0) / 100.0, 4),
        )
        graph_nodes.append(
            {
                "id": node.id,
                "type": node.type,
                "title": node.title,
                "week": node.week,
                "resolved_week": resolved.get(node.id),
                "origin": node.origin,
                "source_page": node.source_page,
                "est_minutes": node.duration_minutes,
                "due_at": node.due_at,
                "outcome_ids": outcomes_of.get(node.title, []),
                "source_pages": json.loads(concept_pages.get(node.concept_id) or "[]"),
                "status": task_status.get(node.id, "pending"),
                "stage_status": effective_statuses.get(node.id, node.status),
                "gate_locked": gate_locks.get(node.id, False),
                "best_test_score": node.best_test_score,
                "source_count": summary.get("source_count", 0),
                "user_material_count": summary.get("user_material_count", 0),
                "sources_status": summary.get("status", "insufficient"),
                "layer": layer_of[node.id],
                "mastery": unified_mastery,
                "known": node.known,
            }
        )

    return {
        "nodes": graph_nodes,
        "edges": transitive_reduction(nodes, edges) if reduce else edges,
    }


# RFC 9110: an entity-tag is [W/] and a quoted string without quotes, commas allowed.
_ENTITY_TAG = re.compile(r'(?:W/)?("[^"]*")')


def _conditional_json(request: Request, model: type[BaseModel], payload) -> Response:
    """``payload`` validated as ``model``, tagged so an unchanged copy costs a 304 (#232).

    The tag hashes the bytes, so it changes exactly when the response does, mastery
    included, which moves with time. ``no-cache`` makes the browser ask every time, and
    it turns a 304 back into its stored 200 for ``fetch``.
    """
    body = model.model_validate(payload).model_dump_json().encode()
    etag = f'"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    field = request.headers.get("if-none-match", "").strip()
    if field == "*" or etag in _ENTITY_TAG.findall(field):  # weak tags match too
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@router.get(
    "/roadmaps/{roadmap_id}/graph",
    response_model=RoadmapGraphOut,
    responses={304: {"description": "The graph is unchanged since the ETag sent"}},
)
def get_roadmap_graph(
    roadmap_id: str,
    db: DB,
    user: CurrentUser,
    request: Request,
    reduce: bool = Query(False),
):
    """Retrieve full course roadmap graph (issue #103, spec 8, UC-03)."""
    graph = _build_roadmap_graph(
        db, roadmap_id, user.id, request.app.state.now(), reduce=reduce
    )
    return _conditional_json(request, RoadmapGraphOut, graph)


@router.get("/roadmap-nodes/{node_id}/graph", response_model=RoadmapGraphOut)
def get_node_subgraph(
    node_id: str,
    db: DB,
    user: CurrentUser,
    request: Request,
    depth: int = Query(2, ge=1, le=5),
    direction: Literal["ancestors", "descendants", "both"] = Query("both"),
):
    """Retrieve local subgraph centered on a roadmap node (issue #97, #103)."""
    _, roadmap, _ = _node(db, node_id, user.id)
    graph = _build_roadmap_graph(db, roadmap.id, user.id, request.app.state.now())
    kept, edges = local_graph(
        graph["nodes"], graph["edges"], node_id, depth=depth, direction=direction
    )
    kept = set(kept)
    return {"nodes": [n for n in graph["nodes"] if n["id"] in kept], "edges": edges}


class EdgeIn(BaseModel):
    """``parent``/``child`` as in spec 8; the older ``parent_id``/``child_id`` still parse."""

    model_config = ConfigDict(extra="forbid")
    parent_id: str = Field(validation_alias=AliasChoices("parent", "parent_id"))
    child_id: str = Field(validation_alias=AliasChoices("child", "child_id"))
    kind: Literal["soft", "strict"] = "strict"
    reason: str = Field("", max_length=300)


@router.get("/roadmaps/{roadmap_id}/edges")
def list_edges(roadmap_id: str, db: DB, user: CurrentUser):
    _owned_roadmap(db, roadmap_id, user.id)
    return [
        {
            "parent_id": e.parent_id,
            "child_id": e.child_id,
            "kind": e.kind,
            "origin": e.origin,
            "confidence": e.confidence,
            "reason": e.reason,
        }
        for e in db.scalars(
            select(RoadmapEdge).where(RoadmapEdge.roadmap_id == roadmap_id)
        )
    ]


EDGE_ERRORS = {
    409: {"description": "Dependency cycle detected"},
    429: {"description": "Rate limit exceeded"},
}


# The /edges and /layout paths predate the spec 8 /graph/... ones; ui/src/api/core.ts
# still calls them, so they stay as undocumented aliases.
@router.post(
    "/roadmaps/{roadmap_id}/graph/edges", status_code=201, responses=EDGE_ERRORS
)
@router.post("/roadmaps/{roadmap_id}/edges", status_code=201, include_in_schema=False)
def add_edge(
    roadmap_id: str, data: EdgeIn, request: Request, db: DB, user: CurrentUser
):
    """Add a prerequisite edge; one that would close a cycle is a 409 with its path."""
    _check_edge_rate_limit(user.id, request.app.state.now().timestamp())
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    try:
        edge = add_roadmap_edge(db, roadmap_id, **data.model_dump(), created_by=user.id)
        _mark_replan_needed(db, user.id, roadmap)
        db.commit()
        return {
            "parent_id": edge.parent_id,
            "child_id": edge.child_id,
            "kind": edge.kind,
            "origin": edge.origin,
            "confidence": edge.confidence,
            "reason": edge.reason,
        }
    except CycleError as exc:
        db.rollback()
        raise HTTPException(409, {"error": "cycle", "path": exc.path}) from None
    except (ValueError, LookupError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from None


@router.delete(
    "/roadmaps/{roadmap_id}/graph/edges/{parent_id}/{child_id}",
    status_code=204,
    responses={429: EDGE_ERRORS[429]},
)
@router.delete(
    "/roadmaps/{roadmap_id}/edges/{parent_id}/{child_id}",
    status_code=204,
    include_in_schema=False,
)
def remove_edge(
    roadmap_id: str,
    parent_id: str,
    child_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
):
    _check_edge_rate_limit(user.id, request.app.state.now().timestamp())
    roadmap = _owned_roadmap(db, roadmap_id, user.id)
    # Same roadmap row lock as additions; deletion cannot race a cycle check.
    db.execute(
        update(Roadmap).where(Roadmap.id == roadmap_id).values(title=Roadmap.title)
    )
    db.execute(
        delete(RoadmapEdge).where(
            RoadmapEdge.roadmap_id == roadmap_id,
            RoadmapEdge.parent_id == parent_id,
            RoadmapEdge.child_id == child_id,
        )
    )
    _mark_replan_needed(db, user.id, roadmap)
    db.commit()


class PositionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str
    x: float = Field(allow_inf_nan=False, ge=-1e7, le=1e7)
    y: float = Field(allow_inf_nan=False, ge=-1e7, le=1e7)
    pinned: bool = False


Positions = Annotated[list[PositionIn], Field(max_length=1000)]


class LayoutIn(BaseModel):
    positions: Positions


@router.put("/roadmaps/{roadmap_id}/graph/layout")
@router.put("/roadmaps/{roadmap_id}/layout", include_in_schema=False)
def put_layout(roadmap_id: str, data: Positions | LayoutIn, db: DB, user: CurrentUser):
    """Save this user's node positions: a bare list (spec 8) or the older {positions}."""
    _owned_roadmap(db, roadmap_id, user.id)
    positions = data if isinstance(data, list) else data.positions
    try:
        save_layouts(db, user.id, roadmap_id, [p.model_dump() for p in positions])
    except LookupError as error:
        _node(db, error.args[0], user.id)  # 404 unless the user owns it on another roadmap
        raise HTTPException(422, "node_outside_roadmap") from None
    db.commit()
    return {"saved": len(positions)}


@router.get("/roadmaps/{roadmap_id}/graph/layout")
@router.get("/roadmaps/{roadmap_id}/layout", include_in_schema=False)
def get_layout(roadmap_id: str, db: DB, user: CurrentUser):
    _owned_roadmap(db, roadmap_id, user.id)
    rows = db.scalars(
        select(GraphLayout)
        .join(RoadmapNode, GraphLayout.node_id == RoadmapNode.id)
        .where(GraphLayout.user_id == user.id, RoadmapNode.roadmap_id == roadmap_id)
    )
    return {
        "positions": [
            {"node_id": r.node_id, "x": r.x, "y": r.y, "pinned": r.pinned} for r in rows
        ]
    }
