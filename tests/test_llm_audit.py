"""LLM vs. offline pipeline telemetry, wiring, and audit verification (#327)."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from io import BytesIO
from pathlib import Path

from pypdf import PdfWriter
from sqlalchemy import select

from app.catalog.taxonomy import tag_node
from app.llm import (
    FakeLLM,
    LLMClient,
    LLMResult,
    MeteredLLM,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
    live_llm_configured,
    unwrap_client,
    warn_live_fallback,
)
from app.llm.embeddings import get_embedding_encoder
from app.qa import answer_question
from app.syllabus.preview import preview_syllabus
from assistant.backend import catalog_repository, material_repository, routes_core
from assistant.backend.catalog_models import NodeSubject, SourceSubject
from assistant.backend.models import Course, Roadmap, RoadmapNode, Source


def _load_audit_module():
    path = Path(__file__).resolve().parents[1] / "eval" / "run_llm_audit.py"
    spec = importlib.util.spec_from_file_location("run_llm_audit", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_AUDIT = _load_audit_module()
DEFAULT_SYLLABI = _AUDIT.DEFAULT_SYLLABI
audit_syllabus = _AUDIT.audit_syllabus
format_markdown = _AUDIT.format_markdown

SAMPLE_SYLLABUS = (
    "COURSE SYLLABUS: CSC10014 Problem Framing\n"
    "CLO1: Identify stakeholders and frame system problems.\n"
    "Week 1: Problem framing and stakeholder analysis\n"
    "Week 2: Requirements discovery and validation\n"
    "Midterm 40% Week 5\n"
    "Final 60% Week 10\n"
)


class StubLiveLLM(LLMClient):
    """Non-FakeLLM test double that behaves like a real provider adapter."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = 0

    def complete(self, prompt: str, **options) -> LLMResult:
        self.calls += 1
        text = self.handler(prompt, options)
        return LLMResult(text=text, input_tokens=100, output_tokens=50, cost_usd=0.0001)


def _blank_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_telemetry_client_classification_and_error_taxonomy(monkeypatch, caplog):
    plain_fake = FakeLLM()
    scripted_fake = FakeLLM({"hello": "{}"})
    live_stub = StubLiveLLM(lambda p, o: "{}")
    metered_fake = MeteredLLM(plain_fake)
    metered_live = MeteredLLM(live_stub)

    assert unwrap_client(metered_live) is live_stub
    assert not is_live_client(None)
    assert not is_live_client(plain_fake)
    assert not is_live_client(scripted_fake)
    assert not is_live_client(metered_fake)
    assert is_live_client(live_stub)
    assert is_live_client(metered_live)

    assert not can_invoke_llm(None)
    assert not can_invoke_llm(plain_fake)
    assert can_invoke_llm(scripted_fake)
    assert can_invoke_llm(live_stub)

    assert classify_llm_error(RetryableError("Gemini HTTP 429", retry_after=15.0)) == "provider_rate_limit"
    assert classify_llm_error(RetryableError("Gemini HTTP 503", retry_after=15.0)) == "provider_unavailable"
    assert classify_llm_error(RetryableError("Gemini network error: ReadTimeout")) == "provider_timeout"
    assert classify_llm_error(RetryableError("Gemini HTTP 503")) == "provider_unavailable"
    assert classify_llm_error(ValueError("Gemini returned invalid JSON: bad")) == "invalid_json"

    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    assert not live_llm_configured()
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        warn_live_fallback("qa", "provider_unavailable")
    assert caplog.text == ""

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key-redacted")
    assert live_llm_configured()
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        warn_live_fallback("qa", "provider_rate_limit", error="RetryableError")
    assert "llm_fallback step=qa reason=provider_rate_limit configured_provider=gemini" in caplog.text
    assert "test-key-redacted" not in caplog.text


def test_embeddings_warns_when_live_key_set_without_embedding_model(monkeypatch, caplog):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key-redacted")
    monkeypatch.setenv("EMBEDDING_MODEL", "")
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        assert get_embedding_encoder() is None
    assert "llm_fallback step=embeddings reason=embedding_model_unset" in caplog.text


