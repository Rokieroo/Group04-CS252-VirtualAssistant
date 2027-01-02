"""Owner-scoped node sources; shared catalog candidates must pass every hard check.

Nodes left ``insufficient`` are the catalog's gaps (#105): ``rematch_sources``
selects for them again once new sources are verified.
"""

import json
import threading
import weakref
from collections import OrderedDict, defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from functools import lru_cache
from typing import NamedTuple

import numpy as np
from sqlalchemy import exists, func, inspect, select
from sqlalchemy.orm import aliased, defer

from app.catalog.institutions import domain_of, parent_domains
from app.catalog.matching import CatalogIndex
from app.catalog.proficiency import target_proficiency_from_learner
from app.catalog.taxonomy import tag_node, tag_records
from app.catalog.verification import (
    FRESH_FOR,
    LABEL_CONFIDENCE,
    is_current,
    latest_results,
)
from app.llm import can_invoke_llm, get_client
from app.llm.embeddings import get_embedding_encoder
from app.roadmap import decode_covers
from app.search.service import canonical_url
from app.syllabus.anchors import textbook_lines
from app.vetting.policy import default_policy

from .catalog_models import (
    CatalogCourse,
    CatalogEmbedding,
    CatalogState,
    Institution,
    NodeMaterial,
    NodeSourceStatus,
    NodeSubject,
    ResourceSubject,
    ResourceVerification,
    SourceSubject,
)
from .jobs import handler
from .models import (
    Course,
    LearningOutcome,
    NodeResource,
    PersonalSource,
    Resource,
    Roadmap,
    RoadmapNode,
    Source,
    Syllabus,
)
from .syllabus_repository import latest_syllabus

COVERED = 0.9  # a page teaches a subject this surely, so no catalog source repeats it
ENOUGH_CATALOG = 3  # verified sources a node needs without the learner's own material
REMATCH = "rematch_sources"


VECTOR_CACHE = 4096
_vectors: OrderedDict[tuple[str, str, str, str], np.ndarray] = OrderedDict()
_vectors_lock = threading.Lock()


def _decode_vector(row: CatalogEmbedding) -> np.ndarray:
    """A stored embedding as a read-only array, decoded once per worker.

    The key is the row and the sha256 of the text it embeds, never the JSON itself:
    a 3072-float vector is ~60 KB of text, which as a key would dwarf the array.
    shortcut: up to VECTOR_CACHE arrays (~24 KB each at 3072 floats, ~100 MB) per
    worker; move vectors into pgvector before the catalog outgrows that.
    """
    key = (row.id, row.kind, row.model, row.content_hash)
    with _vectors_lock:
        vector = _vectors.get(key)
        if vector is not None:
            _vectors.move_to_end(key)
            return vector
    vector = np.asarray(json.loads(row.vector))
    vector.setflags(write=False)
    with _vectors_lock:
        _vectors[key] = vector
        if len(_vectors) > VECTOR_CACHE:
            _vectors.popitem(last=False)
    return vector


@lru_cache(maxsize=8192)
def _canon_url(url: str) -> str:
    return canonical_url(url)


@lru_cache(maxsize=8192)
def _policy_tier(policy, url: str) -> int:
    return policy.tier(url).value


def _verified_resource_filter():
    return (Resource.verification_status == "verified", Resource.failed_checks < 2)


def _load_verified_checks(db, resource_ids=None):
    stmt = (
        select(
            ResourceVerification.resource_id,
            ResourceVerification.check_name,
            ResourceVerification.result,
            ResourceVerification.checked_at,
        )
        .join(Resource, Resource.id == ResourceVerification.resource_id)
        .where(*_verified_resource_filter())
        .order_by(ResourceVerification.checked_at.desc(), ResourceVerification.id.desc())
    )
    if resource_ids is not None:
        stmt = stmt.where(Resource.id.in_(resource_ids))
    return latest_results(db.execute(stmt))


