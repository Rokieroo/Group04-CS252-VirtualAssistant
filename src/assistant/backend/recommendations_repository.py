"""Recommendation storage, feedback events and the external display cache (#155, #156).

``get_or_generate_node_recommendations`` stores what ``app.recommend`` chose for a
learner and node; every query that leaves the process goes through the search job,
whose ``SearchService`` filters PII (spec 11.1).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.catalog.proficiency import target_proficiency_from_learner
from app.curator import Curation
from app.recommend import ENOUGH, VERIFICATION, Feedback, recommend
from app.search import canonical_url
from app.vetting import Node

from .cache import cached_search_entries
from .catalog_repository import nodes_sources, verified_catalog
from .models import (
    Course,
    ExternalResult,
    Job,
    LearningOutcome,
    NodeResource,
    Recommendation,
    RecommendationEvent,
    Resource,
    Roadmap,
    RoadmapNode,
    Source,
    Syllabus,
    User,
    utcnow,
)
from .program_repository import batched_node_mastery
from .resources import (
    _outcomes,
    external_search_configured,
    learner_for,
    request_searches,
    search_signature,
)
from .schemas import (
    RecommendationEventOut,
    RecommendationOut,
    RoadmapRecommendationsSummaryOut,
)

CACHE_LIFETIME = timedelta(days=7)
RECOMMENDATION_TTL = timedelta(hours=24)
EXTERNAL = "recommender"  # external_results provider holding shown pages' title and URL
UNHELPFUL_MEMORY = 50  # latest "not helpful" answers that still lower similar sources


def get_external_cached(db: Session, query_hash: str, provider: str) -> dict | list | None:
    """Retrieve external provider results from cache if fetched within 7 days."""
    row = db.get(ExternalResult, (query_hash, provider))
    if row is None:
        return None
    if utcnow() - row.fetched_at > CACHE_LIFETIME:
        return None
    try:
        return json.loads(row.payload)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def set_external_cache(
    db: Session, query_hash: str, provider: str, payload: dict | list
) -> ExternalResult:
    """Store external results in cache with current timestamp."""
    row = _remember_external(db, query_hash, provider, payload, utcnow())
    db.commit()
    return row


def _remember_external(
    db: Session, query_hash: str, provider: str, payload: dict | list, now: datetime
) -> ExternalResult:
    """Upsert one cache row in the caller's transaction."""
    text_payload = json.dumps(payload, ensure_ascii=False)
    row = db.get(ExternalResult, (query_hash, provider))
    if row is not None:
        row.payload, row.fetched_at = text_payload, now
        return row
    row = ExternalResult(
        query_hash=query_hash, provider=provider, payload=text_payload, fetched_at=now
    )
    try:
        with db.begin_nested():
            db.add(row)
    except IntegrityError:
        # A concurrent request cached the same query first; keep theirs.
        return db.get(ExternalResult, (query_hash, provider))
    return row


def _parse_external_title_url(payload: str) -> tuple[str | None, str | None]:
    try:
        data = json.loads(payload)
        if isinstance(data, dict):
            return data.get("title"), data.get("url")
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return None, None


