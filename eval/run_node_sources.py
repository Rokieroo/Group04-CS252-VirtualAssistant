"""Measure node sources against issue #102: CSC10014 coverage, Precision@5, summary p95.

Usage::

    python eval/run_node_sources.py              # all three, offline, in-memory SQLite
    python eval/run_node_sources.py --json
    python eval/run_node_sources.py --database-url postgresql+psycopg://u:p@host/db
        # p95 on an EMPTY database the run fills with its own roadmap and catalog
    python eval/run_node_sources.py --base-url https://api.example.org --token T --roadmap ID
        # p95 of an existing roadmap on staging; read only
    python eval/run_node_sources.py --record     # re-fetch the labelled pages (network)

Coverage (epic #92). The topic nodes ``roadmap:generate`` builds from the CSC10014
syllabus (one per week of its schedule, ``SyllabusDemand.nodes``) are matched against
the bundled catalog sample the way generation does it (``refresh_node_sources``). At
least 90% must be covered (the learner's own material, or >= 3 verified sources) and
every other node must say ``insufficient``; a node that says ``ready`` without being
covered fails. Milestones are tests: their checkpoint questions are measured by #115.
The week 1-3 slides only add own material to nodes, so catalog coverage is the floor.

Precision@5. The #106 labelled nodes of the 5 benchmark syllabi (``eval/resources.jsonl``)
are matched against the sample plus the labelled pages. A labelled page joins the catalog
with the title recorded from the live page (``--record``); one that did not load or has
no title would fail the fetch or metadata check, so it stays out. Labels are read only
when scoring. ``strict`` counts a shown source that no label of the node covers as not
good; ``judged`` leaves it out (condensed lists). The two bracket the true value.

What it cannot say: the licence check is assumed passed (the labelled set records no
licence), and the catalog is the bundled sample plus the labelled pages, not production.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["LLM_PROVIDER"] = "fake"  # lexical tags and vectors only: offline, reproducible

from run_recommendations import BENCHMARK_SYLLABI
from sqlalchemy import select

from app.catalog import verification
from app.catalog.demand import SyllabusDemand
from app.catalog.institutions import domain_of
from app.catalog.taxonomy import tag_records
from app.search import canonical_url
from assistant.backend.catalog_repository import ENOUGH_CATALOG, refresh_node_sources
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.database import Database
from assistant.backend.models import (
    Course,
    LearningOutcome,
    Resource,
    ResourceVerification,
    Roadmap,
    RoadmapNode,
    Syllabus,
    User,
)

CSC10014 = "01_csc10014_problem_framing"
SYLLABUS_DIR = ROOT / "eval" / "syllabus"
LABELS = ROOT / "eval" / "resources.jsonl"
NODE_SOURCE_LABELS = ROOT / "eval" / "node_sources_labels.jsonl"
PAGES = ROOT / "eval" / "fixtures" / "node_sources" / "labelled_pages.json"
COVERAGE_TARGET = 0.9
PRECISION_TARGET = 0.8
P95_BUDGET_MS = 300.0


@dataclass(frozen=True)
class Coverage:
    nodes: int
    covered: int  # own material or >= ENOUGH_CATALOG verified sources
    insufficient: int
    misleading: int  # "ready" without being covered
    unverified_shown: int
    covered_rate: float

    @property
    def passed(self) -> bool:
        """The done-when: enough covered, and every other node says it is short."""
        return (self.covered_rate >= COVERAGE_TARGET and not self.misleading
                and not self.unverified_shown)


@dataclass(frozen=True)
class Precision:
    nodes: int
    shown_nodes: int  # nodes that showed at least one source; the rest abstained
    strict: float
    judged: float
    unjudged_shown: int


@dataclass(frozen=True)
class Latency:
    where: str
    runs: int
    p50_ms: float
    p95_ms: float


def percentile(values: list[float], share: float) -> float:
    """Nearest-rank percentile: the smallest value at least ``share`` of the runs reach."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def add_verified(db, now: datetime, url: str, title: str) -> Resource:
    """A catalog row whose four checks passed now, as ``verify_catalog`` leaves one."""
    url = canonical_url(url)
    row = Resource(
        url=url, canonical_url=url, title=title, provider="eval", kind="article",
        format="article", lang="en", license="unrecorded", is_free=True,
        verification_status="verified", content_hash=hashlib.sha256(url.encode()).hexdigest(),
        domain=domain_of(url), http_status=200,
    )
    db.add(row)
    db.flush()
    db.add_all(
        ResourceVerification(resource_id=row.id, check_name=check, result=verification.PASS,
                             checked_at=now, checked_by="eval:node-sources")
        for check in verification.CHECKS
    )
    return row


