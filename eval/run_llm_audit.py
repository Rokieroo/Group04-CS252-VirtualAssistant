"""Audit every AI pipeline step across 3 real syllabi with MeteredLLM (#327).

Runs cleanly offline (`LLM_PROVIDER=fake`, default) or against a live provider
(`LLM_PROVIDER=gemini LLM_API_KEY=... python eval/run_llm_audit.py`).

Usage:
    python eval/run_llm_audit.py
    python eval/run_llm_audit.py --json
    LLM_PROVIDER=gemini LLM_API_KEY=... EMBEDDING_MODEL=gemini-embedding-001 python eval/run_llm_audit.py
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv

from app.catalog.taxonomy import tag_node
from app.companion import ChatProvider, Companion, CompanionContext
from app.concepts.syllabus_concepts import extract_course_concepts
from app.llm import (
    LLMClient,
    LLMResult,
    MeteredLLM,
    classify_llm_error,
    get_client,
    is_live_client,
    live_llm_configured,
)
from app.llm.embeddings import get_embedding_encoder
from app.materials import Node as MaterialNode
from app.materials import map_pages
from app.qa import answer_question, exercise_hint
from app.roadmap.builder import build_roadmap, propose_prerequisites_outcome
from app.syllabus.preview import preview_syllabus
from app.vetting.judge import judge_outcome

DEFAULT_SYLLABI = (
    ROOT / "eval/syllabus/01_csc10014_problem_framing.txt",
    ROOT / "eval/syllabus/02_cs102_database_systems.txt",
    ROOT / "eval/syllabus/03_cs201_data_structures.txt",
)


@dataclass(frozen=True)
class StepAudit:
    syllabus: str
    step: str
    provider: str
    calls: int
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    fallback_reason: str | None
    notes: str = ""


def _schema_type_matches(value: object, expected_type: object) -> bool:
    if expected_type is None:
        return True
    if isinstance(expected_type, list):
        return any(_schema_type_matches(value, t) for t in expected_type)
    if expected_type == "null":
        return value is None
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "integer":
        return type(value) is int or (
            isinstance(value, float) and math.isfinite(value) and value.is_integer()
        )
    if expected_type == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if expected_type == "boolean":
        return isinstance(value, bool)
    return True


def _matches_schema_shape(parsed: object, schema: dict) -> bool:
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(parsed, dict):
            return False
        props = schema.get("properties") or {}
        for key in schema.get("required") or ():
            if key not in parsed:
                return False
            prop = props.get(key)
            if isinstance(prop, dict) and not _schema_type_matches(parsed[key], prop.get("type")):
                return False
        return True
    if kind == "array":
        return isinstance(parsed, list)
    return isinstance(parsed, dict | list)


class _AuditMeter(MeteredLLM):
    """Tracks failed provider attempts and JSON decode outcomes alongside MeteredLLM usage."""

    def __init__(self, inner: LLMClient):
        super().__init__(inner)
        self.attempts = 0
        self.last_error: Exception | None = None
        self.valid_json_calls = 0
        self.invalid_json_calls = 0

    def complete(self, prompt: str, **options) -> LLMResult:
        self.attempts += 1
        try:
            result = super().complete(prompt, **options)
        except Exception as exc:
            self.last_error = exc
            raise
        schema = options.get("json_schema")
        if schema is not None:
            try:
                parsed = json.loads(result.text)
            except (ValueError, TypeError):
                self.invalid_json_calls += 1
            else:
                if _matches_schema_shape(parsed, schema):
                    self.valid_json_calls += 1
                else:
                    self.invalid_json_calls += 1
        return result


class _AuditEmbedding:
    """Tracks calls, encoded vector count, and errors for an embedding encoder."""

    def __init__(self, inner):
        self.inner = inner
        self.model = getattr(inner, "model", "unknown-embedding")
        self.calls = 0
        self.encoded = 0
        self.last_error: Exception | None = None

    def prepare(self, texts) -> None:
        self.calls += 1
        try:
            self.inner.prepare(texts)
        except Exception as exc:
            self.last_error = exc
            raise

    def encode(self, value):
        try:
            vec = self.inner.encode(value)
        except Exception as exc:
            self.last_error = exc
            raise
        self.encoded += 1
        return vec


def _step_status(
    live: bool,
    meter: _AuditMeter,
    *,
    default_uninvoked: str,
) -> tuple[str, str | None]:
    if not live:
        return "offline", "not_configured"
    if meter.calls == 0:
        if meter.last_error is not None:
            return "offline", classify_llm_error(meter.last_error)
        return "offline", default_uninvoked
    if meter.invalid_json_calls > 0 and meter.valid_json_calls == 0:
        return "offline", "invalid_json"
    return "llm", None


def _sample_course_pages(title: str) -> list[dict]:
    return [
        {
            "id": "src-audit-1",
            "page": 1,
            "file_name": "Lecture01.txt",
            "text": (
                f"{title}\n"
                "Problem framing identifies stakeholders including end users, operational staff, "
                "sponsors, and regulators before choosing a solution architecture."
            ),
        },
        {
            "id": "src-audit-2",
            "page": 2,
            "file_name": "Lecture01.txt",
            "text": (
                "Course logistics: grading rubrics, attendance policies, office hours, "
                "and lab submission guidelines for the semester."
            ),
        },
    ]


def audit_syllabus(
    path: Path,
    *,
    llm: LLMClient | None = None,
    embedding=None,
    companion: Companion | None = None,
) -> list[StepAudit]:
    """Run all audited pipeline steps on one syllabus file and record metered usage."""
    name = path.name
    pages = [path.read_text(encoding="utf-8")]
    client = llm if llm is not None else get_client()
    live = is_live_client(client)
    results: list[StepAudit] = []

    raw_enc = embedding if embedding is not None else get_embedding_encoder()
    audit_enc = _AuditEmbedding(raw_enc) if raw_enc is not None else None

    # 1. Syllabus parse + document classification
    meter = _AuditMeter(client)
    try:
        draft = preview_syllabus(pages, meter if live else None)
        results.append(
            StepAudit(
                name,
                "parse+classify",
                draft.provider,
                meter.attempts,
                meter.input_tokens,
                meter.output_tokens,
                round(meter.cost_usd, 6),
                draft.fallback_reason,
                f"method={draft.method} weeks={len(draft.parsed.get('weeks', []))}",
            )
        )
        parsed_dict = draft.parsed
    except Exception as exc:  # noqa: BLE001
        results.append(
            StepAudit(
                name,
                "parse+classify",
                "offline",
                meter.attempts,
                meter.input_tokens,
                meter.output_tokens,
                round(meter.cost_usd, 6),
                classify_llm_error(exc),
                "parse failed",
            )
        )
        parsed_dict = {"weeks": [], "outcomes": []}

    # 2. Concept extraction from syllabus (app.concepts.syllabus_concepts)
    meter = _AuditMeter(client)
    concepts = extract_course_concepts(parsed_dict, pages, llm=meter if live else None)
    concepts_provider, concepts_reason = _step_status(
        live, meter, default_uninvoked="step_not_invoked"
    )
    results.append(
        StepAudit(
            name,
            "concepts",
            concepts_provider,
            meter.attempts,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            concepts_reason,
            f"concepts={len(concepts)}",
        )
    )

    # 3. Prerequisite edge extraction (app.roadmap.builder)
    meter = _AuditMeter(client)
    topics = concepts[:8] if concepts else [{"slug": "intro", "title": "Introduction", "week": 1}]
    edges, edges_reason = (
        propose_prerequisites_outcome(meter, topics) if live else ([], "not_configured")
    )
    if not live:
        edges_provider, edges_fallback = "offline", "not_configured"
    elif edges_reason is None and meter.calls > 0:
        edges_provider, edges_fallback = "llm", None
    else:
        edges_provider = "offline"
        edges_fallback = edges_reason or (
            classify_llm_error(meter.last_error) if meter.last_error is not None else "step_not_invoked"
        )
    results.append(
        StepAudit(
            name,
            "edges",
            edges_provider,
            meter.attempts,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            edges_fallback,
            f"strict_edges={len(edges)}",
        )
    )

    # 4. Roadmap generation (app.roadmap.builder wired into generate_roadmap, #329)
    meter = _AuditMeter(client)
    built_roadmap = build_roadmap(topics, llm=meter if live else None)
    if not live:
        rm_provider, rm_reason = "offline", "not_configured"
    elif built_roadmap.prereq_fallback_reason is not None:
        rm_provider, rm_reason = "offline", built_roadmap.prereq_fallback_reason
    else:
        rm_provider, rm_reason = _step_status(live, meter, default_uninvoked="step_not_invoked")
    results.append(
        StepAudit(
            name,
            "roadmap",
            rm_provider,
            meter.attempts,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            rm_reason,
            f"nodes={len(built_roadmap.nodes)} edges={len(built_roadmap.edges)}",
        )
    )

    # 5. Taxonomy tagging on an ambiguous title that forces LLM disambiguation
    meter = _AuditMeter(client)
    tags = tag_node(
        {"title": "Spectral Graph Partitioning"},
        course="",
        llm=meter if live else None,
    )
    used_llm_tag = any(t.method == "llm" for t in tags)
    if live and used_llm_tag:
        tax_provider, tax_reason = "llm", None
    elif not live:
        tax_provider, tax_reason = "offline", "not_configured"
    elif meter.last_error is not None:
        tax_provider, tax_reason = "offline", classify_llm_error(meter.last_error)
    elif meter.invalid_json_calls > 0 and meter.valid_json_calls == 0:
        tax_provider, tax_reason = "offline", "invalid_json"
    else:
        tax_provider, tax_reason = "offline", "rule_or_vector_fallback"
    results.append(
        StepAudit(
            name,
            "taxonomy",
            tax_provider,
            meter.attempts,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            tax_reason,
            f"tags={[f'{t.subject_id}:{t.method}' for t in tags]}",
        )
    )

    # 6. Material page->node matching (app.materials.mapping + segmenter)
    meter = _AuditMeter(client)
    mat_nodes = [
        MaterialNode("n1", topics[0]["title"]),
        MaterialNode("n2", topics[-1]["title"] if len(topics) > 1 else "Advanced Topics"),
    ]
    mat_pages = [
        "Introduction overview and motivation slides without direct topic keywords.",
        "Worked case study covering core analysis steps and exercises.",
    ]
    matches = map_pages(mat_pages, mat_nodes, embedding=audit_enc, llm=meter if live else None)
    mat_provider, mat_reason = _step_status(live, meter, default_uninvoked="deterministic_match")
    results.append(
        StepAudit(
            name,
            "material_matching",
            mat_provider,
            meter.attempts,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            mat_reason,
            f"matches={len(matches)}",
        )
    )

    # 7. Resource vetting judge (app.vetting.judge)
    meter = _AuditMeter(client)
    sample_pages = _sample_course_pages(topics[0]["title"])
    sample_page = sample_pages[0]["text"]
    if live:
        verdict, judge_reason = judge_outcome(
            meter, sample_page, title=topics[0]["title"], level="university"
        )
        judge_note = f"relevance={verdict.relevance:.2f}"
        if judge_reason is None and meter.invalid_json_calls > 0 and meter.valid_json_calls == 0:
            judge_reason = "invalid_json"
        if judge_reason is None and meter.calls > 0:
            judge_provider, judge_fallback = "llm", None
        else:
            judge_provider = "offline"
            judge_fallback = judge_reason or (
                classify_llm_error(meter.last_error) if meter.last_error is not None else "step_not_invoked"
            )
    else:
        judge_note = "skipped offline"
        judge_provider, judge_fallback = "offline", "not_configured"
    results.append(
        StepAudit(
            name,
            "resources_judge",
            judge_provider,
            meter.attempts,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            judge_fallback,
            judge_note,
        )
    )

    # 8. Placement (deterministic by design)
    results.append(
        StepAudit(
            name,
            "placement",
            "offline",
            0,
            0,
            0,
            0.0,
            "deterministic_by_design",
            "binary-search DAG over verified exercise bank (goal engine is #330)",
        )
    )

    # 9a. Node Q&A (/ask)
    meter = _AuditMeter(client)
    qa = answer_question(
        "Which stakeholders does problem framing identify?",
        sample_pages,
        llm=meter,
    )
    results.append(
        StepAudit(
            name,
            "qa_ask",
            qa.provider,
            meter.attempts,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            qa.fallback_reason,
            f"found={qa.found} citations={len(qa.citations)}",
        )
    )

    # 9b. Exercise hints (/hints - deterministic anti-leak policy)
    hint_obj = type("Ex", (), {"location": "Exercise 1", "answer": "Stakeholders", "solution_ref": None})()
    hint_res = exercise_hint(
        hint_obj,
        {"title": "Lecture01.txt", "page": 1},
        level=1,
        graded=False,
        attempts=[],
        concept=topics[0]["title"],
    )
    results.append(
        StepAudit(
            name,
            "qa_hints",
            "offline",
            0,
            0,
            0,
            0.0,
            "deterministic_by_design",
            f"level={hint_res.level} anti-leak deterministic ladder",
        )
    )

    # 10. Companion chat (separate COMPANION_LLM_* config)
    comp = companion
    if comp is None:
        api_key = os.getenv("COMPANION_LLM_API_KEY", "").strip()
        model = os.getenv("COMPANION_LLM_MODEL", "").strip()
        base_url = os.getenv("COMPANION_LLM_BASE_URL", "https://api.openai.com/v1")
        comp = Companion(ChatProvider(base_url, api_key, model, 20.0) if api_key and model else None)
    ctx = CompanionContext(
        name="Audit Learner",
        timezone="UTC",
        mood="neutral",
        mode="buddy",
        personality="warm",
        weekly_progress={
            "completed_minutes": 90,
            "planned_minutes": 180,
            "completed_tasks": 2,
            "total_tasks": 4,
            "missed_sessions": 0,
            "completion_percent": 50,
        },
    )
    reply = comp.reply(ctx, "How am I doing this week?")
    provider_attempted = comp.provider is not None and reply.fallback_reason not in {
        "not_configured",
        "mina_scope",
        "mina_greeting",
    }
    if reply.provider == "llm" or provider_attempted:
        comp_calls = 1
        comp_in = reply.input_tokens
        comp_out = reply.output_tokens
        comp_cost = round(reply.cost_usd, 6) if reply.cost_usd is not None else None
    else:
        comp_calls = 0
        comp_in = 0
        comp_out = 0
        comp_cost = 0.0
    results.append(
        StepAudit(
            name,
            "companion",
            reply.provider,
            comp_calls,
            comp_in,
            comp_out,
            comp_cost,
            reply.fallback_reason,
            "uses COMPANION_LLM_API_KEY + COMPANION_LLM_MODEL (separate from LLM_API_KEY)",
        )
    )

    # 11. Embeddings (get_embedding_encoder)
    if audit_enc is None:
        emb_provider = "offline"
        emb_calls = 0
        emb_reason = "embedding_model_unset" if live_llm_configured() else "not_configured"
        emb_note = "sha256-word-bigram-256-v1"
    else:
        if audit_enc.calls == 0 and audit_enc.last_error is None:
            try:
                audit_enc.prepare([topics[0]["title"]])
                audit_enc.encode(topics[0]["title"])
            except Exception as exc:  # noqa: BLE001
                audit_enc.last_error = exc
        if audit_enc.last_error is None and audit_enc.encoded > 0:
            emb_provider = "llm"
            emb_calls = max(audit_enc.calls, 1)
            emb_reason = None
            emb_note = f"{audit_enc.model} (encoded={audit_enc.encoded})"
        else:
            emb_provider = "offline"
            emb_calls = audit_enc.calls
            emb_reason = (
                classify_llm_error(audit_enc.last_error)
                if audit_enc.last_error is not None
                else "provider_unavailable"
            )
            err_label = (
                type(audit_enc.last_error).__name__ if audit_enc.last_error is not None else "no_vectors"
            )
            emb_note = f"{audit_enc.model} ({err_label})"
    results.append(
        StepAudit(
            name,
            "embeddings",
            emb_provider,
            emb_calls,
            None if emb_provider == "llm" else 0,
            None if emb_provider == "llm" else 0,
            None if emb_provider == "llm" else 0.0,
            emb_reason,
            emb_note,
        )
    )

    return results


def audit_pipeline(
    syllabi: tuple[Path, ...] = DEFAULT_SYLLABI,
    *,
    llm: LLMClient | None = None,
    embedding=None,
    companion: Companion | None = None,
) -> list[StepAudit]:
    rows: list[StepAudit] = []
    for syllabus in syllabi:
        rows.extend(audit_syllabus(syllabus, llm=llm, embedding=embedding, companion=companion))
    return rows


def format_markdown(rows: list[StepAudit]) -> str:
    lines = [
        f"# LLM vs Offline Pipeline Audit ({datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')})",
        "",
        "| Syllabus | Step | Provider | Calls | In tokens | Out tokens | Cost (USD) | Fallback reason | Notes |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |",
    ]
    for r in rows:
        in_tok = str(r.input_tokens) if r.input_tokens is not None else "n/a"
        out_tok = str(r.output_tokens) if r.output_tokens is not None else "n/a"
        cost = f"{r.cost_usd:.6f}" if r.cost_usd is not None else "n/a"
        lines.append(
            f"| `{r.syllabus}` | `{r.step}` | `{r.provider}` | {r.calls} | "
            f"{in_tok} | {out_tok} | {cost} | "
            f"`{r.fallback_reason or '—'}` | {r.notes} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    parser.add_argument(
        "--syllabi",
        nargs="*",
        type=Path,
        default=list(DEFAULT_SYLLABI),
        help="Syllabus text files to audit (default: 3 benchmark syllabi)",
    )
    args = parser.parse_args(argv)
    rows = audit_pipeline(tuple(args.syllabi))
    if args.json:
        print(json.dumps([asdict(r) for r in rows], indent=2))
    else:
        print(format_markdown(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
