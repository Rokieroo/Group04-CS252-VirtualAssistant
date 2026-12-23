"""Issue #558 (steps 3 & 4): Expanded catalog content, sample snapshot, and exercise pointers.

Deterministic offline verification (no external network, no LLM/search keys):
1. `seed-catalog --sample` gives CSC10014 >= 8/10 stages with >= 2 verified sources
   (`en` or `vi`), and >= 80% of core IT/CS topics (`data/domains/it_cs.json`) have
   >= 2 verified catalog sources.
2. Three Vietnam K-12 subjects (Toán, Vật lí, Tin học) have >= 2 verified Vietnamese
   (`vi`, `level=k12`) sources per core topic in the sample snapshot and obey K-12 /
   domain policy checks.
3. `data/catalog/exercise_pointers.yaml` loads cleanly, obeys ADR 004 license, domain,
   and `no_ai_ingest` rules, covers >= 80% of depth-3 taxonomy subjects, and serves
   pointers for core IT/CS and K-12 roadmap nodes without network access.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from app.catalog.connectors import MANUAL_FILES, ManualYamlConnector, check_record
from app.catalog.demand import SyllabusDemand
from app.catalog.pointers import load_pointers
from app.catalog.sources import load_sources
from app.catalog.taxonomy import subjects, tag_node
from app.vetting.policy import DomainTier, default_policy
from assistant.backend.catalog_repository import refresh_node_sources, verified_catalog
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.models import Course, Resource, Roadmap, RoadmapNode, User
from assistant.backend.pointer_repository import save_pointer

ROOT = Path(__file__).resolve().parents[1]
CSC10014_GOLD = ROOT / "eval" / "syllabus" / "01_csc10014_problem_framing.gold.json"
CSC10014_PDF = ROOT / "eval" / "syllabus" / "01_csc10014_problem_framing.pdf"
IT_CS_DOMAIN = ROOT / "data" / "domains" / "it_cs.json"

K12_THREE_SUBJECT_TOPICS = (
    # Toán THPT (k12.math)
    ("Toán 11", "Góc lượng giác"),
    ("Toán 11", "Giá trị lượng giác"),
    ("Toán 11", "Hàm số lượng giác"),
    ("Toán 11", "Dãy số"),
    ("Toán 11", "Cấp số cộng"),
    ("Toán 11", "Cấp số nhân"),
    ("Toán 11", "Giới hạn của dãy số"),
    ("Toán 11", "Hàm số liên tục"),
    ("Toán 11", "Đạo hàm cấp hai"),
    ("Toán 11", "Quan hệ song song"),
    ("Toán 11", "Quan hệ vuông góc"),
    ("Toán 11", "Góc và khoảng cách"),
    ("Toán 11", "Tổ hợp và xác suất"),
    # Vật lí THPT (k12.physics)
    ("Vật lí 11", "Dao động điều hòa"),
    ("Vật lí 11", "Sóng cơ và giao thoa sóng"),
    ("Vật lí 11", "Điện trường và tụ điện"),
    ("Vật lí 11", "Dòng điện không đổi và định luật Ohm"),
    # Tin học THPT (k12.it)
    ("Tin học 11", "An toàn trên mạng"),
    ("Tin học 11", "Phần mềm ứng dụng"),
    ("Tin học 11", "Tìm kiếm và trao đổi thông tin"),
)


def test_sample_snapshot_covers_csc10014_stages_and_it_core_topics(app, client, clock):
    """`seed-catalog --sample` gives CSC10014 >= 8/10 stages with >= 2 verified sources
    (en/vi) and covers >= 80% of IT/CS core topics with >= 2 verified sources."""
    now = clock[0]
    with app.state.database.sessions() as db:
        added = load_snapshot(db, read_snapshot(SAMPLE), now, restamp_by="seed:sample")
        assert added["resources"] >= 200
        assert added["restamped"] >= 200

        # 1. CSC10014: >= 8/10 stages with >= 2 verified sources in en/vi
        gold = json.loads(CSC10014_GOLD.read_text(encoding="utf-8"))
        topics = [
            (spec.title, spec.week)
            for spec in SyllabusDemand.from_gold(gold).nodes()
            if spec.kind == "topic"
        ]
        owner = User(email="csc-558@example.com", password_hash="x", name="CSC")
        db.add(owner)
        db.flush()
        course = Course(
            title=gold["course_name"],
            owner_id=owner.id,
            language="en",
            level="university",
        )
        db.add(course)
        db.flush()
        roadmap = Roadmap(course_id=course.id, user_id=owner.id, title=gold["course_code"])
        db.add(roadmap)
        db.flush()
        nodes = [
            RoadmapNode(roadmap_id=roadmap.id, type="topic", title=title, week=week)
            for title, week in topics
        ]
        db.add_all(nodes)
        db.flush()
        selected = refresh_node_sources(db, nodes, roadmap, course, now)

        assert len(nodes) == 10
        stages_with_two = 0
        for node in nodes:
            srcs = selected[node.id]["sources"]
            verified_en_vi = [
                s
                for s in srcs
                if s.get("verification_status") == "verified"
                and (row := db.get(Resource, s["id"])) is not None
                and row.lang in {"en", "vi"}
            ]
            if len(verified_en_vi) >= 2:
                stages_with_two += 1
        assert stages_with_two >= 8, f"Expected >= 8/10 CSC10014 stages, got {stages_with_two}"

        # 2. Core IT/CS topics from data/domains/it_cs.json: >= 80% with >= 2 verified sources
        catalog = verified_catalog(db, now)
        it_cs = json.loads(IT_CS_DOMAIN.read_text(encoding="utf-8"))
        total_topics = 0
        covered_topics = 0
        pointed_subjects = {s for pointer in load_pointers() for s in pointer.subjects}
        for domain_node in it_cs["nodes"]:
            with_source = with_exercises = 0
            for topic in domain_node["topics"]:
                total_topics += 1
                subjs = [
                    t.subject_id
                    for t in tag_node({"title": topic}, course=domain_node["name"])
                    if not t.needs_review
                ]
                hits = catalog.index.match(
                    {"title": topic, "language": "en", "level": "undergrad", "subjects": subjs},
                    limit=5,
                )
                if len(hits) >= 2 and all(
                    h.get("verification_status") == "verified" and h.get("lang") in {"en", "vi"}
                    for h in hits
                ):
                    covered_topics += 1
                with_source += bool(hits)
                with_exercises += not pointed_subjects.isdisjoint(subjs)

            # Done-when 2 and 3 hold for each course, not only on average.
            size = len(domain_node["topics"])
            assert with_source / size >= 0.80, (domain_node["name"], with_source, size)
            assert with_exercises / size >= 0.80, (domain_node["name"], with_exercises, size)

        coverage = covered_topics / total_topics
        assert coverage >= 0.80, f"IT/CS core topic coverage {covered_topics}/{total_topics} ({coverage:.1%}) < 80%"


def test_csc10014_pdf_import_offline_fills_the_library_and_every_stage_check(
    app, client, headers, clock
):
    """Done-when 1 and 3 through the API: upload, parse and confirm the PDF with no model or key."""
    with app.state.database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), clock[0], restamp_by="seed:sample")
        db.commit()
    api = "/api/v1"
    course = client.post(f"{api}/courses", headers=headers, json={"title": "CSC10014"}).json()["id"]
    uploaded = client.post(
        f"{api}/courses/{course}/sources",
        headers=headers,
        data={"kind": "syllabus"},
        files={"file": ("csc10014.pdf", CSC10014_PDF.read_bytes(), "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    parsed = client.post(
        f"{api}/courses/{course}/syllabus:parse", headers=headers, json={"file_name": "csc10014.pdf"}
    ).json()["parsed"]
    syllabus = client.post(
        f"{api}/courses/{course}/syllabus",
        headers=headers,
        json={"parsed": {**parsed, "file_name": "csc10014.pdf"}},
    )
    assert syllabus.status_code == 201, syllabus.text
    roadmap = client.post(
        f"{api}/courses/{course}/roadmap:generate",
        headers=headers,
        json={"syllabus_id": syllabus.json()["id"]},
    )
    assert roadmap.status_code == 201, roadmap.text
    stages = [n["id"] for n in roadmap.json()["nodes"] if n["type"] == "topic"]
    assert len(stages) == 10

    with_two_sources = with_check = 0
    for stage in stages:
        ranked = client.get(f"{api}/concepts/{stage}/sources", headers=headers).json()["sources"]
        with_two_sources += sum(s["verification_status"] == "verified" for s in ranked) >= 2
        questions = client.get(
            f"{api}/roadmap-nodes/{stage}/assessment", headers=headers
        ).json()["questions"]
        with_check += bool(questions) and all(q["source_page"] and q["quote"] for q in questions)
    assert with_two_sources >= 8
    assert with_check >= 8
    assert client.get(f"{api}/library?course_id={course}", headers=headers).json()["items"]


def test_sample_snapshot_covers_three_k12_subjects_with_safe_vietnamese_sources(
    app, client, clock
):
    """Toán, Vật lí, and Tin học THPT each have >= 2 verified Vietnamese K-12 sources."""
    now = clock[0]
    policy = default_policy()
    with app.state.database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), now, restamp_by="seed:sample")
        catalog = verified_catalog(db, now)

        covered = 0
        for course_name, topic in K12_THREE_SUBJECT_TOPICS:
            subjs = [
                t.subject_id
                for t in tag_node({"title": topic}, course=course_name)
                if not t.needs_review
            ]
            hits = catalog.index.match(
                {"title": topic, "language": "vi", "level": "k12", "subjects": subjs},
                limit=5,
            )
            assert all(
                h.get("level") == "k12"
                and h.get("lang") == "vi"
                and h.get("verification_status") == "verified"
                and policy.tier(h["url"]) is not DomainTier.BLOCKED
                and not policy.is_paywalled(h["url"])
                for h in hits
            )
            if len(hits) >= 2:
                covered += 1

        assert covered / len(K12_THREE_SUBJECT_TOPICS) >= 0.90


def test_manual_yaml_entries_are_unique_lawful_and_policy_clean():
    """Every entry in manual catalog files has a unique canonical URL and passes policy."""
    sources = load_sources()
    policy = default_policy()
    records = list(ManualYamlConnector(MANUAL_FILES, sources).records())
    assert len(records) >= 200
    urls = [r.external_id for r in records]
    assert len(urls) == len(set(urls)), "Duplicate canonical URLs in manual catalog YAML"
    for rec in records:
        assert check_record(rec, sources) is None, rec.url
        assert policy.tier(rec.url) is not DomainTier.BLOCKED, rec.url
        assert not policy.is_paywalled(rec.url), rec.url
        if "openstax.org" in rec.url:
            assert rec.license != "CC-BY-4.0", f"OpenStax must not be CC-BY-4.0: {rec.url}"


def test_sample_snapshot_provenance_and_openstax_licenses():
    """Every verified resource in csc10014-sample.json has real verify_catalog provenance,
    and zero OpenStax entries are labeled CC-BY-4.0 across YAML and snapshot."""
    snapshot = read_snapshot(SAMPLE)
    resources = snapshot["tables"]["resources"]
    verifications = snapshot["tables"]["resource_verifications"]
    verifs_by_res: dict[str, list[dict]] = defaultdict(list)
    for row in verifications:
        verifs_by_res[row["resource_id"]].append(row)

    verified = [r for r in resources if r["verification_status"] == "verified"]
    assert verified
    for r in verified:
        assert r["last_checked_at"] is not None, r["url"]
        url_hash = hashlib.sha256(r["canonical_url"].encode("utf-8")).hexdigest()
        assert r["content_hash"] and r["content_hash"] != url_hash, r["url"]
        rows = verifs_by_res[r["id"]]
        assert rows, r["url"]
        assert all(v["checked_by"] == "job:verify_catalog" for v in rows), r["url"]

    # Zero OpenStax CC-BY-4.0 in snapshot or exercise pointers.
    for r in resources:
        if "openstax.org" in r["url"]:
            assert r["license"] != "CC-BY-4.0", r["url"]
    for pointer in load_pointers():
        if "openstax.org" in pointer.url:
            assert pointer.license != "CC-BY-4.0", pointer.url


def test_no_it_subject_relies_on_wikipedia_alone():
    """Every IT subject with verified sources also has one from outside Wikipedia."""
    tables = read_snapshot(SAMPLE)["tables"]
    domains = {
        r["id"]: r["domain"] for r in tables["resources"] if r["verification_status"] == "verified"
    }
    by_subject: dict[str, set[str]] = defaultdict(set)
    for row in tables["resource_subjects"]:
        if row["resource_id"] in domains:
            by_subject[row["subject_id"]].add(domains[row["resource_id"]])
    it_subjects = [
        s["id"] for s in subjects()
        if s.get("depth") == 3 and not s["id"].startswith(("k12.", "physics."))
    ]
    wikipedia_only = [
        s for s in it_subjects
        if by_subject[s] and all(d.endswith("wikipedia.org") for d in by_subject[s])
    ]
    assert wikipedia_only == []


def test_exercise_pointers_cover_at_least_80_percent_of_core_subjects_safely(app, client, headers):
    """Exercise pointers obey license/domain/no_ai_ingest checks and cover >= 80% of depth-3 subjects."""
    sources = load_sources()
    policy = default_policy()
    pointers = load_pointers()
    assert len(pointers) >= 30

    covered_subjects: set[str] = set()
    for pointer in pointers:
        provider = sources.providers[pointer.provider]
        assert provider.use == "source"
        assert pointer.no_ai_ingest is True
        assert pointer.license in provider.licenses
        assert pointer.url.startswith("https://") and provider.owns(pointer.url)
        assert policy.tier(pointer.url) is not DomainTier.BLOCKED
        assert not policy.is_paywalled(pointer.url)
        covered_subjects.update(pointer.subjects)

    depth3_subjects = {s["id"] for s in subjects() if s.get("depth") == 3}
    ratio = len(covered_subjects & depth3_subjects) / len(depth3_subjects)
    assert ratio >= 0.80, f"Exercise pointer subject coverage {ratio:.1%} < 80%"

    # Core IT/CS and all 3 K-12 subjects must be represented.
    required_core = {
        "prog.basics",
        "prog.oop",
        "ds.lists",
        "ds.trees",
        "ds.algorithms",
        "db.sql",
        "db.design",
        "db.transactions",
        "os.process",
        "os.memory",
        "os.files",
        "math.calculus",
        "math.linear",
        "math.stats",
        "ml.supervised",
        "ai.search",
        "k12.trigonometry",
        "k12.functions",
        "k12.geometry",
        "k12.probability",
        "k12.oscillations",
        "k12.electricity",
        "k12.digital",
    }
    assert required_core <= covered_subjects

    # Idempotent DB seeding and end-to-end API surfacing on IT/CS and K-12 nodes.
    with app.state.database.sessions() as db:
        for _ in range(2):
            for pointer in pointers:
                save_pointer(db, pointer)
        db.commit()

    for course_title, node_title, level, lang in (
        ("Data Structures and Algorithms", "Binary search trees and heaps", "university", "en"),
        ("Database Systems", "Transactions and concurrency control", "university", "en"),
        ("Operating Systems", "Virtual memory", "university", "en"),
        ("Vật lí 11", "Dao động điều hòa", "k12", "vi"),
        ("Tin học 11", "An toàn trên mạng", "k12", "vi"),
    ):
        cid = client.post(
            "/api/v1/courses",
            headers=headers,
            json={"title": course_title, "level": level, "language": lang},
        ).json()["id"]
        node_id = client.post(
            f"/api/v1/courses/{cid}/roadmap:generate",
            headers=headers,
            json={"nodes": [{"title": node_title, "week": 1, "type": "topic"}]},
        ).json()["nodes"][0]["id"]
        resp = client.get(f"/api/v1/roadmap-nodes/{node_id}/exercise-pointers", headers=headers)
        assert resp.status_code == 200, resp.text
        found = resp.json()["pointers"]
        assert found, f"No exercise pointers surfaced for {course_title} / {node_title}"
        assert all(p["no_ai_ingest"] is True for p in found)
