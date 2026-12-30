"""Courses, page-level PDF/DOCX/PPTX/photo/text sources (UC-01, #13, #49, #114), concept proposals (UC-02, #9) and cited items (UC-03, #10)."""

import json
import math
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from app.concepts.extract import decode_concept, extract_concepts, save_concepts
from app.concepts.normalize import pages_in
from app.concepts.visual import PAGES_PER_CALL, read_visuals_with_status
from app.ingest import (
    MAX_UPLOAD_BYTES,
    InvalidDocument,
    InvalidFileName,
    UnsupportedType,
    as_pdf,
    detect_media_type,
    looks_scanned,
    read_document,
    sanitize_file_name,
)
from app.items.find import find_items, save_items
from app.llm import (
    LLMClient,
    can_invoke_llm,
    get_client,
    get_vision_client,
    is_live_client,
)

from .catalog_models import Concept, ExerciseAttempt, Item, Placement, PointerReview
from .dependencies import DB, CurrentUser
from .llm_usage import track_llm_usage
from .material_repository import (
    course_materials,
    delete_material,
    enqueue_mapping,
    is_mapped,
)
from .models import (
    Course,
    CoursePrereq,
    FormativeAssessment,
    NodeStatusEvent,
    Notification,
    Recommendation,
    RecommendationEvent,
    ReviewCard,
    ReviewLog,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Source,
    Task,
)
from .rate_limit import (
    CONCEPTS_PROPOSE_PER_DAY,
    CONCEPTS_PROPOSE_PER_MINUTE,
    SOURCE_VISION_PER_DAY,
    SOURCE_VISION_PER_MINUTE,
    enforce_rate_limit,
    exceeds_rate_limit_window,
    rate_limit_response,
)
from .roadmap_repository import (
    CycleError,
    add_course_prereq,
    delete_course_prereq,
    list_course_prereqs,
)
from .schemas import (
    ConceptGraphOut,
    CourseCreate,
    CourseInsightsOut,
    CourseMaterialsOut,
    CourseOut,
    CoursePrereqIn,
    CoursePrereqOut,
    CourseUpdate,
    ItemOut,
    MaterialKind,
    SourceKind,
    SourceOut,
    UploadOut,
)
from .services import course_insights
from .source_repository import plan_upload, save_upload

router = APIRouter(tags=["Courses and sources"])


def owned_course(db, course_id: str, user_id: str) -> Course:
    course = db.get(Course, course_id)
    if course is None or course.owner_id != user_id:
        raise HTTPException(404, "Course not found")  # never reveal others' courses
    return course


@router.post("/courses", response_model=CourseOut, status_code=201)
def create_course(data: CourseCreate, db: DB, user: CurrentUser):
    course = Course(owner_id=user.id, **data.model_dump())
    db.add(course)
    db.commit()
    return course


@router.get("/courses", response_model=list[CourseOut])
def list_courses(
    db: DB,
    user: CurrentUser,
    include_hidden: bool = Query(default=True),
):
    query = select(Course).where(Course.owner_id == user.id)
    if not include_hidden:
        query = query.where(Course.hidden.is_(False))
    return db.scalars(query.order_by(Course.created_at)).all()


@router.patch("/courses/{course_id}", response_model=CourseOut)
def update_course(course_id: str, data: CourseUpdate, db: DB, user: CurrentUser):
    course = owned_course(db, course_id, user.id)
    changes = data.model_dump(exclude_none=True)
    if changes:
        for key, value in changes.items():
            setattr(course, key, value)
        db.commit()
        db.refresh(course)
    return course