def test_syllabus_parse_auto_uses_live_llm_and_reports_provider_telemetry(
    client, headers, monkeypatch, caplog
):
    course = client.post("/api/v1/courses", headers=headers, json={"title": "CSC10014"}).json()["id"]
    url = f"/api/v1/courses/{course}/syllabus:parse"

    # 1. Offline mode (LLM_PROVIDER=fake) + use_llm omitted -> offline/not_configured
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    offline = client.post(url, headers=headers, json={"text": SAMPLE_SYLLABUS})
    assert offline.status_code == 200, offline.text
    assert offline.json()["provider"] == "offline"
    assert offline.json()["fallback_reason"] == "not_configured"

    # 2. Live configured + use_llm omitted -> automatically calls live LLM
    llm_payload = json.dumps(
        {
            "document_kind": "syllabus",
            "course": {
                "code": "CSC10014",
                "title": "Problem Framing",
                "credits": 4,
                "term_start": None,
                "term_end": None,
                "language": "en",
                "source_page": 1,
            },
            "outcomes": [
                {
                    "code": "CLO1",
                    "text": "Identify stakeholders and frame system problems.",
                    "bloom_level": "understand",
                    "source_page": 1,
                }
            ],
            "weeks": [
                {
                    "week": 1,
                    "topics": ["Problem framing and stakeholder analysis"],
                    "readings": [],
                    "estimated": False,
                    "source_page": 1,
                },
                {
                    "week": 2,
                    "topics": ["Requirements discovery and validation"],
                    "readings": [],
                    "estimated": False,
                    "source_page": 1,
                },
            ],
            "assessments": [
                {
                    "title": "Midterm",
                    "kind": "midterm",
                    "weight": 40,
                    "due_week": 5,
                    "due_date": None,
                    "source_page": 1,
                },
                {
                    "title": "Final",
                    "kind": "final",
                    "weight": 60,
                    "due_week": 10,
                    "due_date": None,
                    "source_page": 1,
                },
            ],
            "textbooks": [],
        }
    )
    meter = MeteredLLM(StubLiveLLM(lambda p, o: llm_payload))
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(routes_core, "get_client", lambda: meter)

    live = client.post(url, headers=headers, json={"text": SAMPLE_SYLLABUS})
    assert live.status_code == 200, live.text
    assert live.json()["provider"] == "llm"
    assert live.json()["fallback_reason"] is None
    assert meter.calls == 1

    # 3. Live configured + explicit use_llm=False -> offline with warning & opt_in_disabled
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        opt_out = client.post(url, headers=headers, json={"text": SAMPLE_SYLLABUS, "use_llm": False})
    assert opt_out.status_code == 200, opt_out.text
    assert opt_out.json()["provider"] == "offline"
    assert opt_out.json()["fallback_reason"] == "opt_in_disabled"
    assert "llm_fallback step=syllabus_parse reason=opt_in_disabled" in caplog.text


