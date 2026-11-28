"""Recall of numbered exercises in real files of a learner's material (#226).

Usage::

    python eval/run_exercise_recall.py          # one table per file; exit 1 below the bar
    python eval/run_exercise_recall.py --json   # machine-readable report

Each fixture in ``eval/fixtures/exercises`` (see its README) is read the way an upload
is: ``app.ingest`` (pypdf, python-docx, Tesseract OCR for photos), then
``app.catalog.exercises.extract_document``. A gold exercise is found when the file yields
one with the same number. The bar, from #226's done-when:

- recall >= 90 % of the gold exercises, in every file;
- 0 on the wrong page: each starts on the page the gold says (its citation link);
- 0 altered: a found exercise's prompt, options and answer equal the gold after
  whitespace normalization.

A file with a text layer is quoted exactly, so an altered word there is a bug and fails
the run. A photo's words come from OCR, which can misread a Vietnamese mark: those are
reported as OCR misreads, the reason the learner reviews quotes before practising them,
but do not fail the run. Recall and pages are held to the bar for every file.

The photo needs the tesseract binary with Vietnamese data (``vie``); without it the
photo yields nothing and the run fails, which is the point.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.catalog.exercises import LABEL, collapse, extract_document
from app.ingest import detect_media_type, extract_pages

FIXTURES = ROOT / "eval" / "fixtures" / "exercises"
MIN_RECALL = 0.9


def _number(location: str) -> str:
    return LABEL.search(location).group().lower()


def _words(exercise: dict) -> list[str]:
    parts = (exercise["prompt"], *exercise["choices"], exercise["answer"])
    return [collapse(part or "") for part in parts]


def score(path: Path, gold: list[dict], *, ocr: bool) -> dict:
    data = path.read_bytes()
    pages = extract_pages(data, detect_media_type(path.name, data))
    found = {_number(item["location"]): item for item in extract_document(pages)}
    rows = []
    for expected in gold:
        item = found.get(_number(expected["location"]))
        rows.append(
            {
                "location": expected["location"],
                "found": item is not None,
                "altered": item is not None and _words(item) != _words(expected),
                "wrong_page": item is not None and item["page"] != expected["page"],
                "expected": _words(expected),
                "got": _words(item) if item else None,
            }
        )
    found_count = sum(row["found"] for row in rows)
    return {
        "file": path.name,
        "ocr": ocr,
        "pages": len(pages),
        "gold": len(rows),
        "found": found_count,
        "recall": found_count / len(rows),
        "altered": sum(row["altered"] for row in rows),
        "wrong_page": sum(row["wrong_page"] for row in rows),
        "rows": rows,
    }


def passes(report: dict) -> bool:
    exact = report["ocr"] or not report["altered"]
    return report["recall"] >= MIN_RECALL and not report["wrong_page"] and exact


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args()
    manifest = json.loads((FIXTURES / "gold.json").read_text(encoding="utf-8"))
    reports = [
        score(FIXTURES / entry["file"], entry["exercises"], ocr=entry["ocr"]) for entry in manifest
    ]
    ok = all(passes(report) for report in reports)
    if args.json:
        print(json.dumps({"pass": ok, "files": reports}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    for report in reports:
        print(
            f"[{'PASS' if passes(report) else 'FAIL'}] {report['file']}: "
            f"{report['found']}/{report['gold']} found ({report['recall']:.0%}), "
            f"{report['altered']} altered{' (OCR misreads)' if report['ocr'] else ''}, "
            f"{report['wrong_page']} on the wrong page, {report['pages']} pages"
        )
        for row in report["rows"]:
            if not row["found"]:
                print(f"    missing {row['location']}")
            elif row["altered"] or row["wrong_page"]:
                print(f"    {row['location']}: expected {row['expected']}")
                print(f"    {'':{len(row['location'])}}  got      {row['got']}")
    found = sum(report["found"] for report in reports)
    total = sum(report["gold"] for report in reports)
    print(f"Overall: {found}/{total} found; {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