def _delete_course_cascade(db, course: Course) -> None:
    """Delete course-linked rows on tables with ON DELETE SET NULL before deleting the course."""
    roadmap_ids = select(Roadmap.id).where(Roadmap.course_id == course.id)
    node_ids = select(RoadmapNode.id).where(RoadmapNode.roadmap_id.in_(roadmap_ids))
    item_ids = select(Item.id).join(Concept, Item.concept_id == Concept.id).where(
        Concept.course_id == course.id
    )
    task_ids = select(Task.id).where(Task.roadmap_node_id.in_(node_ids))

    db.execute(delete(ScheduleEntry).where(ScheduleEntry.task_id.in_(task_ids)))
    db.execute(delete(Task).where(Task.roadmap_node_id.in_(node_ids)))
    db.execute(
        delete(ReviewLog).where(
            ReviewLog.node_id.in_(node_ids) | ReviewLog.item_id.in_(item_ids)
        )
    )
    db.execute(
        delete(ReviewCard).where(
            ReviewCard.node_id.in_(node_ids) | ReviewCard.item_id.in_(item_ids)
        )
    )
    db.execute(
        delete(RecommendationEvent).where(
            RecommendationEvent.recommendation_id.in_(
                select(Recommendation.id).where(Recommendation.node_id.in_(node_ids))
            )
        )
    )
    db.execute(delete(Recommendation).where(Recommendation.node_id.in_(node_ids)))
    db.execute(delete(ExerciseAttempt).where(ExerciseAttempt.node_id.in_(node_ids)))
    db.execute(delete(PointerReview).where(PointerReview.node_id.in_(node_ids)))
    db.execute(delete(FormativeAssessment).where(FormativeAssessment.node_id.in_(node_ids)))
    db.execute(delete(NodeStatusEvent).where(NodeStatusEvent.node_id.in_(node_ids)))
    db.execute(delete(Placement).where(Placement.roadmap_id.in_(roadmap_ids)))
    db.execute(delete(Notification).where(Notification.roadmap_id.in_(roadmap_ids)))
    db.execute(
        delete(CoursePrereq).where(
            (CoursePrereq.parent_course_id == course.id)
            | (CoursePrereq.child_course_id == course.id)
        )
    )
    db.delete(course)


@router.delete("/courses/{course_id}", status_code=204)
def delete_course(
    course_id: str,
    db: DB,
    user: CurrentUser,
    confirm: bool = Query(default=False),
):
    if not confirm:
        raise HTTPException(
            400,
            "Confirmation required to permanently delete course. Pass ?confirm=true.",
        )
    course = owned_course(db, course_id, user.id)
    _delete_course_cascade(db, course)
    db.commit()
    return Response(status_code=204)


@router.get("/courses/{course_id}/insights", response_model=CourseInsightsOut)
def get_course_insights(course_id: str, request: Request, db: DB, user: CurrentUser):
    return course_insights(db, user, course_id, request.app.state.now())


@router.get("/courses/{course_id}/sources", response_model=list[SourceOut])
def list_sources(
    course_id: str,
    db: DB,
    user: CurrentUser,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    file_name: str | None = None,
    include_text: bool = True,
):
    owned_course(db, course_id, user.id)
    filters = [Source.course_id == course_id]
    if file_name is not None:
        filters.append(Source.file_name == file_name)
    if include_text:
        stmt = select(Source).where(*filters).order_by(Source.file_name, Source.page)
        if offset > 0:
            stmt = stmt.offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)
        return db.scalars(stmt).all()
    stmt = (
        select(
            Source.id,
            Source.file_name,
            Source.page,
            Source.kind,
            Source.material_kind,
            Source.created_at,
        )
        .where(*filters)
        .order_by(Source.file_name, Source.page)
    )
    if offset > 0:
        stmt = stmt.offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = db.execute(stmt).all()
    return [
        SourceOut(
            id=r.id,
            file_name=r.file_name,
            page=r.page,
            text="",
            kind=r.kind,
            material_kind=r.material_kind,
            created_at=r.created_at,
        )
        for r in rows
    ]


def _sanitize_file_name(raw: str | None) -> str:
    try:
        return sanitize_file_name(raw)
    except InvalidFileName as exc:
        raise HTTPException(422, exc.code) from None


@router.get("/courses/{course_id}/materials", response_model=CourseMaterialsOut)
def list_course_materials(course_id: str, db: DB, user: CurrentUser):
    """The course's material files, each with its stages and how many exercises it has."""
    return course_materials(db, owned_course(db, course_id, user.id))


