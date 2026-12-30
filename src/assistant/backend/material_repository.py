"""A learner's own material on their roadmap (#114): mapping job, review, deletion.

Private by construction: material lives in ``sources`` (per page), ``node_materials``
and owner-scoped ``exercises`` only, never in the shared ``resources`` catalog, and
never goes through public verification (ADR 004). Callers check course ownership.

Mapping runs as a background job ("map_materials") after an upload or a new
roadmap: it may call the LLM once per file, which does not belong in a request.
The job only rewrites "auto" rows, so it is safe to repeat (jobs are at least once)
and never overrides what the learner confirmed or rejected. Each mapped file's
numbered exercises are quoted right after it is mapped (#226), with no model.
"""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select

from app.catalog.exercises import extract_document, store_private
from app.catalog.taxonomy import ensure_taxonomy, tag_resource
from app.llm import can_invoke_llm, get_client
from app.llm.embeddings import get_embedding_encoder
from app.materials import REVIEW, Node, count_bilingual_hits, map_pages

from .catalog_models import Exercise, NodeMaterial, SourceSubject
from .jobs import enqueue, handler
from .llm_usage import track_llm_usage
from .models import Course, Job, Roadmap, RoadmapNode, Source

MAP_JOB = "map_materials"
ATTACHED, REJECTED = 1.0, 0.0  # confidence of the learner's own decisions
# A page that only shares words with the node's title (#531): always a suggestion.
KEYWORD = 0.3
KEYWORD_PAGES = 6  # as many pages as a stage check reads for one node
_WORD_RE = re.compile(r"[a-zA-Z0-9_À-ỹ]{3,}")  # the words a stage check matches on
_STOPWORDS = frozenset(
    {
        "and",
        "the",
        "for",
        "with",
        "from",
        "into",
        "that",
        "this",
        "week",
        "part",
        "unit",
        "chapter",
        "section",
        "lesson",
        "module",
        "topic",
        "các",
        "của",
        "cho",
        "trong",
        "với",
        "một",
        "những",
        "về",
        "tuần",
        "chương",
        "bài",
        "phần",
        "mục",
    }
)


def _tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFC", text).casefold()
    return set(_WORD_RE.findall(normalized))


def _term_matches(term: str, page_tokens: set[str]) -> bool:
    if term in page_tokens:
        return True
    if len(term) < 4:
        return False
    if f"{term}s" in page_tokens or f"{term}es" in page_tokens:
        return True
    if term.endswith("s") and len(term) >= 5 and term[:-1] in page_tokens:
        return True
    return term.endswith("es") and len(term) >= 6 and term[:-2] in page_tokens


def latest_roadmap(db, course_id: str) -> Roadmap | None:
    return db.scalars(
        select(Roadmap)
        .where(Roadmap.course_id == course_id)
        .order_by(Roadmap.created_at.desc())
        .limit(1)
    ).first()


def enqueue_mapping(
    db, course: Course, now: datetime, *, file_name=None, source_ids=None
) -> Job | None:
    """Queue a mapping run when there is both material and a roadmap to map it onto.
    With ``source_ids`` it places only these pages; the others keep their stages."""
    query = select(Source.id).where(Source.course_id == course.id, Source.kind == "material")
    if file_name is not None:
        query = query.where(Source.file_name == file_name)
    if db.scalar(query.limit(1)) is None or latest_roadmap(db, course.id) is None:
        return None
    payload = {"course_id": course.id, "file_name": file_name, "source_ids": source_ids}
    return enqueue(db, MAP_JOB, payload, now=now, user_id=course.owner_id)


def is_mapped(db, course_id: str, file_name: str) -> bool:
    """Whether a mapping run or the learner has already placed any page of this file."""
    return (
        db.scalar(
            select(NodeMaterial.source_id)
            .join(Source, Source.id == NodeMaterial.source_id)
            .where(Source.course_id == course_id, Source.file_name == file_name)
            .limit(1)
        )
        is not None
    )


@dataclass(frozen=True)
class _SourceSnap:
    id: str
    file_name: str
    page: int
    text: str
    visual_notes: str | None