def _sample_catalog(now: datetime) -> Database:
    database = Database("sqlite://")
    database.create_schema()
    with database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), now, restamp_by="eval:node-sources")
        db.commit()
    return database


def _owner(db) -> User:
    owner = User(email="eval-node-sources@example.com", password_hash="x", name="Eval")
    db.add(owner)
    db.flush()
    return owner


def _course(db, owner: User, stem: str, nodes: list[tuple[str, int]],
            *, language: str = "en", level: str = "university"):
    """Course, syllabus with its outcomes, and a roadmap of ``(title, week)`` topics."""
    gold = json.loads((SYLLABUS_DIR / f"{stem}.gold.json").read_text(encoding="utf-8"))
    course = Course(title=gold["course_name"], owner_id=owner.id, language=language,
                    level=level)
    db.add(course)
    db.flush()
    syllabus = Syllabus(course_id=course.id,
                        raw_text=(SYLLABUS_DIR / f"{stem}.txt").read_text(encoding="utf-8"))
    db.add(syllabus)
    db.flush()
    db.add_all(LearningOutcome(syllabus_id=syllabus.id, code=o["code"],
                               description=o["description"])
               for o in gold["learning_outcomes"])
    roadmap = Roadmap(course_id=course.id, user_id=owner.id, title=gold["course_code"])
    db.add(roadmap)
    db.flush()
    rows = [RoadmapNode(roadmap_id=roadmap.id, type="topic", title=title, week=week)
            for title, week in nodes]
    db.add_all(rows)
    db.flush()
    return course, roadmap, rows


def evaluate_coverage(now: datetime | None = None) -> Coverage:
    now = now or datetime.now(UTC)
    gold = json.loads((SYLLABUS_DIR / f"{CSC10014}.gold.json").read_text(encoding="utf-8"))
    topics = [(s.title, s.week) for s in SyllabusDemand.from_gold(gold).nodes()
              if s.kind == "topic"]
    database = _sample_catalog(now)
    try:
        with database.sessions() as db:
            course, roadmap, nodes = _course(db, _owner(db), CSC10014, topics)
            selected = list(refresh_node_sources(db, nodes, roadmap, course, now).values())
    finally:
        database.engine.dispose()
    covered = sum(1 for s in selected
                  if s["user_material_count"] or s["source_count"] >= ENOUGH_CATALOG)
    insufficient = sum(1 for s in selected if s["status"] == "insufficient")
    return Coverage(
        nodes=len(selected),
        covered=covered,
        insufficient=insufficient,
        misleading=len(selected) - insufficient - covered,
        unverified_shown=sum(1 for s in selected for r in s["sources"]
                             if r["verification_status"] not in {"verified", "private"}),
        covered_rate=round(covered / len(selected), 3),
    )


def labelled_nodes() -> list[dict]:
    codes = {code for _, code in BENCHMARK_SYLLABI}
    lines = LABELS.read_text(encoding="utf-8").splitlines()
    return [case for case in map(json.loads, filter(None, lines))
            if case["node"]["course_code"] in codes]


def _add_labelled_pages(db, now: datetime, cases: list[dict]) -> None:
    """Pages that loaded with a title join the catalog; the label is never read here."""
    pages = json.loads(PAGES.read_text(encoding="utf-8"))["pages"]
    known = set(db.scalars(select(Resource.canonical_url)))
    added = []
    for url in sorted({row["url"] for case in cases for row in case["resources"]}):
        page = pages.get(url, {})
        if page.get("status") == 200 and page.get("title") and canonical_url(url) not in known:
            added.append(add_verified(db, now, url, page["title"]))
    tag_records(db, "resource", [{"id": r.id, "title": r.title} for r in added])


