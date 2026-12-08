"""Concepts of a whole course from its syllabus (issue #97).

Three readers, merged into one list:

- the weekly schedule: each topic line split into its listed parts;
- the learning outcomes (CLOs): the items they enumerate in parentheses;
- with a live model, the page-window extractor of ``from_pages`` over the whole syllabus.

Every concept is *verified or dropped* (as the syllabus parser, #59): the words of its
title must appear on the page it cites, and it keeps that line as its quote. Nothing
here may name a concept of its own; titles come only from the syllabus text.
"""

from __future__ import annotations

from itertools import pairwise
from typing import Any

from app.llm import FakeLLM, LLMClient

from .from_pages import DECORATIVE, extract_concepts
from .normalize import _clean_title, _unique_slug, comparison_key, slugify

MERGE_SIMILARITY = 0.85
QUOTE_CHARS = 200
_ADMIN = DECORATIVE | {
    "orientation",
    "review",
    "course overview",
    "course introduction",
    "course logistics",
    "course policies",
    "grading policy",
    "syllabus",
    "wrap up",
    "final review",
    "midterm review",
    "exam review",
    "on tap",
    "on tap giua ki",
    "on tap cuoi ki",
    "on tap cuoi nam",
    "kiem tra",  # bare "kiem tra" only; subject topics like "kiem tra kieu" stay
    "kiem tra danh gia",  # bare "kiem tra danh gia" only; grounded topics stay
}
_ADMIN_PREFIXES = (
    "on tap giua ki",
    "on tap cuoi ki",
    "on tap cuoi nam",
    "bai tap cuoi chuong",
    "final review",
    "midterm review",
    "exam review",
)
# A schedule line naming an assessment is a milestone (``assessments``), not a concept.
_ASSESSMENT = {"midterm", "final", "exam", "quiz", "test"}
_ASSESSMENT_PREFIXES = (
    "kiem tra giua",
    "kiem tra cuoi",
    "kiem tra hoc",
    "kiem tra thuong xuyen",
    "kiem tra dinh ki",
    "kiem tra dinh ky",
    "kiem tra 15",
    "kiem tra 1 tiet",
    "bai kiem tra",
    "thi giua ki",
    "thi cuoi ki",
    "thi hoc ki",
)
_LEADING_FILLER = (
    "introduction to ",
    "intro to ",
    "overview of ",
    "basics of ",
    "fundamentals of ",
)
_GENERIC_TAIL = {"algorithms", "algorithm", "models", "model", "programming", "concepts", "theory"}


# Assessment context words that turn "kiem tra danh gia ..." into a milestone.
_KIEM_TRA_DANH_GIA_CONTEXT = (
    "giua",
    "cuoi",
    "hoc",
    "thuong xuyen",
    "dinh ki",
    "dinh ky",
    "15",
    "1 tiet",
)


def _is_admin_or_assessment(key: str) -> bool:
    if not key or key in _ADMIN:
        return True
    first = key.split()[0]
    if first in _ASSESSMENT:
        return True
    if any(key == p or key.startswith(f"{p} ") for p in _ADMIN_PREFIXES):
        return True
    if any(key == p or key.startswith(f"{p} ") for p in _ASSESSMENT_PREFIXES):
        return True
    if key.startswith("kiem tra danh gia "):
        rest = key[len("kiem tra danh gia ") :]
        return any(rest == c or rest.startswith(f"{c} ") for c in _KIEM_TRA_DANH_GIA_CONTEXT)
    return False


def _core_words(key: str) -> set[str]:
    stripped = key
    for prefix in _LEADING_FILLER:
        if stripped.startswith(prefix):
            stripped = stripped[len(prefix) :].strip()
    words = [w for w in stripped.split() if w not in {"and", "of", "the", "in", "for", "a", "an"}]
    core = [w for w in words if w not in _GENERIC_TAIL]
    return set(core or words)