def enrich_recommendations(
    db: Session, recs: list[Recommendation]
) -> list[RecommendationOut]:
    """Batch-populate title and URL on RecommendationOut without N+1 queries."""
    if not recs:
        return []

    catalog_ids: set[str] = set()
    material_ids: set[str] = set()
    external_keys: set[str] = set()
    for rec in recs:
        if rec.resource_ref.startswith("catalog:"):
            catalog_ids.add(rec.resource_ref.removeprefix("catalog:"))
        elif rec.resource_ref.startswith("material:"):
            material_ids.add(rec.resource_ref.removeprefix("material:"))
        elif rec.resource_ref.startswith("external:"):
            external_keys.add(rec.resource_ref.removeprefix("external:"))

    resources = (
        {
            r.id: r
            for r in db.scalars(select(Resource).where(Resource.id.in_(catalog_ids)))
        }
        if catalog_ids
        else {}
    )
    sources = (
        {
            s.id: s
            for s in db.scalars(select(Source).where(Source.id.in_(material_ids)))
        }
        if material_ids
        else {}
    )
    externals = (
        {
            e.query_hash: e
            for e in db.scalars(
                select(ExternalResult).where(
                    ExternalResult.provider == EXTERNAL,
                    ExternalResult.query_hash.in_(external_keys),
                )
            )
        }
        if external_keys
        else {}
    )

    out: list[RecommendationOut] = []
    for rec in recs:
        title: str | None = None
        url: str | None = None
        if rec.resource_ref.startswith("catalog:"):
            resource = resources.get(rec.resource_ref.removeprefix("catalog:"))
            if resource:
                title = resource.title
                url = resource.canonical_url or resource.url
        elif rec.resource_ref.startswith("material:"):
            source = sources.get(rec.resource_ref.removeprefix("material:"))
            if source:
                title = source.file_name
        elif rec.resource_ref.startswith("external:"):
            cached = externals.get(rec.resource_ref.removeprefix("external:"))
            if cached:
                title, url = _parse_external_title_url(cached.payload)

        out.append(
            RecommendationOut(
                id=rec.id,
                node_id=rec.node_id,
                resource_ref=rec.resource_ref,
                kind=rec.kind,
                verification_status=VERIFICATION[rec.kind],
                rank=rec.rank,
                score=round(rec.score, 3),
                reason=rec.reason,
                title=title,
                url=url,
                created_at=rec.created_at,
                dismissed_at=rec.dismissed_at,
            )
        )
    return out


def enrich_recommendation(db: Session, rec: Recommendation) -> RecommendationOut:
    """Populate title and URL on RecommendationOut based on resource reference."""
    return enrich_recommendations(db, [rec])[0]


def _remember_externals(
    db: Session, items: Mapping[str, dict | list], now: datetime
) -> None:
    """Batch-upsert external display cache rows in O(1) queries."""
    if not items:
        return
    existing = {
        row.query_hash: row
        for row in db.scalars(
            select(ExternalResult).where(
                ExternalResult.provider == EXTERNAL,
                ExternalResult.query_hash.in_(items),
            )
        )
    }
    new_rows: list[ExternalResult] = []
    for key, payload in items.items():
        text_payload = json.dumps(payload, ensure_ascii=False)
        row = existing.get(key)
        if row is not None:
            row.payload, row.fetched_at = text_payload, now
        else:
            new_rows.append(
                ExternalResult(
                    query_hash=key,
                    provider=EXTERNAL,
                    payload=text_payload,
                    fetched_at=now,
                )
            )
    if not new_rows:
        return
    try:
        with db.begin_nested():
            db.add_all(new_rows)
    except IntegrityError:
        for row in new_rows:
            _remember_external(db, row.query_hash, EXTERNAL, items[row.query_hash], now)


def _outcomes_by_course(
    db: Session, course_ids: set[str]
) -> dict[str, tuple[str, ...]]:
    """Learning outcomes of each course's latest syllabus in O(1) queries."""
    if not course_ids:
        return {}
    if len(course_ids) == 1:
        (course_id,) = course_ids
        return {course_id: _outcomes(db, course_id)}
    latest_by_course: dict[str, str] = {}
    for course_id, syllabus_id in db.execute(
        select(Syllabus.course_id, Syllabus.id)
        .where(Syllabus.course_id.in_(course_ids))
        .order_by(Syllabus.created_at.desc(), Syllabus.id.desc())
    ):
        latest_by_course.setdefault(course_id, syllabus_id)
    if not latest_by_course:
        return {cid: () for cid in course_ids}
    by_syllabus: dict[str, list[str]] = defaultdict(list)
    for syllabus_id, description in db.execute(
        select(LearningOutcome.syllabus_id, LearningOutcome.description)
        .where(LearningOutcome.syllabus_id.in_(set(latest_by_course.values())))
        .order_by(LearningOutcome.code, LearningOutcome.id)
    ):
        by_syllabus[syllabus_id].append(description)
    return {
        cid: tuple(by_syllabus.get(latest_by_course.get(cid, ""), ()))
        for cid in course_ids
    }


