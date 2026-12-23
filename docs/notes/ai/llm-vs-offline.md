# AI Pipeline Audit: Live LLM vs. Offline Execution (`#327`)

- **Date:** 2026-12-04
- **Branch / Issue:** `ai-thinh/327-llm-audit` · [Issue #327](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/327) · Epic [#313](https://github.com/Rokieroo/Group04-CS252-VirtualAssistant/issues/313)
- **Audit Runner:** `python eval/run_llm_audit.py`

## 1. End-to-End Pipeline Matrix (All 11 Steps)

| # | Pipeline Step | Domain Module & Function | API / Worker Entry Point | Live LLM Trigger Condition | Offline Fallback Behavior | Wired to API? | Response Telemetry (`provider` / `fallback_reason`) | Notes / Follow-Up |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | **`parse`** (Syllabus) | `app.syllabus.preview.preview_syllabus` → `app.syllabus.extract.extract_syllabus` | `POST /api/v1/courses/{course_id}/syllabus:parse` (`routes_core.py`) | Auto-enabled when `use_llm` is omitted (`None`) and `LLM_PROVIDER=gemini` + `LLM_API_KEY` are set, or when `use_llm=true`; passes anchor signature gate | `_line_extract` deterministic parser; explicit `use_llm=false` logs `llm_fallback` warning when live key is set | **Yes** | **Yes** (`provider`, `fallback_reason`) | Regex signature gate (`#258`) and 3-type classifier move to `#328`. |
| 2 | **`classify` & visuals** | `extract_syllabus` (`document_kind`: `syllabus\|lecture_slides\|other`); `app.concepts.visual.read_visuals` | `POST /api/v1/courses/{course_id}/syllabus:parse`; `POST /api/v1/courses/{course_id}/sources` (`routes_courses.py`) | `document_kind` runs inside live syllabus parse; `read_visuals` invokes `get_vision_client()` on PDF/image uploads when live client is configured | `read_visuals` keeps previous/empty notes and emits `llm_fallback` warning on error; non-PDF uploads report `fallback_reason="not_applicable"` | **Partial** | **Yes** (`UploadOut.provider`, `fallback_reason`) | 3-type material classifier (`detailed_weekly`, `outcomes_or_topics`, `program_curriculum`) + GDPT THPT is `#328`. |
| 3 | **`concepts`** | `app.concepts.from_pages.extract_concepts` (slide decks); `app.concepts.syllabus_concepts.extract_course_concepts` (syllabi) | `POST /api/v1/courses/{course_id}/concepts:propose` (`routes_courses.py`) | `concepts:propose` invokes `get_client()`; `extract_course_concepts` skips `FakeLLM` (`syllabus_concepts.py:186`) | `concepts:propose` returns `503` if all chunks fail; `extract_course_concepts` keeps deterministic schedule/CLO extraction | **Slide decks only** (`syllabus_concepts` unwired) | **Yes** (`ConceptGraphOut.provider`, `fallback_reason`) | Wiring `extract_course_concepts` into roadmap generation is `#329`. |
| 4 | **`edges`** (Prerequisites) | `app.roadmap.builder.propose_prerequisites` (`prereq_v1.txt`) vs `roadmap_repository.persist_generated_edges` | `POST /api/v1/courses/{course_id}/roadmap:generate` (`routes_core.py`) | `builder.py` calls `llm.complete(...)` when invoked directly, **but** `routes_core.py` calls `persist_generated_edges` (legacy `prereqs` table + `week_order` only) | `builder.py` falls back to week-order edges and logs `llm_fallback` on provider error | **No** (unwired in API) | **Yes** (surfaced on `RoadmapOut` as `fallback_reason="builder_not_wired"`) | Root cause of "mechanical week-order roadmap"; wiring `builder.py` + cross-course edges is `#329`. |
| 5 | **`roadmap`** (Generation) | `syllabus_repository.syllabus_specs` + `app.roadmap.nodes.link` | `POST /api/v1/courses/{course_id}/roadmap:generate` (`routes_core.py`) | Never calls LLM today | Always deterministic from confirmed syllabus specs; logs `llm_fallback step=roadmap_generate reason=builder_not_wired` when live key is set | **Offline only** | **Yes** (`RoadmapOut.provider`, `fallback_reason`) | LLM builder wiring is `#329`; AI weekly personalization is `#331`. |
| 6 | **`resources / matching`** | `app.finder.find_resources` → `app.vetting.judge.judge` (metered via `MeteredLLM` → `costs.py`); `app.materials.mapping.map_pages` → `app.materials.segmenter.segment` | Worker jobs `search_resources` (`resources.py`) & `map_materials` (`material_repository.py`) | `search_resources` runs `MeteredLLM(get_client())` when catalog coverage is insufficient; `map_materials` invokes `segment()` when `can_invoke_llm(llm)` and any page confidence `< 0.6` | `judge()` returns `FAILED` (relevance `0.0`) + logs `llm_fallback`; `segment()` preserves BM25/HMM matches + logs `llm_fallback` | **Yes** (background worker) | Logged in `resource_searches` / `costs.py` + `llm_fallback` warnings | `map_materials` now skips unscripted `FakeLLM()` and passes live `llm` into `tag_pages()`. |
| 7 | **`taxonomy`** (Subject Tagging) | `app.catalog.taxonomy._tags`, `_asked`, `tag_node`, `tag_resource`, `tag_records` | `catalog_repository.refresh_node_sources` (`routes_core.py`, `resources.py`), `material_repository.tag_pages`, `devcli/ai.py` | Invokes `_asked(llm, ...)` only when all rule + vector tags stay below `0.6` (`needs_review`) and `can_invoke_llm(llm)` is `True` | Rules (`rule:title`, `rule:text`, `rule:course`) → cosine vector (`embedding` or `lexical_embedding`) → `unclassified:review (0.3)` + `llm_fallback` warning on error | **Yes (fixed in `#327`)** | Persisted via `method="llm"` vs `"rule:*"` / `"lexical_embedding"` + `llm_fallback` warnings | Previously dead in API because `refresh_node_sources` and `tag_pages` omitted `llm`, and `tag_node` lacked `llm=`. |
| 8 | **`placement`** | `app.roadmap.placement` (`placement_repository.py`) | `POST /api/v1/roadmaps/{id}/placement`, `POST /api/v1/placements/{id}/answers` | None (pure deterministic binary search over DAG + verified exercise bank) | Always deterministic (`offline`, `deterministic_by_design`) | **Yes** (deterministic by design) | Deterministic by design | Goal-first LLM diagnostic engine is `#330`. |
| 9 | **`QA / hints`** | `app.qa.answer.answer_question` (`/ask`); `app.qa.hints.exercise_hint` (`/hints`) | `POST /api/v1/roadmap-nodes/{node_id}/ask`, `POST .../hints` (`routes_learning.py`) | `/ask` calls `get_client()` when BM25 top hit coverage `>= 0.4` and `can_invoke_llm(client)`; `/hints` is pure deterministic (anti-leak policy) | `/ask` falls back to top extractive sentence with exact `fallback_reason` (`not_configured`, `not_found`, `provider_rate_limit`, `provider_timeout`, `provider_unavailable`, `invalid_json`, `ungrounded_citation`) + `llm_fallback` warning | **Yes** | **Yes** (`AnswerOut.provider`, `fallback_reason`); `/hints` is deterministic by design | Fixed silent fallback and wasted `FakeLLM()` calls in `answer_question`. |
| 10 | **`companion`** (Mina) | `app.companion.chat.Companion.reply` (`ChatProvider`) | `POST /api/v1/ai/chat` (`routes_ai.py` → `services.py`) | Requires **separate** `COMPANION_LLM_API_KEY` + `COMPANION_LLM_MODEL` (+ `COMPANION_LLM_BASE_URL`), independent of `LLM_PROVIDER=gemini`/`LLM_API_KEY` | Explicit `CompanionReply(provider="offline", fallback_reason="not_configured" \| "provider_unavailable" \| "crisis_intervention")`; raises `503` when `require_live=True` or `girlfriend` mode | **Yes** | **Yes** (`ChatOut.provider`, `fallback_reason`) | Note: setting only `LLM_API_KEY` does **not** activate Companion; `ChatProvider` bypasses `MeteredLLM`. |
| 11 | **`embeddings`** | `app.llm.embeddings.get_embedding_encoder` (`GeminiEmbeddingEncoder`) | `catalog_repository.refresh_node_sources`, `material_repository.map_materials`, `devcli/ai.py` | Requires **all three**: `LLM_PROVIDER=gemini` **and** `LLM_API_KEY` **and** `EMBEDDING_MODEL=gemini-embedding-001` | Falls back to 256-dim SHA-256 lexical hash (`sha256-word-bigram-256-v1`); now logs `llm_fallback step=embeddings reason=embedding_model_unset` if Gemini key is set without `EMBEDDING_MODEL` | **Yes** | Stored in `catalog_embeddings.model` + `llm_fallback` warnings | `.env.example` leaves `EMBEDDING_MODEL` empty by default, causing silent lexical fallback unless explicitly set. |

---

## 2. Key Gaps Fixed in `#327`

1. **Shared telemetry & structured live-fallback warnings (`src/app/llm/telemetry.py`):**
   - Added `is_live_client()`, `can_invoke_llm()`, `live_llm_configured()`, `classify_llm_error()`, and `warn_live_fallback()`.
   - Whenever `LLM_PROVIDER != "fake"` and `LLM_API_KEY` is non-empty, any silent drop to offline emits:
     `WARNING app.llm llm_fallback step=<step> reason=<reason> configured_provider=<provider> ...`
2. **Taxonomy & matching LLM wiring (`taxonomy.py`, `catalog_repository.py`, `material_repository.py`):**
   - Added `llm=` parameter to `tag_node()`.
   - Wired `get_client()` (gated by `can_invoke_llm`) into `refresh_node_sources()` and `tag_pages()` so low-confidence nodes and pages invoke the LLM tagger instead of staying `unclassified:review`.
   - Stopped invoking unscripted `FakeLLM()` wastefully on optional enrichment paths (`taxonomy`, `materials/mapping`, `qa/answer`, `routes_courses.upload_source`).
3. **Syllabus parse auto-LLM when configured (`routes_core.py`, `schemas.py`, `preview.py`):**
   - Changed `SyllabusParseIn.use_llm` default from `False` to `None` (auto-uses live LLM when `LLM_PROVIDER=gemini` + `LLM_API_KEY` are configured; stays offline when `LLM_PROVIDER=fake` or when `use_llm=false` is explicitly sent).
   - Fixed `SyllabusPreview` so `FakeLLM` never reports `provider="llm"`.
4. **Additive `provider` + `fallback_reason` across main endpoints:**
   - Added `provider: "llm" | "offline"` and `fallback_reason: str | None` to `POST /courses/{id}/syllabus:parse`, `POST /courses/{id}/sources` (`UploadOut`), `POST /courses/{id}/concepts:propose` (`ConceptGraphOut`), `POST /courses/{id}/roadmap:generate` (`RoadmapOut`), and `POST /roadmap-nodes/{id}/ask` (`AnswerOut`), synced into `docs/openapi.json` and `ui/src/demo-data/course.json`.
5. **Silent `EMBEDDING_MODEL` trap:**
   - `get_embedding_encoder()` now emits `llm_fallback step=embeddings reason=embedding_model_unset` when a live Gemini key is configured without `EMBEDDING_MODEL=gemini-embedding-001`.

---

## 3. Standardized `fallback_reason` Taxonomy

| `fallback_reason` | Meaning |
| :--- | :--- |
| `not_configured` | `LLM_PROVIDER=fake` or API key not set |
| `fake_provider` | Scripted `FakeLLM` test double used (not a live vendor) |
| `opt_in_disabled` | Live key is set, but caller explicitly passed `use_llm=false` |
| `not_applicable` | Non-PDF/image upload where vision pass does not apply |
| `builder_not_wired` | Live key is set, but `routes_core.generate_roadmap` awaits `#329` wiring |
| `deterministic_by_design` | Step intentionally avoids LLM (placement DAG, anti-leak hint ladder) |
| `embedding_model_unset` | Live Gemini key is set, but `EMBEDDING_MODEL != gemini-embedding-001` |
| `not_found` | BM25 retrieval coverage `< 0.4`; no LLM call made |
| `provider_rate_limit` | Vendor HTTP `429` / quota exceeded |
| `provider_timeout` | Vendor request timed out |
| `provider_unavailable` | Vendor HTTP `5xx`, network error, or missing model (`404`) |
| `invalid_json` | Model returned malformed JSON or empty required answer |
| `ungrounded_citation` | Model answer had no verbatim citation surviving verification |
| `crisis_intervention` | Companion safety guardrail bypassed LLM |

---

## 4. 3-Syllabus Metered Audit Runs (`eval/run_llm_audit.py`)

Audited syllabi:
1. `eval/syllabus/01_csc10014_problem_framing.txt`
2. `eval/syllabus/02_cs102_database_systems.txt`
3. `eval/syllabus/03_cs201_data_structures.txt`

### Offline Baseline (`LLM_PROVIDER=fake` — verified in CI & local `.env` with no live key)
All 12 audited steps across all 3 syllabi execute cleanly with `0` unexpected calls (`calls=0`, `cost_usd=0.000000`) and report explicit `provider="offline"` + exact `fallback_reason` (`not_configured` or `deterministic_by_design`).

### Reproducing Live Metered Run (Requires Real Provider Key)
Local environment during `#327` had no `LLM_API_KEY` configured. To record live Gemini token counts and costs across the 3 syllabi:

```bash
LLM_PROVIDER=gemini \
LLM_API_KEY="<your-gemini-key>" \
EMBEDDING_MODEL="gemini-embedding-001" \
python eval/run_llm_audit.py
```

Expected with a live key:
- `parse+classify`, `concepts`, `edges`, `taxonomy`, `material_matching`, `resources_judge`, `qa_ask`, `embeddings`: `provider="llm"`, `calls >= 1` (except `embeddings`, which uses `GeminiEmbeddingEncoder`), `fallback_reason=None`.
- `roadmap`: `provider="offline"`, `fallback_reason="builder_not_wired"` (until `#329`).
- `placement`, `qa_hints`: `provider="offline"`, `fallback_reason="deterministic_by_design"`.
- `companion`: `provider="llm"` when `COMPANION_LLM_API_KEY` + `COMPANION_LLM_MODEL` are also set, otherwise `provider="offline"`, `fallback_reason="not_configured"`. With `COMPANION_LLM_BACKUP_*` (and `COMPANION_LLM_BACKUP2_*`) set, a failed main model is followed by each backup in turn, and only all of them failing gives `fallback_reason="provider_unavailable"`.

---

## 5. Handoff Notes for Sprint 1–2 AI Tickets

- **`#328` (3-Type Classifier):** Replace 2-type `document_kind` + remove blocking regex pre-gate (`preview.py:511-516` & `extract.py:103`) while keeping `provider`/`fallback_reason`.
- **`#329` (Cross-Course Graph & `builder.py` Wiring):** Wire `extract_course_concepts` + `app.roadmap.builder` + `persist_built_edges` into `routes_core.generate_roadmap`, flipping `RoadmapOut.provider` from `"offline" / "builder_not_wired"` to `"llm"` when live LLM succeeds.
- **`#330` (Goal Engine):** Reuse `placement_repository` + emit `provider`/`fallback_reason` on diagnostic endpoints.
- **`#331` (Roadmap Personalization):** Emit `provider`/`fallback_reason` on `roadmap:propose`.
- **`#332` (ADR-004 Option B Formative Assessments):** Enforce verbatim `source_page` + `quote` verification and report `ungrounded_citation` / `warn_live_fallback` when generated items fail grounding checks.