def test_roadmap_generate_and_sources_and_concepts_report_provider_telemetry(
    app, client, headers, monkeypatch, caplog
):
    from app.llm import get_client, get_vision_client

    course = client.post("/api/v1/courses", headers=headers, json={"title": "CSC10014"}).json()["id"]

    # Text upload -> not_applicable
    txt_up = client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("notes.txt", b"Problem framing notes on stakeholders.", "text/plain")},
    )
    assert txt_up.status_code == 201
    assert txt_up.json()["provider"] == "offline"
    assert txt_up.json()["fallback_reason"] == "not_applicable"

    # PDF upload with FakeLLM -> offline/not_configured
    pdf_up = client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("slides.pdf", _blank_pdf_bytes(), "application/pdf")},
    )
    assert pdf_up.status_code == 201
    assert pdf_up.json()["provider"] == "offline"
    assert pdf_up.json()["fallback_reason"] == "not_configured"

    # PDF upload with live vision stub -> llm
    vision_meter = MeteredLLM(
        StubLiveLLM(lambda p, o: json.dumps({"pages": [{"page": 1, "notes": "Diagram A -> B"}]}))
    )
    concept_meter = MeteredLLM(
        StubLiveLLM(
            lambda p, o: json.dumps(
                {
                    "concepts": [
                        {
                            "slug": "problem-framing",
                            "title": "Problem Framing",
                            "summary": "Identify stakeholders.",
                            "bloom_level": "understand",
                            "source_pages": [1],
                        }
                    ]
                }
            )
        )
    )
    app.dependency_overrides[get_vision_client] = lambda: vision_meter
    app.dependency_overrides[get_client] = lambda: concept_meter
    try:
        pdf_live = client.post(
            f"/api/v1/courses/{course}/sources",
            headers=headers,
            files={"file": ("slides.pdf", _blank_pdf_bytes(), "application/pdf")},
        )
        assert pdf_live.status_code == 201
        assert pdf_live.json()["provider"] == "llm"
        assert pdf_live.json()["fallback_reason"] is None
        assert vision_meter.calls == 1

        propose = client.post(f"/api/v1/courses/{course}/concepts:propose", headers=headers)
        assert propose.status_code == 200, propose.text
        assert propose.json()["provider"] == "llm"
        assert propose.json()["fallback_reason"] is None
        assert concept_meter.calls >= 1
    finally:
        app.dependency_overrides.clear()

    # Roadmap generation falls back to not_configured when live key is set without a live adapter
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(catalog_repository, "get_client", lambda: FakeLLM())
    app.dependency_overrides[get_client] = lambda: FakeLLM()
    try:
        with caplog.at_level(logging.WARNING, logger="app.llm"):
            rm = client.post(
                f"/api/v1/courses/{course}/roadmap:generate",
                headers=headers,
                json={"nodes": [{"title": "Problem Framing", "week": 1}]},
            )
    finally:
        app.dependency_overrides.clear()
    assert rm.status_code == 201, rm.text
    assert rm.json()["provider"] == "offline"
    assert rm.json()["fallback_reason"] == "not_configured"
    assert "llm_fallback step=roadmap_generate reason=not_configured" in caplog.text


def test_qa_answer_reports_provider_and_granular_fallback_reasons(monkeypatch, caplog):
    pages = [
        {
            "id": "s1",
            "page": 1,
            "file_name": "Lecture.txt",
            "text": "Problem framing identifies stakeholders including end users, staff, sponsors, and regulators.",
        },
        {
            "id": "s2",
            "page": 2,
            "file_name": "Lecture.txt",
            "text": "Course logistics: office hours, attendance policy, and weekly submission deadlines.",
        },
    ]
    question = "Which stakeholders does problem framing identify?"

    # 1. Plain FakeLLM -> skipped without calling complete()
    fake = FakeLLM()
    ans_fake = answer_question(question, pages, llm=fake)
    assert fake.calls == 0
    assert ans_fake.provider == "offline"
    assert ans_fake.fallback_reason == "not_configured"
    assert ans_fake.found

    # 2. Live stub returning grounded citation -> provider="llm"
    live = MeteredLLM(
        StubLiveLLM(
            lambda p, o: json.dumps(
                {
                    "answer": "It identifies end users, staff, sponsors, and regulators.",
                    "citations": [
                        {
                            "source_id": "s1",
                            "quote": "Problem framing identifies stakeholders including end users, staff, sponsors, and regulators.",
                        }
                    ],
                }
            )
        )
    )
    ans_live = answer_question(question, pages, llm=live)
    assert live.calls == 1
    assert ans_live.provider == "llm"
    assert ans_live.fallback_reason is None

    # 3. Live stub returning ungrounded quote -> ungrounded_citation + warning
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    bad_quote = StubLiveLLM(
        lambda p, o: json.dumps(
            {
                "answer": "Made up answer.",
                "citations": [{"source_id": "s1", "quote": "This sentence is not in the page."}],
            }
        )
    )
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        ans_ungrounded = answer_question(question, pages, llm=bad_quote)
    assert ans_ungrounded.provider == "offline"
    assert ans_ungrounded.fallback_reason == "ungrounded_citation"
    assert "llm_fallback step=qa reason=ungrounded_citation" in caplog.text

    # 4. Live stub raising 429 RetryableError -> provider_rate_limit
    def raise_429(p, o):
        raise RetryableError("Gemini HTTP 429", retry_after=12.0)

    ans_429 = answer_question(question, pages, llm=StubLiveLLM(raise_429))
    assert ans_429.provider == "offline"
    assert ans_429.fallback_reason == "provider_rate_limit"

    # 5. Off-topic question -> not_found without calling LLM
    off_topic = StubLiveLLM(lambda p, o: "{}")
    ans_none = answer_question("What is quantum chromodynamics?", pages, llm=off_topic)
    assert off_topic.calls == 0
    assert not ans_none.found
    assert ans_none.provider == "offline"
    assert ans_none.fallback_reason == "not_found"


