"""Measure node sources against issue #102: CSC10014 coverage, Precision@5, summary p95.

Usage::

    python eval/run_node_sources.py              # all three, offline, in-memory SQLite
    python eval/run_node_sources.py --json
    python eval/run_node_sources.py --database-url postgresql+psycopg://u:p@host/db
        # p95 on an EMPTY database the run fills with its own roadmap and catalog
    python eval/run_node_sources.py --base-url https://api.example.org --token T --roadmap ID
        # p95 of an existing roadmap on staging; read only
    python eval/run_node_sources.py --record     # re-fetch the labelled pages (network)
    python eval/run_node_sources.py --all-syllabi [--syllabi 11_,17_] [--export-unlabelled F]
        # coverage and labelled top 5 of every benchmark syllabus (#228), offline
    python eval/run_node_sources.py --unified --syllabi 11_   # the same, as served (network)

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

Syllabus benchmark (#228). Every ``eval/syllabus`` gold file becomes a roadmap the same
way; its shown top 5 are scored against both label files, keyed by syllabus and week
(``eval/node_sources_labels.jsonl`` holds the two raters' labels and the agreed one;
the 91 pairs of PR #662 have one rater and an empty ``rater_b``).
A source nobody labelled counts as not good and is listed by ``--export-unlabelled``.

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
import uuid
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["LLM_PROVIDER"] = "fake"  # lexical tags and vectors only: offline, reproducible

from run_recommendations import BENCHMARK_SYLLABI
from sqlalchemy import insert, inspect, select
from sqlalchemy.orm import defer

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
    judged_nodes: int = 0  # shown nodes with at least one labelled source


@dataclass(frozen=True)
class Latency:
    where: str
    runs: int
    p50_ms: float
    p95_ms: float


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def score_precision(marks: list[list[str | None]]) -> Precision:
    """Precision@5 from each node's shown labels in order (``None``: shown, unlabelled)."""
    strict, judged, unjudged = [], [], 0
    for shown in marks:
        if not shown:
            continue  # abstained: counted in ``nodes``, not in the precision
        strict.append(shown.count("good") / len(shown))
        seen = [m for m in shown if m is not None]
        unjudged += len(shown) - len(seen)
        if seen:
            judged.append(seen.count("good") / len(seen))
    return Precision(
        nodes=len(marks),
        shown_nodes=len(strict),
        strict=round(sum(strict) / len(strict), 3) if strict else 0.0,
        judged=round(sum(judged) / len(judged), 3) if judged else 0.0,
        unjudged_shown=unjudged,
        judged_nodes=len(judged),
    )


