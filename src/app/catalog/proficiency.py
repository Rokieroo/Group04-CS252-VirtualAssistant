"""Proficiency tagging and adaptive level-fit scoring (#333)."""

from __future__ import annotations

import json
import logging
import re

from app.llm import LLMClient, can_invoke_llm

logger = logging.getLogger(__name__)

PROFICIENCY_LEVELS = ("basic", "intermediate", "advanced")
_LEVEL_INDEX = {"basic": 0, "intermediate": 1, "advanced": 2}

PROFICIENCY_PROMPT = (
    "Classify the technical reading difficulty of a study resource into one JSON field "
    '{"proficiency_level": "basic" | "intermediate" | "advanced"}. '
    '"basic" = introductory tutorials, beginner guides, K-12 foundations; '
    '"intermediate" = standard undergraduate course notes/textbooks; '
    '"advanced" = graduate seminars, research papers, deep formal optimization.'
)

_PROFICIENCY_SCHEMA = {
    "type": "object",
    "properties": {"proficiency_level": {"type": "string", "enum": list(PROFICIENCY_LEVELS)}},
    "required": ["proficiency_level"],
}

_BASIC_RE = re.compile(
    r"\b(?:intro(?:duction)?|beginner|basics?|101|starter|fundamentals?|"
    r"visual(?:ized|ization)?|tutorial|getting\s+started|primer|overview|"
    r"nhap\s*mon|co\s*ban|nen\s*tang|truc\s*quan|sgk|lop\s*1[012]|"
    r"nhập\s*môn|cơ\s*bản|nền\s*tảng|trực\s*quan|lớp\s*1[012])\b",
    re.IGNORECASE,
)

_ADVANCED_RE = re.compile(
    r"\b(?:advanced|graduate|research|paper|arxiv|theorem|proof|formal|"
    r"optimization|distributed|kernel|compiler|amortized|competitive|"
    r"olympiad|seminar|ph\.?d|nang\s*cao|chuyen\s*sau|van\s*dung\s*cao|"
    r"nâng\s*cao|chuyên\s*sâu|vận\s*dụng\s*cao|tối\s*ưu)\b",
    re.IGNORECASE,
)


def classify_proficiency_heuristic(
    title: str,
    *,
    description: str = "",
    url: str = "",
    fmt: str = "",
) -> str:
    """Deterministically tag a resource as ``basic``, ``intermediate``, or ``advanced``."""
    del fmt
    text = f"{title} {description} {url}".strip()
    if _ADVANCED_RE.search(text):
        return "advanced"
    if _BASIC_RE.search(text):
        return "basic"
    return "intermediate"


def classify_proficiency_with_source(
    title: str,
    *,
    description: str = "",
    url: str = "",
    fmt: str = "",
    llm: LLMClient | None = None,
) -> tuple[str, str]:
    """Return ``(proficiency_level, source)`` where ``source`` is ``'llm'`` or ``'heuristic'``."""
    if can_invoke_llm(llm):
        payload = f"Title: {title}\nFormat: {fmt}\nURL: {url}\nDescription: {description[:500]}"
        try:
            res = llm.complete(
                payload,
                system=PROFICIENCY_PROMPT,
                json_schema=_PROFICIENCY_SCHEMA,
                max_tokens=64,
                temperature=0.0,
            )
            data = json.loads(res.text)
            level = str(data.get("proficiency_level") or "").strip().lower()
            if level in _LEVEL_INDEX:
                return level, "llm"
        except Exception as exc:
            logger.debug("Falling back to heuristic proficiency tag", exc_info=exc)
    return (
        classify_proficiency_heuristic(
            title, description=description, url=url, fmt=fmt
        ),
        "heuristic",
    )


def classify_proficiency(
    title: str,
    *,
    description: str = "",
    url: str = "",
    fmt: str = "",
    llm: LLMClient | None = None,
) -> str:
    """Use configured/scripted LLM when available, falling back to heuristics."""
    level, _ = classify_proficiency_with_source(
        title, description=description, url=url, fmt=fmt, llm=llm
    )
    return level


def target_proficiency_from_learner(
    *,
    mastery: float | None = None,
    test_score: float | None = None,
    explicit_level: str | None = None,
) -> str | None:
    """Map learner mastery / test score / explicit level into a proficiency bucket."""
    if explicit_level in _LEVEL_INDEX:
        return explicit_level
    if test_score is not None:
        # Lazy import avoids a circular dependency (app.roadmap.nodes imports app.catalog.matching).
        from app.roadmap.gating import PASS_THRESHOLD_PCT

        if test_score < float(PASS_THRESHOLD_PCT):
            return "basic"
        if test_score < 85.0:
            return "intermediate"
        return "advanced"
    if mastery is not None:
        if mastery < 0.5:
            return "basic"
        if mastery < 0.8:
            return "intermediate"
        return "advanced"
    return None


def proficiency_fit(
    resource_level: str | None,
    target_level: str | None,
) -> float:
    """Distance-based level_fit score in (0, 1]; unbiased (1.0) when target is None."""
    if target_level not in _LEVEL_INDEX:
        return 1.0
    res_lvl = resource_level if resource_level in _LEVEL_INDEX else "intermediate"
    distance = abs(_LEVEL_INDEX[res_lvl] - _LEVEL_INDEX[target_level])
    if distance == 0:
        return 1.0
    if distance == 1:
        return 0.65
    return 0.25
