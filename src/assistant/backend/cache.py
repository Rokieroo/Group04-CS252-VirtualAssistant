"""Caches.

ReportCache: small, bounded, per-process progress cache; no cross-user keys.
CatalogCache: the verified catalog (public data), one snapshot per process.
Search cache: search results in the database, shared by every user and worker that
studies the same node for 7 days (spec 11.8). Keys are node signatures built from
course data only (app.search.node_signature), so no user data is shared.
"""

import json
from collections import OrderedDict
from collections.abc import Collection
from datetime import datetime, timedelta
from threading import Lock
from time import monotonic
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import SearchCacheEntry

SEARCH_TTL = timedelta(days=7)


class ReportCache:
    def __init__(self, ttl_seconds=10, max_entries=128):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._items = OrderedDict()
        self._lock = Lock()
        self._generation = 0

    @property
    def generation(self):
        with self._lock:
            return self._generation

    def get(self, key):
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, value = item
            if expires <= monotonic():
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return value.model_copy(deep=True)

    def put(self, key, value, generation):
        with self._lock:
            if generation != self._generation:
                return  # A concurrent commit invalidated the query while it ran.
            self._items[key] = (
                monotonic() + self.ttl_seconds,
                value.model_copy(deep=True),
            )
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def clear(self):
        with self._lock:
            self._generation += 1
            self._items.clear()


class CatalogCache:
    """The last snapshot built, served while the catalog and the clock allow (#232).

    ``version`` is ``catalog_state.version``, which triggers change on every catalog
    write in any process. ``build`` returns the snapshot and the first moment from which
    the passage of time alone may change it (a verification lapsing or taking effect),
    or None. One build runs at a time, so a catalog change costs one rebuild, not one
    per request in flight.
    """

    def __init__(self):
        self._lock = Lock()
        self._entry = None  # (version, built_at, valid_until, snapshot)
        self.versioned = None  # whether the database has catalog_state, once known

    def get(self, version: str | None, now: datetime, build):
        if version is None:  # the database cannot say when its catalog changes
            return build()[0]
        with self._lock:
            if self._entry is None or not self._serves(version, now):
                snapshot, valid_until = build()
                self._entry = (version, now, valid_until, snapshot)
            return self._entry[3]

    def _serves(self, version, now):
        cached, built_at, valid_until, _ = self._entry
        return (cached == version and built_at <= now
                and (valid_until is None or now < valid_until))


def cached_search(db: Session, signature: str, now: datetime) -> Any | None:
    """The stored results for ``signature``, or None when missing or expired."""
    entry = cached_search_entry(db, signature, now)
    return None if entry is None else entry[0]


def cached_search_entry(
    db: Session, signature: str, now: datetime
) -> tuple[Any, datetime] | None:
    """The stored results for ``signature`` and when they were stored, or None."""
    entry = db.get(SearchCacheEntry, signature)
    if entry is None or entry.expires_at <= now:
        return None
    return json.loads(entry.payload), entry.expires_at - SEARCH_TTL


def cached_search_entries(
    db: Session,
    signatures: Collection[str],
    now: datetime,
    *,
    populate_existing: bool = False,
) -> dict[str, tuple[Any, datetime]]:
    """Non-expired search cache entries for ``signatures`` loaded in one query.

    ``populate_existing`` re-reads rows already in the session, for callers that must
    see what other transactions committed (e.g. after taking a lock).
    """
    keys = set(signatures)
    if not keys:
        return {}
    query = select(SearchCacheEntry).where(SearchCacheEntry.signature.in_(keys))
    if populate_existing:
        query = query.execution_options(populate_existing=True)
    entries = db.scalars(query).all()
    return {
        entry.signature: (json.loads(entry.payload), entry.expires_at - SEARCH_TTL)
        for entry in entries
        if entry.expires_at > now
    }


def store_search(db: Session, signature: str, results: Any, now: datetime) -> None:
    """Keep ``results`` for SEARCH_TTL. Expired rows are pruned by the daily job."""
    payload, expires_at = json.dumps(results), now + SEARCH_TTL
    entry = db.get(SearchCacheEntry, signature)
    if entry is not None:
        entry.payload, entry.expires_at = payload, expires_at
        return
    try:
        with db.begin_nested():
            db.add(
                SearchCacheEntry(
                    signature=signature, payload=payload, expires_at=expires_at
                )
            )
    except IntegrityError:
        pass  # Another worker stored the same node at the same time; keep theirs.