@router.post(
    "/courses/{course_id}/sources",
    response_model=UploadOut,
    status_code=201,
    responses={
        409: {
            "description": "`upload_loses_work`: the new version no longer has pages or "
            "questions the learner worked on; `detail` counts what would go. Send "
            "`confirm_loss=true` to replace the file anyway. `upload_in_progress`: the "
            "same file is being uploaded by another request."
        },
        **rate_limit_response("PDF vision upload rate limit reached"),
    },
)
def upload_source(
    course_id: str,
    # Older FastAPI (<0.163) omits "format": "binary" on bare UploadFile (#352); keep
    # local OpenAPI generation identical to docs/openapi.json and CI FastAPI.
    file: Annotated[UploadFile, File(json_schema_extra={"format": "binary"})],
    request: Request,
    db: DB,
    user: CurrentUser,
    vision: Annotated[LLMClient, Depends(get_vision_client)],
    kind: Annotated[SourceKind, Form()] = "material",
    material_kind: Annotated[MaterialKind | None, Form()] = None,
    confirm_loss: Annotated[bool, Form()] = False,
):
    """PDF, DOCX, PPTX, JPEG/PNG photo or UTF-8 .txt up to 20 MB; the type comes from name
    and content, not the client. Its numbered exercises are quoted at once; a job then maps
    material onto the roadmap.

    Uploading a stored file name again updates that file: stage links, answers and removed
    quotes stay with the pages and questions it still has (#626)."""
    course = owned_course(db, course_id, user.id)
    name = _sanitize_file_name(file.filename)
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "file_too_large")
    try:
        media_type = detect_media_type(name, data)
        document = read_document(data, media_type)
    except UnsupportedType:
        raise HTTPException(415, "unsupported_type") from None
    except InvalidDocument as exc:
        raise HTTPException(400, exc.code) from None
    pages = document.pages
    plan = _agreed_plan(db, course, name, pages, kind, confirm_loss)
    previous_notes = plan.notes(len(pages))
    # PDFs and photos have page images for the vision model to read.
    pdf = as_pdf(data, media_type)
    if pdf is not None and can_invoke_llm(vision):
        vision_units = max(1, math.ceil(len(pages) / PAGES_PER_CALL))
        if exceeds_rate_limit_window(
            "source_upload",
            per_minute=SOURCE_VISION_PER_MINUTE,
            per_day=SOURCE_VISION_PER_DAY,
            units=vision_units,
        ):
            notes = previous_notes
            upload_provider = "offline"
            upload_fallback = "vision_chunk_exceeds_quota"
        else:
            enforce_rate_limit(
                db,
                user.id,
                "source_upload",
                per_minute=SOURCE_VISION_PER_MINUTE,
                per_day=SOURCE_VISION_PER_DAY,
                detail="PDF vision upload rate limit reached",
                now_fn=request.app.state.now,
                units=vision_units,
            )
            with track_llm_usage(db, "source_upload", request.app.state.now()):
                notes, upload_provider, upload_fallback = read_visuals_with_status(
                    vision, pdf, len(pages), previous_notes
                )
    else:
        notes = previous_notes if pdf else [""] * len(pages)
        upload_provider = "offline"
        upload_fallback = "not_configured" if pdf else "not_applicable"
    now = request.app.state.now()
    try:
        # One upload at a time per course: the plan holds until it is stored. The learner
        # may also have worked on the old version while the model was reading the new one.
        # FOR NO KEY UPDATE: rows that only refer to the course can still be added.
        row = select(Course.id).where(Course.id == course_id).with_for_update(key_share=True)
        if db.scalar(row) is None:
            raise HTTPException(404, "Course not found")  # deleted in the meantime
        plan = _agreed_plan(db, course, name, pages, kind, confirm_loss)
        changed, exercises, unplaced = save_upload(
            db, course, name, pages, notes, plan, kind=kind, material_kind=material_kind, now=now
        )
        # Pages that say what they said keep the stages they already have.
        mapped = is_mapped(db, course_id, name)
        job = (
            enqueue_mapping(
                db, course, now, file_name=name, source_ids=unplaced if mapped else None
            )
            if kind == "material" and (unplaced or not mapped)
            else None
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "upload_in_progress") from None
    # A page the vision model could describe is still read for stage checks.
    unreadable = [page for page in document.unreadable if not notes[page - 1]]
    if pdf and looks_scanned(pages):
        warning = "scanned_pdf"
    elif unreadable:
        warning = "unreadable_pages"
    else:
        warning = None
    return UploadOut(
        file_name=name,
        pages=len(pages),
        kind=kind,
        material_kind=material_kind,
        created_at=now,
        status="processed",
        warning=warning,
        unreadable_pages=unreadable,
        exercise_count=len({exercise["id"] for exercise in exercises}),
        unchanged=not changed,
        mapping_job_id=job.id if job else None,
        provider=upload_provider,
        fallback_reason=upload_fallback,
    )


def _agreed_plan(db, course: Course, name: str, pages: list[str], kind: str, confirm_loss: bool):
    """How the new version is stored; 409 when it would cost work nobody agreed to lose."""
    plan = plan_upload(db, course, name, pages, kind)
    if plan.lost and not confirm_loss:
        raise HTTPException(409, {"code": "upload_loses_work", **plan.lost})
    return plan