def percentile(values: list[float], share: float) -> float:
    """Nearest-rank percentile: the smallest value at least ``share`` of the runs reach."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def add_verified(db, now: datetime, url: str, title: str) -> Resource:
    """A catalog row whose four checks passed now, as ``verify_catalog`` leaves one."""
    url = canonical_url(url)
    cols = {col["name"] for col in inspect(db.connection()).get_columns(Resource.__tablename__)}
    content_hash = hashlib.sha256(url.encode()).hexdigest()
    domain = domain_of(url)
    if "proficiency_level" not in cols:
        row_id = str(uuid.uuid4())
        db.execute(
            insert(Resource.__table__).values(
                id=row_id,
                url=url,
                canonical_url=url,
                title=title,
                provider="eval",
                kind="article",
                format="article",
                lang="en",
                license="unrecorded",
                is_free=True,
                verification_status="verified",
                content_hash=content_hash,
                domain=domain,
                http_status=200,
            )
        )
        db.add_all(
            ResourceVerification(resource_id=row_id, check_name=check, result=verification.PASS,
                                 checked_at=now, checked_by="eval:node-sources")
            for check in verification.CHECKS
        )
        return db.scalars(
            select(Resource).options(defer(Resource.proficiency_level)).where(Resource.id == row_id)
        ).one()
    row = Resource(
        url=url, canonical_url=url, title=title, provider="eval", kind="article",
        format="article", lang="en", license="unrecorded", is_free=True,
        verification_status="verified", content_hash=content_hash,
        domain=domain, http_status=200,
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


def _course(db, owner: User, stem: str, nodes: list[tuple[str, int]]):
    """Course, syllabus with its outcomes, and a roadmap of ``(title, week)`` topics."""
    gold = json.loads((SYLLABUS_DIR / f"{stem}.gold.json").read_text(encoding="utf-8"))
    language, level = course_profile(gold)
    course = Course(title=gold["course_name"], owner_id=owner.id, language=language,
                    level=level)
    db.add(course)
    db.flush()
    txt_path = SYLLABUS_DIR / f"{stem}.txt"
    raw_text = txt_path.read_text(encoding="utf-8") if txt_path.exists() else ""
    syllabus = Syllabus(course_id=course.id, raw_text=raw_text)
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
    return [case for case in read_jsonl(LABELS) if case["node"]["course_code"] in codes]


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
    marks = []
    for case in cases:
        labels = {canonical_url(r["url"]): r["label"] for r in case["resources"]}
        marks.append([labels.get(url) for url in shown[case["id"]]])
    return score_precision(marks)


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
    """Cohen's kappa of two raters' labels for the same items, in the same order."""
    if not rater_a or len(rater_a) != len(rater_b):
        raise ValueError("kappa needs two non-empty label lists of the same length")
    n = len(rater_a)
    observed = sum(a == b for a, b in zip(rater_a, rater_b)) / n
    count_a, count_b = Counter(rater_a), Counter(rater_b)
    expected = sum(count_a[label] * count_b[label] for label in count_a) / n**2
    return 1.0 if expected == 1 else round((observed - expected) / (1 - expected), 4)


def course_profile(gold: dict) -> tuple[str, str]:
    """``(language, level)`` the gold records; unrecorded means an English university course."""
    return gold.get("language", "en"), gold.get("level", "university")


# Gold records 01-26 have two-rater source labels (#228); later records need raters first.
LABELLED_SYLLABI = 26


def benchmark_syllabi(prefixes: list[str] | None = None, *,
                      include_unlabelled: bool = False) -> list[Path]:
    """Gold records in the labelled regression set, or all records when requested.

    Precision regression checks only include syllabi with human-reviewed source labels.
    Newly added gold records can be inspected explicitly, but must not silently change
    the labelled baseline before raters have reviewed their shown sources.
    """
    paths = sorted(SYLLABUS_DIR.glob("*.gold.json"))
    if prefixes:
        return [p for p in paths if p.name.startswith(tuple(prefixes))]
    if include_unlabelled:
        return paths
    return [p for p in paths if int(p.name[:2]) <= LABELLED_SYLLABI]


def label_index(*, include_unlabelled: bool = False) -> dict[tuple[str, int], dict[str, str]]:
    """``(syllabus stem, week) -> {canonical url: label}`` from both label files.

    The #106 rows of ``resources.jsonl`` name no syllabus; their course code is read as
    the first benchmark syllabus with that code (syllabus 21 reuses CS201 of syllabus 03).
    """
    stem_of: dict[str, str] = {}
    for path in benchmark_syllabi(include_unlabelled=include_unlabelled):
        code = json.loads(path.read_text(encoding="utf-8"))["course_code"]
        stem_of.setdefault(code, path.name.removesuffix(".gold.json"))
    index: dict[tuple[str, int], dict[str, str]] = {}
    for row in read_jsonl(LABELS) + read_jsonl(NODE_SOURCE_LABELS):
        node = row["node"]
        bucket = index.setdefault(
            (node.get("syllabus") or stem_of[node["course_code"]], int(node["week"])), {})
        for resource in row["resources"]:
            if resource.get("label") in {"good", "bad"}:
                bucket[canonical_url(resource["url"])] = resource["label"]
    return index


@dataclass(frozen=True)
class Shown:
    """What one node shows: its top 5 sources and, when it is not covered, why."""

    node: RoadmapNode
    sources: list[dict]  # {"url", "title", ...}: what a rater reads
    shortfall: str | None = None


Picker = Callable[[list[RoadmapNode], dict, dict], list[Shown]]  # (nodes, node sources, gold)


def catalog_picks(nodes: list[RoadmapNode], selected: dict, gold: dict) -> list[Shown]:
    """What generation shows: the catalog sources ``refresh_node_sources`` selected."""
    picks = []
    for node in nodes:
        info = selected[node.id]
        covered = info["user_material_count"] or info["source_count"] >= ENOUGH_CATALOG
        picks.append(Shown(
            node, [{"url": s["url"], "title": s.get("title", "")} for s in info["sources"][:5]],
            None if covered else f"{info['status']}, {info['source_count']} sources"))
    return picks


def unified_picker(db, stack: ExitStack) -> Picker:
    """What the recommender serves: the catalog, topped up by the #157 search (network)."""
    from run_recommendations import ContentJudge

    from app.finder import find_resources
    from app.recommend import recommend
    from app.vetting import Learner, Node, SafeFetcher
    from assistant.backend.resources import default_search

    fetcher = stack.enter_context(SafeFetcher())
    search, judge = default_search(db, quota={}), ContentJudge()

    def found(target: Node, learner: Learner, course: str) -> list:
        """The search job's result as ``vetted_pages`` reads it from the cache."""
        curation = find_resources(target, learner, course=course, search=search, llm=judge,
                                  fetcher=fetcher).curation
        return curation.resources + curation.reserve

    def picks(nodes: list[RoadmapNode], selected: dict, gold: dict) -> list[Shown]:
        language, level = course_profile(gold)
        learner = Learner(langs=("en", "vi") if language == "en" else (language, "en"),
                          level=level, k12=level == "k12")
        outcomes = tuple(o["description"] for o in gold.get("learning_outcomes", []))
        shown = []
        for node in nodes:
            target = Node(node.title, outcomes, node.duration_minutes or 60)
            chosen = recommend(target, learner, database=selected[node.id]["sources"],
                               external=partial(found, target, learner, gold["course_name"]),
                               limit=5)
            shown.append(Shown(
                node,
                [{"url": s.url, "title": s.title, "kind": s.kind, "score": round(s.score, 3)}
                 for s in chosen],
                None if len(chosen) >= ENOUGH_CATALOG else f"{len(chosen)} unified sources"))
        return shown

    return picks


