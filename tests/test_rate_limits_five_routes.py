"""Regression tests for rate limits and LLM usage tracking on the 5 routes (#625)."""

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from assistant.backend import llm_usage, rate_limit
from assistant.backend.models import Base, RateLimitEvent, User


def test_llm_usage_features_include_new_routes():
    assert "concepts_propose" in llm_usage.FEATURES
    assert "diagnostic_start" in llm_usage.FEATURES
    assert "ask" in llm_usage.FEATURES
    assert "roadmap_generate" in llm_usage.FEATURES
    assert "exercise_gen" in llm_usage.FEATURES


def test_all_five_route_buckets_enforce_limits(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'five.db').as_posix()}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    buckets = (
        ("concepts_propose", rate_limit.CONCEPTS_PROPOSE_PER_MINUTE, rate_limit.CONCEPTS_PROPOSE_PER_DAY),
        ("roadmap_generate", rate_limit.ROADMAP_GENERATE_PER_MINUTE, rate_limit.ROADMAP_GENERATE_PER_DAY),
        ("diagnostic_start", rate_limit.DIAGNOSTIC_START_PER_MINUTE, rate_limit.DIAGNOSTIC_START_PER_DAY),
        ("ask", rate_limit.ASK_PER_MINUTE, rate_limit.ASK_PER_DAY),
        ("assessment_gen", rate_limit.ASSESSMENT_GEN_PER_MINUTE, rate_limit.ASSESSMENT_GEN_PER_DAY),
    )
    try:
        with Session(engine) as db:
            db.add(
                User(
                    id="u-five",
                    email="five@example.com",
                    password_hash="x",
                    name="Five",
                    birth_year=2000,
                    account_level="university",
                )
            )
            db.commit()
            for bucket, per_min, per_day in buckets:
                for _ in range(per_min):
                    rate_limit.enforce_rate_limit(
                        db,
                        "u-five",
                        bucket,
                        per_minute=per_min,
                        per_day=per_day,
                        detail=f"{bucket} limit",
                        now=now,
                    )
                with pytest.raises(HTTPException) as exc:
                    rate_limit.enforce_rate_limit(
                        db,
                        "u-five",
                        bucket,
                        per_minute=per_min,
                        per_day=per_day,
                        detail=f"{bucket} limit",
                        now=now,
                    )
                assert exc.value.status_code == 429
                assert "Retry-After" in exc.value.headers
            total = len(list(db.scalars(select(RateLimitEvent))))
            assert total == sum(per_min for _, per_min, _ in buckets)
    finally:
        engine.dispose()
