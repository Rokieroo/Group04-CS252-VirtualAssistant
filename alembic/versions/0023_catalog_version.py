"""catalog_state: a token that changes with every write to the verified catalog (#232).

API workers keep the verified catalog in memory and rebuild it only when this token
changes. Triggers change it on every insert, update or delete in a table
``verified_resources`` reads, from any process and from raw SQL as well as the ORM.
The token is random, not a counter: a rolled-back write or a database reset can never
bring back a token that a worker cached with other rows.

On PostgreSQL the token changes when the writing transaction commits (a deferred
constraint trigger), once per transaction. Otherwise its row would stay locked through
everything the writer does next, such as the verifier's batch of page fetches, and
every other catalog write would wait for it. Until then an immediate trigger sets
``pathly.catalog_written`` for the transaction: rows only it can see must not be cached
under the token every other transaction still reads. SQLite has no row locks, and its
uncommitted token is one no other transaction can read, so it changes at once.

Revision ID: 0023_catalog_version
Revises: 0022_exercise_pointers
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0023_catalog_version"
down_revision: str | None = "0022_exercise_pointers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Table -> condition per event; catalog_embeddings also holds node vectors, which
# roadmap generation writes and the catalog never reads.
_RESOURCE_ROW = {"INSERT": "NEW.kind = 'resource'", "UPDATE": "OLD.kind = 'resource' OR "
                 "NEW.kind = 'resource'", "DELETE": "OLD.kind = 'resource'"}
TABLES = {
    "resources": {},
    "resource_verifications": {},
    "resource_subjects": {},
    "institutions": {},
    "catalog_courses": {},
    "catalog_embeddings": _RESOURCE_ROW,
}
EVENTS = ("INSERT", "UPDATE", "DELETE")
_SQLITE_TOKEN = "lower(hex(randomblob(16)))"
_POSTGRES_FUNCTIONS = {
    "mark_catalog_written": "PERFORM set_config('pathly.catalog_written', 'yes', true);",
    "bump_catalog_version": (
        "IF current_setting('pathly.catalog_bumped', true) IS DISTINCT FROM 'yes' THEN "
        "UPDATE catalog_state SET version = gen_random_uuid()::text; "
        "PERFORM set_config('pathly.catalog_bumped', 'yes', true); END IF;"
    ),
}


def _triggers():
    """(name, table, event, WHEN clause) of each trigger pair."""
    for table, conditions in TABLES.items():
        for event in EVENTS:
            when = f"WHEN ({conditions[event]}) " if event in conditions else ""
            yield f"{table}_{event.lower()}", table, event, when


def upgrade() -> None:
    op.create_table(
        "catalog_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version", sa.Text(), nullable=False),
    )
    if op.get_bind().dialect.name != "postgresql":
        op.execute(f"INSERT INTO catalog_state (id, version) VALUES (1, {_SQLITE_TOKEN})")
        for name, table, event, when in _triggers():
            op.execute(f"CREATE TRIGGER catalog_version_{name} AFTER {event} ON {table} "
                       f"FOR EACH ROW {when}BEGIN "
                       f"UPDATE catalog_state SET version = {_SQLITE_TOKEN}; END")
        return
    op.execute("INSERT INTO catalog_state (id, version) VALUES (1, gen_random_uuid()::text)")
    for function, body in _POSTGRES_FUNCTIONS.items():
        op.execute(f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$ "
                   f"BEGIN {body} RETURN NULL; END $$")
    for name, table, event, when in _triggers():
        op.execute(f"CREATE TRIGGER catalog_written_{name} AFTER {event} ON {table} "
                   f"FOR EACH ROW {when}EXECUTE FUNCTION mark_catalog_written()")
        op.execute(f"CREATE CONSTRAINT TRIGGER catalog_version_{name} AFTER {event} "
                   f"ON {table} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                   f"{when}EXECUTE FUNCTION bump_catalog_version()")


def downgrade() -> None:
    postgres = op.get_bind().dialect.name == "postgresql"
    for name, table, _, _ in _triggers():
        for kind in ("catalog_version", "catalog_written") if postgres else ("catalog_version",):
            op.execute(f"DROP TRIGGER IF EXISTS {kind}_{name}"
                       + (f" ON {table}" if postgres else ""))
    for function in _POSTGRES_FUNCTIONS if postgres else ():
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
    op.drop_table("catalog_state")
