"""Measure the syllabus parser and 3-type classifier on the labelled syllabi (#59, #328).

Usage::

    python eval/run_syllabus.py                     # every *.gold.json in eval/syllabus/
    python eval/run_syllabus.py --offline           # deterministic preview_syllabus baseline
    python eval/run_syllabus.py --limit 3           # the free Gemini tier allows ~20 calls/day
    python eval/run_syllabus.py --refuse slides.pdf # also check a file is not_a_syllabus

Each gold file (built in issue #66 / #316) sits next to its document under the same stem; the
PDF or DOCX is read when there is one, else the .txt, so every ingest format is used.
Four single-course fields are scored, micro-averaged over all of them and by ``input_type``:
``weeks``, ``topics``, ``milestones``, ``weights``. ``program_curriculum`` records are
classified but not F1-scored, because those fields describe one course. When ``input_type``
labels are present (#316), overall and per-type classification accuracy are reported
against the >= 90% #328 target.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv

from app.concepts import comparison_key
from app.ingest import detect_media_type, extract_pages
from app.llm import ModelNotFoundError, RetryableError, get_client, is_live_client
from app.syllabus import INPUT_TYPES, NotASyllabus, extract_syllabus, preview_syllabus
from app.syllabus.preview_validate import _validate

DATASET = ROOT / "eval" / "syllabus"
FIELDS = ("weeks", "topics", "milestones", "weights")
TARGET = 0.9
SIMILAR = 0.7


def similar(a: str, b: str) -> bool:
    words_a, words_b = set(comparison_key(a).split()), set(comparison_key(b).split())
    if not words_a or not words_b:
        return False
    return 2 * len(words_a & words_b) / (len(words_a) + len(words_b)) >= SIMILAR


def _matched(predicted: list, gold: list, same) -> int:
    """Greedy one-to-one matches between the two lists."""
    left, hits = list(gold), 0
    for item in predicted:
        found = next((g for g in left if same(item, g)), None)
        if found is not None:
            left.remove(found)
            hits += 1
    return hits


def _offline_topics_view(parsed: dict) -> list[dict]:
    """Normalize ``preview_syllabus`` parsed payload into ``score()`` shape."""
    return [
        {"week": w["week"], "topics": list(w["topics"])}
        for w in parsed.get("weeks", [])
    ]


def _offline_assessments_view(parsed: dict) -> list[dict]:
    out = []
    for a in parsed.get("assessments", []):
        due = a.get("due_week")
        if due is None and isinstance(a.get("due"), str):
            text = a["due"].strip().casefold()
            if text.startswith("week "):
                tail = text.removeprefix("week ").strip()
                if tail.isdigit():
                    due = int(tail)
        out.append({"title": a["title"], "weight": a.get("weight"), "due_week": due})
    return out


def score(parsed: dict, gold: dict) -> Counter:
    """True positives, predicted and gold counts per field, e.g. ``topics_tp``."""
    if gold.get("input_type") == "program_curriculum":
        return Counter()
    weeks = _offline_topics_view(parsed)
    tests = _offline_assessments_view(parsed)
    # The labeller numbered an undated schedule in order; its week numbers are not facts,
    # so neither the weeks nor the week a topic falls in are scored.
    dated = not gold.get("weeks_inferred")
    pairs = {
        "weeks": ([w["week"] for w in weeks] if dated else [],
                  [w["week"] for w in gold["weeks"]] if dated else [],
                  lambda p, g: p == g),
        "topics": ([(w["week"], ", ".join(w["topics"])) for w in weeks],
                   [(w["week"], w["topic"]) for w in gold["weeks"]],
                   lambda p, g: (not dated or p[0] == g[0]) and similar(p[1], g[1])),
        "milestones": ([(a["title"], a["due_week"]) for a in tests],
                       [(a["name"], a["due_week"]) for a in gold["assessments"]],
                       lambda p, g: p[1] == g[1] and similar(p[0], g[0])),
        "weights": ([(a["title"], a["weight"]) for a in tests if a.get("weight") is not None],
                    [(a["name"], a["weight"]) for a in gold["assessments"] if a.get("weight") is not None],
                    lambda p, g: abs(p[1] - g[1]) <= 0.5 and similar(p[0], g[0])),
    }
    counts: Counter = Counter()
    for name, (predicted, expected, same) in pairs.items():
        counts[f"{name}_tp"] += _matched(predicted, expected, same)
        counts[f"{name}_pred"] += len(predicted)
        counts[f"{name}_gold"] += len(expected)
    return counts


def f1(counts: Counter, name: str) -> float:
    total = counts[f"{name}_pred"] + counts[f"{name}_gold"]
    return 2 * counts[f"{name}_tp"] / total if total else 1.0


def unsourced(parsed: dict, program_courses: list[dict] | None = None) -> int:
    """Values without a page; cite-or-refuse means this is always 0."""
    items = [item for part in ("outcomes", "weeks", "assessments", "textbooks")
             for item in parsed[part]]
    items.extend(program_courses or ())
    course = parsed.get("course") or {}
    if course and all(isinstance(v, dict) for v in course.values()):
        course_unsourced = sum(not row.get("source_page") for row in course.values())
    else:
        course_set = any(course[k] for k in course if k != "source_page")
        course_unsourced = int(course_set and not course.get("source_page"))
    return sum(not item.get("source_page") for item in items) + course_unsourced


def document_for(gold_file: Path) -> Path:
    stem = gold_file.name.removesuffix(".gold.json")
    for suffix in (".pdf", ".docx", ".txt"):
        if (path := gold_file.with_name(stem + suffix)).is_file():
            return path
    raise FileNotFoundError(f"no document next to {gold_file.name}")


def read_pages(path: Path) -> list[str]:
    data = path.read_bytes()
    return extract_pages(data, detect_media_type(path.name, data))


def _read_document_pages(gold_file: Path) -> tuple[Path, list[str]]:
    path = document_for(gold_file)
    pages = read_pages(path)
    if path.suffix == ".pdf" and not any(page.strip() for page in pages):
        stem = gold_file.name.removesuffix(".gold.json")
        if (txt_path := gold_file.with_name(f"{stem}.txt")).is_file():
            return txt_path, read_pages(txt_path)
    return path, pages


def _has_extracted_content(draft) -> bool:
    return any(
        draft.parsed.get(section) for section in ("weeks", "assessments", "outcomes")
    ) or bool(getattr(draft, "program_courses", None))


def _extract_with_retry(
    llm, pages: list[str], *, max_retries: int = 0, sleep_fn=time.sleep
):
    """Call extract_syllabus with paced backoff on transient 429/5xx RetryableError."""
    for attempt in range(max_retries + 1):
        try:
            return extract_syllabus(llm, pages)
        except ModelNotFoundError:
            raise
        except RetryableError as exc:
            if attempt >= max_retries or (exc.retry_after or 0.0) > 60.0:
                raise
            wait = min(max(exc.retry_after or 0.0, 15.0 * (attempt + 1)), 60.0)
            sleep_fn(wait)
    raise AssertionError("unreachable")


def classification_summary(records: list[tuple[str, str]]) -> dict:
    """Compute overall and per-type accuracy from ``(expected_input_type, predicted_input_type)``."""
    per_type: dict[str, dict[str, int]] = {
        kind: {"correct": 0, "total": 0} for kind in INPUT_TYPES
    }
    correct = 0
    for expected, predicted in records:
        bucket = per_type.setdefault(expected, {"correct": 0, "total": 0})
        bucket["total"] += 1
        if expected == predicted:
            bucket["correct"] += 1
            correct += 1
    total = len(records)
    return {
        "correct": correct,
        "total": total,
        "accuracy": (correct / total) if total else None,
        "per_type": {
            kind: {
                **stats,
                "accuracy": (stats["correct"] / stats["total"]) if stats["total"] else None,
            }
            for kind, stats in per_type.items()
            if stats["total"] > 0
        },
    }


def _words(text: str) -> set[str]:
    return set(comparison_key(text).split())


def _cite(row: dict, text: str, page_words: list[set[str]]) -> int:
    """The gold page, else the page sharing the most words with ``text`` (a careful reader's cite)."""
    if row.get("source_page"):
        return row["source_page"]
    wanted = _words(text)
    return max(range(len(page_words)), key=lambda i: (len(wanted & page_words[i]), -i)) + 1


def gold_answer(gold: dict, pages: list[str]) -> dict:
    """The gold record written as a perfect model answer, in the extractor's JSON shape."""
    page_words = [_words(p) for p in pages]
    assessments = []
    for a in gold["assessments"]:
        row = {"title": a["title"], "kind": a["kind"], "source_page": _cite(a, a["title"], page_words)}
        if a.get("weight") is not None:
            row["weight"] = float(a["weight"])
        if a.get("due_week"):
            row["due"] = f"Week {a['due_week']}"
        elif a.get("due_date"):
            row["due"] = a["due_date"]
        assessments.append(row)
    return {
        "outcomes": [
            {"code": o.get("code") or None, "text": o["text"], "bloom_level": o["bloom_level"],
             "source_page": _cite(o, o["text"], page_words)}
            for o in gold.get("outcomes", [])
        ],
        "weeks": [
            {"week": w["week"], "topics": [t["title"] for t in w["topics"]],
             "estimated": bool(w.get("estimated")),
             "source_page": _cite(w, " ".join(t["title"] for t in w["topics"]), page_words)}
            for w in gold["weeks"]
        ],
        "assessments": assessments,
    }


GROUNDED = ("outcomes", "topics", "assessments")


def ground_counts(gold: dict, parsed: dict, warnings: list) -> Counter:
    """How much of the gold answer validation keeps as verified, per section."""
    flagged = {w.path for w in warnings if w.code == "unverified_field"}
    counts: Counter = Counter()
    counts["outcomes_gold"] = len(gold.get("outcomes", []))
    counts["outcomes_kept"] = sum(
        f"outcomes.{i}" not in flagged for i in range(len(parsed["outcomes"]))
    )
    weeks = {w["week"]: (i, w) for i, w in enumerate(parsed["weeks"])}
    for w in gold["weeks"]:
        index, kept = weeks.get(w["week"], (None, {"topics": []}))
        verified = [
            t for j, t in enumerate(kept["topics"])
            if f"weeks.{index}.topics.{j}" not in flagged
        ]
        for t in w["topics"]:
            counts["topics_gold"] += 1
            title_key = comparison_key(t["title"])
            counts["topics_kept"] += any(
                bool(k := comparison_key(piece)) and k in title_key for piece in verified
            )
    counts["assessments_gold"] = len(gold["assessments"])
    by_title = {
        a["title"]: a for i, a in enumerate(parsed["assessments"])
        if f"assessments.{i}" not in flagged
    }
    for a in gold["assessments"]:
        kept = by_title.get(a["title"])
        counts["assessments_kept"] += kept is not None and (
            a.get("weight") is None or "weight" in kept
        )
    return counts


def _ratio(counts: Counter, name: str) -> float:
    return counts[f"{name}_kept"] / counts[f"{name}_gold"] if counts[f"{name}_gold"] else 1.0


def ground_gold(golds: list[tuple[Path, dict]]) -> int:
    """Pass each gold answer through preview validation: no LLM, so it runs in CI (#556).

    Gemini reads real PDFs well; what lost CLOs and weights was validation rejecting correct
    answers whose wording the PDF text layer breaks across lines and cells.
    """
    raw: Counter = Counter()
    print("| syllabus | file | " + " | ".join(GROUNDED) + " | blocking |")
    print("| --- | --- |" + " ---: |" * (len(GROUNDED) + 1))
    for gold_file, gold in golds:
        path, pages = _read_document_pages(gold_file)
        parsed, warnings = _validate(gold_answer(gold, pages), pages)
        counts = ground_counts(gold, parsed, warnings)
        if path.suffix != ".txt":
            raw += counts
        blocking = sum(w.blocking for w in warnings)
        cells = " | ".join(
            f"{counts[f'{n}_kept']}/{counts[f'{n}_gold']}" for n in GROUNDED
        )
        print(f"| {gold['id']} | {path.suffix} | {cells} | {blocking} |")
    ratios = {name: _ratio(raw, name) for name in GROUNDED}
    print("\nRaw PDF/DOCX kept: " + ", ".join(f"{n} {v:.1%}" for n, v in ratios.items()))
    ok = min(ratios.values()) >= TARGET
    print(f"Target >= {TARGET:.0%} kept in every section: {'met' if ok else 'not met'}")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=DATASET)
    parser.add_argument("--limit", type=int, default=None, help="evaluate the first N syllabi")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="run deterministic preview_syllabus(..., None) instead of live LLM extraction",
    )
    parser.add_argument(
        "--ground-gold",
        action="store_true",
        help="validate each gold answer against its document's pages (no LLM) and report "
        "how much of it is kept",
    )
    parser.add_argument("--refuse", type=Path, action="append", default=[],
                        help="a file that must be refused as not_a_syllabus (repeatable)")
    parser.add_argument("--delay", type=float, default=None,
                        help="seconds to pause between live documents (default: 2.0 when live, else 0)")
    parser.add_argument("--max-retries", type=int, default=None,
                        help="extra per-document retries on transient RetryableError (default: 2 when live, else 0)")
    args = parser.parse_args()

    # Read the whole corpus first: an unmigrated record must stop the run before any provider call.
    golds = [(f, json.loads(f.read_text(encoding="utf-8")))
             for f in sorted(args.dir.glob("*.gold.json"))[: args.limit]]
    unmigrated = [f.name for f, gold in golds if "input_type" not in gold]
    if unmigrated:
        print("Gold records without input_type (migrate them per SCHEMA.md): " + ", ".join(unmigrated))
        return 1
    if args.ground_gold:
        return ground_gold(golds)

    llm = None
    if not args.offline:
        load_dotenv(ROOT / ".env")  # LLM_PROVIDER / LLM_API_KEY; real env vars win
        llm = get_client()
    live = (not args.offline) and is_live_client(llm)
    delay = args.delay if args.delay is not None else (2.0 if live else 0.0)
    max_retries = args.max_retries if args.max_retries is not None else (2 if live else 0)
    total: Counter = Counter()
    by_type: dict[str, Counter] = {}
    not_evaluated: Counter = Counter()
    no_page = 0
    extracted_docs = 0
    cls_pairs: list[tuple[str, str]] = []
    type_counts: dict[str, int] = defaultdict(int)

    print("| syllabus | file | input_type | " + " | ".join(FIELDS) + " | no page | warnings |")
    print("| --- | --- | --- |" + " ---: |" * (len(FIELDS) + 2))
    for index, (gold_file, gold) in enumerate(golds):
        if index > 0 and delay > 0:
            time.sleep(delay)
        input_type = gold["input_type"]
        # A curriculum is classified, but the four F1 fields describe a single course.
        scored_type = input_type != "program_curriculum"
        if scored_type:
            group = by_type.setdefault(input_type, Counter())
        else:
            not_evaluated[input_type] += 1
        path = document_for(gold_file)
        try:
            path, pages = _read_document_pages(gold_file)
            draft = (
                preview_syllabus(pages, None)
                if args.offline
                else _extract_with_retry(llm, pages, max_retries=max_retries)
            )
        except (ValueError, RetryableError) as exc:  # NotASyllabus included: all a miss
            print(f"| {gold['id']} | {path.suffix} | error | error: {exc} |")
            if scored_type:
                missed = score({"weeks": [], "assessments": []}, gold)
                total += missed
                group.update(missed)
            if input_type in INPUT_TYPES:
                cls_pairs.append((input_type, "error"))
            continue
        predicted_type = draft.input_type
        type_counts[predicted_type] += 1
        if _has_extracted_content(draft):
            extracted_docs += 1
        if input_type in INPUT_TYPES:
            cls_pairs.append((input_type, predicted_type))
        missing = unsourced(draft.parsed, getattr(draft, "program_courses", []))
        no_page += missing
        codes = ", ".join(dict.fromkeys(w.code for w in draft.warnings)) or "-"
        if not scored_type:
            print(f"| {gold['id']} | {path.suffix} | {predicted_type} | not scored (multi-course curriculum) "
                  f"| {missing} | {codes} |")
            continue
        counts = score(draft.parsed, gold)
        total += counts
        group.update(counts)
        cells = " | ".join(f"{f1(counts, name):.2f}" for name in FIELDS)
        print(f"| {gold['id']} | {path.suffix} | {predicted_type} | {cells} | {missing} | {codes} |")

    scores = {name: f1(total, name) for name in FIELDS}
    print("\n" + ", ".join(f"F1 {name} = {value:.3f}" for name, value in scores.items()))
    for input_type, counts in sorted(by_type.items()):
        print(f"{input_type}: " + ", ".join(
            f"F1 {name} = {f1(counts, name):.3f}" for name in FIELDS))
    for input_type, count in sorted(not_evaluated.items()):
        print(f"{input_type}: F1 not scored ({count} multi-course record(s))")
    print(f"Values without a source page: {no_page}")
    print("Predicted input_type counts:", dict(type_counts))
    summary = classification_summary(cls_pairs)
    cls_ok = True
    if summary["total"] > 0:
        acc = summary["accuracy"]
        cls_ok = acc >= TARGET
        parts = [
            f"{k}={v['correct']}/{v['total']} ({v['accuracy']:.1%})"
            for k, v in summary["per_type"].items()
        ]
        print(
            f"Classification accuracy: {summary['correct']}/{summary['total']} ({acc:.1%}) "
            f"[{', '.join(parts)}]"
        )

    refused = []
    for path in args.refuse:
        if delay > 0:
            time.sleep(delay)
        try:
            pages = read_pages(path)
            if args.offline:
                preview_syllabus(pages, None)
            else:
                _extract_with_retry(llm, pages, max_retries=max_retries)
            refused.append(False)
            print(f"{path.name}: parsed as a syllabus (expected not_a_syllabus)")
        except NotASyllabus:
            refused.append(True)
            print(f"{path.name}: not_a_syllabus")
        except (ValueError, RetryableError) as exc:  # not checked, so not counted as refused
            refused.append(False)
            print(f"{path.name}: error: {exc}")
    if args.offline:
        # A run where no document extracted any content has proven nothing.
        ok = extracted_docs > 0 and cls_ok and no_page == 0 and all(refused)
    else:
        if not by_type:  # empty counters score a perfect F1; nothing scored is not a pass
            print("No single-course syllabus was evaluated.")
        scored = sum(total[f"{name}_gold"] + total[f"{name}_pred"] for name in FIELDS)
        ok = scored > 0 and min(scores.values()) >= TARGET and cls_ok and no_page == 0 and all(refused)
        print(f"Target F1 >= {TARGET} on every field: {'met' if ok else 'not met'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