@router.delete("/courses/{course_id}/sources/{file_name}", status_code=204)
def delete_source_file(course_id: str, file_name: str, db: DB, user: CurrentUser):
    """Delete an uploaded file: its pages, their node links and the exercises quoted from it."""
    course = owned_course(db, course_id, user.id)
    if not delete_material(db, course, file_name):
        raise HTTPException(404, "File not found")
    db.commit()
    return Response(status_code=204)


@router.post(
    "/courses/{course_id}/concepts:propose",
    response_model=ConceptGraphOut,
    responses=rate_limit_response("Concept proposal rate limit reached"),
)
def propose_concepts(
    course_id: str,
    request: Request,
    db: DB,
    user: CurrentUser,
    llm: Annotated[LLMClient, Depends(get_client)],
    file_name: str | None = None,
):
    """Extract concepts from uploaded pages (one file, or every file) and store them unconfirmed.

    Proposals never touch roadmap nodes, so ``origin = "syllabus"`` topics stay as imported (#321).
    """
    owned_course(db, course_id, user.id)
    now = request.app.state.now()
    query = select(Source.file_name, Source.text, Source.visual_notes).where(
        Source.course_id == course_id)
    if file_name is not None:
        query = query.where(Source.file_name == file_name)
    decks: dict[str, tuple[list[str], list[str]]] = {}
    for name, page_text, note in db.execute(query.order_by(Source.file_name, Source.page)):
        pages, notes = decks.setdefault(name, ([], []))
        pages.append(page_text)
        notes.append(note or "")
    if not decks:
        raise HTTPException(404, "no_sources")
    if can_invoke_llm(llm):
        enforce_rate_limit(
            db,
            user.id,
            "concepts_propose",
            per_minute=CONCEPTS_PROPOSE_PER_MINUTE,
            per_day=CONCEPTS_PROPOSE_PER_DAY,
            detail="Concept proposal rate limit reached",
            now=now,
        )
    # A re-run revises what was proposed before rather than starting over.
    previous = [decode_concept(row) for row in db.execute(text(
                    "SELECT slug, title, summary, source_pages, source_refs FROM concepts "
                    "WHERE course_id = :course_id"), {"course_id": course_id}).mappings()]
    # Release the read transaction before live LLM concept extraction (#704).
    db.rollback()
    with track_llm_usage(db, "concepts_propose", now):
        extracted_by_deck: list[tuple[str, list[dict]]] = []
        for name, (pages, notes) in decks.items():
            # Each deck revises only what it cites; other decks' concepts stay known by name.
            deck_previous = [{**c, "source_pages": pages_in(c, name)} for c in previous]
            failed: list[list[int]] = []
            concepts = extract_concepts(llm, pages, notes, deck_previous, failed)
            # A syllabus or agenda legitimately holds no concept and must not stop the other
            # files; an empty result after a failed LLM call (quota, network, bad JSON) is
            # reported rather than shown as an empty deck.
            if not concepts and failed:
                raise HTTPException(503, "concepts_unavailable")
            extracted_by_deck.append((name, concepts))
        for name, concepts in extracted_by_deck:
            save_concepts(db, course_id, concepts, name)
        try:
            db.commit()
        except IntegrityError:  # a concurrent proposal inserted the same slug
            db.rollback()
            raise HTTPException(409, "proposal_in_progress") from None
    rows = db.execute(text(
        "SELECT id, slug, title, summary, bloom_level, source_pages, confirmed FROM concepts "
        "WHERE course_id = :course_id"), {"course_id": course_id}).mappings()
    concepts = [{**row, "source_pages": json.loads(row["source_pages"] or "[]")} for row in rows]
    concepts.sort(key=lambda c: (c["source_pages"] or [0])[0])
    live = is_live_client(llm)
    return {
        "concepts": concepts,
        "prereqs": [],
        "provider": "llm" if live else "offline",
        "fallback_reason": None if live else "not_configured",
    }


@router.get("/courses/{course_id}/prereqs", response_model=list[CoursePrereqOut])
def get_course_prereqs(course_id: str, db: DB, user: CurrentUser):
    owned_course(db, course_id, user.id)
    return list_course_prereqs(db, user.id, course_id)


