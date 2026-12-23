"""Kept apart from ``app.db``, which loads ``.env`` on import: ``alembic/env.py`` must
only ever migrate the database named in the real environment (#642)."""


def psycopg_url(database_url: str) -> str:
    """``postgres://`` / ``postgresql://`` -> ``postgresql+psycopg://``; others unchanged."""
    for prefix in ("postgres://", "postgresql://"):
        if database_url.startswith(prefix):
            return "postgresql+psycopg://" + database_url.removeprefix(prefix)
    return database_url
