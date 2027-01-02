"""Account, profile and session lifecycle."""

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import secrets
from collections import defaultdict, deque
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from app.companion.persona import (
    companion_mode,
    girlfriend_access_state,
    girlfriend_age_eligible,
    girlfriend_mode_allowed,
)

from .catalog_models import ExerciseAttempt, Placement, PointerReview, RoadmapEdge
from .companion_service import learner_today
from .dependencies import DB, CurrentUser
from .library_repository import library_items
from .models import (
    AuthSession,
    Availability,
    BusyBlock,
    ChatMessage,
    Course,
    CourseInfo,
    CoursePrereq,
    CourseTextbook,
    DiagnosticSessionRow,
    FormativeAssessment,
    Goal,
    Job,
    Membership,
    MinaAchievement,
    MinaStoryChoice,
    NodeStatusEvent,
    Notification,
    PreparedCourseEnrollment,
    Recommendation,
    RecommendationEvent,
    ResourceFeedback,
    ResourceSearch,
    ReviewCard,
    ReviewLog,
    Roadmap,
    RoadmapNode,
    RoadmapProposal,
    RoadmapUndo,
    ScheduleEntry,
    SearchRun,
    Source,
    Task,
    Team,
    UnknownLoginLockout,
    User,
)
from .provider_quota import RESERVED_STATUS
from .schemas import CompanionProfile, Login, ProfilePatch, Register, TokenOut, UserOut
from .security import (
    hash_password,
    hash_password_async,
    needs_rehash,
    token_hash,
    verify_password_async,
)

router = APIRouter(tags=["Accounts"])
logger = logging.getLogger(__name__)
_dummy_hash = hash_password("unregistered-account-placeholder")
MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=15)
_UNKNOWN_EMAIL_CACHE_CAP = 10_000
AUTH_LOGIN_IP_PER_MINUTE = 30
AUTH_REGISTER_IP_PER_MINUTE = 20
_AUTH_IP_WINDOW = timedelta(minutes=1)
_AUTH_IP_BUCKET_CAP = 10_000
UNSUBMITTED_ANSWER_KEYS = frozenset(
    {
        "correct_index",
        "expected_answer",
        "explanation",
        "choice_explanations",
        "answer",
        "hint_answer",
        "solution",
        "rubric_answer",
    }
)


def _strip_answer_keys(question: dict) -> dict:
    """Return an unsubmitted question dict with answer keys and spoiling quotes redacted."""
    quote = question.get("quote")
    choices = question.get("choices")
    correct_index = question.get("correct_index")
    cleaned_quote = quote
    if (
        isinstance(quote, str)
        and quote.strip()
        and isinstance(choices, list)
        and isinstance(correct_index, int)
        and not isinstance(correct_index, bool)
        and 0 <= correct_index < len(choices)
        and isinstance(choices[correct_index], str)
    ):
        needle = choices[correct_index].strip()
        if needle and needle.casefold() in quote.casefold():
            cleaned_quote = None
    elif (
        isinstance(quote, str)
        and quote.strip()
        and isinstance(question.get("expected_answer"), str)
    ):
        needle = question["expected_answer"].strip()
        if needle and needle.casefold() in quote.casefold():
            cleaned_quote = None
    stripped = {k: v for k, v in question.items() if k not in UNSUBMITTED_ANSWER_KEYS}
    if cleaned_quote is None and "quote" in stripped:
        stripped["quote"] = None
    return stripped


def _unsubmitted_formative_quote(row: FormativeAssessment) -> str | None:
    """Match live quiz API unless the verbatim quote reveals expected_answer pre-submit."""
    quote = row.quote
    expected = (row.expected_answer or "").strip()
    if quote and expected and expected.casefold() in quote.casefold():
        return None
    return quote


