"""Issue #232: the verified catalog is built once per catalog version, with identical results."""

import cProfile
import pstats
import sys
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from conftest import register, roadmap_with_catalog
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from alembic import command
from app.catalog import verification
from app.catalog.taxonomy import tag_records
from assistant.backend import catalog_repository
from assistant.backend.catalog_models import CatalogEmbedding, CatalogState
from assistant.backend.catalog_repository import node_sources, verified_resources
from assistant.backend.config import Settings
from assistant.backend.database import Database
from assistant.backend.main import create_app
from assistant.backend.models import (
    CatalogCourse,
    Course,
    Institution,
    Resource,
    ResourceSubject,
    ResourceVerification,
    Roadmap,
    RoadmapNode,
    Subject,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
from run_node_sources import add_verified, build_summary_load

TITLES = ["Binary search trees explained", "BST insertion and deletion", "Balanced search trees"]
CATALOG_TABLES = ("resources", "resource_verifications", "resource_subjects", "institutions",
                  "catalog_courses", "catalog_embeddings")


def _sources(db, roadmap_id, now, catalog=None):
    roadmap = db.get(Roadmap, roadmap_id)
    nodes = list(db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == roadmap_id)))
    return node_sources(db, nodes, roadmap, db.get(Course, roadmap.course_id), now,
                        catalog=catalog)


def _uncached(db, roadmap_id, now):
    return _sources(db, roadmap_id, now, catalog=catalog_repository._build_catalog(db, now)[0])


def _committed_version(db):
    """The version once ``db``'s writes commit: PostgreSQL changes it only then."""
    db.commit()
    return db.scalar(select(CatalogState.version))


def _postgres_only(app):
    if app.state.database.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has no row locks, and its in-memory test sessions share one "
                    "connection")


def test_cached_sources_match_a_fresh_read_as_the_catalog_and_clock_change(
    app, client, headers, clock
):
    roadmap, _ = roadmap_with_catalog(client, headers, app, clock[0], TITLES)
    sessions = app.state.database.sessions
    with sessions() as db:
        first = _sources(db, roadmap, clock[0])
        assert first == _uncached(db, roadmap, clock[0])
        assert _sources(db, roadmap, clock[0]) == first

    with sessions() as db:  # another worker verifies one more matching source
        added = add_verified(db, clock[0], "https://bst9.mit.edu/notes", "Binary search trees")
        tag_records(db, "resource", [{"id": added.id, "title": added.title}])
        db.commit()
    with sessions() as db:
        after = _sources(db, roadmap, clock[0])
        assert after == _uncached(db, roadmap, clock[0]) != first

    lapsed = clock[0] + verification.FRESH_FOR + timedelta(seconds=1)  # no write, only time
    with sessions() as db:
        assert _sources(db, roadmap, lapsed) == _uncached(db, roadmap, lapsed)
        assert all(n["source_count"] == 0 for n in _sources(db, roadmap, lapsed).values())


def test_the_catalog_is_built_once_until_it_changes(app, client, headers, clock, monkeypatch):
    roadmap, node = roadmap_with_catalog(client, headers, app, clock[0], TITLES)
    with app.state.database.sessions() as db:  # the snapshot generation built is now stale
        add_verified(db, clock[0], "https://bst9.mit.edu/notes", "Binary search trees")
        db.commit()
    builds, build = [], catalog_repository._build_catalog
    monkeypatch.setattr(catalog_repository, "_build_catalog",
                        lambda db, now: builds.append(now) or build(db, now))
    paths = [f"/api/v1/roadmaps/{roadmap}/graph", f"/api/v1/concepts/{node}/sources",
             f"/api/v1/roadmap-nodes/{node}/recommendations"]
    for path in paths * 2:
        assert client.get(path, headers=headers).status_code == 200
    assert len(builds) == 1


def _fresh_row(db, table, now):
    """A new row of ``table`` that nothing references, so it can be deleted alone."""
    resource = Resource(url="https://probe.edu/a", canonical_url="https://probe.edu/a",
                        title="Probe")
    subject = Subject(slug="probe", name="Probe")
    db.add_all([resource, subject])
    db.flush()
    return {
        "resources": lambda: Resource(url="https://probe.edu/b",
                                      canonical_url="https://probe.edu/b", title="Probe"),
        "resource_verifications": lambda: ResourceVerification(
            resource_id=resource.id, check_name="license", result=verification.PASS,
            checked_at=now, checked_by="test"),
        "resource_subjects": lambda: ResourceSubject(
            resource_id=resource.id, subject_id=subject.id, method="manual"),
        "institutions": lambda: Institution(ror_id="https://ror.org/probe", name="Probe",
                                            country="US", domain="probe.edu"),
        "catalog_courses": lambda: CatalogCourse(
            provider="probe", external_id="1", title="Probe", level="undergrad",
            language="en", url="https://probe.edu/1"),
        "catalog_embeddings": lambda: CatalogEmbedding(
            id=resource.id, kind="resource", model="m", content_hash="h", vector="[1.0]"),
    }[table]()