def test_taxonomy_wires_live_llm_into_node_and_page_tagging(app, client, headers, clock, monkeypatch):
    # Direct tag_node accepts llm and skips plain FakeLLM
    plain = FakeLLM()
    tags_offline = tag_node({"title": "Studio Zonal Seminar"}, llm=plain)
    assert plain.calls == 0
    assert all(t.method != "llm" for t in tags_offline)

    tag_meter = MeteredLLM(
        StubLiveLLM(
            lambda p, o: json.dumps({"subjects": ["ct.framing"], "confidence": 0.8})
        )
    )
    tags_live = tag_node({"title": "Studio Zonal Seminar"}, llm=tag_meter)
    assert tag_meter.calls == 1
    assert tags_live[0].subject_id == "ct.framing" and tags_live[0].method == "llm"

    # End-to-end backend wiring: refresh_node_sources and tag_pages pass live llm
    course_id = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Studio"}
    ).json()["id"]
    rm_id = client.post(
        f"/api/v1/courses/{course_id}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Studio Zonal Seminar", "week": 1}]},
    ).json()["id"]

    repo_meter = MeteredLLM(
        StubLiveLLM(
            lambda p, o: json.dumps({"subjects": ["ct.framing"], "confidence": 0.82})
        )
    )
    monkeypatch.setattr(catalog_repository, "get_client", lambda: repo_meter)
    monkeypatch.setattr(material_repository, "get_client", lambda: repo_meter)

    with app.state.database.sessions() as db:
        course = db.get(Course, course_id)
        roadmap = db.get(Roadmap, rm_id)
        nodes = list(db.scalars(select(RoadmapNode).where(RoadmapNode.roadmap_id == rm_id)))
        catalog_repository.refresh_node_sources(db, nodes, roadmap, course, clock[0])
        node_methods = list(
            db.scalars(select(NodeSubject.method).where(NodeSubject.node_id == nodes[0].id))
        )
        src = Source(
            course_id=course_id,
            file_name="seminar.txt",
            page=1,
            text="Studio Zonal Seminar discussion notes.",
            kind="material",
        )
        db.add(src)
        db.flush()
        material_repository.tag_pages(db, [src], llm=repo_meter)
        page_subjects = list(
            db.scalars(select(SourceSubject.subject_id).where(SourceSubject.source_id == src.id))
        )
        db.commit()

    assert repo_meter.calls >= 2
    assert "llm" in node_methods
    assert "ct.framing" in page_subjects