def get_or_generate_nodes_recommendations(
    db: Session,
    nodes: Sequence[RoadmapNode],
    user_id: str,
    now: datetime,
    limit: int = 5,
    *,
    roadmaps: Mapping[str, Roadmap] | None = None,
    user: User | None = None,
) -> dict[str, list[RecommendationOut]]:
    """Active recommendations for ``nodes``, batching DB reads and writes across nodes (#276)."""
    unique_nodes = list({node.id: node for node in nodes}.values())
    if not unique_nodes:
        return {}

    node_ids = {node.id for node in unique_nodes}
    roadmap_map: dict[str, Roadmap] = dict(roadmaps) if roadmaps else {}
    missing_roadmaps = {node.roadmap_id for node in unique_nodes} - set(roadmap_map)
    if missing_roadmaps:
        for roadmap in db.scalars(select(Roadmap).where(Roadmap.id.in_(missing_roadmaps))):
            roadmap_map[roadmap.id] = roadmap

    course_ids = {roadmap_map[node.roadmap_id].course_id for node in unique_nodes}
    course_map = {
        course.id: course
        for course in db.scalars(select(Course).where(Course.id.in_(course_ids)))
    }

    active_by_node: dict[str, list[Recommendation]] = defaultdict(list)
    for row in db.scalars(
        select(Recommendation)
        .where(
            Recommendation.user_id == user_id,
            Recommendation.node_id.in_(node_ids),
            Recommendation.dismissed_at.is_(None),
        )
        .order_by(Recommendation.node_id, Recommendation.rank)
    ):
        active_by_node[row.node_id].append(row)

    feedback_map = _feedback_by_node(db, user_id, node_ids)
    mastery_by_node = batched_node_mastery(db, user_id, list(node_ids), now)
    target_by_node = {
        node.id: target_proficiency_from_learner(
            test_score=node.best_test_score,
            mastery=mastery_by_node.get(node.id),
        )
        for node in unique_nodes
    }
    outcomes_map = _outcomes_by_course(db, course_ids)

    signatures = {
        node.id: search_signature(
            db,
            node,
            course_map[roadmap_map[node.roadmap_id].course_id],
            outcomes=outcomes_map.get(roadmap_map[node.roadmap_id].course_id, ()),
        )
        for node in unique_nodes
    }
    cached_by_sig = cached_search_entries(db, signatures.values(), now)

    selected_by_node: dict[str, list[Recommendation]] = {}
    stale_nodes: list[RoadmapNode] = []
    nodes_needing_search: dict[str, None] = {}
    for node in unique_nodes:
        active = active_by_node.get(node.id, [])
        _, answered_at = feedback_map[node.id]
        cached = cached_by_sig.get(signatures[node.id])
        changed_at = max((t for t in (answered_at, cached and cached[1]) if t), default=None)
        expected_target = target_by_node[node.id]
        if active:
            newest = max(r.created_at for r in active)
            target_matches = all(r.target_proficiency == expected_target for r in active)
            # An input as new as the list came after it: an answer always refers to a list.
            if (
                target_matches
                and now - newest < RECOMMENDATION_TTL
                and (changed_at is None or changed_at < newest)
            ):
                selected_by_node[node.id] = active[:limit]
                continue
        stale_nodes.append(node)

    if stale_nodes:
        owner_map: dict[str, User] = {}
        if user is not None:
            owner_map[user.id] = user
        missing_owners = {
            roadmap_map[node.roadmap_id].user_id for node in stale_nodes
        } - set(owner_map)
        if missing_owners:
            for owner in db.scalars(select(User).where(User.id.in_(missing_owners))):
                owner_map[owner.id] = owner

        catalog = verified_catalog(db, now)

        def _build_node_rows(
            batch: Sequence[RoadmapNode],
            targets: Mapping[str, str | None],
            current_feedback_map: Mapping[str, tuple[Feedback, datetime | None]],
        ) -> tuple[dict[str, list[Recommendation]], dict[str, dict[str, dict]]]:
            batch_courses = {
                node.id: course_map[roadmap_map[node.roadmap_id].course_id]
                for node in batch
            }
            # One more database candidate per rejected source on that node, so a rejection is
            # replaced from what the database already holds (spec 11.6: no new search) without
            # enlarging sibling nodes' candidate pools.
            wanted_by_node = {
                node.id: limit + len(current_feedback_map[node.id][0].rejected)
                for node in batch
            }
            explicit_targets = {
                node.id: lvl
                for node in batch
                if (lvl := targets.get(node.id)) is not None
            }
            matched = nodes_sources(
                db,
                batch,
                batch_courses,
                now,
                limit=limit,
                limits_by_node=wanted_by_node,
                catalog_limit=limit,
                outcomes_by_course=outcomes_map,
                target_proficiency_by_node=explicit_targets,
                catalog=catalog,
            )
            built: dict[str, list[Recommendation]] = {}
            payloads_by_node: dict[str, dict[str, dict]] = {}
            for node in batch:
                roadmap = roadmap_map[node.roadmap_id]
                course = course_map[roadmap.course_id]
                feedback, _ = current_feedback_map[node.id]
                cached = cached_by_sig.get(signatures[node.id])
                target_level = targets.get(node.id)

                def vetted_pages(_node_id=node.id, _cached=cached):
                    if _cached is not None:
                        curation = Curation.from_dict(_cached[0])
                        return curation.resources + curation.reserve
                    # Searching takes minutes (fetch + judge), so it runs as a job; its results
                    # reach the next request through the cache and replace this list.
                    nodes_needing_search[_node_id] = None
                    return []

                chosen = recommend(
                    Node(node.title, outcomes_map.get(course.id, ()), node.duration_minutes),
                    learner_for(
                        course,
                        owner_map.get(roadmap.user_id),
                        proficiency_level=target_level,
                    ),
                    database=matched[node.id]["sources"],
                    external=vetted_pages,
                    feedback=feedback,
                    limit=limit,
                )
                node_rows: list[Recommendation] = []
                node_payloads: dict[str, dict] = {}
                for rank, item in enumerate(chosen, start=1):
                    if item.kind == "user_material":
                        ref = f"material:{item.source_id}"
                    elif item.kind == "catalog":
                        ref = f"catalog:{item.source_id}"
                    else:
                        key = hashlib.sha256(item.source_id.encode("utf-8")).hexdigest()
                        node_payloads[key] = {"title": item.title, "url": item.url}
                        ref = f"external:{key}"
                    node_rows.append(
                        Recommendation(
                            user_id=user_id,
                            node_id=node.id,
                            resource_ref=ref,
                            kind=item.kind,
                            rank=rank,
                            score=item.score,
                            reason=item.reason,
                            target_proficiency=target_level,
                            created_at=now,
                        )
                    )
                built[node.id] = node_rows
                payloads_by_node[node.id] = node_payloads
            return built, payloads_by_node

        built_by_node, payloads_by_node = _build_node_rows(
            stale_nodes, target_by_node, feedback_map
        )

        # Acquire RoadmapNode locks in deterministic order BEFORE dismissing or inserting
        # recommendations so PostgreSQL lock order matches assessment submits and pointer reviews.
        stale_ids = sorted(node.id for node in stale_nodes)
        db.execute(
            select(RoadmapNode.id)
            .where(RoadmapNode.id.in_(stale_ids))
            .order_by(RoadmapNode.id)
            .with_for_update()
        ).all()
        db.execute(
            update(RoadmapNode)
            .where(RoadmapNode.id.in_(stale_ids))
            .values(status=RoadmapNode.status)
        )
        fresh_scores = dict(
            db.execute(
                select(RoadmapNode.id, RoadmapNode.best_test_score).where(
                    RoadmapNode.id.in_(stale_ids)
                )
            ).all()
        )
        fresh_mastery = batched_node_mastery(db, user_id, stale_ids, now)
        # The pre-lock cache snapshot may predate a search another request stored (#410).
        stale_sigs = {signatures[node.id] for node in stale_nodes}
        pre_lock_cached = {sig: cached_by_sig.get(sig) for sig in stale_sigs}
        refreshed_cache = cached_search_entries(
            db,
            stale_sigs,
            now,
            populate_existing=True,
        )
        for sig in stale_sigs:
            if sig in refreshed_cache:
                cached_by_sig[sig] = refreshed_cache[sig]
            else:
                cached_by_sig.pop(sig, None)
        fresh_feedback_map = _feedback_by_node(db, user_id, set(stale_ids))
        fresh_active_by_node: dict[str, list[Recommendation]] = defaultdict(list)
        for row in db.scalars(
            select(Recommendation)
            .where(
                Recommendation.user_id == user_id,
                Recommendation.node_id.in_(stale_ids),
                Recommendation.dismissed_at.is_(None),
            )
            .order_by(Recommendation.node_id, Recommendation.rank)
            .execution_options(populate_existing=True)
        ):
            fresh_active_by_node[row.node_id].append(row)

        nodes_to_persist: list[RoadmapNode] = []
        changed_nodes: list[RoadmapNode] = []
        for node in stale_nodes:
            fresh_score = fresh_scores.get(node.id)
            fresh_target = target_proficiency_from_learner(
                test_score=fresh_score,
                mastery=fresh_mastery.get(node.id),
            )
            fresh_feedback, fresh_answered_at = fresh_feedback_map[node.id]
            sig = signatures[node.id]
            cached = cached_by_sig.get(sig)
            fresh_changed_at = max(
                (t for t in (fresh_answered_at, cached and cached[1]) if t),
                default=None,
            )
            fresh_active = fresh_active_by_node.get(node.id, [])
            if fresh_active:
                fresh_newest = max(r.created_at for r in fresh_active)
                fresh_target_matches = all(
                    r.target_proficiency == fresh_target for r in fresh_active
                )
                if (
                    fresh_target_matches
                    and now - fresh_newest < RECOMMENDATION_TTL
                    and (fresh_changed_at is None or fresh_changed_at < fresh_newest)
                ):
                    selected_by_node[node.id] = fresh_active[:limit]
                    nodes_needing_search.pop(node.id, None)
                    payloads_by_node.pop(node.id, None)
                    continue

            nodes_to_persist.append(node)
            if (
                fresh_target != target_by_node.get(node.id)
                or fresh_feedback != feedback_map[node.id][0]
                or cached != pre_lock_cached.get(sig)
            ):
                node.best_test_score = fresh_score
                target_by_node[node.id] = fresh_target
                feedback_map[node.id] = fresh_feedback_map[node.id]
                nodes_needing_search.pop(node.id, None)
                payloads_by_node.pop(node.id, None)
                changed_nodes.append(node)

        if changed_nodes:
            rebuilt, rebuilt_payloads = _build_node_rows(
                changed_nodes, target_by_node, feedback_map
            )
            built_by_node.update(rebuilt)
            payloads_by_node.update(rebuilt_payloads)

        if nodes_to_persist:
            persist_ids = [node.id for node in nodes_to_persist]
            db.execute(
                update(Recommendation)
                .where(
                    Recommendation.user_id == user_id,
                    Recommendation.node_id.in_(persist_ids),
                    Recommendation.dismissed_at.is_(None),
                )
                .values(dismissed_at=now)
            )
            new_rows: list[Recommendation] = []
            final_external_payloads: dict[str, dict] = {}
            for node in nodes_to_persist:
                rows_for_node = built_by_node[node.id]
                selected_by_node[node.id] = rows_for_node
                new_rows.extend(rows_for_node)
                final_external_payloads.update(payloads_by_node.get(node.id, {}))

            if new_rows:
                db.add_all(new_rows)
                db.flush()
            if final_external_payloads:
                _remember_externals(db, final_external_payloads, now)
            db.flush()

    ordered_recs: list[Recommendation] = []
    counts: list[tuple[str, int]] = []
    for node in unique_nodes:
        recs = selected_by_node.get(node.id, [])
        counts.append((node.id, len(recs)))
        ordered_recs.extend(recs)

    enriched = enrich_recommendations(db, ordered_recs)
    if stale_nodes:
        if nodes_needing_search:
            request_searches(db, list(nodes_needing_search), user_id, now)
        db.commit()

    result: dict[str, list[RecommendationOut]] = {}
    offset = 0
    for node_id, count in counts:
        result[node_id] = enriched[offset : offset + count]
        offset += count
    return result


