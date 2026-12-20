"""Daily call quotas for the external search providers (issue #161).

``PROVIDER_DAILY_QUOTA`` caps each provider's calls per UTC day across all learners
and ``PROVIDER_LEARNER_DAILY_QUOTA`` per learner. Both read ``name=calls`` pairs,
e.g. ``youtube=90,web=2000``; a provider left out is unlimited. Calls are counted
from ``search_runs``, the rows the cost dashboard reads, so both always agree.
"""

import os
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .models import SearchRun

DAILY_ENV = "PROVIDER_DAILY_QUOTA"
LEARNER_ENV = "PROVIDER_LEARNER_DAILY_QUOTA"


class QuotaConfigError(ValueError):
    """A quota environment variable is malformed: a deploy error, not bad user input."""


def parse_limits(name: str, value: str) -> dict[str, int]:
    """``"youtube=90, web=2000"`` -> ``{"youtube": 90, "web": 2000}``.

    Raises ``QuotaConfigError`` (a ``ValueError``) so routes that turn a
    ``ValueError`` into a 422 can let a broken config surface as a 500 (#553).
    """
    limits = {}
    for pair in filter(None, (part.strip() for part in value.split(","))):
        provider, _, calls = (piece.strip() for piece in pair.partition("="))
        if not provider or not calls.isdigit():
            raise QuotaConfigError(f"{name} must look like 'youtube=90,web=2000', got {pair!r}")
        limits[provider] = int(calls)
    return limits


def remaining_calls(db: Session, user_id: str, now: datetime) -> dict[str, int]:
    """Calls each limited provider may still make today for ``user_id``.

    Workers read the count before their own calls are logged, so on PostgreSQL each
    limited provider's advisory lock is held until the caller's transaction ends:
    searches on 4 API workers and the background worker then take turns per provider
    and can't all spend the same remaining calls.
    """
    daily = parse_limits(DAILY_ENV, os.getenv(DAILY_ENV, ""))
    per_learner = parse_limits(LEARNER_ENV, os.getenv(LEARNER_ENV, ""))
    limited = daily.keys() | per_learner.keys()
    if not limited:
        return {}
    _lock_providers(db, limited)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    used = {
        provider: (everyone, mine)
        for provider, everyone, mine in db.execute(
            select(
                SearchRun.provider,
                func.count(),
                func.coalesce(func.sum(case((SearchRun.user_id == user_id, 1), else_=0)), 0),
            )
            .where(SearchRun.created_at >= today, SearchRun.provider.in_(limited))
            .group_by(SearchRun.provider)
        )
    }
    remaining = {}
    for provider in limited:
        everyone, mine = used.get(provider, (0, 0))
        caps = [daily[provider] - everyone] if provider in daily else []
        if provider in per_learner:
            caps.append(per_learner[provider] - mine)
        remaining[provider] = max(0, min(caps))
    return remaining


def _lock_providers(db: Session, providers) -> None:
    """Take each provider's transaction-scoped advisory lock on PostgreSQL.

    Locks are taken in sorted order so two searches limited on the same providers
    never wait on each other in a cycle. SQLite runs one writer at a time already.
    """
    if db.get_bind().dialect.name != "postgresql":
        return
    for provider in sorted(providers):
        db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"provider_quota:{provider}", 0)))
        )
