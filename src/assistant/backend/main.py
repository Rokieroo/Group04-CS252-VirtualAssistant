"""Run: python -m uvicorn assistant.backend.main:app --app-dir src --reload."""

from contextlib import asynccontextmanager, nullcontext
from datetime import UTC
from threading import RLock

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.companion import ChatProvider, ChatProviderChain, Companion
from app.ingest import MAX_UPLOAD_BYTES

from . import (
    routes_admin,
    routes_ai,
    routes_auth,
    routes_core,
    routes_courses,
    routes_jobs,
    routes_learning,
    routes_mina,
    routes_placement,
    routes_program,
    routes_recommendations,
    routes_resources,
    routes_reviews,
    routes_schedule,
    routes_tasks,
)
from .config import Settings
from .database import Database
from .models import Job, utcnow

API = "/api/v1"
# Multipart framing around the file; anything larger is rejected before parsing.
_UPLOAD_OVERHEAD = 64 * 1024


def create_app(settings: Settings | None = None, *, now=utcnow, ai_transport=None):
    settings = settings or Settings.from_env()
    database = Database(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle,
    )
    provider = (
        ChatProvider(
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_model,
            settings.llm_timeout_seconds,
            ai_transport,
        )
        if settings.llm_api_key and settings.llm_model
        else None
    )
    if provider is not None and settings.llm_backups:
        provider = ChatProviderChain(
            provider,
            *(
                ChatProvider(*backup, settings.llm_timeout_seconds, ai_transport)
                for backup in settings.llm_backups
            ),
        )

    @asynccontextmanager
    async def lifespan(app):
        try:
            if settings.run_migrations:
                database.create_schema()
            with provider.connection_pool() if provider is not None else nullcontext():
                yield
        finally:
            database.engine.dispose()

    application = FastAPI(
        title="Pathly Study Companion API",
        version="0.3.0",
        lifespan=lifespan,
        description="CS252 Group 04 — courses and PDF ingest, accounts, scheduling "
        "workspace and AI companion. Register or log in, then use Authorize with the "
        "returned access_token.",
    )
    application.state.database = database
    application.state.settings = settings
    application.state.now = now
    application.state.companion = Companion(provider)
    # SQLite has no row locks, so one process-wide lock serializes schedule writes.
    # PostgreSQL already serializes them per user with SELECT ... FOR UPDATE.
    application.state.schedule_lock = (
        RLock() if database.engine.dialect.name == "sqlite" else nullcontext()
    )

    @application.middleware("http")
    async def limit_upload_size(request, call_next):
        if request.method == "POST" and request.url.path.endswith("/sources"):
            length = request.headers.get("content-length", "")
            if not length.isdigit():
                return JSONResponse({"detail": "length_required"}, status_code=411)
            if int(length) > MAX_UPLOAD_BYTES + _UPLOAD_OVERHEAD:
                return JSONResponse({"detail": "file_too_large"}, status_code=413)
        return await call_next(request)

    # Added last so it is outermost: CORS headers also reach the 411/413 replies.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_origin_regex=settings.cors_origin_regex,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["Retry-After"],
    )
    for router in (
        routes_auth.router,
        routes_courses.router,
        routes_core.router,
        routes_resources.router,
        routes_tasks.router,
        routes_schedule.router,
        routes_ai.router,
        routes_mina.router,
        routes_jobs.router,
        routes_learning.router,
        routes_placement.router,
        routes_program.router,
        routes_reviews.router,
        routes_recommendations.router,
        routes_admin.router,
    ):
        application.include_router(router, prefix=API)

    @application.get(API + "/health", tags=["Health"])
    def health():
        queued_jobs = 0
        oldest_queued_seconds = 0
        last_activity_at: str | None = None
        suspect_stopped = False
        try:
            with application.state.database.sessions() as db:
                row = db.execute(
                    select(
                        func.coalesce(
                            func.sum(case((Job.status == "queued", 1), else_=0)), 0
                        ),
                        func.coalesce(
                            func.sum(case((Job.status == "running", 1), else_=0)), 0
                        ),
                        func.min(case((Job.status == "queued", Job.created_at), else_=None)),
                        func.max(
                            case(
                                (Job.status.in_(("running", "done", "failed")), Job.updated_at),
                                else_=None,
                            )
                        ),
                    )
                ).one()
                db.rollback()
            queued_jobs = int(row[0] or 0)
            running_jobs = int(row[1] or 0)
            oldest_queued = row[2]
            last_activity = row[3]
            if oldest_queued is not None:
                ref_now = application.state.now()
                if ref_now.tzinfo is None:
                    ref_now = ref_now.replace(tzinfo=UTC)
                if oldest_queued.tzinfo is None:
                    oldest_queued = oldest_queued.replace(tzinfo=UTC)
                oldest_queued_seconds = max(0, int((ref_now - oldest_queued).total_seconds()))
            if last_activity is not None:
                if last_activity.tzinfo is None:
                    last_activity = last_activity.replace(tzinfo=UTC)
                last_activity_at = last_activity.isoformat()
            suspect_stopped = (
                queued_jobs > 0 and running_jobs == 0 and oldest_queued_seconds > 45
            )
        except SQLAlchemyError:
            pass
        return {
            "status": "ok",
            "ai_provider": "llm" if settings.llm_model else "offline",
            "worker_queued_jobs": queued_jobs,
            "worker_oldest_queued_seconds": oldest_queued_seconds,
            "worker_last_activity_at": last_activity_at,
            "worker_suspect_stopped": suspect_stopped,
        }

    return application


def __getattr__(name):
    # Built on first access (uvicorn), so importing create_app reads no env or .env.
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