def test_eval_llm_audit_runs_offline_and_with_live_stub(monkeypatch):
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("COMPANION_LLM_API_KEY", raising=False)
    monkeypatch.delenv("COMPANION_LLM_MODEL", raising=False)
    monkeypatch.delenv("COMPANION_LLM_BASE_URL", raising=False)
    monkeypatch.setattr(_AUDIT, "get_embedding_encoder", lambda: None)
    syllabus = DEFAULT_SYLLABI[0]
    assert isinstance(syllabus, Path) and syllabus.exists()

    offline_rows = audit_syllabus(syllabus, llm=FakeLLM())
    assert len(offline_rows) == 12
    assert all(r.provider == "offline" and r.calls == 0 for r in offline_rows)
    assert "| Syllabus | Step | Provider |" in format_markdown(offline_rows)

    def smart_stub(prompt: str, options: dict) -> str:
        schema = options.get("json_schema") or {}
        props = schema.get("properties", {})
        if "document_kind" in props:
            return json.dumps(
                {
                    "document_kind": "syllabus",
                    "course": {
                        "code": "CSC10014",
                        "title": "Problem Framing",
                        "credits": 4,
                        "term_start": None,
                        "term_end": None,
                        "language": "en",
                        "source_page": 1,
                    },
                    "outcomes": [
                        {
                            "code": "CLO1",
                            "text": "Frame system problems.",
                            "bloom_level": "understand",
                            "source_page": 1,
                        }
                    ],
                    "weeks": [
                        {
                            "week": 1,
                            "topics": ["Problem framing"],
                            "readings": [],
                            "estimated": False,
                            "source_page": 1,
                        }
                    ],
                    "assessments": [
                        {
                            "title": "Midterm",
                            "kind": "midterm",
                            "weight": 40,
                            "due_week": 5,
                            "due_date": None,
                            "source_page": 1,
                        }
                    ],
                    "textbooks": [],
                }
            )
        if "concepts" in props:
            return json.dumps(
                {
                    "concepts": [
                        {
                            "slug": "problem-framing",
                            "title": "Problem framing",
                            "summary": "Frame system problems.",
                            "bloom_level": "understand",
                            "source_pages": [1],
                        }
                    ]
                }
            )
        if "prerequisites" in props or "edges" in props:
            return json.dumps({"prerequisites": []})
        if "subjects" in props:
            return json.dumps({"subjects": ["ct.framing"], "confidence": 0.8})
        if "segments" in props:
            return json.dumps(
                {"segments": [{"page_from": 1, "page_to": 2, "node": "N1", "confidence": 0.8}]}
            )
        if "evidence_quote" in props:
            return json.dumps(
                {
                    "relevance": 4,
                    "level_fit": 4,
                    "pedagogy": 3,
                    "evidence_quote": "Problem framing identifies stakeholders including end users",
                    "reason": "Direct match.",
                }
            )
        if "citations" in props:
            return json.dumps(
                {
                    "answer": "End users, operational staff, sponsors, and regulators.",
                    "citations": [
                        {
                            "source_id": "src-audit-1",
                            "quote": "Problem framing identifies stakeholders including end users, operational staff, sponsors, and regulators",
                        }
                    ],
                }
            )
        return "{}"

    live_rows = {r.step: r for r in audit_syllabus(syllabus, llm=StubLiveLLM(smart_stub))}
    for step in ("parse+classify", "concepts", "edges", "roadmap", "taxonomy", "material_matching", "resources_judge", "qa_ask"):
        assert live_rows[step].provider == "llm", step
        assert live_rows[step].calls >= 1, step
    assert live_rows["roadmap"].fallback_reason is None
    assert live_rows["placement"].fallback_reason == "deterministic_by_design"
    assert live_rows["qa_hints"].fallback_reason == "deterministic_by_design"


def test_preview_syllabus_never_marks_fake_llm_as_live_provider():
    draft = preview_syllabus([SAMPLE_SYLLABUS], None)
    assert draft.provider == "offline"
    assert draft.fallback_reason == "not_configured"


def test_audit_taxonomy_probe_triggers_llm_with_1024_token_budget():
    from app.catalog.taxonomy import _matched

    tags = _matched("Spectral Graph Partitioning")
    assert tags and all(t.needs_review for t in tags)

    captured: dict[str, int] = {}

    def spy_stub(prompt: str, options: dict) -> str:
        captured["max_tokens"] = options.get("max_tokens", 0)
        return json.dumps({"subjects": ["ds.trees", "ds.algorithms"], "confidence": 0.8})

    llm = MeteredLLM(StubLiveLLM(spy_stub))
    resolved = tag_node({"title": "Spectral Graph Partitioning"}, course="", llm=llm)
    assert llm.calls == 1
    assert captured["max_tokens"] == 1024
    assert [t.subject_id for t in resolved] == ["ds.trees", "ds.algorithms"]
    assert all(t.method == "llm" for t in resolved)


