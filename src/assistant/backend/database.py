"""One session per request; foreign keys are enabled for SQLite as well."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command

from .cache import CatalogCache

ROOT = Path(__file__).resolve().parents[3]


class Database:
    def __init__(
        self,
        url: str,
        *,
        pool_size: int = 5,
        max_overflow: int = 5,
        pool_timeout: float = 30.0,
        pool_recycle: int = 1800,
    ):
        options: dict = {"pool_pre_ping": True}
        is_memory_sqlite = url in {"sqlite://", "sqlite:///:memory:"}
        if url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False, "timeout": 30}
            if is_memory_sqlite:
                options["poolclass"] = StaticPool
        else:
            options["pool_size"] = pool_size
            options["max_overflow"] = max_overflow
            options["pool_timeout"] = pool_timeout
            if pool_recycle > 0:
                options["pool_recycle"] = pool_recycle
        self.engine = create_engine(url, **options)
        if self.engine.dialect.name == "sqlite":

            @event.listens_for(self.engine, "connect")
            def configure_sqlite(connection, _):
                cursor = connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=30000")
                if not is_memory_sqlite:
                    cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()

        self.catalog_cache = CatalogCache()
        self.sessions = sessionmaker(
            self.engine,
            expire_on_commit=False,
            info={"catalog_cache": self.catalog_cache},
        )

    def create_schema(self):
        """Apply Alembic migrations; the same history the CLI and staging use."""
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "alembic"))
        with self.engine.begin() as connection:
            if connection.dialect.name == "postgresql":
                # Serialize concurrent startup migrations across replicas (#637).
                connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('pathly_alembic_upgrade', 0))"))
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