def get_or_generate_node_recommendations(
    db: Session,
    node: RoadmapNode,
    user_id: str,
    now: datetime,
    limit: int = 5,
) -> list[RecommendationOut]:
    """The node's active recommendations, recomputed when stale or when an input changed.

    Inputs are the node's database sources, the shared external search cache and
    this learner's "not helpful" answers; a newer cache entry or answer than the
    newest recommendation means the stored list no longer reflects them.
    """
    return get_or_generate_nodes_recommendations(
        db, [node], user_id, now, limit=limit
    )[node.id]


def _has_active_search_job(db: Session, node_id: str, user_id: str) -> bool:
    escaped = node_id.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    if (
        db.scalar(
            select(Job.id)
            .where(
                Job.kind == "search_resources",
                Job.status.in_(("queued", "running")),
                Job.user_id == user_id,
                Job.dedupe_key.like(f"search_resources:{escaped}:%", escape="\\"),
            )
            .limit(1)
        )
        is not None
    ):
        return True
    # Fallback only for legacy/manual jobs queued without a dedupe_key.
    payloads = db.scalars(
        select(Job.payload).where(
            Job.kind == "search_resources",
            Job.status.in_(("queued", "running")),
            Job.user_id == user_id,
            Job.dedupe_key.is_(None),
        )
    ).all()
    for payload in payloads:
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("node_id") == node_id:
            return True
    return False