@dataclass(frozen=True)
class SyllabusReport:
    stem: str
    course_code: str
    language: str
    level: str
    nodes: int
    covered: int
    covered_rate: float
    precision: Precision
    failed_nodes: list[str]


@dataclass(frozen=True)
class Benchmark:
    syllabi: list[SyllabusReport]
    precision: Precision  # pooled over the nodes of every syllabus
    unlabelled: list[dict]  # shown sources nobody labelled, as node_sources_labels.jsonl rows

    @property
    def nodes(self) -> int:
        return sum(r.nodes for r in self.syllabi)

    @property
    def covered(self) -> int:
        return sum(r.covered for r in self.syllabi)


BLANK_LABEL = {"rater_a": "", "rater_b": "", "label": "", "reason": ""}


def evaluate_syllabi(prefixes: list[str] | None = None, *, unified: bool = False,
                     include_unlabelled: bool = False,
                     now: datetime | None = None) -> Benchmark:
    """Coverage and labelled top 5 of every benchmark syllabus, the way generation picks
    sources (or, ``unified``, the way the recommender serves them)."""
    now = now or datetime.now(UTC)
    labels = label_index(include_unlabelled=include_unlabelled)
    database = _sample_catalog(now)
    reports, marks, unlabelled = [], [], []
    try:
        with database.sessions() as db, ExitStack() as stack:
            _add_labelled_pages(db, now, read_jsonl(LABELS))
            owner = _owner(db)
            pick = unified_picker(db, stack) if unified else catalog_picks
            for path in benchmark_syllabi(prefixes, include_unlabelled=include_unlabelled):
                stem = path.name.removesuffix(".gold.json")
                gold = json.loads(path.read_text(encoding="utf-8"))
                topics = [(s.title, s.week) for s in SyllabusDemand.from_gold(gold).nodes()
                          if s.kind == "topic" and s.week is not None]
                course, roadmap, nodes = _course(db, owner, stem, topics)
                shown = pick(nodes, refresh_node_sources(db, nodes, roadmap, course, now), gold)
                mine = []
                for item in shown:
                    if item.node.week is None:
                        continue
                    known = labels.get((stem, int(item.node.week)), {})
                    mine.append([known.get(canonical_url(s["url"])) for s in item.sources])
                    if todo := [{**s, **BLANK_LABEL} for s, label in zip(item.sources, mine[-1])
                                if label is None]:
                        unlabelled.append({
                            "id": f"{stem}-W{item.node.week}",
                            "node": {"syllabus": stem, "title": item.node.title,
                                     "course_code": gold["course_code"], "week": item.node.week},
                            "resources": todo,
                        })
                # Only scheduled topics are eligible for week-based source coverage.
                shown = [item for item in shown if item.node.week is not None]
                covered = sum(item.shortfall is None for item in shown)
                reports.append(SyllabusReport(
                    stem, gold["course_code"], *course_profile(gold),
                    nodes=len(shown), covered=covered,
                    covered_rate=round(covered / len(shown), 3) if shown else 0.0,
                    precision=score_precision(mine),
                    failed_nodes=[f"W{i.node.week}: {i.node.title} ({i.shortfall})"
                                  for i in shown if i.shortfall],
                ))
                marks += mine
    finally:
        database.engine.dispose()
    return Benchmark(reports, score_precision(marks), unlabelled)


