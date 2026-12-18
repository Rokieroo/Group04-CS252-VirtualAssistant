"""Unified library repository (UC-15 + Pathly v1 §5.4 / #324)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import func, select, update

from app.catalog.proficiency import classify_proficiency_heuristic
from app.catalog.sources import load_sources
from app.materials import REVIEW
from app.vetting.filters import content_failure
from app.vetting.policy import default_policy

from .catalog_models import NodeMaterial
from .catalog_repository import nodes_sources, verified_resource_map
from .material_repository import REJECTED
from .models import (
    CatalogCourse,
    Course,
    CourseTextbook,
    NodeResource,
    PersonalSource,
    Recommendation,
    Resource,
    ResourceFeedback,
    Roadmap,
    RoadmapNode,
    Source,
    User,
)

_LOGIN_MARKERS = ("login", "signin", "sign-in", "signup", "sign-up", "auth/", "paywall")
_K12_BLOCKED_TOKENS = ("18+", "adult", "nsfw", "casino", "betting", "gambling", "porn", "erotic")
_KIND_ORDER = {"user_material": 0, "textbook": 1, "external": 2}
# Catalog sources per stage in the unified listing, on top of the stage's own uploads.
_EXTERNAL_PER_NODE = 5


def personal_states(db, node_id: str) -> dict[str, str]:
    """``source_key -> state`` for one node, to mark the sources a learner sees."""
    return dict(
        db.execute(
            select(PersonalSource.source_key, PersonalSource.state).where(
                PersonalSource.node_id == node_id
            )
        ).all()
    )


def library_items(db, user_id: str, now: datetime) -> list[dict]:
    """Legacy personal source list for one learner."""
    rows = (
        db.execute(
            select(
                PersonalSource.node_id,
                RoadmapNode.title.label("node_title"),
                Course.id.label("course_id"),
                Course.title.label("course_title"),
                Roadmap.id.label("roadmap_id"),
                PersonalSource.source_key,
                PersonalSource.title,
                PersonalSource.state,
                PersonalSource.note,
                Source.page,
            )
            .select_from(PersonalSource)
            .join(RoadmapNode)
            .join(Roadmap)
            .join(Course)
            .outerjoin(
                Source,
                (Source.id == PersonalSource.source_key) & (Source.course_id == Course.id),
            )
            .where(Roadmap.user_id == user_id, Course.owner_id == user_id)
            .order_by(Course.title, RoadmapNode.title, PersonalSource.title)
        )
        .mappings()
        .all()
    )
    urls = (
        verified_resource_map(db, now, [r.source_key for r in rows if r.page is None])
        if any(r.page is None for r in rows)
        else {}
    )
    return [dict(r, url=urls.get(r.source_key) if r.page is None else None) for r in rows]


def offered_source(db, node, course, source_key: str, now) -> dict | None:
    """A source the stage page shows for ``node``: one ranked by GET
    /concepts/{id}/sources, or a curated NodeResource shown by GET
    /roadmap-nodes/{id}/resources (#432). ``resource_id`` is set when the source is a
    catalog or web resource, which can take feedback; ``None`` when not offered."""
    offered = nodes_sources(db, [node], {node.id: course}, now)[node.id]["sources"]
    source = next((s for s in offered if s["id"] == source_key), None)
    if source is not None:
        resource = db.get(Resource, source_key) if source.get("kind") != "user_material" else None
        return {"title": source["title"], "resource_id": resource.id if resource else None}
    link = db.get(NodeResource, (node.id, source_key))
    if link is not None and link.status == "shown":
        resource = db.get(Resource, source_key)
        if resource is not None:
            return {"title": resource.title, "resource_id": resource.id}
    return None


def edit_library(
    db,
    node,
    roadmap,
    course,
    source_key: str,
    state: str | None,
    note: str | None,
    now,
    *,
    _offered: dict | None = None,
) -> bool:
    """Apply a pin/hide/note change; False when the source is not offered on the node."""
    db.execute(
        update(RoadmapNode)
        .where(RoadmapNode.id == node.id)
        .values(title=RoadmapNode.title)
    )
    row = db.get(PersonalSource, (node.id, source_key))
    if row is None:
        source = _offered if _offered is not None else offered_source(db, node, course, source_key, now)
        if source is None:
            return False
        row = PersonalSource(
            node_id=node.id,
            source_key=source_key,
            title=source["title"],
            state="none",
            note="",
        )
    if state is not None:
        row.state = state
    if note is not None:
        row.note = note.strip()
    if row.state == "none" and not row.note:
        if row in db:
            db.delete(row)
    else:
        db.add(row)
    return True


def record_source_feedback(
    db, user_id: str, node, roadmap, course, source_key: str, helpful: bool,
    reason: str | None, now,
) -> dict | None:
    """Thumbs up/down on any source of the stage page (#432). A catalog or web
    resource keeps the rating in resource_feedback; a thumbs-down also hides the
    source on this stage so it is not offered again. ``None`` when not offered."""
    source = offered_source(db, node, course, source_key, now)
    personal = db.get(PersonalSource, (node.id, source_key)) if source is None else None
    if source is None and personal is None:
        return None
    resource_id = (
        source["resource_id"]
        if source is not None
        else (res.id if (res := db.get(Resource, source_key)) is not None else None)
    )
    clean_reason = reason.strip() or None if reason is not None else None
    if resource_id is not None:
        db.add(
            ResourceFeedback(
                user_id=user_id,
                resource_id=resource_id,
                rating=1 if helpful else 0,
                comment=clean_reason,
            )
        )
    hidden = False
    if not helpful:
        hidden = edit_library(
            db, node, roadmap, course, source_key, "hidden", None, now, _offered=source
        )
    return {"status": "ok", "hidden": hidden}


def _is_open_oer_url(url: str | None, user: User) -> bool:
    """Exclude login/paywall URLs, blocklisted domains, and unsafe K-12 candidates."""
    if not url:
        return False
    lower = url.casefold()
    if any(marker in lower for marker in _LOGIN_MARKERS):
        return False
    policy = default_policy()
    # The paywall list is separate from the tiers: check it on its own.
    if policy.tier(url) == 0 or policy.is_paywalled(url) or policy.imitates_paywalled(url):
        return False
    if user.account_level == "k12":
        host = (urlsplit(url).hostname or "").casefold()
        is_adult = any(tok in host or tok in lower for tok in _K12_BLOCKED_TOKENS)
        doc = type("_Doc", (), {"text": lower, "lang": "vi", "adult": is_adult})()
        if content_failure(doc, type("_Learner", (), {"langs": ("vi", "en"), "k12": True})()):
            return False
    return True


def _outside_k12_scope(resource: Resource, catalog_level: str | None) -> bool:
    """A source the configured registry (or its catalog course) serves only to other
    levels: what the matcher's audience filter keeps from a K-12 learner."""
    if catalog_level is not None and catalog_level != "k12":
        return True
    provider = load_sources().provider_of(resource.canonical_url or resource.url)
    return provider is not None and "k12" not in provider.levels


def _resource_is_k12_allowed(
    resource: Resource, user: User, *, catalog_level: str | None = None
) -> bool:
    if resource.verification_status != "verified":
        return False
    # Free and registration-free must be stated, not assumed from a neutral URL.
    if resource.is_free is not True:
        return False
    if not _is_open_oer_url(resource.canonical_url or resource.url, user):
        return False
    if user.account_level == "k12":
        if _outside_k12_scope(resource, catalog_level):
            return False
        title_lower = (resource.title or "").casefold()
        is_adult = any(tok in title_lower for tok in _K12_BLOCKED_TOKENS)
        doc = type("_Doc", (), {"text": title_lower, "lang": "vi", "adult": is_adult})()
        if content_failure(doc, type("_Learner", (), {"langs": ("vi", "en"), "k12": True})()):
            return False
    return True


def _eligible_resources(db, user: User, now: datetime, resource_ids) -> dict[str, tuple]:
    """``resource_id -> (Resource, url)`` for resources the Library may link to.

    The shared catalog read gate (current checks, license, hash, canonical URL, domain
    policy) runs on every candidate, saved associations included, so a resource whose
    checks expired or failed is not served as verified; the free, paywall and K-12
    rules follow.
    """
    readable = verified_resource_map(db, now, resource_ids)
    if not readable:
        return {}
    out: dict[str, tuple] = {}
    for res, catalog_level in db.execute(
        select(Resource, CatalogCourse.level)
        .outerjoin(CatalogCourse, CatalogCourse.id == Resource.catalog_course_id)
        .where(Resource.id.in_(list(readable)))
    ).all():
        if _resource_is_k12_allowed(res, user, catalog_level=catalog_level):
            out[res.id] = (res, readable[res.id])
    return out


def _external_associations(
    db, user: User, now: datetime, course_ids: list[str]
) -> dict[str, set[tuple[str, str]]]:
    """``resource_id -> {(course_id, node_id)}``: every stage that shows the resource in
    the Library, from the same sources GET /library reads."""
    # Only each course's newest roadmap counts, as on Today and the program map: a
    # regenerated roadmap replaces the old one, so its stages' resources stay out.
    latest: dict[str, Roadmap] = {}
    for roadmap in db.scalars(
        select(Roadmap)
        .where(Roadmap.course_id.in_(course_ids), Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc(), Roadmap.id)
    ):
        latest.setdefault(roadmap.course_id, roadmap)
    roadmaps = list(latest.values())
    if not roadmaps:
        return {}
    roadmap_course = {r.id: r.course_id for r in roadmaps}
    nodes = list(
        db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id.in_(list(roadmap_course))))
    )
    if not nodes:
        return {}
    node_course = {n.id: roadmap_course[n.roadmap_id] for n in nodes}
    node_ids = list(node_course)
    found: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for nr in db.scalars(
        select(NodeResource).where(
            NodeResource.node_id.in_(node_ids),
            NodeResource.status.notin_(("replaced", "removed")),
        )
    ):
        found[nr.resource_id].add((node_course[nr.node_id], nr.node_id))
    for rec in db.scalars(
        select(Recommendation).where(
            Recommendation.node_id.in_(node_ids),
            Recommendation.user_id == user.id,
            Recommendation.kind == "catalog",
            Recommendation.dismissed_at.is_(None),
        )
    ):
        if rec.resource_ref.startswith("catalog:"):
            found[rec.resource_ref.removeprefix("catalog:")].add(
                (node_course[rec.node_id], rec.node_id)
            )
    # Matched catalog candidates not yet saved on a stage. Uploads are listed on their
    # own, so they must not take catalog slots: each stage gets a full catalog budget.
    courses_by_id = {c.id: c for c in db.scalars(select(Course).where(Course.id.in_(course_ids)))}
    matched = nodes_sources(
        db,
        nodes,
        {n.id: courses_by_id[node_course[n.id]] for n in nodes},
        now,
        limit=_EXTERNAL_PER_NODE,
        catalog_limit=_EXTERNAL_PER_NODE,
        # Free/paywall/K-12 rules apply before the per-stage cap, not after (#410).
        catalog_filter=lambda ids: set(_eligible_resources(db, user, now, ids)),
    )
    for nid, payload in matched.items():
        for src in payload.get("sources") or ():
            if src.get("kind") != "user_material" and src.get("id"):
                found[src["id"]].add((node_course[nid], nid))
    return found