@pytest.mark.parametrize("table", CATALOG_TABLES)
def test_every_write_to_a_catalog_table_changes_the_version(app, client, clock, table):
    with app.state.database.sessions() as db:
        row = _fresh_row(db, table, clock[0])
        key = next(iter(row.__table__.primary_key.columns))
        writes = {
            "insert": lambda: db.add(row),
            "update": lambda: db.execute(update(row.__table__).values({key.name: key})),
            "delete": lambda: db.delete(row),
        }
        for event, write in writes.items():
            before = _committed_version(db)
            write()
            assert _committed_version(db) != before, event


def test_a_node_vector_is_not_a_catalog_write(app, client):
    with app.state.database.sessions() as db:
        before = _committed_version(db)
        db.add(CatalogEmbedding(id="node-1", kind="node", model="m", content_hash="h",
                                vector="[1.0]"))
        assert _committed_version(db) == before


def test_a_database_without_the_version_row_is_never_cached(app, client, headers, clock):
    roadmap, _ = roadmap_with_catalog(client, headers, app, clock[0], TITLES)
    with app.state.database.sessions() as db:
        db.query(CatalogState).delete()
        db.commit()
        first = _sources(db, roadmap, clock[0])
        db.query(Resource).update({Resource.verification_status: "pending"})
        assert _sources(db, roadmap, clock[0]) != first


def test_a_database_before_migration_0023_is_read_uncached(clock):
    database = Database("sqlite://")
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    with database.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0022_exercise_pointers")
    with database.sessions() as db:
        add_verified(db, clock[0], "https://bst1.mit.edu/notes", "Binary search trees")
        assert [r["title"] for r in verified_resources(db, clock[0])] == ["Binary search trees"]
    assert database.catalog_cache.versioned is False


def test_catalog_writers_do_not_wait_for_each_other(app, client, clock):
    """The verifier writes, then fetches pages before it commits; an admin's decision
    on another source meanwhile must not wait on the version row (PostgreSQL)."""
    _postgres_only(app)
    sessions = app.state.database.sessions
    with sessions() as verifier, sessions() as admin:
        add_verified(verifier, clock[0], "https://slow.edu/a", "Still being checked")
        verifier.flush()  # its transaction stays open, as during the batch's fetches
        admin.execute(text("SET LOCAL lock_timeout = '2s'"))
        add_verified(admin, clock[0], "https://fast.edu/b", "Decided by a person")
        admin.commit()
        verifier.commit()


def test_a_transaction_never_caches_catalog_rows_others_cannot_see(app, client, clock):
    _postgres_only(app)
    sessions = app.state.database.sessions
    with sessions() as writer, sessions() as reader:
        assert verified_resources(reader, clock[0]) == []
        reader.commit()
        add_verified(writer, clock[0], "https://draft.edu/a", "Uncommitted source")
        writer.flush()
        assert [r["title"] for r in verified_resources(writer, clock[0])] == [
            "Uncommitted source"]
        writer.rollback()
        assert verified_resources(reader, clock[0]) == []


def _summary(stack, clock, catalog):
    """A fresh app whose 40-node roadmap has ``catalog`` sources to match."""
    app = create_app(Settings(database_url="sqlite://", session_minutes=43200),
                     now=lambda: clock[0])
    client = stack.enter_context(TestClient(app))
    headers = {"Authorization": "Bearer " + register(client)["access_token"]}
    roadmap = build_summary_load(client, headers, app.state.database.sessions, clock[0],
                                 nodes=40, catalog=catalog)
    return app.state.database.sessions, roadmap


def _work(sessions, roadmap, now):
    """Python calls a warm ``node_sources`` for the roadmap makes, counted rather than
    timed so load on the machine cannot fail the test (#232 step 4).

    It runs in this thread: a TestClient serves requests from others, which cProfile
    before Python 3.12 does not see.
    """
    with sessions() as db:
        _sources(db, roadmap, now)  # builds the snapshot
        with cProfile.Profile() as profile:
            _sources(db, roadmap, now)
    stats = pstats.Stats(profile)
    assert any(file.endswith("matching.py") and name == "match"
               for file, _, name in stats.stats), "the profile missed the catalog work"
    return stats.total_calls


def test_sources_take_at_most_10_percent_longer_with_a_5x_catalog(clock):
    """#232 done-when: the request costs what its nodes need, not what the catalog holds.

    Every source shares the nodes' subject and topic, so their pools grow 5x as well.
    Before the snapshot, the work grew with every catalog row.
    """
    with ExitStack() as stack:
        small = _work(*_summary(stack, clock, 200), clock[0])
        large = _work(*_summary(stack, clock, 1000), clock[0])
    assert large <= 1.10 * small, f"{small} calls -> {large} calls"