def _passes_read_gate(resource: Resource, checks, now, policy) -> tuple[bool, int]:
    if (
        not is_current(checks.get(resource.id, {}), now)
        or not resource.license
        or not resource.content_hash
        or not resource.canonical_url
        or resource.http_status not in {None, 200}
    ):
        return False, 0
    policy_tier = _policy_tier(policy, resource.url)
    if policy_tier == 0 or resource.canonical_url != _canon_url(resource.url):
        return False, policy_tier
    return True, policy_tier


_PROFICIENCY_COLUMN_CACHE: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _has_resource_proficiency_column(db) -> bool:
    bind = db.get_bind()
    engine = getattr(bind, "engine", bind)
    cached = _PROFICIENCY_COLUMN_CACHE.get(engine)
    if cached is not None:
        return cached
    has_col = any(
        col["name"] == "proficiency_level"
        for col in inspect(db.connection()).get_columns(Resource.__tablename__)
    )
    _PROFICIENCY_COLUMN_CACHE[engine] = has_col
    return has_col


def verified_resource_map(db, now, resource_ids) -> dict[str, str]:
    """Scoped ``resource_id -> canonical_url`` for already-identified resources.

    Applies the exact same verification and policy checks as :func:`verified_resources`
    without reading catalog-wide embeddings, tags or institutions (#102, #168).
    """
    ids = list(dict.fromkeys(i for i in resource_ids if i))
    if not ids:
        return {}
    policy = default_policy()
    checks = _load_verified_checks(db, ids)
    stmt = select(Resource).where(Resource.id.in_(ids), *_verified_resource_filter())
    if not _has_resource_proficiency_column(db):
        stmt = stmt.options(defer(Resource.proficiency_level))
    rows = db.scalars(stmt)
    return {
        r.id: r.canonical_url
        for r in rows
        if _passes_read_gate(r, checks, now, policy)[0]
    }


class VerifiedCatalog(NamedTuple):
    """What learners may see and its match index; shared, so callers never mutate it."""

    rows: list[dict]
    index: CatalogIndex


def verified_catalog(db, now) -> VerifiedCatalog:
    """The verified catalog, built once per catalog version and worker (#232).

    The version is read before the rows, so a write that commits in between at worst
    costs one more rebuild on the next request; it never keeps stale rows.
    """
    cache = db.info.get("catalog_cache")
    if cache is None:
        return _build_catalog(db, now)[0]
    if cache.versioned is None:  # a process may start on a database before migration 0023
        cache.versioned = inspect(db.connection()).has_table(CatalogState.__tablename__)
    version = _catalog_version(db) if cache.versioned else None
    return cache.get(version, now, lambda: _build_catalog(db, now))


def _catalog_version(db):
    """``catalog_state.version`` as this transaction may cache under it, or None.

    On PostgreSQL the version changes when a writer commits (migration 0023), so a
    transaction that wrote catalog rows itself sees rows no one else does yet.
    """
    columns = [CatalogState.version]
    if db.get_bind().dialect.name == "postgresql":
        columns.append(func.current_setting("pathly.catalog_written", True))
    row = db.execute(select(*columns).where(CatalogState.id == 1)).first()
    if row is None or "yes" in row[1:]:
        return None
    return row[0]


def verified_resources(db, now):
    """Bulk read of what learners may see (``verification.is_current``).

    Read paths do not mutate the catalog.
    """
    return verified_catalog(db, now).rows


def _valid_until(checks, now):
    """The first moment from ``now`` when time alone changes ``is_current`` for a row."""
    moments = (at if at > now else at + FRESH_FOR
               for latest in checks.values() for _, at in latest.values())
    return min((moment for moment in moments if moment >= now), default=None)