def _textbook_url(url: str | None, user: User) -> str | None:
    """A textbook link only when it is openable for free; the entry itself stays."""
    return url if url and _is_open_oer_url(url, user) else None


def _access_rank(item: dict) -> int:
    """Uploads first, then free openable sources, then entries without a link."""
    if item["kind"] == "user_material":
        return 0
    return 1 if item.get("url") else 2


def unified_library(
    db,
    user: User,
    now: datetime,
    *,
    course_ids: list[str],
    kind: str | None = None,
    level: str | None = None,
    fmt: str | None = None,
) -> list[dict]:
    """Return ordered unified library items: uploads -> free openable sources -> the rest."""
    if not course_ids:
        return []

    items: list[dict] = []

    # 1. User materials (aggregated cleanly per uploaded file per course)
    material_groups = db.execute(
        select(
            Source.course_id,
            Source.file_name,
            func.min(Source.id).label("first_id"),
            func.count(Source.id).label("page_count"),
            func.max(Source.material_kind).label("material_kind"),
            func.max(Source.created_at).label("created_at"),
        )
        .where(Source.course_id.in_(course_ids), Source.kind == "material")
        .group_by(Source.course_id, Source.file_name)
        .order_by(Source.file_name)
    ).all()
    for cid, file_name, first_id, page_count, material_kind, created_at in material_groups:
        items.append(
            {
                "id": first_id,
                "course_id": cid,
                "kind": "user_material",
                "title": file_name,
                "proficiency_level": None,
                "verified": True,
                "url": None,
                "source_page": None,
                "pages": int(page_count),
                "format": "document",
                "material_kind": material_kind,
                "created_at": created_at,
            }
        )

    # 2. Textbooks from syllabus block 5
    for tb in db.scalars(
        select(CourseTextbook)
        .where(CourseTextbook.course_id.in_(course_ids))
        .order_by(CourseTextbook.required.desc(), CourseTextbook.title, CourseTextbook.id)
    ):
        prof = classify_proficiency_heuristic(tb.title, url=tb.url or "", fmt="book")
        items.append(
            {
                "id": tb.id,
                "course_id": tb.course_id,
                "kind": "textbook",
                "title": tb.title,
                "proficiency_level": prof,
                "verified": True,
                "url": _textbook_url(tb.url, user),
                "source_page": tb.source_page,
                "pages": None,
                "format": "book",
                "authors": tb.authors or "",
                "required": bool(tb.required),
            }
        )

    # 3. Free open-OER verified external resources linked to user's roadmaps/courses
    associations = _external_associations(db, user, now, course_ids)
    eligible = _eligible_resources(db, user, now, list(associations))
    for res, url in sorted(eligible.values(), key=lambda pair: (pair[0].title, pair[0].id)):
        prof = res.proficiency_level or classify_proficiency_heuristic(
            res.title, url=res.canonical_url, fmt=res.format or res.kind
        )
        res_fmt = res.format or res.kind or "article"
        for cid in sorted({cid for cid, _ in associations[res.id]}):
            items.append(
                {
                    "id": res.id,
                    "course_id": cid,
                    "kind": "external",
                    "title": res.title,
                    "proficiency_level": prof,
                    "verified": True,
                    "url": url,
                    "source_page": None,
                    "pages": None,
                    "format": res_fmt,
                }
            )

    filtered: list[dict] = []
    for item in items:
        if kind is not None and item["kind"] != kind:
            continue
        if level is not None and item["proficiency_level"] != level:
            continue
        if fmt is not None and (item.get("format") or "").casefold() != fmt.casefold():
            continue
        filtered.append(item)

    filtered.sort(
        key=lambda row: (
            _access_rank(row),
            _KIND_ORDER.get(row["kind"], 9),
            row["title"].casefold(),
            row["id"],
        )
    )
    return filtered