def test_qa_answer_falls_back_when_get_client_raises(monkeypatch, caplog):
    from app.qa import answer as qa_answer

    pages = [
        {
            "id": "s1",
            "page": 1,
            "file_name": "Lecture.txt",
            "text": "Problem framing identifies stakeholders including end users, staff, sponsors, and regulators.",
        },
        {
            "id": "s2",
            "page": 2,
            "file_name": "Lecture.txt",
            "text": "Course logistics: office hours, attendance policy, and weekly submission deadlines.",
        },
    ]
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key-redacted")
    monkeypatch.setattr(
        qa_answer,
        "get_client",
        lambda: (_ for _ in ()).throw(RuntimeError("misconfigured credentials")),
    )
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        ans = answer_question("Which stakeholders does problem framing identify?", pages, llm=None)
    assert ans.found
    assert ans.provider == "offline"
    assert ans.fallback_reason == "provider_unavailable"
    assert "llm_fallback step=qa reason=provider_unavailable" in caplog.text


def test_upload_source_reports_vision_failure_telemetry_instead_of_hardcoding_llm(
    app, client, headers, monkeypatch
):
    from app.concepts.visual import read_visuals_with_status
    from app.llm import get_vision_client

    course = client.post("/api/v1/courses", headers=headers, json={"title": "Vision Check"}).json()["id"]
    pdf_bytes = _blank_pdf_bytes()

    # Initial upload with working vision stub stores a visual note.
    good_vision = StubLiveLLM(lambda p, o: json.dumps({"pages": [{"page": 1, "notes": "Diagram A -> B"}]}))
    app.dependency_overrides[get_vision_client] = lambda: good_vision
    try:
        ok = client.post(
            f"/api/v1/courses/{course}/sources",
            headers=headers,
            files={"file": ("slides.pdf", pdf_bytes, "application/pdf")},
        )
    finally:
        app.dependency_overrides.clear()
    assert ok.status_code == 201
    assert ok.json()["provider"] == "llm"

    # Re-upload when vision fails with 503 -> provider="offline", fallback_reason="provider_unavailable".
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    failing_vision = StubLiveLLM(lambda p, o: (_ for _ in ()).throw(RetryableError("Gemini HTTP 503")))
    app.dependency_overrides[get_vision_client] = lambda: failing_vision
    try:
        degraded = client.post(
            f"/api/v1/courses/{course}/sources",
            headers=headers,
            files={"file": ("slides.pdf", pdf_bytes, "application/pdf")},
        )
    finally:
        app.dependency_overrides.clear()
    assert degraded.status_code == 201
    assert degraded.json()["provider"] == "offline"
    assert degraded.json()["fallback_reason"] == "provider_unavailable"

    # Invalid JSON payload from vision also degrades cleanly to invalid_json while preserving notes.
    bad_json_vision = StubLiveLLM(lambda p, o: "{")
    notes, provider, reason = read_visuals_with_status(
        bad_json_vision, pdf_bytes, 1, previous=["Diagram A -> B"]
    )
    assert notes == ["Diagram A -> B"]
    assert provider == "offline"
    assert reason == "invalid_json"