def _normalize_ip(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        addr = ipaddress.ip_address(raw.strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return str(addr.ipv4_mapped)
    return str(addr)


def _trusted_proxy_hops() -> int:
    raw = os.getenv("TRUSTED_PROXY_HOPS", "1").strip()
    try:
        hops = int(raw)
    except ValueError:
        return 1
    return max(hops, 1)


def _client_ip(request: Request) -> str:
    """Return caller IP; trust X-Forwarded-For only when TRUST_PROXY_HEADERS is enabled."""
    trust_proxy = os.getenv("TRUST_PROXY_HEADERS", "0").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    fallback = _normalize_ip(request.client.host if request.client else None) or "unknown"
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            parts = [part.strip() for part in forwarded.split(",") if part.strip()]
            if parts:
                hops = _trusted_proxy_hops()
                selected = parts[-min(hops, len(parts))]
                normalized = _normalize_ip(selected)
                if normalized is not None:
                    return normalized
    return fallback


def _is_auth_ip_bypass_allowed() -> bool:
    """Allow disabling per-IP auth limits only in explicit test/E2E environments."""
    env = os.getenv("ENVIRONMENT", "").strip().lower()
    vercel_env = os.getenv("VERCEL_ENV", "").strip().lower()
    if env == "production" or vercel_env == "production":
        return False
    app_env = os.getenv("APP_ENV", "").strip().lower()
    return app_env in {"test", "e2e"} or bool(os.getenv("PYTEST_CURRENT_TEST"))


def _auth_ip_limit(env_name: str, default: int) -> int:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = int(raw.strip())
    except ValueError:
        return default
    if parsed <= 0:
        if _is_auth_ip_bypass_allowed():
            return 0
        logger.warning(
            "Ignoring %s=%s outside test/e2e environment; enforcing default %d",
            env_name,
            parsed,
            default,
        )
        return default
    return parsed


def _enforce_auth_ip_limit(
    request: Request, action: str, limit: int, now: datetime
) -> None:
    """Sliding-window per-IP rate limit on auth endpoints to stop Argon2id DoS (#704)."""
    if limit <= 0:
        return
    buckets: dict[tuple[str, str], deque[datetime]] | None = getattr(
        request.app.state, "_auth_ip_buckets", None
    )
    if buckets is None:
        buckets = {}
        request.app.state._auth_ip_buckets = buckets
    cutoff = now - _AUTH_IP_WINDOW
    key = (action, _client_ip(request))
    hits = buckets.get(key)
    if hits is None:
        if len(buckets) >= _AUTH_IP_BUCKET_CAP:
            # Drop stale buckets first; fall back to oldest insertion if all are hot.
            stale = [k for k, q in buckets.items() if not q or q[-1] <= cutoff]
            for k in stale[:1000] or [next(iter(buckets))]:
                buckets.pop(k, None)
        hits = deque()
        buckets[key] = hits
    while hits and hits[0] <= cutoff:
        hits.popleft()
    if len(hits) >= limit:
        retry_after = max(1, int((hits[0] + _AUTH_IP_WINDOW - now).total_seconds()))
        raise HTTPException(
            429,
            "Too many requests. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    hits.append(now)


def _unknown_email_key(email: str) -> str:
    """SHA-256 digest of an unknown email so raw addresses are never stored."""
    return hashlib.sha256(email.encode()).hexdigest()


def _evict_excess_unknown_lockouts(db, now: datetime) -> None:
    total = db.scalar(select(func.count()).select_from(UnknownLoginLockout)) or 0
    excess = total - _UNKNOWN_EMAIL_CACHE_CAP
    if excess <= 0:
        return
    # Drop unlocked or expired entries first so an active lock survives floods.
    victims = list(
        db.scalars(
            select(UnknownLoginLockout.email_hash)
            .where(
                UnknownLoginLockout.locked_until.is_(None)
                | (UnknownLoginLockout.locked_until <= now)
            )
            .order_by(
                UnknownLoginLockout.updated_at.asc(),
                UnknownLoginLockout.email_hash.asc(),
            )
            .limit(excess)
        )
    )
    if len(victims) < excess:
        extra_stmt = (
            select(UnknownLoginLockout.email_hash)
            .order_by(
                UnknownLoginLockout.updated_at.asc(),
                UnknownLoginLockout.email_hash.asc(),
            )
            .limit(excess - len(victims))
        )
        if victims:
            extra_stmt = extra_stmt.where(UnknownLoginLockout.email_hash.not_in(victims))
        victims.extend(db.scalars(extra_stmt))
    if victims:
        db.execute(
            delete(UnknownLoginLockout).where(
                UnknownLoginLockout.email_hash.in_(victims)
            )
        )


def _record_unknown_email_failure(
    db, unknown_key: str, now: datetime
) -> datetime | None:
    """Record one failed guess for an unregistered email; return active lock if set."""
    sqlite = db.get_bind().dialect.name == "sqlite"
    for attempt in (1, 2):
        if sqlite:
            # FOR UPDATE does nothing on SQLite: a no-op write takes the database write
            # lock before the read, so parallel wrong guesses queue instead of each
            # counting from the same value and losing updates.
            db.execute(
                update(UnknownLoginLockout)
                .where(UnknownLoginLockout.email_hash == unknown_key)
                .values(failed_attempts=UnknownLoginLockout.failed_attempts)
            )
        row = db.scalar(
            select(UnknownLoginLockout)
            .where(UnknownLoginLockout.email_hash == unknown_key)
            .with_for_update()
        )
        if row is not None:
            if row.locked_until is not None and row.locked_until > now:
                return row.locked_until
            if row.locked_until is not None and row.locked_until <= now:
                row.failed_attempts = 0
                row.locked_until = None
            row.failed_attempts += 1
            if row.failed_attempts >= MAX_FAILED_LOGINS:
                row.failed_attempts = 0
                row.locked_until = now + LOCKOUT
            row.updated_at = now
            db.commit()
            return None

        db.add(
            UnknownLoginLockout(
                email_hash=unknown_key,
                failed_attempts=0 if MAX_FAILED_LOGINS <= 1 else 1,
                locked_until=now + LOCKOUT if MAX_FAILED_LOGINS <= 1 else None,
                updated_at=now,
            )
        )
        try:
            db.flush()
        except IntegrityError:
            # Another worker inserted the first failure for this hash concurrently.
            db.rollback()
            if attempt == 2:
                raise
            continue
        _evict_excess_unknown_lockouts(db, now)
        db.commit()
        return None
    return None


def _locked_response(until: datetime, now: datetime) -> HTTPException:
    return HTTPException(
        429,
        "Too many failed attempts. Try again later.",
        headers={"Retry-After": str(max(1, int((until - now).total_seconds())))},
    )


def issue_session(db, user, request):
    raw = secrets.token_urlsafe(32)
    now = request.app.state.now()
    expires = now + timedelta(minutes=request.app.state.settings.session_minutes)
    # Expired sessions are swept by the periodic background prune jobs (#233),
    # keeping /auth/login free of DELETE traffic.
    db.add(AuthSession(token_hash=token_hash(raw), user_id=user.id, expires_at=expires))
    db.commit()
    return TokenOut(
        access_token=raw, expires_at=expires, user=UserOut.model_validate(user)
    )


@router.post("/auth/register", response_model=TokenOut, status_code=201)
async def register(data: Register, request: Request):
    now = request.app.state.now()
    _enforce_auth_ip_limit(
        request,
        "register",
        _auth_ip_limit("AUTH_REGISTER_IP_PER_MINUTE", AUTH_REGISTER_IP_PER_MINUTE),
        now,
    )
    # We store only birth_year, so anyone turning 18 this calendar year may still be 17 (#628).
    may_be_minor = now.year - data.birth_year <= 18
    if may_be_minor and not data.parental_consent:
        raise HTTPException(
            422, "Parental consent is required if you turn 18 this year or are younger"
        )

    # Run Argon2id off the event loop and before checking out a DB connection (#233).
    password_hash = await hash_password_async(data.password)

    def _create_user() -> TokenOut:
        with request.app.state.database.sessions() as db:
            user = User(
                email=data.email,
                name=data.name,
                timezone=data.timezone,
                birth_year=data.birth_year,
                account_level=data.account_level,
                password_hash=password_hash,
                parental_consent=1 if data.parental_consent else 0,
                parental_consent_at=now.isoformat() if data.parental_consent else None,
            )
            db.add(user)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                raise HTTPException(
                    409, "An account with this email already exists"
                ) from None
            return issue_session(db, user, request)

    return await asyncio.to_thread(_create_user)


@router.post(
    "/auth/login",
    response_model=TokenOut,
    responses={429: {"description": "Too many failed attempts; retry later"}},
)
async def login(data: Login, request: Request):
    now = request.app.state.now()
    _enforce_auth_ip_limit(
        request,
        "login",
        _auth_ip_limit("AUTH_LOGIN_IP_PER_MINUTE", AUTH_LOGIN_IP_PER_MINUTE),
        now,
    )

    # 1. Read user credentials in a short session and release the pooled DB connection
    #    before running Argon2id so connections are never held idle-in-transaction (#233).
    def _load_candidate() -> tuple[
        str | None, str | None, str | None, str | None, datetime | None
    ]:
        with request.app.state.database.sessions() as db:
            row = db.execute(
                select(User.id, User.password_hash, User.locked_until).where(
                    User.email == data.email
                )
            ).first()
            if row is not None:
                return row[0], row[1], row[2], None, None
            email_key = _unknown_email_key(data.email)
            unknown_locked = db.scalar(
                select(UnknownLoginLockout.locked_until).where(
                    UnknownLoginLockout.email_hash == email_key
                )
            )
            return None, None, None, email_key, unknown_locked

    (
        user_id,
        stored_hash,
        locked_until_raw,
        unknown_key,
        unknown_until,
    ) = await asyncio.to_thread(_load_candidate)

    if user_id is not None and locked_until_raw:
        locked_until = datetime.fromisoformat(locked_until_raw)
        if locked_until > now:
            logger.info("login user_id=%s result=locked", user_id)
            raise _locked_response(locked_until, now)
    # An email with no account locks the same way, so 429 never reveals that one exists.
    if unknown_until is not None and unknown_until > now:
        logger.info("login user_id=unknown result=locked")
        raise _locked_response(unknown_until, now)

    # 2. Verify password off the event loop with no DB session or row lock held.
    valid = await verify_password_async(
        data.password, stored_hash if stored_hash is not None else _dummy_hash
    )
    if unknown_key is not None:

        def _record_unknown() -> datetime | None:
            with request.app.state.database.sessions() as db:
                return _record_unknown_email_failure(db, unknown_key, now)

        unknown_until = await asyncio.to_thread(_record_unknown)
        if unknown_until is not None:
            logger.info("login user_id=unknown result=locked")
            raise _locked_response(unknown_until, now)
        logger.info("login user_id=unknown result=invalid")
        raise HTTPException(401, "Invalid email or password")

    rehashed: str | None = None
    if valid and stored_hash is not None and needs_rehash(stored_hash):
        rehashed = await hash_password_async(data.password)

    # 3. Acquire a brief row lock only for the sub-millisecond lockout/session update.
    def _finalize_login() -> TokenOut:
        with request.app.state.database.sessions() as db:
            # Row lock: concurrent wrong guesses cannot all slip under the limit.
            user = db.scalar(select(User).where(User.id == user_id).with_for_update())
            if user is None:
                logger.info("login user_id=unknown result=invalid")
                raise HTTPException(401, "Invalid email or password")
            if user.locked_until:
                locked_until = datetime.fromisoformat(user.locked_until)
                if locked_until > now:
                    logger.info("login user_id=%s result=locked", user.id)
                    raise _locked_response(locked_until, now)
            if not valid:
                # shortcut: counts consecutive failures since the last success, not a
                # sliding 15-minute window; add a failure timestamp column if that matters.
                user.failed_login_attempts += 1
                if user.failed_login_attempts >= MAX_FAILED_LOGINS:
                    user.failed_login_attempts = 0
                    user.locked_until = (now + LOCKOUT).isoformat()
                db.commit()
                logger.info("login user_id=%s result=invalid", user.id)
                raise HTTPException(401, "Invalid email or password")
            user.failed_login_attempts, user.locked_until = 0, None
            if rehashed is not None:
                user.password_hash = rehashed
            logger.info("login user_id=%s result=ok", user.id)
            return issue_session(db, user, request)

    return await asyncio.to_thread(_finalize_login)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, db: DB, user: CurrentUser):
    raw = request.headers["authorization"].split()[1]
    db.execute(delete(AuthSession).where(AuthSession.token_hash == token_hash(raw)))
    db.commit()
    return Response(status_code=204)


@router.get("/me", response_model=CompanionProfile)
def profile(request: Request, user: CurrentUser):
    enabled = request.app.state.settings.girlfriend_enabled
    today = learner_today(user, request.app.state.now())
    access = girlfriend_access_state(user, today, enabled)
    fields = UserOut.model_validate(user).model_dump()
    fields["companion_mode"] = companion_mode(user, today, enabled)
    return CompanionProfile(**fields, girlfriend_access=access)


@router.post("/me/confirm-adult", status_code=204)
def confirm_adult(request: Request, user: CurrentUser, db: DB):
    if not request.app.state.settings.girlfriend_enabled or not girlfriend_age_eligible(
        user, learner_today(user, request.app.state.now())
    ):
        raise HTTPException(403, "This account is ineligible for adult confirmation")
    user.adult_verified = 1
    db.commit()
    return Response(status_code=204)


@router.patch("/me", response_model=UserOut)
def update_profile(data: ProfilePatch, request: Request, user: CurrentUser, db: DB):
    changes = data.model_dump(exclude_unset=True)
    if changes.get("companion_mode") == "girlfriend" and not (
        request.app.state.settings.girlfriend_enabled
        and girlfriend_mode_allowed(user, learner_today(user, request.app.state.now()))
    ):
        raise HTTPException(403, "This companion mode needs a verified adult account")
    for key, value in changes.items():
        setattr(user, key, value)
    db.commit()
    return user


@router.get("/me/export")
def export_user_data(user: CurrentUser, db: DB, request: Request):
    """Export complete personal data in JSON format (Issue #164, GDPR/Child Safety)."""
    user_id = user.id

    profile_data = {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "account_level": user.account_level,
        "birth_year": user.birth_year,
        "companion_mode": user.companion_mode,
        "adult_verified": bool(user.adult_verified),
        "parental_consent": bool(user.parental_consent),
        "parental_consent_at": user.parental_consent_at,
        "timezone": user.timezone,
        "personality": user.personality,
        "language": user.language,
        "guide_enabled": bool(user.guide_enabled),
        "weekly_reminder": bool(user.weekly_reminder),
        "weekly_hours": user.weekly_hours,
        "max_daily_minutes": user.max_daily_minutes,
        "program_name": user.program_name,
        "program_source_file": user.program_source_file,
        "created_at": str(user.created_at),
    }

    courses = db.scalars(select(Course).where(Course.owner_id == user_id)).all()
    courses_data = [
        {
            "id": c.id,
            "title": c.title,
            "level": c.level,
            "created_at": str(c.created_at),
        }
        for c in courses
    ]

    roadmaps = db.scalars(select(Roadmap).where(Roadmap.user_id == user_id)).all()
    roadmap_ids = [r.id for r in roadmaps]
    nodes_by_roadmap: dict[str, list[RoadmapNode]] = defaultdict(list)
    edges_by_roadmap: dict[str, list[RoadmapEdge]] = defaultdict(list)
    if roadmap_ids:
        for node in db.scalars(
            # Archived nodes are the learner's data too (#230).
            select(RoadmapNode)
            .where(RoadmapNode.roadmap_id.in_(roadmap_ids))
            .execution_options(include_archived=True)
        ):
            nodes_by_roadmap[node.roadmap_id].append(node)
        for edge in db.scalars(
            select(RoadmapEdge).where(RoadmapEdge.roadmap_id.in_(roadmap_ids))
        ):
            edges_by_roadmap[edge.roadmap_id].append(edge)

    roadmaps_data = [
        {
            "id": r.id,
            "course_id": r.course_id,
            "title": r.title,
            "nodes": [
                {
                    "id": n.id,
                    "title": n.title,
                    "type": getattr(n, "type", ""),
                    "week": n.week,
                    "due_at": str(n.due_at) if n.due_at else None,
                    "duration_minutes": getattr(n, "duration_minutes", None),
                    "known": n.known,
                    "archived_at": str(n.archived_at) if n.archived_at else None,
                }
                for n in nodes_by_roadmap[r.id]
            ],
            "edges": [
                {"parent_id": e.parent_id, "child_id": e.child_id}
                for e in edges_by_roadmap[r.id]
            ],
        }
        for r in roadmaps
    ]

    tasks = db.scalars(
        select(Task).where((Task.owner_id == user_id) | (Task.assignee_id == user_id))
    ).all()
    tasks_data = [
        {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "due_at": str(t.due_at) if t.due_at else None,
            "duration_minutes": t.duration_minutes,
            "completed_minutes": t.completed_minutes,
            "roadmap_node_id": t.roadmap_node_id,
        }
        for t in tasks
    ]

    schedule_entries = db.scalars(
        select(ScheduleEntry).where(ScheduleEntry.user_id == user_id)
    ).all()
    schedule_data = [
        {
            "id": s.id,
            "task_id": s.task_id,
            "starts_at": str(s.starts_at),
            "ends_at": str(s.ends_at),
            "status": s.status,
        }
        for s in schedule_entries
    ]

    chat_messages = db.scalars(
        select(ChatMessage).where(ChatMessage.user_id == user_id).order_by(ChatMessage.created_at)
    ).all()
    chat_data = [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "created_at": str(m.created_at),
            "safety_flag": bool(m.safety_flag),
        }
        for m in chat_messages
    ]

    course_ids = [c.id for c in courses]
    sources = (
        db.scalars(select(Source).where(Source.course_id.in_(course_ids))).all()
        if course_ids
        else []
    )
    sources_data = [
        {
            "id": s.id,
            "course_id": s.course_id,
            "file_name": s.file_name,
            "page": s.page,
            "kind": getattr(s, "kind", ""),
        }
        for s in sources
    ]

    notifications = db.scalars(
        select(Notification).where(Notification.user_id == user_id)
    ).all()
    notifications_data = [
        {
            "id": n.id,
            "message": n.message,
            "read": n.read,
            "created_at": str(n.created_at),
        }
        for n in notifications
    ]

    feedback = db.scalars(
        select(ResourceFeedback).where(ResourceFeedback.user_id == user_id)
    ).all()
    feedback_data = [
        {
            "id": f.id,
            "resource_id": f.resource_id,
            "rating": f.rating,
            "comment": f.comment,
        }
        for f in feedback
    ]

    goals = db.scalars(select(Goal).where(Goal.owner_id == user_id)).all()
    goals_data = [
        {
            "id": g.id,
            "title": g.title,
            "description": g.description,
            "due_at": str(g.due_at) if g.due_at else None,
        }
        for g in goals
    ]

    review_cards = db.scalars(
        select(ReviewCard).where(ReviewCard.user_id == user_id)
    ).all()
    review_cards_data = [
        {
            "item_id": rc.item_id,
            "node_id": rc.node_id,
            "due_at": str(rc.due_at),
            "stability": rc.stability,
            "difficulty": rc.difficulty,
            "state": rc.state,
            "step": rc.step,
            "last_review": str(rc.last_review) if rc.last_review else None,
        }
        for rc in review_cards
    ]

    review_logs = db.scalars(
        select(ReviewLog)
        .where(ReviewLog.user_id == user_id)
        .order_by(ReviewLog.reviewed_at)
    ).all()
    review_logs_data = [
        {
            "id": rl.id,
            "item_id": rl.item_id,
            "node_id": rl.node_id,
            "rating": rl.rating,
            "reviewed_at": str(rl.reviewed_at),
            "elapsed_days": rl.elapsed_days,
            "scheduled_days": rl.scheduled_days,
        }
        for rl in review_logs
    ]

    attempts = db.scalars(
        select(ExerciseAttempt)
        .where(ExerciseAttempt.user_id == user_id)
        .order_by(ExerciseAttempt.created_at)
    ).all()
    attempts_data = [
        {
            "id": a.id,
            "exercise_id": a.exercise_id,
            "node_id": a.node_id,
            "response": a.response,
            "correct": a.correct,
            "created_at": str(a.created_at),
        }
        for a in attempts
    ]

    pointer_reviews_data = [
        {
            "id": r.id,
            "pointer_id": r.pointer_id,
            "number": r.number,
            "node_id": r.node_id,
            "rating": r.rating,
            "reviewed_at": str(r.reviewed_at),
            "due_at": str(r.due_at),
            "stability": r.stability,
            "difficulty": r.difficulty,
            "state": r.state,
            "step": r.step,
        }
        for r in db.scalars(
            select(PointerReview)
            .where(PointerReview.user_id == user_id)
            .order_by(PointerReview.reviewed_at)
        )
    ]

    placements_data = [
        {
            "id": p.id,
            "roadmap_id": p.roadmap_id,
            "answers": json.loads(p.answers),
            "skipped": json.loads(p.skipped),
            "created_at": str(p.created_at),
            "finished_at": str(p.finished_at) if p.finished_at else None,
        }
        for p in db.scalars(
            select(Placement)
            .where(Placement.user_id == user_id)
            .order_by(Placement.created_at)
        )
    ]

    mina_story_choices_data = [
        {
            "id": row.id,
            "route": row.route,
            "chapter_id": row.chapter_id,
            "beat_id": row.beat_id,
            "choice_id": row.choice_id,
            "points": row.points,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(MinaStoryChoice)
            .where(MinaStoryChoice.user_id == user_id)
            .order_by(MinaStoryChoice.created_at)
        )
    ]

    mina_achievements_data = [
        {
            "achievement_id": row.achievement_id,
            "unlocked_at": str(row.unlocked_at),
        }
        for row in db.scalars(
            select(MinaAchievement)
            .where(MinaAchievement.user_id == user_id)
            .order_by(MinaAchievement.unlocked_at)
        )
    ]

    node_status_events_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "from_status": row.from_status,
            "to_status": row.to_status,
            "score_pct": row.score_pct,
            "passed": row.passed,
            "reason": row.reason,
            "result": json.loads(row.result_json) if row.result_json else None,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(NodeStatusEvent)
            .where(NodeStatusEvent.user_id == user_id)
            .order_by(NodeStatusEvent.created_at)
        )
    ]
    # Answer keys only for questions a graded submit actually covered: a retake makes a
    # new set with new ids, and its keys must stay hidden until it is submitted too.
    graded_question_ids = {
        r.get("question_id")
        for ev in node_status_events_data
        if ev["reason"] == "assessment_submit" and isinstance(ev["result"], dict)
        for r in (ev["result"].get("question_results") or ())
        if isinstance(r, dict) and r.get("question_id")
    }

    formative_assessments_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "question_index": row.question_index,
            "kind": row.kind,
            "level": row.level,
            "prompt": row.prompt,
            "choices": json.loads(row.choices_json),
            "choice_explanations": (
                json.loads(row.choice_explanations_json)
                if row.id in graded_question_ids
                else []
            ),
            "correct_index": (
                row.correct_index if row.id in graded_question_ids else None
            ),
            "expected_answer": (
                row.expected_answer if row.id in graded_question_ids else None
            ),
            "origin": row.origin,
            "source_ref": row.source_ref,
            "source_id": row.source_id,
            "source_page": row.source_page,
            "quote": (
                row.quote
                if row.id in graded_question_ids
                else _unsubmitted_formative_quote(row)
            ),
            "explanation": (
                row.explanation if row.id in graded_question_ids else None
            ),
            "provider": row.provider,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(FormativeAssessment)
            .where(FormativeAssessment.user_id == user_id)
            .order_by(FormativeAssessment.created_at, FormativeAssessment.question_index)
        )
    ]

    diagnostic_sessions_data = []
    for row in db.scalars(
        select(DiagnosticSessionRow)
        .where(DiagnosticSessionRow.user_id == user_id)
        .order_by(DiagnosticSessionRow.created_at)
    ):
        session_payload = json.loads(row.session)
        if row.submitted_at is None and isinstance(session_payload, dict):
            questions = session_payload.get("questions")
            if isinstance(questions, list):
                session_payload["questions"] = [
                    _strip_answer_keys(q) if isinstance(q, dict) else q
                    for q in questions
                ]
        diagnostic_sessions_data.append(
            {
                "diagnostic_id": row.diagnostic_id,
                "track": row.track,
                "session": session_payload,
                "answers": json.loads(row.answers) if row.answers else None,
                "result": json.loads(row.result) if row.result else None,
                "created_at": str(row.created_at),
                "expires_at": str(row.expires_at),
                "submitted_at": str(row.submitted_at) if row.submitted_at else None,
            }
        )

    roadmap_proposals_data = [
        {
            "proposal_id": row.proposal_id,
            "course_id": row.course_id,
            "roadmap_id": row.roadmap_id,
            "proposal": json.loads(row.proposal),
            "snapshot_hash": row.snapshot_hash,
            "applied_indices": json.loads(row.applied_indices),
            "created_at": str(row.created_at),
            "expires_at": str(row.expires_at),
        }
        for row in db.scalars(
            select(RoadmapProposal)
            .where(RoadmapProposal.user_id == user_id)
            .order_by(RoadmapProposal.created_at)
        )
    ]

    prepared_course_enrollments_data = [
        {
            "prepared_course_id": row.prepared_course_id,
            "enrolled": bool(row.enrolled),
            "updated_at": str(row.updated_at),
        }
        for row in db.scalars(
            select(PreparedCourseEnrollment)
            .where(PreparedCourseEnrollment.user_id == user_id)
            .order_by(PreparedCourseEnrollment.updated_at)
        )
    ]

    course_info_data = (
        [
            {
                "course_id": row.course_id,
                "syllabus_id": row.syllabus_id,
                "code": row.code,
                "title": row.title,
                "credits": row.credits,
                "language": row.language,
                "term_start": row.term_start,
                "term_end": row.term_end,
                "description": row.description,
                "source_page": row.source_page,
                "semester": row.semester,
            }
            for row in db.scalars(
                select(CourseInfo).where(CourseInfo.course_id.in_(course_ids))
            )
        ]
        if course_ids
        else []
    )

    course_textbooks_data = (
        [
            {
                "id": row.id,
                "course_id": row.course_id,
                "syllabus_id": row.syllabus_id,
                "title": row.title,
                "authors": row.authors,
                "required": bool(row.required),
                "url": row.url,
                "source_page": row.source_page,
            }
            for row in db.scalars(
                select(CourseTextbook).where(CourseTextbook.course_id.in_(course_ids))
            )
        ]
        if course_ids
        else []
    )

    course_prereqs_data = (
        [
            {
                "id": row.id,
                "parent_course_id": row.parent_course_id,
                "child_course_id": row.child_course_id,
                "reason": row.reason,
                "origin": row.origin,
                "confidence": row.confidence,
                "created_at": str(row.created_at),
            }
            for row in db.scalars(
                select(CoursePrereq)
                .where(
                    CoursePrereq.parent_course_id.in_(course_ids)
                    | CoursePrereq.child_course_id.in_(course_ids)
                )
                .order_by(CoursePrereq.created_at)
            )
        ]
        if course_ids
        else []
    )

    availability_data = [
        {
            "id": row.id,
            "starts_at": str(row.starts_at),
            "ends_at": str(row.ends_at),
        }
        for row in db.scalars(
            select(Availability)
            .where(Availability.user_id == user_id)
            .order_by(Availability.starts_at)
        )
    ]

    busy_blocks_data = [
        {
            "id": row.id,
            "title": row.title,
            "starts_at": str(row.starts_at),
            "ends_at": str(row.ends_at),
        }
        for row in db.scalars(
            select(BusyBlock)
            .where(BusyBlock.user_id == user_id)
            .order_by(BusyBlock.starts_at)
        )
    ]

    rec_rows = list(
        db.scalars(
            select(Recommendation)
            .where(Recommendation.user_id == user_id)
            .order_by(Recommendation.created_at)
        )
    )
    recommendations_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "resource_ref": row.resource_ref,
            "kind": row.kind,
            "rank": row.rank,
            "score": row.score,
            "created_at": str(row.created_at),
        }
        for row in rec_rows
    ]
    rec_ids = [row.id for row in rec_rows]
    recommendation_events_data = (
        [
            {
                "id": row.id,
                "recommendation_id": row.recommendation_id,
                "event": row.event,
                "created_at": str(row.created_at),
            }
            for row in db.scalars(
                select(RecommendationEvent)
                .where(RecommendationEvent.recommendation_id.in_(rec_ids))
                .order_by(RecommendationEvent.created_at)
            )
        ]
        if rec_ids
        else []
    )

    resource_searches_data = [
        {
            "id": row.id,
            "node_id": row.node_id,
            "node_title": row.node_title,
            "status": row.status,
            "cache_hit": bool(row.cache_hit),
            "queries": row.queries,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(ResourceSearch)
            .where(ResourceSearch.user_id == user_id)
            .order_by(ResourceSearch.created_at)
        )
    ]

    search_runs_data = [
        {
            "id": row.id,
            "query": row.query,
            "provider": row.provider,
            "status": row.status,
            "results_count": row.results_count,
            "latency_ms": row.latency_ms,
            "created_at": str(row.created_at),
        }
        for row in db.scalars(
            select(SearchRun)
            .where(
                SearchRun.user_id == user_id,
                SearchRun.status != RESERVED_STATUS,
            )
            .order_by(SearchRun.created_at)
        )
    ]

    teams_data = [
        {
            "id": row.id,
            "name": row.name,
            "owner_id": row.owner_id,
        }
        for row in db.scalars(select(Team).where(Team.owner_id == user_id))
    ]

    memberships_data = [
        {"team_id": row.team_id, "user_id": row.user_id}
        for row in db.scalars(select(Membership).where(Membership.user_id == user_id))
    ]

    roadmap_ids = [r["id"] for r in roadmaps_data]
    roadmap_undo_data = (
        [
            {
                "roadmap_id": row.roadmap_id,
                "created_at": str(row.created_at),
                "snapshot": json.loads(row.snapshot),
            }
            for row in db.scalars(
                select(RoadmapUndo).where(RoadmapUndo.roadmap_id.in_(roadmap_ids))
            )
        ]
        if roadmap_ids
        else []
    )

    jobs_data = [
        {
            "id": row.id,
            "kind": row.kind,
            "status": row.status,
            "attempts": row.attempts,
            "error": row.error,
            "created_at": str(row.created_at),
            "updated_at": str(row.updated_at),
        }
        for row in db.scalars(
            select(Job).where(Job.user_id == user_id).order_by(Job.created_at)
        )
    ]

    return {
        "exported_at": request.app.state.now().isoformat(),
        "user": profile_data,
        "courses": courses_data,
        "course_info": course_info_data,
        "course_textbooks": course_textbooks_data,
        "course_prereqs": course_prereqs_data,
        "roadmaps": roadmaps_data,
        "roadmap_proposals": roadmap_proposals_data,
        "roadmap_undo": roadmap_undo_data,
        "goals": goals_data,
        "teams": teams_data,
        "memberships": memberships_data,
        "tasks": tasks_data,
        "availability": availability_data,
        "busy_blocks": busy_blocks_data,
        "schedule_entries": schedule_data,
        "chat_messages": chat_data,
        "sources": sources_data,
        "notifications": notifications_data,
        "recommendations": recommendations_data,
        "recommendation_events": recommendation_events_data,
        "resource_searches": resource_searches_data,
        "search_runs": search_runs_data,
        "resource_feedback": feedback_data,
        "jobs": jobs_data,
        "review_cards": review_cards_data,
        "review_logs": review_logs_data,
        "exercise_attempts": attempts_data,
        "pointer_reviews": pointer_reviews_data,
        "placements": placements_data,
        "formative_assessments": formative_assessments_data,
        "node_status_events": node_status_events_data,
        "diagnostic_sessions": diagnostic_sessions_data,
        "prepared_course_enrollments": prepared_course_enrollments_data,
        "mina_story_choices": mina_story_choices_data,
        "mina_achievements": mina_achievements_data,
        "personal_library": library_items(db, user.id, request.app.state.now()),
    }