def _build_catalog(db, now) -> tuple[VerifiedCatalog, datetime | None]:
    policy = default_policy()
    verified_filter = _verified_resource_filter()
    checks = _load_verified_checks(db)
    tags = defaultdict(set)
    for row in db.scalars(
        select(ResourceSubject)
        .join(Resource, Resource.id == ResourceSubject.resource_id)
        .where(ResourceSubject.confidence >= 0.6, *verified_filter)
    ):
        tags[row.resource_id].add(row.subject_id)
    institutions = {}  # domain -> its best-tier institution
    for org in db.scalars(select(Institution).order_by(Institution.tier, Institution.ror_id)):
        institutions.setdefault(domain_of(org.domain), org)
    vectors = {  # decoded once per worker (_decode_vector), not once per request
        r.id: (_decode_vector(r), r.model)
        for r in db.scalars(
            select(CatalogEmbedding)
            .join(Resource, Resource.id == CatalogEmbedding.id)
            .where(CatalogEmbedding.kind == "resource", *verified_filter)
        )
    }
    rows = []
    has_proficiency = _has_resource_proficiency_column(db)
    catalog_stmt = (
        select(Resource, CatalogCourse)
        .outerjoin(CatalogCourse, Resource.catalog_course_id == CatalogCourse.id)
        .where(*verified_filter)
    )
    if not has_proficiency:
        catalog_stmt = catalog_stmt.options(defer(Resource.proficiency_level))
    for resource, course in db.execute(catalog_stmt):
        ok, policy_tier = _passes_read_gate(resource, checks, now, policy)
        if not ok:
            continue
        matching = [
            institutions[domain]
            for domain in parent_domains(resource.url)
            if domain in institutions
        ]
        institution = min(matching, key=lambda org: org.tier) if matching else None
        tier = min([org.tier for org in matching] + [policy_tier])
        rows.append(
            {
                "id": resource.id,
                "kind": "catalog" if resource.catalog_course_id else "web",
                "title": resource.title,
                "url": resource.canonical_url,
                "provider": resource.provider,
                "institution": institution.name if institution else None,
                "license": resource.license,
                "format": resource.format or resource.kind,
                "duration_min": resource.duration_min,
                "verification_status": "verified",
                "lang": resource.lang,
                "level": course.level if course else "undergrad",
                "proficiency_level": resource.proficiency_level if has_proficiency else None,
                "domain": domain_of(resource.url),
                "tier": tier,
                "subjects": tags[resource.id],
                "is_free": resource.is_free,
                "vector": vectors.get(resource.id, (None, None))[0],
                "vector_model": vectors.get(resource.id, (None, None))[1],
            }
        )
    return VerifiedCatalog(rows, CatalogIndex(rows)), _valid_until(checks, now)


