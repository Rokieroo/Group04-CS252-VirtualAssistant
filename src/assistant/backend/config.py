"""Environment settings; no credentials or external calls are needed locally."""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from app.db import psycopg_url
from app.search.web import web_search_api_key, web_search_api_url
from app.search.youtube_client import youtube_api_key


def _flag(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError("RUN_MIGRATIONS must be 1/0, true/false, yes/no or on/off")


# Written out in full: tests/test_deploy.py looks for these names in both compose files.
_BACKUP_MODEL_SETTINGS = (
    (
        "COMPANION_LLM_BACKUP_BASE_URL",
        "COMPANION_LLM_BACKUP_API_KEY",
        "COMPANION_LLM_BACKUP_MODEL",
    ),
    (
        "COMPANION_LLM_BACKUP2_BASE_URL",
        "COMPANION_LLM_BACKUP2_API_KEY",
        "COMPANION_LLM_BACKUP2_MODEL",
    ),
)


def _backup_models() -> tuple[tuple[str, str, str], ...]:
    models = []
    for names in _BACKUP_MODEL_SETTINGS:
        values = tuple(os.getenv(name, "").strip() for name in names)
        if any(values) and not all(values):
            raise ValueError(f"Set {', '.join(names)} together, or leave all three empty")
        if all(values):
            models.append(values)
    return tuple(models)


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./local.db"
    cors_origins: tuple[str, ...] = ("http://127.0.0.1:5173", "http://localhost:5173")
    # Matched against the whole origin: preview deployments get a new address per branch.
    cors_origin_regex: str | None = None
    session_minutes: int = 60
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = ""
    llm_timeout_seconds: float = 15
    # (base URL, API key, model) of each backup, asked in order once the main model fails.
    llm_backups: tuple[tuple[str, str, str], ...] = field(default=(), repr=False)
    girlfriend_enabled: bool = False
    # Search providers for the resource finder (spec 11.2); empty disables them.
    youtube_api_key: str = field(default="", repr=False)
    web_search_api_key: str = field(default="", repr=False)
    web_search_api_url: str = ""
    search_api_key: str = field(default="", repr=False)
    # Off when a separate one-shot `alembic upgrade head` (run as the schema owner)
    # migrates first, so the API can log in as a role that cannot change the schema.
    run_migrations: bool = True
    # Explicit SQLAlchemy pool bounds per process (#233) so
    # workers * (db_pool_size + db_max_overflow) stays safely below PostgreSQL max_connections.
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_timeout: float = 30.0
    db_pool_recycle: int = 1800

    def __post_init__(self):
        if not 5 <= self.session_minutes <= 43200:
            raise ValueError("SESSION_MINUTES must be between 5 and 43200")
        if not 1 <= self.llm_timeout_seconds <= 60:
            raise ValueError("COMPANION_LLM_TIMEOUT_SECONDS must be between 1 and 60")
        if bool(self.llm_api_key) != bool(self.llm_model):
            raise ValueError(
                "Set both COMPANION_LLM_API_KEY and COMPANION_LLM_MODEL, or leave both empty"
            )
        if not 1 <= self.db_pool_size <= 100:
            raise ValueError("DB_POOL_SIZE must be between 1 and 100")
        if not 0 <= self.db_max_overflow <= 100:
            raise ValueError("DB_MAX_OVERFLOW must be between 0 and 100")
        if not 1 <= self.db_pool_timeout <= 300:
            raise ValueError("DB_POOL_TIMEOUT must be between 1 and 300")
        if not 0 <= self.db_pool_recycle <= 86400:
            raise ValueError("DB_POOL_RECYCLE must be between 0 and 86400")

    @classmethod
    def from_env(cls):
        load_dotenv()
        return cls(
            # One database for the whole app, shared with Alembic and the dev CLI.
            database_url=psycopg_url(
                os.getenv("DATABASE_URL", "sqlite:///./local.db")
            ),
            cors_origins=tuple(
                value.strip()
                for value in os.getenv(
                    "CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173"
                ).split(",")
                if value.strip()
            ),
            cors_origin_regex=os.getenv("CORS_ORIGIN_REGEX", "").strip() or None,
            girlfriend_enabled=os.getenv("COMPANION_GIRLFRIEND_ENABLED", "").lower()
            in {"1", "true", "yes"},
            session_minutes=int(os.getenv("SESSION_MINUTES", "60")),
            llm_base_url=os.getenv(
                "COMPANION_LLM_BASE_URL", "https://api.openai.com/v1"
            ).rstrip("/"),
            llm_api_key=os.getenv("COMPANION_LLM_API_KEY", ""),
            llm_model=os.getenv("COMPANION_LLM_MODEL", ""),
            llm_timeout_seconds=float(os.getenv("COMPANION_LLM_TIMEOUT_SECONDS", "15")),
            llm_backups=_backup_models(),
            youtube_api_key=youtube_api_key(),
            web_search_api_key=web_search_api_key(),
            web_search_api_url=web_search_api_url(),
            search_api_key=os.getenv("SEARCH_API_KEY", "").strip(),
            run_migrations=_flag(os.getenv("RUN_MIGRATIONS", "1")),
            db_pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
            db_max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "5")),
            db_pool_timeout=float(os.getenv("DB_POOL_TIMEOUT", "30")),
            db_pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "1800")),
        )
