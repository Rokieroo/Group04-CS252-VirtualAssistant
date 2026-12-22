"""Background worker: ``python -m assistant.backend.worker`` (Compose service ``worker``).

Run as many as needed against one database; claims and the daily dedupe keep them
from doing the same work twice. The API applies migrations, so start it first.
"""

import logging
import signal
import threading

# Importing these modules registers their job handlers.
from . import maintenance, material_repository, resources  # noqa: F401
from .catalog_health import log_provider_status
from .config import Settings
from .database import Database
from .jobs import run_once
from .models import utcnow

log = logging.getLogger(__name__)
POLL_SECONDS = 2.0
ERROR_PAUSE_SECONDS = 10.0


def serve(database: Database, stop: threading.Event) -> None:
    """Run due jobs until ``stop`` is set; sleep only when the queue is empty."""
    scheduled_day = None
    scheduled_hour = None
    while not stop.is_set():
        try:
            now = utcnow()
            hour_bucket = (now.date(), now.hour)
            if scheduled_day != now.date() or scheduled_hour != hour_bucket:
                with database.sessions() as db:
                    if scheduled_day != now.date():
                        maintenance.schedule_daily(db, now)
                    if scheduled_hour != hour_bucket:
                        maintenance.schedule_hourly(db, now)
                    db.commit()
                scheduled_day = now.date()
                scheduled_hour = hour_bucket
            if run_once(database.sessions, now) is None:
                stop.wait(POLL_SECONDS)
        except Exception:  # e.g. the database restarted; keep the worker alive
            log.exception("worker loop failed; retrying")
            stop.wait(ERROR_PAUSE_SECONDS)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    settings = Settings.from_env()
    database = Database(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle,
    )
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        # Finish the current job, then exit.
        signal.signal(signum, lambda *_: stop.set())
    log.info("worker started")
    log_provider_status(log)
    serve(database, stop)
    database.engine.dispose()


if __name__ == "__main__":
    main()
