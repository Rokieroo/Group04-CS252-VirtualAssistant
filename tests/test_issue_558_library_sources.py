"""Tests for Epic #558: bilingual catalog matching, syllabus language inference/backfill,
explicit recommendation status, and SQLite WAL + busy_timeout concurrency."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from alembic.config import Config
from conftest import roadmap_with_catalog
from sqlalchemy import create_engine, select, text

from alembic import command
from app.catalog.matching import OTHER_LANGUAGE, CatalogIndex
from app.language import infer_syllabus_language
from app.recommend import recommend
from app.vetting import Learner, Node
from app.vetting.filters import content_failure
from assistant.backend.database import Database
from assistant.backend.models import Course, CourseInfo, Job

ROOT = Path(__file__).resolve().parents[1]


def _catalog_row(
    row_id: str,
    title: str,
    *,
    lang: str,
    level: str = "undergrad",
    subject: str = "cs.algorithms",
    domain: str | None = None,
) -> dict:
    host = domain or f"{row_id}.mit.edu"
    return {
        "id": row_id,
        "kind": "catalog",
        "title": title,
        "url": f"https://{host}/{row_id}",
        "provider": "curated",
        "institution": "MIT",
        "license": "CC-BY-4.0",
        "format": "article",
        "duration_min": 20,
        "verification_status": "verified",
        "lang": lang,
        "level": level,
        "proficiency_level": "intermediate",
        "domain": host,
        "tier": 1,
        "subjects": {subject},
        "is_free": True,
        "vector": None,
        "vector_model": None,
    }


# --- 1. Relax hard language filter (#558) ------------------------------------


def test_university_vi_course_receives_en_sources_and_prefers_course_language():
    subject = "cs.algorithms"
    rows = [
        _catalog_row("en-1", "Binary Search Trees", lang="en", subject=subject),
        _catalog_row("en-2", "Binary Search Trees Operations", lang="en", subject=subject),
    ]
    index = CatalogIndex(rows)
    node_vi = {
        "title": "Binary Search Trees",
        "language": "vi",
        "level": "undergrad",
        "subjects": [subject],
    }
    # English sources are no longer hard-dropped for a Vietnamese university course.
    matched = index.match(node_vi, limit=5)
    assert [r["id"] for r in matched] == ["en-1", "en-2"]

    # When both vi and en sources match equally well, the course's preferred language ranks first.
    mixed_index = CatalogIndex(
        [
            _catalog_row("en-1", "Binary Search Trees", lang="en", subject=subject),
            _catalog_row("vi-1", "Binary Search Trees", lang="vi", subject=subject),
        ]
    )
    ranked_for_vi = mixed_index.match(node_vi, limit=5)
    assert [r["id"] for r in ranked_for_vi] == ["vi-1", "en-1"]

    ranked_for_en = mixed_index.match({**node_vi, "language": "en"}, limit=5)
    assert [r["id"] for r in ranked_for_en] == ["en-1", "vi-1"]


def test_k12_prefers_vi_fills_with_en_when_short_and_blocks_undergrad_and_adult():
    subject = "k12.cs"
    en_k12 = [
        _catalog_row(f"en-k12-{i}", "Binary Search Trees", lang="en", level="k12", subject=subject)
        for i in range(3)
    ]
    vi_k12 = [
        _catalog_row(f"vi-k12-{i}", "Binary Search Trees", lang="vi", level="k12", subject=subject)
        for i in range(3)
    ]
    undergrad_row = _catalog_row(
        "uni-1", "Binary Search Trees", lang="vi", level="undergrad", subject=subject
    )

    # Sufficient vi K-12 sources -> vi fills all 3 slots; undergrad stays excluded.
    full_index = CatalogIndex(en_k12 + vi_k12 + [undergrad_row])
    node_k12 = {
        "title": "Binary Search Trees",
        "language": "vi",
        "level": "k12",
        "subjects": [subject],
    }
    full_match = full_index.match(node_k12, limit=3)
    assert [r["lang"] for r in full_match] == ["vi", "vi", "vi"]
    assert all(r["level"] == "k12" for r in full_match)

    # Insufficient vi K-12 sources (only 1) -> vi first, then en K-12 fills remaining slots.
    short_index = CatalogIndex([vi_k12[0], *en_k12, undergrad_row])
    short_match = short_index.match(node_k12, limit=3)
    assert len(short_match) == 3
    assert short_match[0]["id"] == "vi-k12-0"
    assert [r["lang"] for r in short_match[1:]] == ["en", "en"]
    assert all(r["level"] == "k12" for r in short_match)

    # K-12 adult safety filter remains strictly enforced.
    adult_doc = type("_Doc", (), {"text": "adult content", "lang": "vi", "adult": True})()
    assert content_failure(adult_doc, Learner(langs=("vi", "en"), level="k12", k12=True)) == "age"


def test_recommend_applies_other_language_multiplier_to_catalog_rows():
    db_rows = [
        {
            "kind": "catalog",
            "id": "cat-en",
            "title": "Binary Search Trees",
            "url": "https://ocw.mit.edu/bst-en",
            "provider": "mit",
            "institution": "MIT",
            "format": "reading",
            "lang": "en",
            "duration_min": 20,
            "score": 0.9,
            "reason": "matched",
        },
        {
            "kind": "catalog",
            "id": "cat-vi",
            "title": "Binary Search Trees",
            "url": "https://hcmus.edu.vn/bst-vi",
            "provider": "hcmus",
            "institution": "HCMUS",
            "format": "reading",
            "lang": "vi",
            "duration_min": 20,
            "score": 0.9,
            "reason": "matched",
        },
    ]
    shown = recommend(
        Node("Binary Search Trees"),
        Learner(langs=("vi", "en"), level="university"),
        database=db_rows,
        external=lambda: (),
        limit=5,
    )
    assert [r.source_id for r in shown] == ["cat-vi", "cat-en"]
    assert shown[0].score == 0.9
    assert shown[1].score == round(0.9 * OTHER_LANGUAGE, 3)


# --- 2. Course language detection & backfill migration (#558) ----------------


def test_infer_syllabus_language_plain_and_json():
    assert infer_syllabus_language("1.8. Ngôn ngữ giảng dạy: Tiếng Anh\nTuần 1: Cây nhị phân") == "en"
    assert infer_syllabus_language("Language of instruction: Vietnamese\nWeek 1: Intro") == "vi"
    assert infer_syllabus_language("Week 1: Binary Search Trees and Hash Tables") == "en"
    assert infer_syllabus_language("Tuần 1: Cấu trúc dữ liệu và giải thuật cơ bản") == "vi"
    parsed_en = json.dumps(
        {
            "course": {"title": {"value": "Operating Systems"}},
            "weeks": [{"week": 1, "topics": ["Processes and Threads"]}],
            "outcomes": [{"code": "CLO1", "description": "Explain virtual memory"}],
        }
    )
    assert infer_syllabus_language(parsed_en) == "en"
    parsed_explicit = json.dumps(
        {
            "course": {"title": {"value": "Operating Systems"}, "language": {"value": "vi"}},
            "weeks": [{"week": 1, "topics": ["Processes and Threads"]}],
        }
    )
    assert infer_syllabus_language(parsed_explicit) == "vi"
    assert infer_syllabus_language("") is None


def test_course_creation_and_syllabus_confirmation_infer_language(app, client, headers):
    # POST /courses keeps the default: an English title is common for Vietnamese-taught courses.
    en_course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures and Algorithms"},
    ).json()["id"]
    vi_course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Cấu trúc dữ liệu và giải thuật"},
    ).json()["id"]
    explicit_vi_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures", "language": "vi"},
    ).json()["id"]
    k12_course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Toan 10", "level": "k12"},
    ).json()["id"]

    with app.state.database.sessions() as db:
        assert db.get(Course, en_course_id).language == "vi"
        assert db.get(Course, vi_course_id).language == "vi"
        assert db.get(Course, explicit_vi_id).language == "vi"
        assert db.get(Course, k12_course_id).language == "vi"

    # Confirming an English syllabus updates a course whose language was defaulted to vi.
    syl_resp = client.post(
        f"/api/v1/courses/{explicit_vi_id}/syllabus",
        headers=headers,
        json={
            "raw_text": (
                "1.8. Ngôn ngữ giảng dạy: Tiếng Anh\n"
                "Week 1: Arrays and Linked Lists\n"
                "Week 2: Binary Search Trees\n"
            )
        },
    )
    assert syl_resp.status_code == 201, syl_resp.text
    assert syl_resp.json()["course_info"]["language"] == "en"
    with app.state.database.sessions() as db:
        assert db.get(Course, explicit_vi_id).language == "en"
        assert db.get(CourseInfo, explicit_vi_id).language == "en"


def test_migration_0051_backfills_course_language_from_syllabus(tmp_path):
    db_path = tmp_path / "backfill_0051.db"
    url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))

    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "0050_rate_limit_global_idx")

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash) "
                    "VALUES ('u1', 'backfill@example.com', 'hash')"
                )
            )
            courses = [
                ("c-en-plain", "CS101", "vi"),
                ("c-en-stated", "CS102", "vi"),
                ("c-en-json", "CS103", "vi"),
                ("c-vi-plain", "CS104", "vi"),
                ("c-no-syl", "CS105", "vi"),
            ]
            for cid, title, lang in courses:
                conn.execute(
                    text(
                        "INSERT INTO courses (id, owner_id, title, language) "
                        "VALUES (:id, 'u1', :title, :lang)"
                    ),
                    {"id": cid, "title": title, "lang": lang},
                )
                conn.execute(
                    text(
                        "INSERT INTO course_info (course_id, title, language) "
                        "VALUES (:id, :title, :lang)"
                    ),
                    {"id": cid, "title": title, "lang": lang},
                )

            syllabi = [
                ("s1", "c-en-plain", "Week 1: Binary Search Trees and Graph Traversal"),
                (
                    "s2",
                    "c-en-stated",
                    "1.8. Ngôn ngữ giảng dạy: Tiếng Anh\nTuần 1: Giới thiệu môn học",
                ),
                (
                    "s3",
                    "c-en-json",
                    json.dumps(
                        {
                            "course": {"title": {"value": "Computer Networks"}},
                            "weeks": [{"week": 1, "topics": ["TCP/IP Stack"]}],
                        }
                    ),
                ),
                ("s4", "c-vi-plain", "Tuần 1: Cấu trúc dữ liệu và giải thuật cơ bản"),
            ]
            for sid, cid, raw in syllabi:
                conn.execute(
                    text(
                        "INSERT INTO syllabi (id, course_id, raw_text) "
                        "VALUES (:sid, :cid, :raw)"
                    ),
                    {"sid": sid, "cid": cid, "raw": raw},
                )

        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")

        with engine.connect() as conn:
            course_langs = dict(
                conn.execute(text("SELECT id, language FROM courses")).all()
            )
            info_langs = dict(
                conn.execute(text("SELECT course_id, language FROM course_info")).all()
            )

        expected = {
            "c-en-plain": "en",
            "c-en-stated": "en",
            "c-en-json": "en",
            "c-vi-plain": "vi",
            "c-no-syl": "vi",
        }
        assert course_langs == expected
        assert info_langs == expected
    finally:
        engine.dispose()


# --- 3. Explicit recommendation status (#558) --------------------------------


def _clear_search_key_env(monkeypatch):
    for name in (
        "WEB_SEARCH_API_KEY", "SERPER_API_KEY", "BRAVE_SEARCH_API_KEY", "TAVILY_API_KEY",
        "YOUTUBE_API_KEY", "YOUTUBE_DATA_API_KEY", "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def test_recommendations_status_ready_searching_no_search_keys_and_insufficient(
    app, client, clock, headers, monkeypatch
):
    _clear_search_key_env(monkeypatch)

    # 1. ready: >= 3 verified catalog sources.
    _, ready_node = roadmap_with_catalog(
        client,
        headers,
        app,
        clock[0],
        [
            "Binary Search Trees lecture notes",
            "Binary Search Trees worked examples",
            "Binary Search Trees problem set",
        ],
    )
    resp_ready = client.get(
        f"/api/v1/roadmap-nodes/{ready_node}/recommendations", headers=headers
    )
    assert resp_ready.status_code == 200, resp_ready.text
    body_ready = resp_ready.json()
    assert body_ready["status"] == "ready"
    assert len(body_ready["recommendations"]) == 3

    # 2. no_search_keys: 0 catalog matches and no external search API keys configured.
    uncovered_course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Quantum Topology", "language": "en"},
    ).json()["id"]
    uncovered_rm = client.post(
        f"/api/v1/courses/{uncovered_course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Quantum Topology Foundations", "week": 1}]},
    ).json()
    empty_node = uncovered_rm["nodes"][0]["id"]

    resp_no_keys = client.get(
        f"/api/v1/roadmap-nodes/{empty_node}/recommendations", headers=headers
    )
    assert resp_no_keys.status_code == 200, resp_no_keys.text
    body_no_keys = resp_no_keys.json()
    assert body_no_keys["status"] == "no_search_keys"
    assert body_no_keys["recommendations"] == []

    # 3. searching: search API key is set and the search_resources job is queued.
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "test-search-key")
    resp_searching = client.get(
        f"/api/v1/roadmap-nodes/{empty_node}/recommendations", headers=headers
    )
    assert resp_searching.status_code == 200, resp_searching.text
    assert resp_searching.json()["status"] == "searching"

    # 4. insufficient: search job completed with 0 usable results, no active search job left.
    with app.state.database.sessions() as db:
        for job in db.scalars(select(Job).where(Job.kind == "search_resources")).all():
            job.status = "done"
        db.commit()

    resp_insuff = client.get(
        f"/api/v1/roadmap-nodes/{empty_node}/recommendations", headers=headers
    )
    assert resp_insuff.status_code == 200, resp_insuff.text
    assert resp_insuff.json()["status"] == "insufficient"
    assert resp_insuff.json()["recommendations"] == []


# --- 4. SQLite WAL & busy_timeout from #570, under API + worker load -------------------------------------


def test_sqlite_wal_and_busy_timeout_pragmas_and_concurrent_access(tmp_path):
    # In-memory Database keeps working cleanly with foreign_keys + busy_timeout.
    mem_db = Database("sqlite://")
    try:
        with mem_db.engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert (
                conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one()
                == 30000
            )
    finally:
        mem_db.engine.dispose()

    # File-backed Database enables WAL + busy_timeout + foreign_keys.
    file_path = tmp_path / "wal_test.db"
    url = f"sqlite:///{file_path.as_posix()}"
    db_api = Database(url)
    db_worker = Database(url)
    try:
        db_api.create_schema()
        with db_api.engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert (
                conn.exec_driver_sql("PRAGMA journal_mode").scalar_one().lower()
                == "wal"
            )
            assert (
                conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one()
                == 30000
            )

        # Simulate concurrent API + worker writes and reads against the same SQLite file.
        errors: list[Exception] = []
        barrier = threading.Barrier(4)

        def _worker_task(worker_idx: int) -> None:
            database = db_api if worker_idx % 2 == 0 else db_worker
            barrier.wait()
            try:
                for step in range(10):
                    with database.sessions() as session:
                        session.execute(
                            text(
                                "INSERT INTO users (id, email, password_hash) "
                                "VALUES (:id, :email, 'hash')"
                            ),
                            {
                                "id": f"u-{worker_idx}-{step}",
                                "email": f"u-{worker_idx}-{step}@example.com",
                            },
                        )
                        session.commit()
                    with database.sessions() as session:
                        count = session.execute(
                            text("SELECT COUNT(*) FROM users")
                        ).scalar_one()
                        assert count >= 1
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(_worker_task, range(4)))

        assert errors == []
        with db_api.sessions() as session:
            assert (
                session.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 40
            )
    finally:
        db_api.engine.dispose()
        db_worker.engine.dispose()