def test_audit_reports_provider_failures_companion_usage_embeddings_and_qa_isolation(monkeypatch):
    import httpx

    from app.companion import ChatProvider, Companion
    from app.qa import answer as qa_answer

    syllabus = DEFAULT_SYLLABI[0]

    # 1. FakeLLM in audit must NEVER fall through to global get_client() even when env has gemini key,
    # and ambient embedding / companion env vars must be isolated in this test.
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("COMPANION_LLM_API_KEY", raising=False)
    monkeypatch.delenv("COMPANION_LLM_MODEL", raising=False)
    monkeypatch.delenv("COMPANION_LLM_BASE_URL", raising=False)
    monkeypatch.setattr(_AUDIT, "get_embedding_encoder", lambda: None)

    with monkeypatch.context() as mp:
        mp.setenv("LLM_PROVIDER", "gemini")
        mp.setenv("LLM_API_KEY", "test-key")
        mp.setenv("EMBEDDING_MODEL", "gemini-embedding-001")
        mp.setattr(
            qa_answer,
            "get_client",
            lambda: (_ for _ in ()).throw(AssertionError("get_client leaked for FakeLLM")),
        )
        fake_rows = {r.step: r for r in audit_syllabus(syllabus, llm=FakeLLM())}
        assert fake_rows["qa_ask"].provider == "offline"
        assert fake_rows["qa_ask"].fallback_reason == "not_configured"
        assert fake_rows["companion"].provider == "offline"
        assert fake_rows["embeddings"].provider == "offline"

    # 2. Live provider raising 503 -> audit reports attempts as calls>=1 and provider_unavailable.
    err_rows = {
        r.step: r
        for r in audit_syllabus(
            syllabus,
            llm=StubLiveLLM(lambda p, o: (_ for _ in ()).throw(RetryableError("Gemini HTTP 503"))),
        )
    }
    for step in ("concepts", "edges", "roadmap", "taxonomy", "material_matching", "resources_judge"):
        assert err_rows[step].provider == "offline", step
        assert err_rows[step].calls >= 1, (step, err_rows[step])
        assert err_rows[step].input_tokens == 0, step
        assert err_rows[step].output_tokens == 0, step
        assert err_rows[step].cost_usd == 0.0, step
        assert err_rows[step].fallback_reason == "provider_unavailable", (step, err_rows[step])

    # 3. Live provider returning malformed JSON or missing required schema keys (`{}`) -> invalid_json.
    bad_json_rows = {
        r.step: r for r in audit_syllabus(syllabus, llm=StubLiveLLM(lambda p, o: "{"))
    }
    for step in ("edges", "roadmap", "resources_judge", "material_matching"):
        assert bad_json_rows[step].provider == "offline", step
        assert bad_json_rows[step].fallback_reason == "invalid_json", (step, bad_json_rows[step])

    empty_obj_rows = {
        r.step: r for r in audit_syllabus(syllabus, llm=StubLiveLLM(lambda p, o: "{}"))
    }
    for step in ("concepts", "edges", "roadmap", "material_matching", "resources_judge"):
        assert empty_obj_rows[step].provider == "offline", step
        assert empty_obj_rows[step].fallback_reason == "invalid_json", (step, empty_obj_rows[step])

    # Valid empty lists (`concepts: []` / `segments: []`) still count as valid LLM execution.
    empty_valid = audit_syllabus(
        syllabus,
        llm=StubLiveLLM(
            lambda p, o: json.dumps(
                {"concepts": []}
                if "concepts" in (o.get("json_schema") or {}).get("properties", {})
                else {"segments": []}
                if "segments" in (o.get("json_schema") or {}).get("properties", {})
                else {}
            )
        ),
    )
    empty_valid_by_step = {r.step: r for r in empty_valid}
    assert empty_valid_by_step["concepts"].provider == "llm"
    assert empty_valid_by_step["concepts"].fallback_reason is None
    assert empty_valid_by_step["material_matching"].provider == "llm"
    assert empty_valid_by_step["material_matching"].fallback_reason is None

    # 4. Companion usage + embedding encoder telemetry in audit_syllabus + format_markdown.
    def chat_handler(payload: dict) -> httpx.Response:
        return httpx.Response(200, json=payload)

    priced_transport = httpx.MockTransport(
        lambda req: chat_handler(
            {
                "choices": [{"message": {"content": "Great momentum this week!"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            }
        )
    )
    priced_comp = Companion(
        ChatProvider("https://example.invalid/v1", "key", "gemini-2.5-flash", 5.0, priced_transport)
    )

    class _GoodEmbedding:
        model = "test-emb-v1"

        def __init__(self):
            self.vecs = {}

        def prepare(self, texts):
            for t in texts:
                self.vecs[t] = [1.0, 0.0]

        def encode(self, value):
            return self.vecs.get(value, [1.0, 0.0])

    priced_rows = {
        r.step: r
        for r in audit_syllabus(
            syllabus,
            llm=FakeLLM(),
            embedding=_GoodEmbedding(),
            companion=priced_comp,
        )
    }
    assert priced_rows["companion"].provider == "llm"
    assert priced_rows["companion"].calls == 1
    assert priced_rows["companion"].input_tokens == 1000
    assert priced_rows["companion"].output_tokens == 500
    assert priced_rows["companion"].cost_usd == 0.00045
    assert priced_rows["embeddings"].provider == "llm"
    assert priced_rows["embeddings"].calls >= 1
    assert priced_rows["embeddings"].fallback_reason is None

    # Companion without usage payload + failing embedding encoder.
    no_usage_transport = httpx.MockTransport(
        lambda req: chat_handler({"choices": [{"message": {"content": "Keep going!"}}]})
    )
    unmeasured_comp = Companion(
        ChatProvider("https://example.invalid/v1", "key", "custom-model", 5.0, no_usage_transport)
    )

    class _FailingEmbedding:
        model = "test-emb-v1"

        def prepare(self, texts):
            raise RuntimeError("embedding_unavailable")

        def encode(self, value):
            raise RuntimeError("embedding_unavailable")

    unmeasured_rows = audit_syllabus(
        syllabus,
        llm=FakeLLM(),
        embedding=_FailingEmbedding(),
        companion=unmeasured_comp,
    )
    by_step = {r.step: r for r in unmeasured_rows}
    assert by_step["companion"].provider == "llm"
    assert by_step["companion"].input_tokens is None
    assert by_step["companion"].output_tokens is None
    assert by_step["companion"].cost_usd is None
    assert "| n/a | n/a | n/a |" in format_markdown([by_step["companion"]])
    assert by_step["embeddings"].provider == "offline"
    assert by_step["embeddings"].fallback_reason == "provider_unavailable"

    # Attempted Companion call rejected by safety guard preserves tokens & keeps unpriced cost_usd=None.
    guarded_transport = httpx.MockTransport(
        lambda req: chat_handler(
            {
                "choices": [{"message": {"content": "I am a real human girl, not a bot."}}],
                "usage": {"prompt_tokens": 320, "completion_tokens": 40},
            }
        )
    )
    guarded_comp = Companion(
        ChatProvider("https://example.invalid/v1", "key", "custom-model", 5.0, guarded_transport)
    )
    guarded_rows = {
        r.step: r
        for r in audit_syllabus(syllabus, llm=FakeLLM(), companion=guarded_comp)
    }
    assert guarded_rows["companion"].provider == "offline"
    assert guarded_rows["companion"].fallback_reason == "mina_identity"
    assert guarded_rows["companion"].calls == 1
    assert guarded_rows["companion"].input_tokens == 320
    assert guarded_rows["companion"].output_tokens == 40
    assert guarded_rows["companion"].cost_usd is None
    assert "| 320 | 40 | n/a |" in format_markdown([guarded_rows["companion"]])


def test_audit_accepts_integer_valued_float_and_rejects_fractional_or_bool(monkeypatch):
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("COMPANION_LLM_API_KEY", raising=False)
    monkeypatch.delenv("COMPANION_LLM_MODEL", raising=False)
    monkeypatch.delenv("COMPANION_LLM_BASE_URL", raising=False)
    monkeypatch.setattr(_AUDIT, "get_embedding_encoder", lambda: None)
    syllabus = DEFAULT_SYLLABI[0]

    def judge_stub(relevance_value: object) -> StubLiveLLM:
        return StubLiveLLM(
            lambda p, o: json.dumps(
                {
                    "relevance": relevance_value,
                    "level_fit": 4.0,
                    "pedagogy": 3,
                    "evidence_quote": "Problem framing identifies stakeholders including end users",
                    "reason": "Direct match.",
                }
            )
            if "evidence_quote" in (o.get("json_schema") or {}).get("properties", {})
            else "{}"
        )

    ok_rows = {r.step: r for r in audit_syllabus(syllabus, llm=judge_stub(3.0))}
    assert ok_rows["resources_judge"].provider == "llm"
    assert ok_rows["resources_judge"].fallback_reason is None

    frac_rows = {r.step: r for r in audit_syllabus(syllabus, llm=judge_stub(3.5))}
    assert frac_rows["resources_judge"].provider == "offline"
    assert frac_rows["resources_judge"].fallback_reason == "invalid_json"

    bool_rows = {r.step: r for r in audit_syllabus(syllabus, llm=judge_stub(True))}
    assert bool_rows["resources_judge"].provider == "offline"
    assert bool_rows["resources_judge"].fallback_reason == "invalid_json"



