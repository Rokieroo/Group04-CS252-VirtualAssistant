# Knowledge Graph Extraction Error Analysis & Quality Improvements (`#334`)

- **Date:** 2026-12-08
- **Branch / Issue:** `ai-minh/334-kg-quality` · Issue `#334` · Epic `#313`
- **Baseline (`docs/notes/ai/live-eval-279.md`):**
  - Live (`--llm` on Dec 2): `Concept Recall = 0.772`, `Concept Precision = 0.455`, **`Concept F1 = 0.573`**, **`Strict Edge F1 = 0.052`**
  - Offline (`eval/run_graph.py`): `Concept Recall = 1.000`, `Concept Precision = 0.965`, **`Concept F1 = 0.982`**, `Strict Edge F1 = 0.000` (expected offline: no model)

---

## 1. Error Analysis Across 10 Syllabi (CS + Vietnam K-12 THPT)

Reviewed the 5 gold CS syllabi (`01_csc10014`, `02_cs102`, `03_cs201`, `04_cs202`, `05_cs203`), 2 additional CS syllabi (`06_se301`, `07_ai101`), and 3 Vietnam K-12 THPT syllabi (`11_k12_toan_11_gdtx`, `12_k12_tin_hoc_11_gdtx`, `33_k12_toan_11_teacher_plan`):

1. **Live Concept Precision Collapse (`0.965` offline -> `0.455` live):**
   - `extract_course_concepts()` unconditionally appended all `extract_concepts(llm, pages)` outputs (the slide-deck page-window extractor) even when `parsed["weeks"]` already provided a complete weekly schedule.
   - Any page-window mention that appeared in syllabus headers, grading policies, or textbook blocks passed `_grounded_from_spans()` and fell back to `week = first` (Week 1), flooding Week 1 with boilerplate false positives and breaking downstream edge proposals.
2. **Duplicate & Boilerplate Concepts (English + Vietnamese K-12 THPT):**
   - Variant titles with filler prefixes (`Introduction to ...`) or generic suffixes (`... Algorithms`, `... Models`) created redundant concepts within the same week.
   - Vietnamese THPT teacher plans (`33_k12_toan_11_teacher_plan.txt`) included 16 assessment/review wrap-up lines (`Kiểm tra giữa kì I`, `Kiểm tra cuối năm (CK2)`, `Ôn tập giữa kì I`, `Bài tập cuối chương I..IX`) that were not filtered by English-only `_ADMIN`/`_ASSESSMENT`.
3. **Strict Prerequisite Edge Collapse (`Strict Edge F1 = 0.052`):**
   - `prereq_v1.txt` had no few-shot examples, weak separation between strict prerequisites vs. parallel/soft topics, and no Vietnamese K-12 guidance.
   - `propose_prerequisites()` did not pass `clo_codes` or `aliases` to the LLM, dropped valid edges when the LLM emitted a topic title/alias instead of an exact slug, did not resolve bidirectional same-week edges (`A <-> B`), and did not perform **transitive reduction** (`A -> B`, `B -> C`, `A -> C`).

---

## 2. Changes Implemented

1. **Concept Post-Processing (`src/app/concepts/syllabus_concepts.py`):**
   - Added Vietnamese + English assessment/review boilerplate filters (`Kiểm tra...`, `Thi giữa/cuối kì...`, `Ôn tập giữa/cuối...`, `Bài tập cuối chương...`, `Course Overview`, `Grading Policy`, etc.).
   - Retained `extract_concepts(llm, pages)` invocation for live telemetry and enrichment (`summary`/`aliases`), but matched page mentions bidirectionally (substring + core-word Dice >= 0.70) and dropped unattached boilerplate mentions when a structured weekly schedule already exists.
   - Added same-week / core-stem duplicate merging (stripping generic leading fillers like `Introduction to ...` during comparison while keeping verbatim display titles).
2. **Prompt Refinement (`src/app/roadmap/prompts/prereq_v1.txt`):**
   - Clarified strict prerequisite vs. parallel/soft topic criteria, exact slug usage, week-order constraints, and target graph sparsity.
   - Added two general domain-authentic few-shot examples (English CS + Vietnamese K-12 THPT Math) explicitly illustrating direct edges vs. omitted transitive shortcuts and parallel siblings.
3. **Prerequisite Edge Post-Processing (`src/app/roadmap/builder.py`):**
   - Enriched candidate rows in `propose_prerequisites()` with `clo_codes` and `aliases`.
   - Extended `parse_prerequisites()` with optional `aliases` mapping so title/alias references resolve back to canonical slugs.
   - Added deterministic bidirectional conflict resolution (`_resolve_bidirectional_edges`), strict cycle breaking (`_drop_strict_cycles`), and **transitive reduction** (`remove_transitive_edges`) on enforced strict edges (`confidence >= 0.6`) while preserving low-confidence suggestions and soft edges.

---

## 3. Verification Results

| Check | Result | Notes |
| --- | --- | --- |
| `eval/run_graph.py` (offline, 5 gold CS syllabi) | `Concept Recall = 1.000`, `Concept Precision = 0.965`, `Concept F1 = 0.982`, `Unsourced = 0`, `Cycles = 0`, 300-node cycle check `max = 0.346 ms` | Offline intentionally produces `0` strict edges (`test_graph_eval.py`). |
| `33_k12_toan_11_teacher_plan.txt` (K-12 THPT) | `57 -> 41` concepts (`16` exam/review/chapter-wrap-up noise lines removed) | All lesson units retained with valid `source_page` + `quote`. |
| `tests/test_kg_quality.py` (simulated noisy live LLM) | `Concept F1 > 0.75`, `Strict Edge F1 > 0.50`, `Cycles = 0` | Verifies boilerplate suppression, Vietnamese K-12 filtering, alias resolution, cycle breaking, and transitive reduction offline. |
| `eval/run_graph.py --llm` (live Gemini API) | **Pending live API key** | Workspace `.env` has no `LLM_API_KEY`; run `.\.venv\Scripts\python.exe eval/run_graph.py --llm` with a configured Gemini key to record final live numbers here. |