def print_benchmark(benchmark: Benchmark, *, as_json: bool) -> None:
    pooled = benchmark.precision
    if as_json:
        print(json.dumps({"nodes": benchmark.nodes, "covered": benchmark.covered,
                          "precision": asdict(pooled),
                          "syllabi": [asdict(r) for r in benchmark.syllabi],
                          "unlabelled_nodes": len(benchmark.unlabelled)},
                         ensure_ascii=False, indent=2))
        return
    nodes, covered = benchmark.nodes, benchmark.covered
    print(f"Syllabus benchmark ({len(benchmark.syllabi)} syllabi, {nodes} nodes): covered "
          f"{covered}/{nodes} ({covered / nodes if nodes else 0:.1%}), P@5 strict "
          f"{pooled.strict:.3f}, judged {pooled.judged:.3f} ({pooled.shown_nodes} nodes showed "
          f"sources); {pooled.unjudged_shown} shown sources unlabelled")
    for r in benchmark.syllabi:
        p5 = f"{r.precision.strict:.3f}" if r.precision.shown_nodes else "n/a"
        print(f"  {r.stem:<44} {r.covered:2d}/{r.nodes:2d} ({r.covered_rate:5.1%}) | "
              f"P@5 strict {p5} | unlabelled {r.precision.unjudged_shown}")
        for line in r.failed_nodes[:3]:
            print(f"      - {line}")
        if len(r.failed_nodes) > 3:
            print(f"      - ... (+{len(r.failed_nodes) - 3} more)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--database-url", default="sqlite://")
    parser.add_argument("--base-url")
    parser.add_argument("--token")
    parser.add_argument("--roadmap")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--all-syllabi", action="store_true",
                        help="coverage and labelled top 5 of every eval/syllabus/*.gold.json")
    parser.add_argument("--unified", action="store_true",
                        help="as --all-syllabi, through the recommender and #157 search (network)")
    parser.add_argument("--syllabi",
                        help="comma-separated gold file name prefixes to keep, e.g. 11_,17_")
    parser.add_argument("--export-unlabelled", type=Path,
                        help="write the shown sources nobody labelled to this JSONL file")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):  # Vietnamese titles on a non-UTF-8 Windows console
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.record:
        return record_pages()
    if args.base_url and not (args.token and args.roadmap):
        parser.error("--base-url needs --token and --roadmap")

    if args.all_syllabi or args.unified:
        prefixes = None
        if args.syllabi is not None:
            prefixes = [p.strip() for p in args.syllabi.split(",") if p.strip()]
            if not prefixes or not benchmark_syllabi(prefixes):
                parser.error(f"--syllabi {args.syllabi!r} names no eval/syllabus/*.gold.json")
        benchmark = evaluate_syllabi(prefixes, unified=args.unified,
                                     include_unlabelled=args.all_syllabi or args.unified)
        if args.export_unlabelled:
            args.export_unlabelled.parent.mkdir(parents=True, exist_ok=True)
            args.export_unlabelled.write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in benchmark.unlabelled),
                encoding="utf-8")
            print(f"{len(benchmark.unlabelled)} nodes with unlabelled sources -> "
                  f"{args.export_unlabelled}", file=sys.stderr)
        print_benchmark(benchmark, as_json=args.json)
        return 0
    if args.syllabi or args.export_unlabelled:
        parser.error("--syllabi and --export-unlabelled need --all-syllabi or --unified")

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
