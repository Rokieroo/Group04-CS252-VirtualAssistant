"""Shared catalog signals and exact source extraction; no HTTP or ORM dependency."""

from app.catalog.proficiency import (
    PROFICIENCY_LEVELS,
    classify_proficiency,
    classify_proficiency_heuristic,
    classify_proficiency_with_source,
    proficiency_fit,
    target_proficiency_from_learner,
)

__all__ = [
    "PROFICIENCY_LEVELS",
    "classify_proficiency",
    "classify_proficiency_heuristic",
    "classify_proficiency_with_source",
    "proficiency_fit",
    "target_proficiency_from_learner",
]