@handler(MAP_JOB)
def map_materials(db, payload: dict, now: datetime) -> dict:
    """Suggest a node for every page of the course's material (or of one file)."""
    course = db.get(Course, payload["course_id"])
    roadmap = latest_roadmap(db, course.id) if course else None
    if roadmap is None:
        return {"status": "nothing_to_map"}
    course_id = course.id
    owner_id = course.owner_id
    # Milestones examine topics; material is attached to the topics themselves.
    nodes = [
        Node(node.id, node.title)
        for node in db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap.id, RoadmapNode.type == "topic")
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.title)
        )
    ]
    query = select(Source).where(Source.course_id == course_id, Source.kind == "material")
    if payload.get("file_name"):
        query = query.where(Source.file_name == payload["file_name"])
    files: dict[str, list[_SourceSnap]] = defaultdict(list)
    for source in db.scalars(query.order_by(Source.file_name, Source.page)):
        files[source.file_name].append(
            _SourceSnap(
                id=source.id,
                file_name=source.file_name,
                page=source.page,
                text=source.text,
                visual_notes=source.visual_notes,
            )
        )
    only = set(payload["source_ids"]) if payload.get("source_ids") is not None else None
    # Release read transaction before running per-file embedding/LLM calls (#704).
    db.rollback()
    raw_llm, embedding = get_client(), get_embedding_encoder()
    llm = raw_llm if can_invoke_llm(raw_llm) else None
    active_llm = llm if can_invoke_llm(llm) else None
    counts = {"status": "done", "files": len(files), "attached": 0, "suggested": 0}
    with track_llm_usage(db, "map_materials", now, keep_empty=False):
        for file_name, sources in files.items():
            # The whole file is read for context, also when only some pages need a place.
            unplaced = sources if only is None else [s for s in sources if s.id in only]
            if not unplaced:
                continue  # a later upload replaced them, and has its own run
            # Vision notes carry what the text layer misses (diagrams, photos).
            pages = [f"{s.text}\n{s.visual_notes or ''}" for s in sources]
            matches = map_pages(pages, nodes, embedding=embedding, llm=llm)
            page_tags = {}
            for source in unplaced:
                best: dict[str, float] = {}
                for tag in tag_resource({"title": source.text[:12000]}, llm=active_llm):
                    best[tag.subject_id] = max(tag.confidence, best.get(tag.subject_id, 0.0))
                page_tags[source.id] = best
            unplaced_ids = [s.id for s in unplaced]
            live_rows = list(
                db.scalars(
                    select(Source)
                    .where(Source.id.in_(unplaced_ids))
                    .order_by(Source.page)
                )
            )
            if not live_rows:
                db.rollback()
                continue
            ensure_taxonomy(db)
            live_ids = [row.id for row in live_rows]
            db.execute(delete(SourceSubject).where(SourceSubject.source_id.in_(live_ids)))
            for row in live_rows:
                best = page_tags.get(row.id, {})
                db.add_all(
                    SourceSubject(source_id=row.id, subject_id=subject, confidence=confidence)
                    for subject, confidence in best.items()
                )
            db.flush()
            for match in _save(db, live_rows, matches):
                counts["attached" if match.confidence >= REVIEW else "suggested"] += 1
            store_private(db, course_id, file_name, owner_id)
            db.commit()  # commit each file and release the txn before the next file's LLM calls
    return counts


def _save(db, sources, matches):
    """Replace the "auto" rows of these pages; pages the learner decided are kept."""
    ids = [source.id for source in sources]
    db.execute(
        delete(NodeMaterial).where(
            NodeMaterial.source_id.in_(ids), NodeMaterial.method == "auto"
        )
    )
    decided = {
        (row.node_id, row.source_id): row.confidence
        for row in db.scalars(select(NodeMaterial).where(NodeMaterial.source_id.in_(ids)))
    }
    confirmed = {source for (_, source), value in decided.items() if value >= REVIEW}
    by_page = {source.page: source for source in sources}
    saved = []
    for match in matches:
        source = by_page.get(match.page)
        if source is None or source.id in confirmed or (match.node_id, source.id) in decided:
            continue
        db.add(
            NodeMaterial(
                node_id=match.node_id,
                source_id=source.id,
                confidence=match.confidence,
                method="auto",
            )
        )
        saved.append(match)
    db.flush()
    return saved


