"""catalog_state: a token that changes with every write to the verified catalog (#232).

API workers keep the verified catalog in memory and rebuild it only when this token
changes. Triggers change it on every insert, update or delete in a table
``verified_resources`` reads, from any process and from raw SQL as well as the ORM.
The token is random, not a counter: a rolled-back write or a database reset can never
bring back a token that a worker cached with other rows.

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
_TOKEN = {"sqlite": "lower(hex(randomblob(16)))", "postgresql": "gen_random_uuid()::text"}


def upgrade() -> None:
    op.create_table(
        "catalog_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version", sa.Text(), nullable=False),
    )
    dialect = op.get_bind().dialect.name
    token = _TOKEN[dialect]
    op.execute(f"INSERT INTO catalog_state (id, version) VALUES (1, {token})")
    if dialect == "postgresql":
        op.execute(
            "CREATE FUNCTION bump_catalog_version() RETURNS trigger LANGUAGE plpgsql AS $$ "
            f"BEGIN UPDATE catalog_state SET version = {token}; RETURN NULL; END $$"
        )
    for table, conditions in TABLES.items():
        for event in EVENTS:
            name = f"catalog_version_{table}_{event.lower()}"
            when = f"WHEN ({conditions[event]}) " if event in conditions else ""
            if dialect == "postgresql":
                op.execute(f"CREATE TRIGGER {name} AFTER {event} ON {table} FOR EACH ROW "
                           f"{when}EXECUTE FUNCTION bump_catalog_version()")
            else:
                op.execute(f"CREATE TRIGGER {name} AFTER {event} ON {table} FOR EACH ROW "
                           f"{when}BEGIN UPDATE catalog_state SET version = {token}; END")


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    for table in TABLES:
        for event in EVENTS:
            name = f"catalog_version_{table}_{event.lower()}"
            op.execute(f"DROP TRIGGER IF EXISTS {name}"
                       + (f" ON {table}" if dialect == "postgresql" else ""))
    if dialect == "postgresql":
        op.execute("DROP FUNCTION IF EXISTS bump_catalog_version()")
    op.drop_table("catalog_state")