def _owned_node(db, user: User, node_id: str) -> tuple[RoadmapNode, str] | None:
    row = db.execute(
        select(RoadmapNode, Roadmap.course_id)
        .join(Roadmap, Roadmap.id == RoadmapNode.roadmap_id)
        .where(RoadmapNode.id == node_id, Roadmap.user_id == user.id)
    ).first()
    return (row[0], row[1]) if row is not None else None


def _stamp(db, nodes, now: datetime) -> bool:
    for n in nodes:
        if n.material_opened_at is None:
            n.material_opened_at = now
    db.commit()
    return True


def open_library_item(
    db,
    user: User,
    item_id: str,
    now: datetime,
    *,
    node_id: str | None = None,
) -> bool:
    """Record material_opened_at for the stage linked to an opened library item.

    False when the item is not in the learner's Library or ``node_id`` is not a stage it
    belongs to. Without ``node_id`` an upload or external resource opens every stage
    that lists it; with one, only that stage.
    """
    owned_src = db.scalar(
        select(Source)
        .join(Course, Course.id == Source.course_id)
        .where(Source.id == item_id, Course.owner_id == user.id)
    )
    owned_tb = (
        None
        if owned_src is not None
        else db.scalar(
            select(CourseTextbook)
            .join(Course, Course.id == CourseTextbook.course_id)
            .where(CourseTextbook.id == item_id, Course.owner_id == user.id)
        )
    )
    target = _owned_node(db, user, node_id) if node_id is not None else None
    if node_id is not None and target is None:
        return False

    if owned_src is not None:
        # GET lists one id per uploaded file: resolve every page of it.
        page_ids = select(Source.id).where(
            Source.course_id == owned_src.course_id,
            Source.file_name == owned_src.file_name,
            Source.kind == owned_src.kind,
        )
        if target is not None:
            # A stage of the file's own course that has not rejected the file: every
            # attachment of it there rejected (and none confirmed) refuses the open.
            confidences = list(
                db.scalars(
                    select(NodeMaterial.confidence).where(
                        NodeMaterial.node_id == target[0].id,
                        NodeMaterial.source_id.in_(page_ids),
                    )
                )
            )
            if target[1] != owned_src.course_id or (
                confidences and all(c <= REJECTED for c in confidences)
            ):
                return False
            return _stamp(db, [target[0]], now)
        # Without a stage: every stage the file is confirmed on (a rejected page keeps
        # confidence 0).
        return _stamp(
            db,
            db.scalars(
                select(RoadmapNode)
                .join(NodeMaterial, NodeMaterial.node_id == RoadmapNode.id)
                .join(Roadmap, Roadmap.id == RoadmapNode.roadmap_id)
                .where(
                    NodeMaterial.source_id.in_(page_ids),
                    NodeMaterial.confidence >= REVIEW,
                    Roadmap.user_id == user.id,
                    Roadmap.course_id == owned_src.course_id,
                )
                .distinct()
            ).all(),
            now,
        )

    if owned_tb is not None:
        if target is None:
            return True  # a textbook links to no stage; pass node_id to record its study
        return target[1] == owned_tb.course_id and _stamp(db, [target[0]], now)

    if db.get(Resource, item_id) is None:
        return False
    course_ids = list(db.scalars(select(Course.id).where(Course.owner_id == user.id)))
    stages = (
        _external_associations(db, user, now, course_ids).get(item_id, set())
        if course_ids
        else set()
    )
    if not stages or not _eligible_resources(db, user, now, [item_id]):
        return False  # not in the learner's Library
    stage_ids = {nid for _, nid in stages}
    if target is not None:
        return target[0].id in stage_ids and _stamp(db, [target[0]], now)
    # Like an upload, an open without a stage counts for every stage listing it.
    nodes = [n for n in (_owned_node(db, user, nid) for nid in sorted(stage_ids)) if n]
    return _stamp(db, [n[0] for n in nodes], now)