def node_recommendations_status(
    db: Session,
    node_id: str,
    user_id: str,
    recommendations: Sequence[RecommendationOut],
    *,
    limit: int = 5,
) -> str:
    """Explicit readiness state for ``GET /roadmap-nodes/{id}/recommendations`` (#558)."""
    if len(recommendations) >= min(ENOUGH, max(1, limit)):
        return "ready"
    active_search = _has_active_search_job(db, node_id, user_id)
    if active_search:
        return "searching"
    if recommendations:
        return "ready"
    if not external_search_configured():
        return "no_search_keys"
    return "insufficient"


def get_or_generate_node_recommendations_with_status(
    db: Session,
    node: RoadmapNode,
    user_id: str,
    now: datetime,
    limit: int = 5,
) -> tuple[list[RecommendationOut], str]:
    """Return ``(recommendations, status)`` for one roadmap node (#558)."""
    recommendations = get_or_generate_node_recommendations(
        db, node, user_id, now, limit=limit
    )
    status = node_recommendations_status(
        db, node.id, user_id, recommendations, limit=limit
    )
    return recommendations, status


def _ref(db: Session, item, now: datetime) -> str:
    """``kind:key`` of a recommended source; an external page is remembered for display."""
    if item.kind == "user_material":
        return f"material:{item.source_id}"
    if item.kind == "catalog":
        return f"catalog:{item.source_id}"
    key = hashlib.sha256(item.source_id.encode("utf-8")).hexdigest()
    _remember_external(db, key, EXTERNAL, {"title": item.title, "url": item.url}, now)
    return f"external:{key}"


