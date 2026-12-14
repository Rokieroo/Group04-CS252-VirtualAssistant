"""Store what one feature invocation spent on the LLM, for GET /admin/costs (#433)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy.orm import Session

from app.llm.usage import UsageMeter, metered_feature

from .models import LLMUsage

# The features the cost page lists; "search" comes from resource_searches instead.
FEATURES = ("syllabus_parse", "ask", "companion", "exercise_gen", "roadmap_generate")


@contextmanager
def track_llm_usage(
    db: Session, feature: str, now: datetime, *, keep_empty: bool = True
) -> Iterator[UsageMeter]:
    """Meter the LLM calls made inside the block and log them as one ``llm_usage`` row.

    The row is written even when no call was made (offline), so the cost page shows the
    feature was used at no cost; ``keep_empty=False`` skips it for reads that usually
    serve a cached result. A block that raises logs nothing: failed calls are not
    billed. The row is committed on its own, after the work it measures.
    """
    with metered_feature(feature) as meter:
        yield meter
    if not meter.calls and not keep_empty:
        return
    db.add(
        LLMUsage(
            feature=feature,
            calls=meter.calls,
            input_tokens=meter.input_tokens,
            output_tokens=meter.output_tokens,
            cost_usd=meter.cost_usd,
            created_at=now,
        )
    )
    db.commit()