def select_sources(cases: list[dict], now: datetime | None = None) -> dict[str, list[str]]:
    """The URLs each labelled node shows, chosen from the URLs alone: labels unread."""
    now = now or datetime.now(UTC)
    database = _sample_catalog(now)
    shown = {}
    try:
        with database.sessions() as db:
            _add_labelled_pages(db, now, cases)
            owner = _owner(db)
            for filename, code in BENCHMARK_SYLLABI:
                mine = [case for case in cases if case["node"]["course_code"] == code]
                course, roadmap, nodes = _course(
                    db, owner, filename.removesuffix(".gold.json"),
                    [(c["node"]["title"], c["node"]["week"]) for c in mine])
                selected = refresh_node_sources(db, nodes, roadmap, course, now)
                for case, node in zip(mine, nodes, strict=True):
                    shown[case["id"]] = [s["url"] for s in selected[node.id]["sources"][:5]]
    finally:
        database.engine.dispose()
    return shown


def evaluate_precision(now: datetime | None = None) -> Precision:
    cases = labelled_nodes()
    shown = select_sources(cases, now)
    strict, judged, unjudged = [], [], 0
    for case in cases:
        labels = {canonical_url(r["url"]): r["label"] for r in case["resources"]}
        marks = [labels.get(url) for url in shown[case["id"]]]
        if not marks:
            continue  # abstained: counted in ``shown_nodes``, not in the precision
        strict.append(marks.count("good") / len(marks))
        seen = [m for m in marks if m is not None]
        unjudged += len(marks) - len(seen)
        if seen:
            judged.append(seen.count("good") / len(seen))
    return Precision(
        nodes=len(cases),
        shown_nodes=len(strict),
        strict=round(sum(strict) / len(strict), 3) if strict else 0.0,
        judged=round(sum(judged) / len(judged), 3) if judged else 0.0,
        unjudged_shown=unjudged,
    )


def build_summary_load(client, headers: dict, sessions, now: datetime, *,
                       nodes: int = 40, catalog: int = 300) -> str:
    """A ``nodes``-topic roadmap whose subject has ``catalog`` verified sources; its id."""
    course = client.post("/api/v1/courses", headers=headers,
                         json={"title": "CSC10014", "language": "en"}).json()["id"]
    with sessions() as db:
        rows = [add_verified(db, now, f"https://ladder{i}.example.edu/notes",
                             f"Solution ladder notes, part {i}") for i in range(catalog)]
        tag_records(db, "resource", [{"id": r.id, "title": r.title} for r in rows])
        db.commit()
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate", headers=headers,
        json={"nodes": [{"title": f"Solution ladder step {i}", "week": 1 + i // 4}
                        for i in range(nodes)]},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def measure_latency(get: Callable[[], int], where: str, *, runs: int = 20,
                    warmup: int = 3, clock: Callable[[], float] = time.perf_counter) -> Latency:
    """Time ``get``: one ``sources:summary`` request that returns its status code.

    ``clock=time.process_time`` measures the in-process API's CPU instead, which other
    load on the machine does not inflate (#232).
    """
    for _ in range(warmup):
        assert get() == 200
    timings = []
    for _ in range(runs):
        started = clock()
        assert get() == 200
        timings.append((clock() - started) * 1000)
    return Latency(where, runs, round(percentile(timings, 0.5), 1),
                   round(percentile(timings, 0.95), 1))


def latency_in_process(database_url: str) -> Latency:
    from fastapi.testclient import TestClient

    from assistant.backend.config import Settings
    from assistant.backend.main import create_app

    app = create_app(Settings(database_url=database_url))
    with TestClient(app) as client:  # startup applies the migrations
        with app.state.database.sessions() as db:
            if db.scalar(select(Resource.id).limit(1)) is not None:
                raise SystemExit(f"{database_url}: not empty; the run adds its own catalog")
        account = client.post("/api/v1/auth/register", json={
            "name": "Eval", "email": f"eval-{time.time_ns()}@example.com",
            "password": "correct-horse-123", "birth_year": 2004}).json()
        headers = {"Authorization": "Bearer " + account["access_token"]}
        roadmap = build_summary_load(client, headers, app.state.database.sessions,
                                     app.state.now())
        path = f"/api/v1/roadmaps/{roadmap}/sources:summary"
        dialect = app.state.database.engine.dialect.name
        return measure_latency(lambda: client.get(path, headers=headers).status_code,
                               f"in-process {dialect}, 40 nodes, 300 sources")


def latency_remote(base_url: str, token: str, roadmap: str) -> Latency:
    import httpx

    url = f"{base_url.rstrip('/')}/api/v1/roadmaps/{roadmap}/sources:summary"
    with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=30) as client:
        return measure_latency(lambda: client.get(url).status_code, base_url)