def _feedback_by_node(
    db: Session, user_id: str, node_ids: set[str]
) -> dict[str, tuple[Feedback, datetime | None]]:
    """This learner's "not helpful" answers sliced per node in O(1) queries."""
    answers = db.execute(
        select(Recommendation, RecommendationEvent.created_at)
        .join(RecommendationEvent, RecommendationEvent.recommendation_id == Recommendation.id)
        .where(Recommendation.user_id == user_id, RecommendationEvent.event == "not_helpful")
        .order_by(RecommendationEvent.created_at.desc())
        .limit(UNHELPFUL_MEMORY)
    ).all()
    shown = enrich_recommendations(db, [rec for rec, _ in answers])
    titles = tuple(out.title for out in shown if out.title)
    rejected_by_node: dict[str, set[str]] = defaultdict(set)
    # A web page disliked in the stage's source list is still in the shared cache (#627).
    for node_id, url in db.execute(
        select(NodeResource.node_id, Resource.canonical_url)
        .join(Resource, Resource.id == NodeResource.resource_id)
        .where(NodeResource.node_id.in_(node_ids), NodeResource.status == "replaced")
    ):
        rejected_by_node[node_id].add(canonical_url(url))
    latest_by_node: dict[str, datetime] = {}
    for (rec, at), out in zip(answers, shown, strict=True):
        if rec.node_id not in node_ids:
            continue
        if rec.kind != "external" or out.url:
            key = (
                canonical_url(out.url)
                if rec.kind == "external"
                else rec.resource_ref.split(":", 1)[1]
            )
            rejected_by_node[rec.node_id].add(key)
        prev = latest_by_node.get(rec.node_id)
        if prev is None or at > prev:
            latest_by_node[rec.node_id] = at
    return {
        node_id: (
            Feedback(frozenset(rejected_by_node.get(node_id, ())), titles),
            latest_by_node.get(node_id),
        )
        for node_id in node_ids
    }


