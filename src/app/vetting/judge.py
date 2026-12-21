"""LLM judge: rubric scores backed by a verbatim quote (spec 11.4, 11.9).

Two safeguards live here.  *Grounded justification*: a quote that is not a
substring of the page text zeroes ``relevance`` and is never returned.
*Prompt injection*: the page sits in a ``<page_text>`` data block, and its
directives (``app.vetting.injection``) are removed before the judge ever sees them.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.llm import LLMClient, classify_llm_error, warn_live_fallback
from app.llm.blocks import BLOCKS
from app.vetting.document import collapse
from app.vetting.injection import strip_commands

__all__ = ["FAILED", "JUDGE_PROMPT", "Judgement", "judge", "parse_judgement"]

log = logging.getLogger("app.vetting.judge")

JUDGE_PROMPT = "judge_v1"
PROMPTS = Path(__file__).parent / "prompts"
MAX_PAGE_CHARS = 12_000  # about 3k tokens: enough to judge, kind to the daily quota
MIN_QUOTE_CHARS = 20  # a word or two matches any page; evidence has to say something
RUBRIC_MAX = 4

SCHEMA = {
    "type": "object",
    "properties": {
        "relevance": {"type": "integer", "minimum": 0, "maximum": RUBRIC_MAX},
        "level_fit": {"type": "integer", "minimum": 0, "maximum": RUBRIC_MAX},
        "pedagogy": {"type": "integer", "minimum": 0, "maximum": RUBRIC_MAX},
        "evidence_quote": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["relevance", "level_fit", "pedagogy", "evidence_quote", "reason"],
}

@dataclass(frozen=True)
class Judgement:
    relevance: float  # [0, 1]; already 0 when the quote is not grounded
    level_fit: float
    pedagogy: float
    evidence_quote: str  # a verbatim substring of the page text, or ""
    reason: str


FAILED = Judgement(0.0, 0.0, 0.0, "", "")


def _rubric(value: object) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        points = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return min(RUBRIC_MAX, max(0.0, points)) / RUBRIC_MAX


def _decode_judgement(answer: str, page_text: str) -> tuple[Judgement, str | None]:
    try:
        data = json.loads(answer)
    except (json.JSONDecodeError, TypeError):
        return FAILED, "invalid_json"
    if not isinstance(data, dict) or not any(k in data for k in ("relevance", "level_fit", "pedagogy")):
        return FAILED, "invalid_json"
    quote = collapse(str(data.get("evidence_quote") or ""))
    grounded = len(quote) >= MIN_QUOTE_CHARS and quote in collapse(page_text)
    return (
        Judgement(
            relevance=_rubric(data.get("relevance")) if grounded else 0.0,
            level_fit=_rubric(data.get("level_fit")),
            pedagogy=_rubric(data.get("pedagogy")),
            evidence_quote=quote if grounded else "",
            reason=collapse(str(data.get("reason") or ""))[:300],
        ),
        None,
    )


def parse_judgement(answer: str, page_text: str) -> Judgement:
    """Validate the judge's JSON; the quote must appear in ``page_text`` once both have
    their whitespace collapsed (extracted pages keep line breaks, the model's quote does not)."""
    return _decode_judgement(answer, page_text)[0]


def _goal(title: str, outcomes: Sequence[str], level: str, course: str = "") -> str:
    # A stage title alone can mean another field: "Finger placement" of a guitar course.
    lines = [f"Course: {course}"] if course else []
    lines.append(f"Stage: {title}")
    lines += [f"CLO: {outcome}" for outcome in outcomes]
    if level:
        lines.append(f"Learner level: {level}")
    return "\n".join(lines)


def judge_outcome(
    llm: LLMClient,
    page_text: str,
    *,
    title: str,
    outcomes: Sequence[str] = (),
    level: str = "",
    course: str = "",
) -> tuple[Judgement, str | None]:
    """Score one page against one node and return ``(verdict, fallback_reason)``."""
    prompt = (
        BLOCKS.wrap("learning_goal", _goal(title, outcomes, level, course))
        + "\n"
        + BLOCKS.wrap("page_text", strip_commands(page_text)[:MAX_PAGE_CHARS])
    )
    try:
        answer = llm.complete(
            prompt,
            system=(PROMPTS / f"{JUDGE_PROMPT}.txt").read_text(encoding="utf-8"),
            json_schema=SCHEMA,
            max_tokens=1024,
            temperature=0.0,
        ).text
    except Exception as exc:  # noqa: BLE001 - one page's LLM error must not sink the whole search
        # Gemini raises APIError for 400/403/safety blocks and RuntimeError elsewhere;
        # the page is marked failed and the other candidates are still judged.
        log.warning("vetting: judge failed: %s", type(exc).__name__)
        reason = classify_llm_error(exc)
        warn_live_fallback("vetting_judge", reason, error=type(exc).__name__)
        return FAILED, reason
    verdict, reason = _decode_judgement(answer, page_text)
    if reason is not None:
        log.warning("vetting: judge returned invalid JSON")
        warn_live_fallback("vetting_judge", reason)
    return verdict, reason


def judge(
    llm: LLMClient,
    page_text: str,
    *,
    title: str,
    outcomes: Sequence[str] = (),
    level: str = "",
    course: str = "",
) -> Judgement:
    """Score one page against one node; any LLM failure scores 0 rather than raising."""
    return judge_outcome(
        llm,
        page_text,
        title=title,
        outcomes=outcomes,
        level=level,
        course=course,
    )[0]