def _cascade_delete_user(database, user_id: str) -> None:
    """Hard-delete a user and all owned/related rows in a single transaction."""
    with database.sessions() as tx:
        tx.execute(delete(ResourceFeedback).where(ResourceFeedback.user_id == user_id))
        tx.execute(
            delete(RecommendationEvent).where(
                RecommendationEvent.recommendation_id.in_(
                    select(Recommendation.id).where(Recommendation.user_id == user_id)
                )
            )
        )
        tx.execute(delete(Recommendation).where(Recommendation.user_id == user_id))
        tx.execute(delete(ReviewLog).where(ReviewLog.user_id == user_id))
        tx.execute(delete(ExerciseAttempt).where(ExerciseAttempt.user_id == user_id))
        tx.execute(delete(PointerReview).where(PointerReview.user_id == user_id))
        tx.execute(delete(Placement).where(Placement.user_id == user_id))
        tx.execute(delete(FormativeAssessment).where(FormativeAssessment.user_id == user_id))
        tx.execute(delete(NodeStatusEvent).where(NodeStatusEvent.user_id == user_id))
        tx.execute(delete(ReviewCard).where(ReviewCard.user_id == user_id))

        owned_team_ids = select(Team.id).where(Team.owner_id == user_id)
        tx.execute(delete(ScheduleEntry).where(ScheduleEntry.user_id == user_id))
        tx.execute(delete(Task).where(Task.owner_id == user_id))
        # A task someone else owns is their data: hand it back to them (#638).
        tx.execute(
            update(Task).where(Task.assignee_id == user_id).values(assignee_id=Task.owner_id)
        )
        # Other members' tasks in a team this user owned are their data: keep them, drop the team.
        tx.execute(
            update(Task).where(Task.team_id.in_(owned_team_ids)).values(team_id=None)
        )
        tx.execute(delete(Membership).where(Membership.user_id == user_id))
        tx.execute(delete(Team).where(Team.owner_id == user_id))
        tx.execute(delete(Goal).where(Goal.owner_id == user_id))
        tx.execute(delete(Availability).where(Availability.user_id == user_id))
        tx.execute(delete(BusyBlock).where(BusyBlock.user_id == user_id))
        tx.execute(delete(Job).where(Job.user_id == user_id))
        tx.execute(delete(MinaStoryChoice).where(MinaStoryChoice.user_id == user_id))
        tx.execute(delete(MinaAchievement).where(MinaAchievement.user_id == user_id))
        tx.execute(delete(ChatMessage).where(ChatMessage.user_id == user_id))
        tx.execute(delete(Notification).where(Notification.user_id == user_id))
        tx.execute(delete(Roadmap).where(Roadmap.user_id == user_id))
        tx.execute(delete(Course).where(Course.owner_id == user_id))
        tx.execute(delete(AuthSession).where(AuthSession.user_id == user_id))
        tx.execute(delete(User).where(User.id == user_id))
        tx.commit()


@router.delete("/me", status_code=204)
async def delete_account(
    request: Request,
    user: CurrentUser,
    db: DB,
    confirm: bool = False,
):
    """Hard-delete current user and all related records with explicit confirmation."""
    confirmed = confirm
    if not confirmed:
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("confirm") is True:
                confirmed = True
        except (ValueError, TypeError):
            logger.debug("No JSON body provided for account deletion confirmation")

    if not confirmed:
        raise HTTPException(
            400,
            "Confirmation required to permanently delete account. Pass ?confirm=true or JSON body {'confirm': true}.",
        )

    user_id = user.id
    # Release the auth session's DB connection before running the synchronous cascade in a worker thread.
    db.close()
    await asyncio.to_thread(_cascade_delete_user, request.app.state.database, user_id)
    return Response(status_code=204)