def record_pages() -> int:
    """Fetch every labelled page once and keep the facts verification would read."""
    import trafilatura

    from app.vetting import SafeFetcher

    pages = {}
    with SafeFetcher() as fetcher:
        for url in sorted({row["url"] for case in labelled_nodes() for row in case["resources"]}):
            try:
                fetched = fetcher.fetch(url)
            except Exception as error:  # noqa: BLE001 - a failed fetch is itself the fact
                pages[url] = {"status": None, "title": None, "error": type(error).__name__}
                continue
            meta = (trafilatura.extract_metadata(fetched.text, default_url=fetched.final_url)
                    if fetched.status == 200 and "html" in fetched.content_type else None)
            pages[url] = {"status": fetched.status, "title": meta.title if meta else None}
    PAGES.parent.mkdir(parents=True, exist_ok=True)
    PAGES.write_text(json.dumps({"recorded": date.today().isoformat(), "pages": pages},
                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"recorded {len(pages)} pages to {PAGES.relative_to(ROOT)}")
    return 0


def cohen_kappa(rater_a: list[str], rater_b: list[str]) -> float:
    """Compute Cohen's kappa for two equal-length lists of categorical labels."""
    if not rater_a or len(rater_a) != len(rater_b):
        return 0.0
    n = len(rater_a)
    po = sum(a == b for a, b in zip(rater_a, rater_b)) / n
    labels = set(rater_a) | set(rater_b)
    pe = sum((rater_a.count(k) / n) * (rater_b.count(k) / n) for k in labels)
    return round((po - pe) / (1.0 - pe), 4) if pe < 1.0 else 1.0


@dataclass(frozen=True)
class SyllabusReport:
    stem: str
    course_code: str
    level: str
    language: str
    nodes: int
    covered: int
    covered_rate: float
    shown_nodes: int
    judged_nodes: int
    strict_p5: float | None
    judged_p5: float | None
    unjudged_shown: int
    failed_nodes: list[str]


def _course_meta(stem: str) -> tuple[str, str]:
    low = stem.casefold()
    level = "k12" if "_k12_" in low else "university"
    lang = "vi" if any(tag in low for tag in ("_k12_", "_hust_", "_hus_")) else "en"
    return lang, level


def _load_label_index() -> tuple[list[dict], dict[tuple[str, int], dict[str, str]]]:
    """Load base ``eval/resources.jsonl`` rows and merged ``(syllabus_stem, week) -> {url: label}`` index."""
    base_rows = [json.loads(line) for line in LABELS.read_text(encoding="utf-8").splitlines() if line.strip()]
    extra_rows = (
        [json.loads(line) for line in NODE_SOURCE_LABELS.read_text(encoding="utf-8").splitlines() if line.strip()]
        if NODE_SOURCE_LABELS.exists()
        else []
    )
    legacy_stems = {code: fn.removesuffix(".gold.json") for fn, code in BENCHMARK_SYLLABI}
    legacy_stems["SE301"] = "06_se301_software_engineering"

    by_key: dict[tuple[str, int], dict[str, str]] = {}
    for row in (*base_rows, *extra_rows):
        node = row["node"]
        stem = node.get("syllabus") or legacy_stems[node["course_code"]]
        key = (stem, int(node["week"]))
        bucket = by_key.setdefault(key, {})
        for res in row["resources"]:
            label = (res.get("label") or "").strip().lower()
            if label in {"good", "bad"}:
                bucket[canonical_url(res["url"])] = label
    return base_rows, by_key


def evaluate_all_syllabi(now: datetime | None = None) -> tuple[list[SyllabusReport], list[dict]]:
    """Run coverage and top-5 source matching across every ``*.gold.json`` in ``eval/syllabus/``."""
    now = now or datetime.now(UTC)
    label_rows, by_key = _load_label_index()

    database = _sample_catalog(now)
    reports: list[SyllabusReport] = []
    unlabelled: list[dict] = []
    try:
        with database.sessions() as db:
            _add_labelled_pages(db, now, label_rows)
            owner = _owner(db)
            for gold_path in sorted(SYLLABUS_DIR.glob("*.gold.json")):
                stem = gold_path.name.removesuffix(".gold.json")
                gold = json.loads(gold_path.read_text(encoding="utf-8"))
                topics = [(s.title, s.week) for s in SyllabusDemand.from_gold(gold).nodes()
                          if s.kind == "topic"]
                lang, level = _course_meta(stem)
                course, roadmap, nodes = _course(db, owner, stem, topics, language=lang, level=level)
                selected = refresh_node_sources(db, nodes, roadmap, course, now)

                covered = 0
                failed: list[str] = []
                strict_scores: list[float] = []
                judged_scores: list[float] = []
                unjudged = 0
                for node in nodes:
                    info = selected[node.id]
                    if info["user_material_count"] or info["source_count"] >= ENOUGH_CATALOG:
                        covered += 1
                    else:
                        failed.append(f"W{node.week}: {node.title} ({info['status']}, {info['source_count']} sources)")
                    srcs = info["sources"][:5]
                    if not srcs:
                        continue
                    node_labels = by_key.get((stem, int(node.week)), {})
                    marks = [node_labels.get(canonical_url(s["url"])) for s in srcs]
                    strict_scores.append(marks.count("good") / len(marks))
                    seen = [m for m in marks if m is not None]
                    unjudged += len(marks) - len(seen)
                    if seen:
                        judged_scores.append(seen.count("good") / len(seen))
                    missing = [
                        {"url": s["url"], "title": s.get("title", ""), "rater_a": "", "rater_b": "",
                         "label": "", "reason": ""}
                        for s, m in zip(srcs, marks) if m is None
                    ]
                    if missing:
                        unlabelled.append({
                            "id": f"{stem}-W{node.week}",
                            "node": {"syllabus": stem, "title": node.title,
                                     "course_code": gold["course_code"], "week": node.week},
                            "resources": missing,
                        })

                reports.append(SyllabusReport(
                    stem=stem,
                    course_code=gold["course_code"],
                    level=level,
                    language=lang,
                    nodes=len(nodes),
                    covered=covered,
                    covered_rate=round(covered / len(nodes), 3) if nodes else 0.0,
                    shown_nodes=len(strict_scores),
                    judged_nodes=len(judged_scores),
                    strict_p5=round(sum(strict_scores) / len(strict_scores), 3) if strict_scores else None,
                    judged_p5=round(sum(judged_scores) / len(judged_scores), 3) if judged_scores else None,
                    unjudged_shown=unjudged,
                    failed_nodes=failed,
                ))
    finally:
        database.engine.dispose()
    return reports, unlabelled


def evaluate_unified_syllabi(
    prefixes: list[str] | None = None,
    now: datetime | None = None,
) -> tuple[list[SyllabusReport], list[dict]]:
    """Run Unified Recommender (catalog + #157 open-API search) across selected syllabi."""
    from run_recommendations import ContentJudge

    from app.curator import curate
    from app.recommend import recommend
    from app.vetting import Learner, Node, SafeFetcher, vet
    from assistant.backend.resources import default_search

    now = now or datetime.now(UTC)
    label_rows, by_key = _load_label_index()

    gold_paths = sorted(SYLLABUS_DIR.glob("*.gold.json"))
    if prefixes:
        gold_paths = [p for p in gold_paths if any(p.name.startswith(pre) for pre in prefixes)]

    database = _sample_catalog(now)
    reports: list[SyllabusReport] = []
    unlabelled: list[dict] = []
    llm = ContentJudge()
    try:
        with database.sessions() as db, SafeFetcher() as fetcher:
            _add_labelled_pages(db, now, label_rows)
            owner = _owner(db)
            search = default_search(db, quota={})
            for gold_path in gold_paths:
                stem = gold_path.name.removesuffix(".gold.json")
                gold = json.loads(gold_path.read_text(encoding="utf-8"))
                topics = [(s.title, s.week) for s in SyllabusDemand.from_gold(gold).nodes()
                          if s.kind == "topic"]
                outcomes = tuple(o["description"] for o in gold.get("learning_outcomes", []))
                lang, level = _course_meta(stem)
                course, roadmap, nodes = _course(db, owner, stem, topics, language=lang, level=level)
                selected = refresh_node_sources(db, nodes, roadmap, course, now)
                learner = Learner(langs=(lang, "en") if lang != "en" else ("en", "vi"),
                                  level=level, k12=(level == "k12"))

                covered = 0
                failed: list[str] = []
                strict_scores: list[float] = []
                judged_scores: list[float] = []
                unjudged = 0
                for node in nodes:
                    info = selected[node.id]
                    db_sources = info["sources"]

                    def _external_for(
                        nd=node,
                        db_srcs=db_sources,
                        n_lang=lang,
                        n_outcomes=outcomes,
                        n_learner=learner,
                    ):
                        if len(db_srcs) >= ENOUGH_CATALOG:
                            return []
                        candidates = search.search(nd.title, lang=n_lang)
                        if not candidates:
                            return []
                        vetted = vet(
                            candidates[:8],
                            Node(nd.title, n_outcomes, nd.duration_minutes or 60),
                            n_learner,
                            llm=llm,
                            fetcher=fetcher,
                        )
                        return curate(vetted.resources, est_minutes=nd.duration_minutes or 60).resources

                    chosen = recommend(
                        Node(node.title, outcomes, node.duration_minutes or 60),
                        learner,
                        database=db_sources,
                        external=_external_for,
                        limit=5,
                    )
                    if len(chosen) >= ENOUGH_CATALOG:
                        covered += 1
                    else:
                        failed.append(f"W{node.week}: {node.title} ({len(chosen)} unified sources)")

                    if not chosen:
                        continue
                    node_labels = by_key.get((stem, int(node.week)), {})
                    marks = [node_labels.get(canonical_url(s.url)) for s in chosen]
                    strict_scores.append(marks.count("good") / len(marks))
                    seen = [m for m in marks if m is not None]
                    unjudged += len(marks) - len(seen)
                    if seen:
                        judged_scores.append(seen.count("good") / len(seen))
                    missing = [
                        {"url": s.url, "title": s.title, "kind": s.kind, "score": round(s.score, 3),
                         "rater_a": "", "rater_b": "", "label": "", "reason": ""}
                        for s, m in zip(chosen, marks) if m is None
                    ]
                    if missing:
                        unlabelled.append({
                            "id": f"{stem}-W{node.week}",
                            "node": {"syllabus": stem, "title": node.title,
                                     "course_code": gold["course_code"], "week": node.week},
                            "resources": missing,
                        })

                reports.append(SyllabusReport(
                    stem=stem,
                    course_code=gold["course_code"],
                    level=level,
                    language=lang,
                    nodes=len(nodes),
                    covered=covered,
                    covered_rate=round(covered / len(nodes), 3) if nodes else 0.0,
                    shown_nodes=len(strict_scores),
                    judged_nodes=len(judged_scores),
                    strict_p5=round(sum(strict_scores) / len(strict_scores), 3) if strict_scores else None,
                    judged_p5=round(sum(judged_scores) / len(judged_scores), 3) if judged_scores else None,
                    unjudged_shown=unjudged,
                    failed_nodes=failed,
                ))
    finally:
        database.engine.dispose()
    return reports, unlabelled


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--database-url", default="sqlite://")
    parser.add_argument("--base-url")
    parser.add_argument("--token")
    parser.add_argument("--roadmap")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--all-syllabi", action="store_true",
                        help="evaluate coverage and top-5 sources across all eval/syllabus/*.gold.json")
    parser.add_argument("--unified", action="store_true",
                        help="use Unified Recommender (catalog + #157 open-API search; requires network)")
    parser.add_argument("--syllabi",
                        help="comma-separated filename prefixes for --unified (e.g. 11_,17_,19_)")
    parser.add_argument("--export-unlabelled", type=Path,
                        help="write unlabelled top-5 sources from --all-syllabi to JSONL for two-rater labelling")
    args = parser.parse_args()
    if args.record:
        return record_pages()
    if args.base_url and not (args.token and args.roadmap):
        parser.error("--base-url needs --token and --roadmap")

    if args.all_syllabi or args.unified:
        prefixes: list[str] | None = None
        if args.syllabi is not None:
            prefixes = [p.strip() for p in args.syllabi.split(",") if p.strip()]
            if not prefixes:
                parser.error("--syllabi must contain at least one prefix")
            if args.unified and not [
                p for p in SYLLABUS_DIR.glob("*.gold.json")
                if any(p.name.startswith(pre) for pre in prefixes)
            ]:
                parser.error(f"no syllabi matched --syllabi={args.syllabi!r}")
        reports, unlabelled = (
            evaluate_unified_syllabi(prefixes=prefixes) if args.unified else evaluate_all_syllabi()
        )
        if args.export_unlabelled:
            args.export_unlabelled.parent.mkdir(parents=True, exist_ok=True)
            args.export_unlabelled.write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in unlabelled) + ("\n" if unlabelled else ""),
                encoding="utf-8",
            )
        if args.json:
            print(json.dumps({"syllabi": [asdict(r) for r in reports], "unlabelled_nodes": len(unlabelled)},
                             ensure_ascii=False, indent=2))
        else:
            total_nodes = sum(r.nodes for r in reports)
            total_cov = sum(r.covered for r in reports)
            total_unjudged = sum(r.unjudged_shown for r in reports)
            total_shown_nodes = sum(r.shown_nodes for r in reports)
            total_judged_nodes = sum(r.judged_nodes for r in reports)
            weighted_strict = (
                sum((r.strict_p5 or 0.0) * r.shown_nodes for r in reports) / total_shown_nodes
                if total_shown_nodes
                else 0.0
            )
            weighted_judged = (
                sum((r.judged_p5 or 0.0) * r.judged_nodes for r in reports if r.judged_p5 is not None)
                / total_judged_nodes
                if total_judged_nodes
                else 0.0
            )
            cov_rate = total_cov / total_nodes if total_nodes else 0.0
            print(f"All-syllabi benchmark ({len(reports)} syllabi, {total_nodes} nodes): "
                  f"covered {total_cov}/{total_nodes} ({cov_rate:.1%}), "
                  f"P@5 strict={weighted_strict:.3f}, judged={weighted_judged:.3f} "
                  f"({total_shown_nodes} shown nodes), "
                  f"unlabelled top-5 sources: {total_unjudged}")
            for r in reports:
                p5 = f"{r.strict_p5:.3f}" if r.strict_p5 is not None else "n/a"
                print(f"  {r.stem:<44} {r.covered:2d}/{r.nodes:2d} ({r.covered_rate:5.1%}) | "
                      f"P@5 strict={p5} | unlabelled={r.unjudged_shown}")
                for fn in r.failed_nodes[:3]:
                    print(f"      - {fn}")
                if len(r.failed_nodes) > 3:
                    print(f"      - ... (+{len(r.failed_nodes) - 3} more)")
            if args.export_unlabelled:
                print(f"Exported {len(unlabelled)} nodes with unlabelled top-5 sources to {args.export_unlabelled}")
        return 0

    coverage, precision = evaluate_coverage(), evaluate_precision()
    latency = (latency_remote(args.base_url, args.token, args.roadmap) if args.base_url
               else latency_in_process(args.database_url))
    checks = {
        "coverage": coverage.passed,
        "precision_at_5": precision.strict >= PRECISION_TARGET,
        "summary_p95": latency.p95_ms < P95_BUDGET_MS,
    }
    if args.json:
        print(json.dumps({"coverage": asdict(coverage), "precision": asdict(precision),
                          "latency": asdict(latency), "checks": checks}, indent=2))
    else:
        print(f"Coverage CSC10014 ({coverage.nodes} topic nodes): {coverage.covered_rate:.1%} "
              f"covered (target {COVERAGE_TARGET:.0%}); covered {coverage.covered}, insufficient "
              f"{coverage.insufficient}, ready-but-uncovered {coverage.misleading}, "
              f"unverified shown {coverage.unverified_shown}")
        print(f"Precision@5 ({precision.shown_nodes}/{precision.nodes} nodes showed sources): "
              f"strict {precision.strict:.3f}, judged {precision.judged:.3f} "
              f"(target {PRECISION_TARGET}); {precision.unjudged_shown} shown sources unlabelled")
        print(f"sources:summary ({latency.where}): p50 {latency.p50_ms} ms, "
              f"p95 {latency.p95_ms} ms (budget {P95_BUDGET_MS:.0f} ms)")
        for name, ok in checks.items():
            print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