def _syllabus_context_by_course(
    db,
    course_ids: set[str],
    outcomes_by_course: Mapping[str, Sequence[str]] | None = None,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Latest syllabus outcomes and textbook lines per course in O(1) queries."""
    if not course_ids:
        return {}, {}
    latest_id_by_course: dict[str, str] = {}
    for course_id, syllabus_id in db.execute(
        select(Syllabus.course_id, Syllabus.id)
        .where(Syllabus.course_id.in_(course_ids))
        .order_by(Syllabus.created_at.desc(), Syllabus.id.desc())
    ):
        latest_id_by_course.setdefault(course_id, syllabus_id)
    if not latest_id_by_course:
        return {cid: list((outcomes_by_course or {}).get(cid, ())) for cid in course_ids}, {
            cid: [] for cid in course_ids
        }
    latest_ids = set(latest_id_by_course.values())
    raw_by_id = dict(
        db.execute(
            select(Syllabus.id, Syllabus.raw_text).where(Syllabus.id.in_(latest_ids))
        ).all()
    )
    textbooks = {
        cid: textbook_lines(raw_by_id.get(latest_id_by_course[cid], ""))
        if cid in latest_id_by_course
        else []
        for cid in course_ids
    }
    if outcomes_by_course is not None:
        return {cid: list(outcomes_by_course.get(cid, ())) for cid in course_ids}, textbooks
    by_syllabus: dict[str, list[str]] = defaultdict(list)
    for syllabus_id, description in db.execute(
        select(LearningOutcome.syllabus_id, LearningOutcome.description)
        .where(LearningOutcome.syllabus_id.in_(latest_ids))
        .order_by(LearningOutcome.code, LearningOutcome.id)
    ):
        by_syllabus[syllabus_id].append(description)
    outcomes = {
        cid: by_syllabus.get(latest_id_by_course[cid], [])
        if cid in latest_id_by_course
        else []
        for cid in course_ids
    }
    return outcomes, textbooks


_FILTER_CHUNK = 200  # keeps SQLite IN(...) queries well below its bind parameter limit


def _apply_filter_chunked(catalog_filter, ids: Sequence[str]) -> set[str]:
    allowed: set[str] = set()
    for offset in range(0, len(ids), _FILTER_CHUNK):
        allowed.update(catalog_filter(list(ids[offset : offset + _FILTER_CHUNK])))
    return allowed


def _match_eligible(catalog, context, room: int, exclude, catalog_filter) -> list:
    """Top ``room`` catalog matches, skipping candidates ``catalog_filter`` rejects.

    For a ``CatalogIndex`` with full audience/subject context, eligibility runs on the
    node's audience+subject pool before ``match`` so rejected candidates cannot crowd out
    eligible ones inside the matcher's candidate window or domain cap. Otherwise batches
    widen until ``room`` eligible matches are collected or the candidate pool is exhausted.
    """
    if catalog_filter is None or room <= 0:
        return catalog.index.match(context, limit=room, exclude=exclude)

    seen = set(exclude)
    index = getattr(catalog, "index", None)
    if (
        isinstance(index, CatalogIndex)
        and context.get("title")
        and context.get("language")
        and context.get("level")
    ):
        subjects = context.get("subjects") or ()
        if not subjects:
            return []
        language = context["language"]
        level = context["level"]
        pool_ids = [
            r["id"]
            for r in index.rows
            if r["id"] not in seen
            and r.get("lang") == language
            and r.get("level") == level
            and any(s in r.get("subjects", ()) for s in subjects)
        ]
        if not pool_ids:
            return []
        allowed = _apply_filter_chunked(catalog_filter, pool_ids)
        if not allowed:
            return []
        ineligible = {rid for rid in pool_ids if rid not in allowed}
        return index.match(context, limit=room, exclude=seen | ineligible)

    picked: list = []
    batch_limit = min(room * 4, _FILTER_CHUNK)
    while len(picked) < room:
        batch = catalog.index.match(context, limit=batch_limit, exclude=seen)
        if not batch:
            break
        fresh = [r for r in batch if r["id"] not in seen]
        if not fresh:
            break
        allowed = _apply_filter_chunked(catalog_filter, [r["id"] for r in fresh])
        for r in fresh:
            rid = r["id"]
            seen.add(rid)
            if rid in allowed:
                picked.append(r)
                if len(picked) >= room:
                    break
        if batch_limit < _FILTER_CHUNK:
            batch_limit = min(batch_limit * 2, _FILTER_CHUNK)
    return picked[:room]


def nodes_sources(
    db,
    nodes: Sequence[RoadmapNode],
    courses_by_node: Mapping[str, Course],
    now,
    *,
    limit: int = 5,
    limits_by_node: Mapping[str, int] | None = None,
    catalog_limit: int | None = None,
    outcomes_by_course: Mapping[str, Sequence[str]] | None = None,
    target_proficiency_by_node: Mapping[str, str] | None = None,
    catalog=None,
    catalog_filter: Callable[[list[str]], set[str]] | None = None,
):
    """Bulk node-source matching across one or many courses/roadmaps in O(1) SQL (#276).

    ``catalog_limit`` gives every node its own catalog budget, whatever its uploads
    (the Library lists uploads separately); by default uploads share ``limit``.
    ``catalog_filter`` returns the eligible subset of candidate ids; it runs before
    each node's catalog budget is capped, so ineligible matches cannot crowd out an
    eligible one (#410).
    """
    if not nodes:
        return {}
    identifiers = [n.id for n in nodes]
    course_ids = {courses_by_node[n.id].id for n in nodes}
    node_vectors = {
        r.id: (_decode_vector(r), r.model)
        for r in db.scalars(
            select(CatalogEmbedding).where(
                CatalogEmbedding.kind == "node",
                CatalogEmbedding.id.in_(identifiers),
            )
        )
    }
    tags = defaultdict(set)
    tagged_nodes: set[str] = set()
    for node_id, subject_id, confidence in db.execute(
        select(NodeSubject.node_id, NodeSubject.subject_id, NodeSubject.confidence).where(
            NodeSubject.node_id.in_(identifiers)
        )
    ):
        tagged_nodes.add(node_id)
        if confidence >= 0.6:
            tags[node_id].add(subject_id)
    attached = (
        NodeMaterial.node_id.in_(identifiers),
        Source.course_id.in_(course_ids),
        NodeMaterial.confidence >= 0.6,
    )
    marked = {
        tuple(row)
        for row in db.execute(
            select(PersonalSource.node_id, PersonalSource.source_key).where(
                PersonalSource.node_id.in_(identifiers)
            )
        )
    }
    materials = defaultdict(dict)  # node -> file name -> one item for all its pages
    for node_id, source_course_id, source_id, file_name, page in db.execute(
        # Page text stays in the database: only the citation is needed here.
        select(
            NodeMaterial.node_id,
            Source.course_id,
            Source.id,
            Source.file_name,
            Source.page,
        )
        .join(Source, NodeMaterial.source_id == Source.id)
        .where(*attached)
        .order_by(Source.file_name, Source.page)
    ):
        if source_course_id != courses_by_node[node_id].id:
            continue
        item = materials[node_id].setdefault(
            file_name,
            {
                "kind": "user_material",
                "id": source_id,
                "title": file_name,
                "source_id": source_id,
                "pages": [],
                "url": None,
                "provider": "user",
                "institution": None,
                "license": "private",
                "format": "document",
                "duration_min": None,
                "verification_status": "private",
                "score": 1.0,
                "reason": "Your material",
            },
        )
        item["pages"].append(page)
        # A pin, hide or note names the page that came first then; others may precede it now.
        if (node_id, source_id) in marked and (node_id, item["id"]) not in marked:
            item["id"] = item["source_id"] = source_id
    covered_subjects = defaultdict(set)  # what the learner's own pages already teach
    for node_id, source_course_id, subject_id in db.execute(
        select(NodeMaterial.node_id, Source.course_id, SourceSubject.subject_id)
        .join(Source, NodeMaterial.source_id == Source.id)
        .join(SourceSubject, SourceSubject.source_id == Source.id)
        .where(*attached, SourceSubject.confidence >= COVERED)
    ):
        if source_course_id != courses_by_node[node_id].id:
            continue
        covered_subjects[node_id].add(subject_id)
    outcomes_map, textbooks_map = _syllabus_context_by_course(
        db, course_ids, outcomes_by_course=outcomes_by_course
    )
    for node in nodes:
        if node.id not in tagged_nodes:
            course = courses_by_node[node.id]
            tags[node.id].update(
                t.subject_id
                for t in tag_node(
                    node,
                    course=course.title,
                    outcomes=outcomes_map.get(course.id, ()),
                )
                if t.confidence >= 0.6
            )
    rejected = defaultdict(set)
    for row in db.scalars(
        select(NodeResource).where(
            NodeResource.node_id.in_(identifiers), NodeResource.status == "replaced"
        )
    ):
        rejected[row.node_id].add(row.resource_id)
    catalog = verified_catalog(db, now) if catalog is None else catalog
    active_filter = catalog_filter
    if catalog_filter is not None:
        eligibility_cache: dict[str, bool] = {}

        def _memoized_filter(ids: list[str]) -> set[str]:
            missing = [rid for rid in dict.fromkeys(ids) if rid not in eligibility_cache]
            if missing:
                allowed_missing = _apply_filter_chunked(catalog_filter, missing)
                for rid in missing:
                    eligibility_cache[rid] = rid in allowed_missing
            return {rid for rid in ids if eligibility_cache.get(rid, False)}

        active_filter = _memoized_filter
    result = {}
    for node in nodes:
        course = courses_by_node[node.id]
        node_limit = (
            limits_by_node.get(node.id, limit) if limits_by_node is not None else limit
        )
        # The learner's own files come first (spec 12.1), one item per file.
        private = list(materials[node.id].values())[:node_limit]
        explicit_target = (target_proficiency_by_node or {}).get(node.id)
        target_proficiency = target_proficiency_from_learner(
            test_score=getattr(node, "best_test_score", None),
            explicit_level=explicit_target,
        )
        context = {
            "title": node.title,
            "vector": node_vectors.get(node.id, (None, None))[0],
            "vector_model": node_vectors.get(node.id, (None, None))[1],
            "subjects": tags[node.id],
            "language": course.language,
            "level": "undergrad" if course.level == "university" else course.level,
            "outcomes": outcomes_map.get(course.id, []),
            "textbooks": textbooks_map.get(course.id, []),
            "target_proficiency": target_proficiency,
        }
        taught = covered_subjects[node.id]  # by the learner's own pages
        exclude = rejected[node.id] | (
            {r["id"] for r in catalog.rows if taught.issuperset(r["subjects"])}
            if taught
            else set()
        )
        # A node with private material still gets up to 3 catalog sources for the
        # subjects that material does not cover, within ``node_limit`` items in all.
        if catalog_limit is not None:
            room = max(catalog_limit, node_limit)
        else:
            room = min(3, node_limit - len(private)) if private else node_limit
        ranked = _match_eligible(catalog, context, room, exclude, active_filter)
        public = [
            {
                k: r.get(k)
                for k in (
                    "kind",
                    "id",
                    "title",
                    "url",
                    "provider",
                    "institution",
                    "license",
                    "format",
                    "lang",
                    "duration_min",
                    "proficiency_level",
                    "is_free",
                    "verification_status",
                    "score",
                    "reason",
                )
            }
            for r in ranked
        ]
        sources = private + public
        covered = bool(private) or len(public) >= ENOUGH_CATALOG
        result[node.id] = {
            "node_id": node.id,
            # Fewer sources stay visible, but the node is a gap for #105 to fill.
            "status": "ready" if covered else "insufficient",
            "source_count": len(sources),
            "user_material_count": len(private),
            "sources": sources,
        }
    return result


def node_sources(
    db,
    nodes,
    roadmap,
    course,
    now,
    *,
    limit=5,
    target_proficiency_by_node=None,
    catalog=None,
):
    """One bulk context for a full roadmap, avoiding a query per node (#102).

    ``catalog`` is ``verified_catalog(db, now)``, passed by callers that match
    several roadmaps in one transaction so the catalog is read once.
    """
    del roadmap
    return nodes_sources(
        db,
        nodes,
        {n.id: course for n in nodes},
        now,
        limit=limit,
        target_proficiency_by_node=target_proficiency_by_node,
        catalog=catalog,
    )


def refresh_node_sources(db, nodes, roadmap, course, now):
    """Write selections only from explicit generation/search jobs, never from GET."""
    latest = latest_syllabus(db, course.id)
    outcomes = (
        list(
            db.scalars(
                select(LearningOutcome.description).where(
                    LearningOutcome.syllabus_id == latest.id
                )
            )
        )
        if latest
        else []
    )
    titles = dict(
        db.execute(
            select(RoadmapNode.id, RoadmapNode.title).where(
                RoadmapNode.roadmap_id == roadmap.id
            )
        ).all()
    )
    raw_llm = get_client()
    tag_records(
        db,
        "node",
        [
            {
                "id": node.id,
                "title": node.title,
                "course": course.title,
                "outcomes": outcomes,
                "covers": [
                    titles[i] for i in decode_covers(node.covers) if i in titles
                ],
            }
            for node in nodes
        ],
        embedding=get_embedding_encoder(),
        llm=raw_llm if can_invoke_llm(raw_llm) else None,
    )
    return save_node_sources(db, nodes, roadmap, course, now)


def save_node_sources(db, nodes, roadmap, course, now, *, catalog=None):
    """Select sources for already-tagged nodes and record each node's status."""
    result = node_sources(db, nodes, roadmap, course, now, catalog=catalog)
    if not result:
        return result

    node_ids = list(result.keys())
    statuses_by_node = {
        row.node_id: row
        for row in db.scalars(
            select(NodeSourceStatus).where(NodeSourceStatus.node_id.in_(node_ids))
        )
    }
    existing_links = list(
        db.scalars(select(NodeResource).where(NodeResource.node_id.in_(node_ids)))
    )
    links_by_pair = {(link.node_id, link.resource_id): link for link in existing_links}
    shown_by_node: dict[str, list[NodeResource]] = defaultdict(list)
    for link in existing_links:
        if link.status == "shown":
            shown_by_node[link.node_id].append(link)

    new_rows: list[object] = []
    for node_id, value in result.items():
        signal = statuses_by_node.get(node_id)
        if signal is None:
            new_rows.append(
                NodeSourceStatus(
                    node_id=node_id, status=value["status"], updated_at=now
                )
            )
        else:
            signal.status, signal.updated_at = value["status"], now
        selected = {
            r["id"]: r for r in value["sources"] if r["kind"] != "user_material"
        }
        for resource_id, resource in selected.items():
            link = links_by_pair.get((node_id, resource_id))
            if link is None:
                new_rows.append(
                    NodeResource(
                        node_id=node_id,
                        resource_id=resource_id,
                        relevance_score=resource["score"],
                    )
                )
            else:
                link.status = "shown"
                link.relevance_score = resource["score"]
        for link in shown_by_node.get(node_id, ()):
            if link.resource_id not in selected:
                link.status = "removed"
    if new_rows:
        db.add_all(new_rows)
    return result


# --- gaps (#105) ---------------------------------------------------------------------


def current_nodes():
    """Nodes of each course's newest roadmap, the one its learner follows."""
    newer = aliased(Roadmap)
    current = select(Roadmap.id).where(
        ~exists().where(newer.course_id == Roadmap.course_id, newer.created_at > Roadmap.created_at)
    )
    return select(RoadmapNode.id).where(RoadmapNode.roadmap_id.in_(current))


def insufficient_nodes():
    """Ids of current nodes whose last selection left them ``insufficient``."""
    return select(NodeSourceStatus.node_id).where(
        NodeSourceStatus.status == "insufficient",
        NodeSourceStatus.node_id.in_(current_nodes()),
    )


def gap_subjects(db) -> dict[str, int]:
    """Subject label -> insufficient nodes carrying it, the labels to ingest for."""
    return dict(
        db.execute(
            select(NodeSubject.subject_id, func.count())
            .where(
                NodeSubject.node_id.in_(insufficient_nodes()),
                NodeSubject.confidence >= LABEL_CONFIDENCE,
            )
            .group_by(NodeSubject.subject_id)
            .order_by(NodeSubject.subject_id)
        ).all()
    )


def rematch_insufficient(db, now) -> dict:
    """Select again for insufficient nodes, e.g. after new sources were verified.

    Labels stay as they are (no embedding calls) and the catalog is read once for
    every roadmap, so the cost grows with the catalog, not with the learners.
    """
    # shortcut: one job re-matches every insufficient node; chain batches of roadmaps
    # once that nears the 10-minute job lease (thousands of roadmaps with gaps).
    nodes = list(db.scalars(select(RoadmapNode).where(RoadmapNode.id.in_(insufficient_nodes()))))
    if not nodes:
        return {"insufficient_before": 0, "insufficient_after": 0}
    by_roadmap = defaultdict(list)
    for node in nodes:
        by_roadmap[node.roadmap_id].append(node)
    roadmaps_by_id = {
        r.id: r
        for r in db.scalars(select(Roadmap).where(Roadmap.id.in_(by_roadmap.keys())))
    }
    course_ids = {r.course_id for r in roadmaps_by_id.values()}
    courses_by_id = (
        {
            c.id: c
            for c in db.scalars(select(Course).where(Course.id.in_(course_ids)))
        }
        if course_ids
        else {}
    )
    catalog = verified_catalog(db, now)
    for roadmap_id, group in by_roadmap.items():
        roadmap = roadmaps_by_id.get(roadmap_id)
        if roadmap is None:
            continue
        save_node_sources(
            db,
            group,
            roadmap,
            courses_by_id.get(roadmap.course_id),
            now,
            catalog=catalog,
        )
    db.flush()
    after = db.scalar(select(func.count()).select_from(insufficient_nodes().subquery()))
    return {"insufficient_before": len(nodes), "insufficient_after": after}


@handler(REMATCH)
def rematch_sources(db, payload, now) -> dict:
    return rematch_insufficient(db, now)