def _feedback(db: Session, user_id: str, node_id: str) -> tuple[Feedback, datetime | None]:
    """This learner's "not helpful" answers, and when the node last received one."""
    return _feedback_by_node(db, user_id, {node_id})[node_id]


def record_recommendation_event(
    db: Session,
    recommendation_id: str,
    user_id: str,
    event: str,
    now: datetime,
) -> RecommendationEventOut | None:
    """Record an interaction event (shown, opened, helpful, not_helpful, pinned)."""
    rec = db.get(Recommendation, recommendation_id)
    if rec is None or rec.user_id != user_id:
        return None

    if event == "not_helpful" and rec.node_id:
        # Same node row lock as the refresh path, so a dismissal cannot interleave with
        # a concurrent rebuild of this node's list (#410).
        db.execute(
            select(RoadmapNode.id).where(RoadmapNode.id == rec.node_id).with_for_update()
        ).all()
        db.execute(
            update(RoadmapNode)
            .where(RoadmapNode.id == rec.node_id)
            .values(status=RoadmapNode.status)
        )
        db.refresh(rec)

    event_row = RecommendationEvent(
        recommendation_id=rec.id,
        event=event,
        created_at=now,
    )
    db.add(event_row)

    if event == "not_helpful" and rec.dismissed_at is None:
        rec.dismissed_at = now

    db.commit()
    return RecommendationEventOut(
        id=event_row.id,
        recommendation_id=event_row.recommendation_id,
        event=event_row.event,
        created_at=event_row.created_at,
    )


def summarize_roadmap_recommendations(
    db: Session,
    roadmap_id: str,
    user_id: str,
) -> RoadmapRecommendationsSummaryOut | None:
    """Summarize recommendation metrics across all nodes of a roadmap."""
    roadmap = db.get(Roadmap, roadmap_id)
    if roadmap is None or roadmap.user_id != user_id:
        return None

    node_ids = list(
        db.scalars(select(RoadmapNode.id).where(RoadmapNode.roadmap_id == roadmap.id))
    )
    if not node_ids:
        return RoadmapRecommendationsSummaryOut(
            roadmap_id=roadmap.id,
            total_nodes=0,
            total_recommendations=0,
            by_kind={},
            events_summary={},
            pinned_count=0,
        )

    # Active recommendations
    active_recs = db.scalars(
        select(Recommendation).where(
            Recommendation.node_id.in_(node_ids),
            Recommendation.user_id == user_id,
            Recommendation.dismissed_at.is_(None),
        )
    ).all()

    by_kind = Counter(r.kind for r in active_recs)

    # Events summary across all recommendations (including dismissed/not_helpful ones)
    event_counts = db.execute(
        select(RecommendationEvent.event, func.count())
        .join(Recommendation, Recommendation.id == RecommendationEvent.recommendation_id)
        .where(
            Recommendation.node_id.in_(node_ids),
            Recommendation.user_id == user_id,
        )
        .group_by(RecommendationEvent.event)
    ).all()
    events_summary = {event: int(count) for event, count in event_counts}
    pinned_count = events_summary.get("pinned", 0)

    return RoadmapRecommendationsSummaryOut(
        roadmap_id=roadmap.id,
        total_nodes=len(node_ids),
        total_recommendations=len(active_recs),
        by_kind=dict(by_kind),
        events_summary=events_summary,
        pinned_count=pinned_count,
    )