def _dice_words(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return 2.0 * len(a & b) / (len(a) + len(b))


def split_outside_parens(text: str, delimiters: tuple[str, ...] = (",", ";")) -> list[str]:
    """Split on any delimiter that is not inside parentheses."""
    parts, current, depth, i = [], [], 0, 0
    while i < len(text):
        delimiter = next((d for d in delimiters if depth == 0 and text.startswith(d, i)), None)
        if delimiter:
            parts.append("".join(current))
            current, i = [], i + len(delimiter)
            continue
        depth = max(0, depth + {"(": 1, ")": -1}.get(text[i], 0))
        current.append(text[i])
        i += 1
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def topic_parts(topic: str) -> list[str]:
    """``"Stacks, Queues, and Parsing."`` -> the three listed parts.

    A bare "and" with a one-word side ("Divide and Conquer", "Data Structures and
    Algorithms") is part of a name. It joins two topics after a closing parenthesis
    ("Sorts (Merge) and Hashing") or between two phrases of two or more words
    ("Relational Algebra and Tuple Relational Calculus").
    A heading before a colon is a concept of its own.
    """
    head, _, rest = topic.partition(":") if ":" in topic else ("", "", topic)
    parts = [head] if head.strip() else []
    for part in split_outside_parens(rest.strip().rstrip(".")):
        pieces = split_outside_parens(part[4:] if part.casefold().startswith("and ") else part,
                                      (" and ",))
        parts.append(pieces[0])
        for piece in pieces[1:]:
            if parts[-1].endswith(")") or min(_word_count(parts[-1]), _word_count(piece)) >= 2:
                parts.append(piece)
            else:
                parts[-1] += f" and {piece}"
    return [p.strip(" .") for p in parts if p.strip(" .")]


def _word_count(text: str) -> int:
    """Words outside parentheses: "Normalization Theory (1NF, 2NF)" has two."""
    return sum(not word.startswith("(") for word in split_outside_parens(text, (" ",)))


def enumerated(outcome: str) -> list[str]:
    """Items an outcome lists in parentheses: ``"(arrays, linked lists)"`` -> both."""
    items: list[str] = []
    depth, start = 0, 0
    for i, ch in enumerate(outcome):
        if ch == "(":
            depth += 1
            start = i + 1 if depth == 1 else start
        elif ch == ")" and depth:
            depth -= 1
            inner = split_outside_parens(outcome[start:i]) if depth == 0 else []
            if len(inner) > 1:  # "(BFS)" is an abbreviation, not a list
                items += [item.removeprefix("and ").strip() for item in inner]
    return items


def _words(text: str) -> list[str]:
    return comparison_key(text).split()


def _contains_key(key: str, words: list[str]) -> bool:
    """Every word sits in ``key``, a comparison key padded with spaces on both ends."""
    return bool(words) and all(f" {w} " in key for w in words)


def _prepare_page_spans(page_text: str) -> list[tuple[str, str]]:
    """``(quote, padded comparison key)`` for each line and each pair of adjacent
    lines (PDF text wraps long topics), normalized once per page, not once per title."""
    lines = page_text.splitlines()
    spans = [*lines, *(f"{a} {b}" for a, b in pairwise(lines))]
    return [(" ".join(span.split())[:QUOTE_CHARS], f" {comparison_key(span)} ") for span in spans]


def _grounded_from_spans(words: list[str], spans: list[tuple[str, str]]) -> str | None:
    """The quote of the first span holding every title word, else None."""
    return next((quote for quote, key in spans if _contains_key(key, words)), None)


def merge_similar_concepts(
    concepts: list[dict[str, Any]],
    *,
    encoder: Any | None = None,
    threshold: float = MERGE_SIMILARITY,
) -> list[dict[str, Any]]:
    """Merge concepts whose title embeddings have cosine similarity >= ``threshold``.

    Embeddings put "BFS" next to "DFS", so a merge also needs one normalized word in
    common ("BFS" and "Breadth-First Search (BFS)"). The earlier concept absorbs the
    later one: pages, CLO codes and its title (as an alias) are kept. Without an
    encoder, or if it fails, nothing is merged. Inputs are not modified.
    """
    if encoder is None or len(concepts) < 2:
        return concepts
    titles = [c["title"] for c in concepts]
    try:
        encoder.prepare(titles)
        vectors = [encoder.encode(t) for t in titles]
    except Exception:  # noqa: BLE001 - embeddings are optional; never lose concepts
        return concepts

    kept: list[tuple[dict[str, Any], list[float], set[str]]] = []
    for concept, vector in zip(concepts, vectors, strict=True):
        words = set(_words(concept["title"]))
        target = next(
            (k for k, v, k_words in kept
             if (words & k_words) and sum(a * b for a, b in zip(v, vector, strict=True)) >= threshold),
            None,
        )
        if target is None:
            kept.append(({**concept, "aliases": list(concept.get("aliases", []))}, vector, words))
        else:
            _absorb(target, concept)
    return [concept for concept, _, _ in kept]


def _absorb(into: dict[str, Any], other: dict[str, Any]) -> None:
    into["week"] = min(into["week"], other["week"])
    into["source_pages"] = sorted(set(into["source_pages"]) | set(other["source_pages"]))
    into["clo_codes"] = list(dict.fromkeys([*into["clo_codes"], *other["clo_codes"]]))
    if not into.get("summary") and other.get("summary"):
        into["summary"] = other["summary"]
    known = {comparison_key(t) for t in [into["title"], *into["aliases"]]}
    for alias in [other["title"], *other.get("aliases", [])]:
        if comparison_key(alias) not in known:
            known.add(comparison_key(alias))
            into["aliases"].append(alias)


def _candidates(parsed: dict[str, Any], pages: list[str], llm: LLMClient | None):
    """(title, week, page, CLO codes, source_kind, summary) proposals, before grounding.

    Schedule parts come first. A concept read elsewhere is a *mention* (`"clo"` or
    `"llm_page"`): it takes the first week whose topics name it, and joins a schedule
    concept that overlaps it. When a structured weekly schedule already exists, an
    ``llm_page`` mention that appears in no week is treated as syllabus boilerplate
    and skipped instead of polluting Week 1.
    """
    weeks = [(int(r.get("week") or 1), f" {comparison_key(' '.join(map(str, r.get('topics', []))))} ")
             for r in parsed.get("weeks", [])]
    first = min((week for week, _ in weeks), default=1)

    def matched_week_of(title: str) -> int | None:
        words = _words(title)
        return min((week for week, text_key in weeks if _contains_key(text_key, words)),
                   default=None)

    def week_of(title: str) -> int:
        found = matched_week_of(title)
        return found if found is not None else first

    has_schedule = False
    for row in parsed.get("weeks", []):
        week, page = int(row.get("week") or 1), int(row.get("source_page") or 1)
        for topic in row.get("topics", []):
            for part in topic_parts(str(topic)):
                # Only a real topic makes page mentions redundant; a schedule of
                # "Orientation" alone keeps the page reader's concepts.
                if not _is_admin_or_assessment(comparison_key(_clean_title(part))):
                    has_schedule = True
                yield part, week, page, [], "schedule", ""
    for outcome in parsed.get("outcomes", []):
        code = str(outcome.get("code") or "").upper()
        page = int(outcome.get("source_page") or 1)
        for item in enumerated(str(outcome.get("text") or "")):
            yield item, week_of(item), page, [code] if code else [], "clo", ""
    if llm is not None and not isinstance(llm, FakeLLM):
        for concept in extract_concepts(llm, pages):
            title = concept["title"]
            summary = str(concept.get("summary") or "").strip()
            matched_week = matched_week_of(title) if has_schedule else None
            week = matched_week if matched_week is not None else first
            source_kind = "llm_page_matched" if (not has_schedule or matched_week is not None) else "llm_page_unmatched"
            yield title, week, concept["source_pages"][0], [], source_kind, summary


def _find_matching_concept(
    by_key: dict[str, dict[str, Any]],
    key: str,
    title_words: list[str],
    *,
    week: int,
    mention: bool,
) -> dict[str, Any] | None:
    exact = by_key.get(key)
    if exact is not None:
        return exact
    core = _core_words(key)
    if mention:
        # "BFS" in a CLO or page mention joins "Breadth-First Search (BFS)" and vice versa.
        for existing_key, existing in by_key.items():
            if _contains_key(f" {existing_key} ", title_words):
                return existing
            existing_words = existing_key.split()
            if existing_words and _contains_key(f" {key} ", existing_words):
                return existing
            existing_core = _core_words(existing_key)
            if core and existing_core and _dice_words(core, existing_core) >= 0.70:
                return existing
        return None
    # Schedule concepts: merge near-duplicate variants in the same week (e.g.
    # "Multithreaded Models" vs "Multithreaded Programming Models", or repeated
    # phrasing with an "Introduction to ..." prefix).
    if len(core) >= 2:
        for existing_key, existing in by_key.items():
            existing_core = _core_words(existing_key)
            if not existing_core:
                continue
            if core == existing_core and (existing["week"] == week or len(core) >= 3):
                return existing
    return None


def extract_course_concepts(
    parsed: dict[str, Any],
    pages: list[str],
    *,
    llm: LLMClient | None = None,
    encoder: Any | None = None,
) -> list[dict[str, Any]]:
    """Every grounded concept of the course, duplicates merged, slugs unique.

    ``parsed`` is a parsed syllabus (``weeks``, ``outcomes``); ``pages[0]`` is page 1.
    Each concept has ``source_page`` (its first citation), ``source_pages``, ``quote``
    (the cited line), ``week``, ``clo_codes`` and ``aliases``.
    """
    by_key: dict[str, dict[str, Any]] = {}
    page_spans: dict[int, list[tuple[str, str]]] = {}
    for raw, week, page, codes, source_kind, summary in _candidates(parsed, pages, llm):
        title = _clean_title(raw)
        key = comparison_key(title)
        if _is_admin_or_assessment(key):
            continue
        if not 1 <= page <= len(pages):
            continue
        spans = page_spans.get(page)
        if spans is None:
            spans = page_spans[page] = _prepare_page_spans(pages[page - 1])
        title_words = key.split()
        quote = _grounded_from_spans(title_words, spans)
        if quote is None:
            continue  # verify or drop
        concept = {
            "title": title,
            "week": week,
            "source_page": page,
            "source_pages": [page],
            "quote": quote,
            "clo_codes": codes,
            "aliases": [],
            **({"summary": summary} if summary else {}),
        }
        mention = source_kind != "schedule"
        same = _find_matching_concept(by_key, key, title_words, week=week, mention=mention)
        if same:
            _absorb(same, concept)
        elif source_kind == "llm_page_unmatched":
            # In a structured weekly syllabus, unattached page-window mentions are almost
            # always boilerplate (course headers, policies, textbooks) rather than new topics.
            continue
        else:
            by_key[key] = concept

    concepts = merge_similar_concepts(list(by_key.values()), encoder=encoder)
    used: set[str] = set()
    return [{**c, "slug": _unique_slug(slugify(c["title"]), used)} for c in concepts]


__all__ = [
    "MERGE_SIMILARITY",
    "enumerated",
    "extract_course_concepts",
    "merge_similar_concepts",
    "split_outside_parens",
    "topic_parts",
]
