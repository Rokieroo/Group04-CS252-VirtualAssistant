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


def test_eval_llm_audit_runs_offline_and_with_live_stub():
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
        if "edges" in props:
            return json.dumps({"edges": []})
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

