"""db/schema.sql, the Alembic migrations and the backend ORM must describe one schema."""

from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from alembic import command
from app.db import _TABLES, get_engine, init_db
from assistant.backend.database import Database
from assistant.backend.models import Base

ROOT = Path(__file__).resolve().parents[1]


# Same types, different spellings: Alembic on SQLite vs. portable SQL.
_SAME_TYPE = {
    "DATETIME": "TIMESTAMP",
    "FLOAT": "REAL",
    "DOUBLE": "REAL",
    "DOUBLE PRECISION": "REAL",
}


def _shape(engine):
    found = inspect(engine)
    shape = {}
    for table in found.get_table_names():
        keys = set(found.get_pk_constraint(table)["constrained_columns"])
        shape[table] = {
            column["name"]: (
                _SAME_TYPE.get(
                    str(column["type"]).upper(), str(column["type"]).upper()
                ),
                # SQLite reports non-INTEGER primary keys as nullable; they are not.
                column["nullable"] and column["name"] not in keys,
            )
            for column in found.get_columns(table)
        }
    return shape


def _migrated(url):
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    engine = create_engine(url)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    return engine


def test_schema_sql_matches_migrations(tmp_path):
    from_sql = tmp_path / "sql.db"
    init_db(database_url=from_sql, reset=True)
    migrated = _migrated(f"sqlite:///{(tmp_path / 'alembic.db').as_posix()}")
    assert _shape(get_engine(from_sql)) == _shape(migrated)
    with get_engine(from_sql).connect() as connection:
        stamped = connection.exec_driver_sql("SELECT version_num FROM alembic_version")
        head = command.ScriptDirectory.from_config(
            Config(str(ROOT / "alembic.ini"))
        ).get_current_head()
        assert head is not None and len(head) <= 32, f"Alembic revision ID exceeds VARCHAR(32): {head!r}"
        assert stamped.scalar_one() == head


def test_orm_models_match_migrations(tmp_path):
    engine = _migrated(f"sqlite:///{(tmp_path / 'orm.db').as_posix()}")
    mapped = set(Base.metadata.tables)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        diffs = compare_metadata(context, Base.metadata)
    # The ORM maps only some tables; ignore differences in the ones it does not own.
    # SQLAlchemy's SQLite FK_PATTERN parses table-level FOREIGN KEY syntax only;
    # native ADD COLUMN ... REFERENCES has correct PRAGMA actions but loses those
    # actions in reflection. Check the actual constraints below instead of
    # rebuilding referenced parent tables (which would cascade-delete child data).
    assert [
        diff
        for diff in diffs
        if _table_of(diff) in mapped and diff[0] not in {"add_fk", "remove_fk"}
    ] == []
    _assert_sqlite_foreign_keys(engine)


def _assert_sqlite_foreign_keys(engine):
    with engine.connect() as connection:
        for table in Base.metadata.tables.values():
            actual = {
                (r[3], r[2], r[4], r[6])
                for r in connection.exec_driver_sql(
                    f'PRAGMA foreign_key_list("{table.name}")'
                )
            }
            expected = {
                (
                    fk.parent.name,
                    fk.column.table.name,
                    fk.column.name,
                    fk.ondelete or "NO ACTION",
                )
                for fk in table.foreign_keys
            }
            assert actual == expected, table.name


def test_reset_knows_every_table(tmp_path):
    # A reset on PostgreSQL drops _TABLES in reverse; a missing table blocks the drop.
    created = init_db(database_url=tmp_path / "all.db", reset=True)
    assert set(created) == {*_TABLES, "alembic_version"}


def test_backend_accepts_a_database_created_by_the_dev_cli(tmp_path):
    path = tmp_path / "cli.db"
    init_db(database_url=path, reset=True)
    get_engine(path).dispose()
    Database(f"sqlite:///{path.as_posix()}").create_schema()  # must be a no-op


def test_query_indexes_exist_in_schema_sql_and_migrations(tmp_path):
    """#276: new query indexes must match across schema.sql, Alembic upgrade, and downgrade."""
    expected = {
        "sources": {"ix_sources_course_id": ["course_id"]},
        "concepts": {"ix_concepts_course_id": ["course_id"]},
        "review_cards": {"ix_review_cards_user_due": ["user_id", "due_at"]},
        "pointer_reviews": {
            "ix_pointer_reviews_user_reviewed_at": ["user_id", "reviewed_at"],
            "ix_pointer_reviews_node_id": ["node_id"],
        },
    }

    sql_path = tmp_path / "indexes_sql.db"
    init_db(database_url=sql_path, reset=True)
    sql_engine = get_engine(sql_path)
    alembic_url = f"sqlite:///{(tmp_path / 'indexes_alembic.db').as_posix()}"
    alembic_engine = _migrated(alembic_url)

    for label, engine in (("schema.sql", sql_engine), ("alembic", alembic_engine)):
        insp = inspect(engine)
        for table, required in expected.items():
            actual = {idx["name"]: idx["column_names"] for idx in insp.get_indexes(table)}
            for name, cols in required.items():
                assert actual.get(name) == cols, (label, table, name, actual)

    # Downgrade 0026 -> 0025 drops the 5 indexes, then upgrade restores them cleanly.
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    with alembic_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0025_chat_mode")
    insp_down = inspect(alembic_engine)
    for table, required in expected.items():
        actual_names = {idx["name"] for idx in insp_down.get_indexes(table)}
        for name in required:
            assert name not in actual_names, (table, name)

    # Pre-existing index at 0025 (e.g. interrupted SQLite run or schema.sql) upgrades cleanly.
    with alembic_engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE INDEX ix_sources_course_id ON sources (course_id)"
        )
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    insp_up = inspect(alembic_engine)
    for table, required in expected.items():
        actual = {idx["name"]: idx["column_names"] for idx in insp_up.get_indexes(table)}
        for name, cols in required.items():
            assert actual.get(name) == cols, (table, name, actual)


def _table_of(diff):
    if isinstance(
        diff, list
    ):  # column modifications: [("modify_type", schema, table, ...)]
        return diff[0][2]
    kind, item = diff[0], diff[1]
    if kind.endswith("_table"):
        return item.name
    if kind.endswith("_column"):
        return diff[2]
    return item.table.name  # indexes and constraints
