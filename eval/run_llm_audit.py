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
    MeteredLLM,
    get_client,
    is_live_client,
    live_llm_configured,
)
from app.llm.embeddings import get_embedding_encoder
from app.materials import Node as MaterialNode
from app.materials import map_pages
from app.qa import answer_question, exercise_hint
from app.roadmap.builder import build_roadmap, propose_prerequisites
from app.syllabus.preview import preview_syllabus
from app.vetting.judge import judge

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
    input_tokens: int
    output_tokens: int
    cost_usd: float
    fallback_reason: str | None
    notes: str = ""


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

    # 1. Syllabus parse + document classification
    meter = MeteredLLM(client)
    try:
        draft = preview_syllabus(pages, meter if live else None)
        results.append(
            StepAudit(
                name,
                "parse+classify",
                draft.provider,
                meter.calls,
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
                meter.calls,
                meter.input_tokens,
                meter.output_tokens,
                round(meter.cost_usd, 6),
                type(exc).__name__,
                "parse failed",
            )
        )
        parsed_dict = {"weeks": [], "outcomes": []}

    # 2. Concept extraction from syllabus (app.concepts.syllabus_concepts)
    meter = MeteredLLM(client)
    concepts = extract_course_concepts(parsed_dict, pages, llm=meter if live else None)
    results.append(
        StepAudit(
            name,
            "concepts",
            "llm" if live and meter.calls > 0 else "offline",
            meter.calls,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            None if live and meter.calls > 0 else "not_configured",
            f"concepts={len(concepts)} (API generate_roadmap still unwired -> #329)",
        )
    )

    # 3. Prerequisite edge extraction (app.roadmap.builder)
    meter = MeteredLLM(client)
    topics = concepts[:8] if concepts else [{"slug": "intro", "title": "Introduction", "week": 1}]
    edges = propose_prerequisites(meter, topics) if live else []
    results.append(
        StepAudit(
            name,
            "edges",
            "llm" if live and meter.calls > 0 else "offline",
            meter.calls,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            None if live and meter.calls > 0 else ("not_configured" if not live else "builder_not_wired"),
            f"strict_edges={len(edges)} (API generate_roadmap still uses week_order -> #329)",
        )
    )

    # 4. Roadmap generation (app.roadmap.builder wired into generate_roadmap, #329)
    meter = MeteredLLM(client)
    built_roadmap = build_roadmap(topics, llm=meter if live else None)
    results.append(
        StepAudit(
            name,
            "roadmap",
            "llm" if live and meter.calls > 0 else "offline",
            meter.calls,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            None if live and meter.calls > 0 else "not_configured",
            f"nodes={len(built_roadmap.nodes)} edges={len(built_roadmap.edges)}",
        )
    )

    # 5. Taxonomy tagging on an ambiguous title that forces LLM disambiguation
    meter = MeteredLLM(client)
    tags = tag_node(
        {"title": "Studio Zonal Seminar"},
        course="",
        llm=meter if live else None,
    )
    used_llm_tag = any(t.method == "llm" for t in tags)
    results.append(
        StepAudit(
            name,
            "taxonomy",
            "llm" if live and used_llm_tag else "offline",
            meter.calls,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            None if (live and used_llm_tag) else ("not_configured" if not live else "rule_or_vector_fallback"),
            f"tags={[f'{t.subject_id}:{t.method}' for t in tags]}",
        )
    )

    # 6. Material page->node matching (app.materials.mapping + segmenter)
    meter = MeteredLLM(client)
    mat_nodes = [
        MaterialNode("n1", topics[0]["title"]),
        MaterialNode("n2", topics[-1]["title"] if len(topics) > 1 else "Advanced Topics"),
    ]
    mat_pages = [
        "Introduction overview and motivation slides without direct topic keywords.",
        "Worked case study covering core analysis steps and exercises.",
    ]
    matches = map_pages(mat_pages, mat_nodes, embedding=embedding, llm=meter if live else None)
    results.append(
        StepAudit(
            name,
            "material_matching",
            "llm" if live and meter.calls > 0 else "offline",
            meter.calls,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            None if (live and meter.calls > 0) else "not_configured",
            f"matches={len(matches)}",
        )
    )

    # 7. Resource vetting judge (app.vetting.judge)
    meter = MeteredLLM(client)
    sample_pages = _sample_course_pages(topics[0]["title"])
    sample_page = sample_pages[0]["text"]
    if live:
        verdict = judge(meter, sample_page, title=topics[0]["title"], level="university")
        judge_note = f"relevance={verdict.relevance:.2f}"
    else:
        judge_note = "skipped offline"
    results.append(
        StepAudit(
            name,
            "resources_judge",
            "llm" if live and meter.calls > 0 else "offline",
            meter.calls,
            meter.input_tokens,
            meter.output_tokens,
            round(meter.cost_usd, 6),
            None if (live and meter.calls > 0) else "not_configured",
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
    meter = MeteredLLM(client)
    qa = answer_question(
        "Which stakeholders does problem framing identify?",
        sample_pages,
        llm=meter if live else None,
    )
    results.append(
        StepAudit(
            name,
            "qa_ask",
            qa.provider,
            meter.calls,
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
    results.append(
        StepAudit(
            name,
            "companion",
            reply.provider,
            1 if reply.provider == "llm" else 0,
            0,
            0,
            0.0,
            reply.fallback_reason,
            "uses COMPANION_LLM_API_KEY + COMPANION_LLM_MODEL (separate from LLM_API_KEY)",
        )
    )

    # 11. Embeddings (get_embedding_encoder)
    enc = embedding if embedding is not None else get_embedding_encoder()
    emb_provider = "llm" if enc is not None else "offline"
    emb_reason = (
        None
        if enc is not None
        else ("embedding_model_unset" if live_llm_configured() else "not_configured")
    )
    results.append(
        StepAudit(
            name,
            "embeddings",
            emb_provider,
            0,
            0,
            0,
            0.0,
            emb_reason,
            getattr(enc, "model", "sha256-word-bigram-256-v1"),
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
        lines.append(
            f"| `{r.syllabus}` | `{r.step}` | `{r.provider}` | {r.calls} | "
            f"{r.input_tokens} | {r.output_tokens} | {r.cost_usd:.6f} | "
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