@router.post(
    "/courses/{course_id}/prereqs",
    response_model=CoursePrereqOut,
    status_code=201,
)
def create_course_prereq(
    course_id: str, data: CoursePrereqIn, db: DB, user: CurrentUser
):
    owned_course(db, course_id, user.id)
    try:
        row, _ = add_course_prereq(
            db,
            user.id,
            data.parent_course_id,
            course_id,
            reason=data.reason,
        )
    except LookupError:
        raise HTTPException(404, "Course not found") from None
    except CycleError as exc:
        raise HTTPException(
            409, {"error": "dependency_cycle", "cycle": exc.path}
        ) from None
    db.commit()
    return row


@router.delete(
    "/courses/{course_id}/prereqs/{parent_course_id}",
    status_code=204,
)
def remove_course_prereq(
    course_id: str, parent_course_id: str, db: DB, user: CurrentUser
):
    owned_course(db, course_id, user.id)
    if not delete_course_prereq(db, user.id, parent_course_id, course_id):
        raise HTTPException(404, "Course prerequisite not found")
    db.commit()
    return Response(status_code=204)


def course_concept(db, course_id: str, concept_id: str) -> dict:
    row = db.execute(text(
        "SELECT id, title, summary, source_pages, source_refs FROM concepts "
        "WHERE id = :id AND course_id = :course_id"),
        {"id": concept_id, "course_id": course_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Concept not found")
    return decode_concept(row)


def concept_items(db, concept_id: str) -> list[dict]:
    import hashlib

    from app.catalog.exercises import exact, file_documents, quote_hash
    rows = db.execute(text(
        "SELECT i.id, i.type, i.prompt, i.choices, i.answer, i.rubric, i.source_id, i.status, "
        "c.course_id, s.page, s.file_name, s.text AS source_text, e.quote_hash, e.source_hash, "
        "e.origin, e.location "
        "FROM items i JOIN sources s ON s.id = i.source_id "
        "JOIN exercises e ON e.id = i.exercise_id AND e.source_id = i.source_id "
        "JOIN concepts c ON c.id = i.concept_id JOIN courses co ON co.id = c.course_id "
        "WHERE i.concept_id = :id AND e.verification_status = 'verified' AND i.status <> 'rejected' "
        "AND s.course_id=c.course_id AND e.owner_id=co.owner_id "
        "ORDER BY s.file_name, s.page, i.type, i.id"),
        {"id": concept_id}).mappings().all()
    # A quote may run onto the next page or take its answer from the file's key (#226).
    documents = file_documents(
        db, rows[0]["course_id"] if rows else None, {row["file_name"] for row in rows}
    )
    result = []
    for row in rows:
        item = {**row, "choices": json.loads(row["choices"] or "[]"),
                "rubric": json.loads(row["rubric"] or "[]")}
        if (exact(item, documents.get(row["file_name"], "")) and
                hashlib.sha256(row["source_text"].encode()).hexdigest() == row["source_hash"] and
                quote_hash(item["prompt"], item["choices"], item["answer"]) == row["quote_hash"]):
            result.append(item)
    return result


@router.get("/courses/{course_id}/concepts/{concept_id}/items", response_model=list[ItemOut])
def list_items(course_id: str, concept_id: str, db: DB, user: CurrentUser):
    owned_course(db, course_id, user.id)
    course_concept(db, course_id, concept_id)
    return concept_items(db, concept_id)


@router.post("/courses/{course_id}/concepts/{concept_id}/items:find",
             response_model=list[ItemOut], status_code=201)
# shortcut: one-release alias for old clients; delete once the UI ships items:find.
@router.post("/courses/{course_id}/concepts/{concept_id}/items:generate",
             response_model=list[ItemOut], status_code=201, deprecated=True)
def find_concept_items(
    course_id: str,
    concept_id: str,
    db: DB,
    user: CurrentUser,
):
    """Find the numbered exercises the course's pages already print; no model writes one (#115)."""
    owned_course(db, course_id, user.id)
    concept = course_concept(db, course_id, concept_id)
    sources = [dict(row) for row in db.execute(
        select(Source.id, Source.file_name, Source.page, Source.text)
        .where(Source.course_id == course_id)
        .order_by(Source.file_name, Source.page)).mappings()]
    if not sources:
        raise HTTPException(404, "no_sources")
    items = find_items(concept, sources)
    if not items:
        raise HTTPException(409, "exercise_bank_insufficient")
    save_items(db, concept_id, items)
    db.commit()
    return concept_items(db, concept_id)