def node_materials(
    db, node: RoadmapNode, course_id: str | None = None
) -> list[dict]:
    """Pages attached to or suggested for ``node``, grouped by file; rejected ones left out.

    When nothing is mapped to the node yet, the course's own pages that share words
    with its title are suggested: they are the pages its stage check quotes (#531).
    """
    rows = db.execute(
        select(NodeMaterial, Source)
        .join(Source, NodeMaterial.source_id == Source.id)
        .where(NodeMaterial.node_id == node.id)
    ).all()
    found = [
        (source, row.confidence, row.method)
        for row, source in rows
        if row.confidence > REJECTED
    ]
    if not found:
        decided = {source.id for _, source in rows}
        found = [
            (source, KEYWORD, "auto")
            for source in keyword_pages(
                db, node, course_id=course_id, exclude_ids=decided
            )
        ]
    files = {}
    for source, confidence, method in sorted(
        found, key=lambda item: (item[0].file_name, item[0].page)
    ):
        status = "attached" if confidence >= REVIEW else "suggested"
        group = files.setdefault(
            (source.file_name, status),
            {"file_name": source.file_name, "status": status, "pages": [], "exercise_count": 0},
        )
        group["pages"].append(
            {
                "source_id": source.id,
                "page": source.page,
                "confidence": confidence,
                "method": method,
            }
        )
    _count_exercises(db, files)
    return list(files.values())


def _count_exercises(db, files) -> None:
    """Set each file group's ``exercise_count``: what practice gets from its pages.

    A suggested file the mapping job has not reached yet has no rows, so it is read here,
    without storing anything. One row, even a quote the learner removed, means it was read.
    """
    stored = defaultdict(list)  # source id -> the review status of each of its exercises
    for source_id, status in db.execute(
        select(Exercise.source_id, Exercise.verification_status).where(
            Exercise.source_id.in_(
                [page["source_id"] for group in files.values() for page in group["pages"]]
            ),
            Exercise.origin == "user_material",
        )
    ):
        stored[source_id].append(status)
    for (file_name, status), group in files.items():
        ids = [page["source_id"] for page in group["pages"]]
        if status == "suggested" and not any(stored[source_id] for source_id in ids):
            pages = db.execute(
                select(Source.id, Source.text)
                .where(
                    Source.course_id
                    == select(Source.course_id).where(Source.id == ids[0]).scalar_subquery(),
                    Source.file_name == file_name,
                )
                .order_by(Source.page)
            ).all()
            found = [pages[item["page"] - 1].id for item in extract_document([p.text for p in pages])]
            group["exercise_count"] = sum(source_id in ids for source_id in found)
        else:
            group["exercise_count"] = sum(stored[source_id].count("verified") for source_id in ids)


def course_materials(db, course: Course) -> dict:
    """Every material file of a course with the stages its pages are on (#635).

    One read of each table, whatever the number of topics: opening "My materials" used to
    ask for every stage in turn. Stages are those of the roadmap the learner follows.
    """
    files, names = {}, {}
    no_text = (func.length(func.trim(Source.text)) == 0) & Source.visual_notes.is_(None)
    for source_id, name, page, kind, material_kind, created_at, blank in db.execute(
        select(Source.id, Source.file_name, Source.page, Source.kind, Source.material_kind,
               Source.created_at, no_text)
        .where(Source.course_id == course.id)
        .order_by(Source.file_name, Source.page)
    ):
        if kind != "material":
            names[name] = None
            continue
        file = files.setdefault(
            name,
            {"source_id": source_id, "file_name": name, "material_kind": material_kind,
             "created_at": created_at, "pages": 0, "unreadable_pages": [],
             "exercise_count": 0, "stages": []},
        )
        file["pages"] += 1
        if created_at and (file["created_at"] is None or created_at > file["created_at"]):
            file["created_at"] = created_at
        if blank:
            file["unreadable_pages"].append(page)
    for name, count in db.execute(
        select(Source.file_name, func.count(Exercise.id))
        .join(Exercise, Exercise.source_id == Source.id)
        .where(Source.course_id == course.id, Source.kind == "material",
               Exercise.owner_id == course.owner_id, Exercise.verification_status == "verified")
        .group_by(Source.file_name)
    ):
        if name in files:  # not one uploaded since the first read
            files[name]["exercise_count"] = count
    roadmap = latest_roadmap(db, course.id) if files else None
    stages = {}
    for node_id, title, week, name, page, confidence in (
        db.execute(
            select(RoadmapNode.id, RoadmapNode.title, RoadmapNode.week, Source.file_name,
                   Source.page, NodeMaterial.confidence)
            .join(NodeMaterial, NodeMaterial.node_id == RoadmapNode.id)
            .join(Source, Source.id == NodeMaterial.source_id)
            .where(RoadmapNode.roadmap_id == roadmap.id, Source.course_id == course.id,
                   Source.kind == "material", NodeMaterial.confidence > REJECTED)
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.title, Source.page)
        )
        if roadmap
        else ()
    ):
        if name not in files:
            continue
        status = "attached" if confidence >= REVIEW else "suggested"
        if (name, node_id, status) not in stages:
            stages[name, node_id, status] = {
                "node_id": node_id, "title": title, "week": week, "status": status, "pages": []
            }
            files[name]["stages"].append(stages[name, node_id, status])
        stages[name, node_id, status]["pages"].append(page)
    return {"course_id": course.id, "files": list(files.values()), "reserved_names": list(names)}


