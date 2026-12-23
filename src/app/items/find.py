"""Find the numbered exercises a concept's own pages already print; never write one (#115)."""

import json
from collections import defaultdict
from uuid import uuid4

from sqlalchemy import bindparam, text

from app.catalog.exercises import extract_document, from_offsets, store_private
from app.concepts.normalize import pages_in
from app.retrieval import retrieve_top_k

TOP_K = 3
MAX_ITEMS = 5


def pick_pages(concept: dict, sources: list[dict]) -> list[dict]:
    """Top-3 BM25 pages for the concept, ranked among the pages it cites in their own file
    (``source_refs``, see pages_in) when it has any, else among all pages; its other cited
    pages fill the rest."""
    own = [
        {"id": str(s["id"]), "page": s["page"], "text": s["text"]}
        for s in sources
        if s["page"] in pages_in(concept, s.get("file_name"))
    ]
    hits = retrieve_top_k(
        f"{concept['title']} {concept['summary']}", own or sources, top_k=TOP_K
    )
    picked = [{"id": h.source_id, "page": h.page, "text": h.text} for h in hits]
    ids = {p["id"] for p in picked}
    return (picked + [p for p in own if p["id"] not in ids])[:TOP_K]


def parse_items(answer, sources):
    """Accept offset proposals only; a collection of source IDs is not evidence."""
    data = json.loads(answer)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise TypeError("expected offset items")
    if not isinstance(sources, dict):
        return []
    result = []
    for proposal in data["items"]:
        if not isinstance(proposal, dict) or set(proposal) - {
            "source_id",
            "start",
            "end",
        }:
            continue
        source = sources.get(proposal.get("source_id"))
        if source is None:
            continue
        spans = [{k: proposal[k] for k in ("start", "end") if k in proposal}]
        result.extend(
            {**item, "source_id": proposal["source_id"]}
            for item in from_offsets(source, spans)
        )
    return result[:MAX_ITEMS]


def find_items(concept, sources):
    """Quoted exercises that start on the concept's best pages, at most MAX_ITEMS.

    Each file is read whole (#226): a question keeps its continuation on the next
    page and the answer the file's key prints for it.
    """
    starting_on = _items_by_page(sources)
    found = {}  # quote hash -> its first copy: a file may be stored under two names (#626)
    for page in pick_pages(concept, sources):
        for item in starting_on.get(page["id"], []):
            found.setdefault(item["quote_hash"], {**item, "source_id": page["id"]})
    return list(found.values())[:MAX_ITEMS]


def _items_by_page(sources):
    """Page id -> the exercises that start on it, each file read as one document."""
    files = defaultdict(list)
    for source in sources:
        files[source.get("file_name")].append(source)
    found = defaultdict(list)
    for pages in files.values():
        pages.sort(key=lambda page: page["page"])
        for item in extract_document([page["text"] for page in pages]):
            found[str(pages[item["page"] - 1]["id"])].append(item)
    return found


def save_items(db, concept_id, items):
    """FSRS compatibility rows always point at a verified, owner-scoped exercise.

    An item is saved only when its file, re-read here, still quotes it on that page,
    and with the stored quote's words, never the caller's.
    """
    course = db.execute(
        text(
            "SELECT c.course_id, cr.owner_id FROM concepts c "
            "JOIN courses cr ON cr.id = c.course_id WHERE c.id = :id"
        ),
        {"id": concept_id},
    ).first()
    if course is None or course.owner_id is None or not items:
        return []
    # items come from find_items, at most MAX_ITEMS, so one IN query needs no chunking.
    files = set(
        db.scalars(
            text(
                "SELECT DISTINCT file_name FROM sources WHERE id IN :ids AND course_id = :course"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list({item.get("source_id") for item in items}), "course": course.course_id},
        )
    )
    exercises = {  # (page id, quote hash) -> exercise; one store_private per file
        (exercise["source_id"], exercise["quote_hash"]): exercise
        for name in sorted(files)
        for exercise in store_private(db, course.course_id, name, course.owner_id)
    }
    known = set(
        db.scalars(
            text(
                "SELECT e.quote_hash FROM items i JOIN exercises e ON e.id = i.exercise_id "
                "WHERE i.concept_id=:c"
            ),
            {"c": concept_id},
        )
    )
    saved = []
    for item in items:
        exercise = exercises.get((item.get("source_id"), item.get("quote_hash")))
        if exercise is None or exercise["quote_hash"] in known:
            continue
        known.add(exercise["quote_hash"])
        saved.append(
            {
                "id": str(uuid4()),
                "concept_id": concept_id,
                "exercise_id": exercise["id"],
                "source_id": exercise["source_id"],
                "type": exercise["type"],
                "prompt": exercise["prompt"],
                "choices": json.dumps(exercise["choices"], ensure_ascii=False),
                "answer": exercise["answer"] or "",
                "rubric": None,
            }
        )
    if saved:
        db.execute(
            text(
                "INSERT INTO items (id,concept_id,exercise_id,source_id,type,prompt,choices,answer,rubric) "
                "VALUES (:id,:concept_id,:exercise_id,:source_id,:type,:prompt,:choices,:answer,:rubric)"
            ),
            saved,
        )
    return saved
