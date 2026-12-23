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
from datetime import datetime

from sqlalchemy import delete, select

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


def enqueue_mapping(db, course: Course, now: datetime, *, file_name=None) -> Job | None:
    """Queue a mapping run when there is both material and a roadmap to map it onto."""
    query = select(Source.id).where(Source.course_id == course.id, Source.kind == "material")
    if file_name is not None:
        query = query.where(Source.file_name == file_name)
    if db.scalar(query.limit(1)) is None or latest_roadmap(db, course.id) is None:
        return None
    payload = {"course_id": course.id, "file_name": file_name}
    return enqueue(db, MAP_JOB, payload, now=now, user_id=course.owner_id)


@handler(MAP_JOB)
def map_materials(db, payload: dict, now: datetime) -> dict:
    """Suggest a node for every page of the course's material (or of one file)."""
    course = db.get(Course, payload["course_id"])
    roadmap = latest_roadmap(db, course.id) if course else None
    if roadmap is None:
        return {"status": "nothing_to_map"}
    # Milestones examine topics; material is attached to the topics themselves.
    nodes = [
        Node(node.id, node.title)
        for node in db.scalars(
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id == roadmap.id, RoadmapNode.type == "topic")
            .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.title)
        )
    ]
    query = select(Source).where(Source.course_id == course.id, Source.kind == "material")
    if payload.get("file_name"):
        query = query.where(Source.file_name == payload["file_name"])
    files = defaultdict(list)
    for source in db.scalars(query.order_by(Source.file_name, Source.page)):
        files[source.file_name].append(source)
    raw_llm, embedding = get_client(), get_embedding_encoder()
    llm = raw_llm if can_invoke_llm(raw_llm) else None
    counts = {"status": "done", "files": len(files), "attached": 0, "suggested": 0}
    with track_llm_usage(db, "map_materials", now, keep_empty=False):
        for file_name, sources in files.items():
            # Vision notes carry what the text layer misses (diagrams, photos).
            pages = [f"{s.text}\n{s.visual_notes or ''}" for s in sources]
            matches = map_pages(pages, nodes, embedding=embedding, llm=llm)
            tag_pages(db, sources, llm=llm)
            for match in _save(db, sources, matches):
                counts["attached" if match.confidence >= REVIEW else "suggested"] += 1
            store_private(db, course.id, file_name, course.owner_id)
        db.commit()  # first the mapping: a usage row that fails to save rolls back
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
        source = by_page[match.page]
        if source.id in confirmed or (match.node_id, source.id) in decided:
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
    if files:
        all_source_ids = [page["source_id"] for g in files.values() for page in g["pages"]]
        stored_counts: dict[str, int] = defaultdict(int)
        for src_id in db.scalars(
            select(Exercise.source_id).where(
                Exercise.source_id.in_(all_source_ids),
                Exercise.origin == "user_material",
                Exercise.verification_status == "verified",
            )
        ):
            if src_id is not None:
                stored_counts[src_id] += 1
        effective_course_id = course_id or db.scalar(
            select(Roadmap.course_id).where(Roadmap.id == node.roadmap_id)
        )
        extracted_cache: dict[str, dict[int, int]] = {}
        for (file_name, _status), group in files.items():
            count = sum(stored_counts.get(p["source_id"], 0) for p in group["pages"])
            if count == 0 and effective_course_id:
                if file_name not in extracted_cache:
                    file_pages = list(
                        db.execute(
                            select(Source.page, Source.text)
                            .where(Source.course_id == effective_course_id, Source.file_name == file_name)
                            .order_by(Source.page)
                        ).all()
                    )
                    by_page: dict[int, int] = defaultdict(int)
                    for item in extract_document([row.text or "" for row in file_pages]):
                        idx = item["page"] - 1
                        if 0 <= idx < len(file_pages):
                            by_page[file_pages[idx].page] += 1
                    extracted_cache[file_name] = by_page
                page_map = extracted_cache[file_name]
                count = sum(page_map.get(p["page"], 0) for p in group["pages"])
            group["exercise_count"] = count
    return list(files.values())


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