def keyword_pages(
    db,
    node: RoadmapNode,
    course_id: str | None = None,
    exclude_ids: Collection[str] = (),
) -> list[Source]:
    """The learner's pages for the node's course that use the most words of its title."""
    raw_terms = _tokens(node.title or "")
    terms = raw_terms - _STOPWORDS or raw_terms
    if not terms:
        return []
    if course_id is None:
        course_id = db.scalar(
            select(Roadmap.course_id).where(Roadmap.id == node.roadmap_id)
        )
    if not course_id:
        return []
    excluded = set(exclude_ids)
    scored = []
    for source in db.scalars(
        select(Source).where(Source.course_id == course_id, Source.kind == "material")
    ):
        if source.id in excluded:
            continue
        combined = f"{source.text or ''}\n{source.visual_notes or ''}"
        page_tokens = _tokens(combined)
        direct_hits = sum(1 for term in terms if _term_matches(term, page_tokens))
        bilingual_hits = count_bilingual_hits(node.title or "", combined)
        if direct_hits or bilingual_hits:
            scored.append(
                (-(direct_hits * 2 + bilingual_hits), -direct_hits, source.page, source.file_name, source)
            )
    scored.sort(key=lambda item: item[:4])
    return [item[4] for item in scored[:KEYWORD_PAGES]]


def decide(db, node: RoadmapNode, source: Source, *, attached: bool, owner_id: str):
    """The learner attaches, confirms or rejects one page for one node."""
    row = db.get(NodeMaterial, (node.id, source.id))
    if row is None:
        row = NodeMaterial(node_id=node.id, source_id=source.id)
        db.add(row)
    row.confidence, row.method = (ATTACHED if attached else REJECTED), "manual"
    if attached:
        # Idempotent: a file the mapping job never reached still yields its exercises.
        store_private(db, source.course_id, source.file_name, owner_id)
        raw_llm = get_client()
        tag_pages(db, [source], llm=raw_llm if can_invoke_llm(raw_llm) else None)
    db.flush()
    return row


def tag_pages(db, sources, *, llm=None) -> None:
    """Store the subjects each page teaches; reading a node's sources only looks them up.

    Rule-based tagging of a long page is too slow for a request that reads a whole
    roadmap (#102), so it happens here, on the mapping job and on an attach.
    """
    ensure_taxonomy(db)
    db.execute(
        delete(SourceSubject).where(SourceSubject.source_id.in_([s.id for s in sources]))
    )
    active_llm = llm if can_invoke_llm(llm) else None
    for source in sources:
        best = {}
        for tag in tag_resource({"title": source.text[:12000]}, llm=active_llm):
            best[tag.subject_id] = max(tag.confidence, best.get(tag.subject_id, 0.0))
        db.add_all(
            SourceSubject(source_id=source.id, subject_id=subject, confidence=confidence)
            for subject, confidence in best.items()
        )
    db.flush()


def delete_material(db, course: Course, file_name: str) -> int:
    """Delete one file's pages; node links and its private exercises cascade (FKs)."""
    result = db.execute(
        delete(Source).where(Source.course_id == course.id, Source.file_name == file_name)
    )
    return result.rowcount
