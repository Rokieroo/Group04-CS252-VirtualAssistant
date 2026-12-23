# Pathly Comprehensive System Audit & Validation Report

> **Audited Commit:** `c75e90a9` (`origin/main`, post-PRs `#664`–`#668`)  
> **Audit Date:** 2026-12-23  
> **Repository:** `Rokieroo/Group04-CS252-VirtualAssistant` (Pathly v0.5 / API v0.3.0)  
> **Validation Scope:** Live codebase inspection, exact GitHub Issue/PR ledger, local lint/unit/build/eval execution, and local SQLite WAL API latency micro-benchmarking.

---

## 1. Executive Summary & Validation Scorecard

Pathly has evolved into a mature, well-tested study assistant platform covering two entry paths (Goal-first and Syllabus-first), a two-level roadmap (Program Map + Weekly Path/Knowledge Graph), a verified open-source catalog, own-file flashcard practice & spaced review (FSRS), AI-generated reasoning assessments, and the bilingual Mina companion. At commit `c75e90a9`, the repository spans **1,060 commits**, **377 merged PRs**, **263 closed issues** (**75 closed `bug`-labeled issues**), **8 open issues**, and **0 open PRs**.

### 1.1 Fresh Local Validation Results (`c75e90a9`)

| Check | Command | Result | Key Metrics |
| --- | --- | --- | --- |
| Lint & static invariants | `dev.py qa lint` | **PASS** | `ruff check .` — All checks passed |
| Benchmark fixtures | `dev.py ai benchmark validate` | **PASS** | 39 QA cases, 30 resource stages, 43 syllabus files, 60 exercise cases, 5 KG gold files, red-team fixtures valid |
| Backend full test suite | `pytest -q tests/` | **PASS** | **4,114 passed**, 7 skipped (PostgreSQL-only tests), 11 warnings in 18m31s (1111.24s) |
| Frontend unit tests | `corepack pnpm test` (in `ui/`) | **PASS** *(1 flake under parallel load)* | 726 tests across 71 files; 725/726 passed while full `pytest` saturated CPU; `review.test.tsx` passed **11/11 in 1.44s** on rerun |
| Frontend type-check & build | `corepack pnpm run build` (in `ui/`) | **PASS** | `tsc --noEmit` 0 errors; Vite 7.3.7 built 201 modules in **6.06s** |
| Offline formative difficulty eval | `eval/run_formative_difficulty.py --json` | **PASS** *(with noted caveats)* | EN paraphrase **18/18**, VI paraphrase **10/14**, held-out wrong **2/19** / right **7/9**, fresh wrong **0/15** / right **8/9** |
| Offline exercise grading eval | `eval/run_grading.py` | **PASS** | **95.0%** agreement on 60 cases (target: 85%) |
| GitHub Actions CI (`main` prior head `5ba2a08f`) | `Basic CI` + `UI demo on GitHub Pages` | **PASS** | 3/3 `Basic CI` jobs + 3/3 Pages jobs green |
| Vercel deployment checks (`5ba2a08f`, `#664–#668`) | External Vercel status | **BLOCKED (Quota)** | Hobby plan `api-deployments-free-per-day` (>100 deploys/24h on `vodat2553-4664`) |

> **Note on Environment:** Local `pytest` and latency timings were executed on Windows with SQLite WAL (`LLM_PROVIDER=fake`) and FastAPI `TestClient`. Live PostgreSQL 17 integration is covered by GitHub Actions (`PostgreSQL backend integration`), and live Gemini LLM/network latency was not invoked during offline deterministic validation.

### 1.2 Domain Health Scorecard

| Domain | Rating | Summary Assessment |
| --- | --- | --- |
| **UI/UX (Night UI)** | **Good (B+)** | Classic UI cleanly retired (`#651`); Flashcard deck (`#667`) and 1-request `My materials` (`#665`) shipped; dragged down by 4.19 MB uncompressed Mina PNGs (`#644`), ~12 unlabeled progress bars, and unused Mina panel files. |
| **Database & Data Layer** | **Strong (A-)** | 73 tables, 81 indexes, 54 Alembic migrations, PostgreSQL 17 unified (`#664`), least-privilege DB roles, `pg_advisory_xact_lock` (`#657`), SQLite WAL + weak locks (`#650`); lacks `tsvector`/`pgvector` and event-driven worker wakeup. |
| **Security & Safety** | **Strong (A-)** | Argon2id off-loop, SHA-256 opaque sessions, anti-enumeration lockout, SSRF IP-pinning, linear ReDoS scanner (`#639`), 11-bucket DB rate limits, K-12 safeguards, crisis redaction; lacks `HttpOnly` cookie sessions, CSP in Caddy/Vercel, and `/auth/register` rate limiting. |
| **AI Pipeline** | **Good (B+)** | Multi-model fallback for Gemini & Mina (`#663`), 816 verified catalog items, audited 115-entry diagnostic bank (`#658`), strong own-file parsing (`#666`); VI paraphrase grading regression (`#668`), no Vercel OCR, unimplemented `local.py`, and pending live LLM evals. |
| **Latency & Performance** | **Good (B+)** | Fast local API endpoints (p50 **4–31 ms** offline reads, **52–58 ms** Argon2id auth); major wins in `#665` (40–80x -> 1x) & `#639` (ReDoS ~32–47s -> <1s); production gaps: no LLM streaming, 4.19 MB Mina PNGs, 2s DB polling waking Neon, 4.5 MB Vercel edge cap. |
| **Operations & DevOps** | **Needs Attention (C+)** | Strong CI/Docker/Compose hygiene (`#657`, `#664`), but blocked by Vercel Hobby caps (100 deploys/24h, 420 GB-hr/mo daemon limit), untested PG16->17 upgrade runbook, and no APM/error tracking. |

---

## 2. System Architecture & Codebase Inventory

### 2.1 High-Level Architecture

```mermaid
flowchart LR
    Browser["Learner Browser (React 19 Night UI)"]
    Pages["GitHub Pages Demo (Offline Snapshot)"]
    Edge["Caddy Proxy / Vercel Edge"]
    API["FastAPI Backend (src/assistant/backend)"]
    Domain["Pure Domain Logic (src/app - ADR 003)"]
    DB["PostgreSQL 17 / SQLite WAL (73 tables)"]
    Worker["Background Worker (worker.py / Vercel Daemon)"]
    LLM["Gemini API (3.5/3.1 Flash-Lite) & Mina Backup Chain"]
    Search["Catalog + Wiki/OpenStax/OpenAlex + Optional YT/Web"]

    Browser --> Edge
    Edge --> API
    Pages -.-> Browser
    API --> Domain
    API --> DB
    Worker --> DB
    Worker --> Domain
    Domain --> LLM
    Domain --> Search
```

### 2.2 Codebase Size & Inventory (`c75e90a9`)

| Layer | Files | Lines of Code (LOC) | Notes |
| --- | ---: | ---: | --- |
| Python source (`src/`) | 229 | 64,784 | Strict ADR 003 layering verified by `tests/test_layers.py` |
| — Pure domain (`src/app/`) | 159 | 37,044 | 18 subpackages; zero `fastapi`/`starlette` imports |
| — Backend API & workers (`src/assistant/backend/`) | 62 | 26,512 | FastAPI routers, repositories, jobs, rate limits, auth |
| — Dev/QA CLI (`src/devcli/`) | 8 | 1,228 | `qa lint`, `qa test`, `devops ci`, `ai benchmark`, conventions |
| Python tests (`tests/`) | 176 | 65,579 | Offline deterministic tests (`LLM_PROVIDER=fake`, SQLite + PG CI) |
| Frontend source (`ui/src/`) | 242 *(240 code)* | 52,668 | React 19 + TypeScript + StyleX / Astryx Design; Night UI only |
| Browser E2E (`ui/e2e/`) | 16 | 1,419 | Playwright: `night`, `night-api`, `night-api-mobile` + axe-core |
| Database schema & migrations | 54 migrations | — | `0001_initial.py` → `0054_formative_difficulty_meta.py`; **73 tables, 81 indexes** |
| OpenAPI contract (`docs/openapi.json`) | 1 file | — | **119 paths, 141 operations, 240 schemas** |

### 2.3 Pure Domain Subpackages (`src/app/`)

| Subpackage | Files | LOC | Responsibility |
| --- | ---: | ---: | --- |
| `companion` | 16 | 5,381 | Mina persona, VN pronouns, `ChatProviderChain`, story engine, offline replies |
| `syllabus` | 17 | 5,124 | 3-type classifier, NFD/NFC checks, extraction, validation, diffing |
| `roadmap` | 12 | 4,559 | Graph builder, duration allocation, cycle breaker, prereq rules, `resolved_week` |
| `catalog` | 18 | 3,922 | Verified catalog, connectors, exercise extraction/requoting, grading |
| `onboarding` | 5 | 3,752 | Diagnostic bank (`80` in `DIAGNOSTIC_BANK` + `35` in `DIAGNOSTIC_BANK_EN` = **115** entries) |
| `formative` | 8 | 3,665 | Stage Check generation, claim verification, reasoning filter, short-answer grading |
| `search` | 16 | 2,274 | YouTube, Serper web, Wikipedia/Wikibooks, OpenStax, OpenAlex, PII filter |
| `vetting` | 12 | 1,784 | SSRF IP-pinning, `robots.txt`, `DomainThrottle`, piracy checks, linear `tags.py` |
| `ingest` | 10 | 1,174 | PDF, DOCX (incl. `m:oMath`), PPTX (`.pptx`), OCR/image rotation, TXT encodings |
| `concepts` | 6 | 1,077 | Concept extraction from pages & visual PDF pages |
| `planner` | 6 | 829 | Availability/busy-block scheduling engine |
| `llm` | 10 | 767 | `GeminiClient`, model fallback/cooldown, metering, `CachedLLM`, `FakeLLM` |
| `materials` | 4 | 482 | Learner material classification and mapping |
| `qa` | 3 | 322 | Cited Q&A over stage sources |
| `retrieval` | 2 | 307 | BM25 chunk retrieval |
| `recommend` | 1 | 289 | Resource ranking & language weighting |
| `curator` | 2 | 228 | Diversity & duration-capped selection |
| `items` | 2 | 153 | Exercise item parsing |

### 2.4 Data & Governance Assets

- **Catalog snapshot (`data/catalog/snapshots/csc10014-sample.json`):** `816` `catalog_courses`, `816` `resources`, `1,105` `resource_subjects`, `3,328` `resource_verifications`, `816` `catalog_embeddings`, `0` `institutions`, `0` `catalog_units`.
- **Policy registry (`data/policy/catalog_sources.yaml`):** `23` registered providers, `13` licenses (ADR 004 §3 updated in `#658`).
- **Taxonomy & pointers:** `91` subjects (`data/catalog/subjects.yaml`), `50` exercise pointers (`data/catalog/exercise_pointers.yaml`).
- **Diagnostic bank (`src/app/onboarding/diagnostic_bank.py`):** **115 total entries** (`it_cs`: 35 VI + 35 EN; `k12_vn`: 45 VI). In `DIAGNOSTIC_BANK`, all 80 base entries are `origin="ai_formative"` (`71` `verbatim`, `9` `summary` citing `nxbgd_sgk`). Provider breakdown across the 80 base entries: `mit_ocw` (18), `doe_handbooks` (14), `nist` (9), `nxbgd_sgk` (9), `project_gutenberg` (9), `green_tea_press` (7), `rfc_editor` (7), `wikipedia` (4), `scrum_guide` (1), `dr_chuck` (1), `w3c` (1).
- **Codebase trade-off hygiene:** **0** `TODO`/`FIXME`/`HACK` comments and **19** documented `shortcut:` trade-off comments in `src/` and `ui/src/` (covering deliberate caps/fallbacks such as per-process caches, consecutive login lockout counting, and BM25 rebuilds).

---

## 3. UI/UX Audit (Night UI)

### 3.1 What Works Well
- **Single Deployed UI (`#651`):** Classic UI, legacy offline demo, `VITE_UI=classic`, and dead env vars (`VITE_CHECK_MODE`, `VITE_API_BASE_URL`) were cleanly retired (`-40,398` lines across 229 files). Real-backend browser tests now cover `night`, `night-api`, and `night-api-mobile` Playwright projects with `@axe-core/playwright` dark/light sweeps.
- **8 Modular Night Screen Groups (`ui/src/night/screens/`):** `entry`, `program`, `roadmap`, `graph`, `stage`, `plan`, `insights`, and `account` — with lazy code-splitting per route/feature.
- **Flashcard Practice & Shared Card (`#667`):** `Practice.tsx` was decomposed into `AiPractice.tsx`, `Deck.tsx`, `Exercises.tsx`, `FlashCard.tsx`, and `StageCheck.tsx`. Both Practice and Review share `FlashCard` with keyboard (`Space`, `1`–`4`), focus management, and screen-reader announcements.
- **Single-Request Materials Loading (`#665`):** `Library → My materials` moved from per-stage fan-out (40–80 HTTP requests per course) to one `GET /courses/{id}/materials` call.
- **Dynamic PDF.js Loading:** `pdfjs-dist` and its 1.26 MB worker are loaded via dynamic `import()` in `ui/src/api/demoParser.ts:19-20`, keeping PDF parsing out of the initial page load.
- **Cross-Tab Session Resilience (`#652`):** `session.readShared()` preserves tab-only sign-ins when `localStorage` throws `QuotaExceededError`, while still honoring sign-outs from other tabs.

### 3.2 Production Build Breakdown (`vite build`)

| Asset / Chunk | Raw Size | Gzip Size | Loading Strategy |
| --- | ---: | ---: | --- |
| `dist/assets/index-DQLxu9Vi.js` | 389.56 kB | 128.18 kB | Initial entry |
| `dist/assets/index-6uJ3CoL1.css` | 154.92 kB | 64.77 kB | Initial entry |
| `dist/assets/course-CUGtkmp8.js` | 63.97 kB | 6.23 kB | Demo snapshot |
| `dist/assets/Stage-AsIUjbJg.js` | 47.24 kB | 15.26 kB | Route chunk |
| `dist/assets/Roadmap-D8t1_Ywi.js` | 37.00 kB | 12.37 kB | Route chunk |
| `dist/assets/Schedule-CFPDsMyE.js` | 36.90 kB | 12.95 kB | Route chunk |
| `dist/assets/Library-BZ6fhSBs.js` | 31.40 kB | 10.85 kB | Route chunk |
| `dist/assets/Syllabus-B82zAnVg.js` | 28.81 kB | 9.47 kB | Route chunk |
| `dist/assets/Uploader-CQzUqOg4.js` | 28.39 kB | 10.51 kB | Route chunk |
| `dist/assets/KnowledgeGraph-4IIzUjHk.js` | 26.49 kB | 10.04 kB | Route chunk |
| `dist/assets/pdf-CfhDiWmk.js` | 437.62 kB | 131.39 kB | Lazy (`import()` on upload) |
| `dist/assets/pdf.worker.min-CjEcRF4W.mjs` | 1,264.34 kB | — | Lazy Web Worker |

### 3.3 Verified UI/UX Defects & Gaps
1. **4.19 MB Uncompressed Mina PNG Assets (Open `#644`):** `ui/public/companion-motion/` totals **4,392,622 bytes (4.19 MB)** (`mina-lift-sprites.png` 1,172.5 KB, `mina-sprites.png` 1,172.4 KB, `mina-idle-sprites.png` 1,131.0 KB, `mina-portrait-open.png` 270.0 KB, `mina-portrait-browless.png` 267.9 KB, `mina-portrait-blink.png` 253.7 KB, plus 22.2 KB JS/HTML). Heavy on mobile networks.
2. **Unused Legacy Mina Files Still Present:** `ui/src/features/mina/MinaPanel.tsx`, `frame.ts`, and `panel.css` remain unused after `#651` (left for Mina owner `minh`).
3. **Accessibility Debt:** ~12 Night progress bars still lack accessible names (`#651` notes); `graph.api.spec.ts` excludes `.g-node` from axe checks because truncated canvas labels cannot contain full accessible names.
4. **Confirmed-Syllabus Edit Loss:** Unsaved edits to an *already confirmed* syllabus are still lost on in-app navigation (only unconfirmed import drafts persist).
5. **Minor Client/Server Boundary Drift (`ui/src/features/mina/access.ts:14`):** Uses `yearIn(user.timezone) - user.birth_year < 18` while backend `src/app/companion/persona.py:61` requires `today.year - user.birth_year - 1 >= 18` (blocks `<= 18`). Backend stays authoritative (no security bypass), but if `girlfriend_mode_allowed` is omitted on a client payload, a learner turning 18 this year sees inconsistent state.
6. **Doc & Test Fragility:** `AGENTS.md` still references retired `Workspace.tsx` and `GraphCanvas.tsx`; mobile Mina E2E coverage is missing from `night-api-mobile`; the browser test `"every main screen renders without errors"` can flake on a cold test server (noted in `#664`–`#668`); `review.test.tsx` can hit a 1s timeout under heavy CPU contention (passed 11/11 standalone).

---

## 4. Database & Data-Layer Audit

### 4.1 Strengths & Verified Invariants
- **Unified PostgreSQL 17 Parity (`#664`):** `docker-compose.yml`, `deploy/docker-compose.prod.yml`, CI, ADRs, and docs all target `postgres:17-alpine`, enforced by `tests/test_deploy.py`.
- **Least-Privilege Roles (`db/postgres/roles.sql`):** Separates `pathly_owner` (DDL / Alembic owner) from `pathly_app` (DML only, `idle_in_transaction_session_timeout = '60s'`, `statement_timeout = '30s'`).
- **Migration Serialization (`#657`):** `alembic/env.py` acquires transaction-scoped `pg_advisory_xact_lock(hashtextextended('pathly_alembic_upgrade', 0))` before reading revisions — safe behind Neon's transaction pooler and for concurrent container startups. `app/db_url.py` isolates `psycopg_url` from `app.db` so bare `alembic` never reads `.env`.
- **Safe Concurrency & Bounded Pools:** Explicit SQLAlchemy pool settings (`db_pool_size=5`, `db_max_overflow=5`, `db_pool_timeout=30.0`, `db_pool_recycle=1800`, `pool_pre_ping=True`). SQLite uses WAL mode, `PRAGMA foreign_keys=ON`, `busy_timeout=30000`, and `WeakValueDictionary` locks (`#650`) so lock maps cannot leak memory.
- **Effective Read Caching:** `CatalogCache` uses `catalog_state.version` triggers for cross-process invalidation; `search_cache` stores shared topic results for 7 days (`SEARCH_TTL`). Dislikes no longer mutate shared `search_cache` (`#646`).
- **Schema Synchronization:** 73 tables, 81 indexes, and 54 Alembic revisions are kept aligned with ORM models by `tests/test_schema_sync.py`.

### 4.2 Database & Data Gaps
1. **No Native Full-Text or Vector Search:** `db/schema.sql` contains neither `tsvector` GIN indexes nor `pgvector` embeddings; retrieval relies on in-process BM25/NumPy (`catalog_embeddings` loaded as blobs/JSON).
2. **Worker Polling Keeps Serverless Postgres Awake:** `worker.py` polls `jobs` every `POLL_SECONDS = 2.0` seconds continuously, preventing Neon free-tier compute from auto-suspending and wasting DB compute hours.
3. **Untested PostgreSQL 16 → 17 Upgrade Runbook:** `#664` documented export/reload steps in `PRODUCTION.md` from upstream docs; those steps have not been executed end-to-end against a real PG16 volume.
4. **Maintenance Jobs Stall When Worker = 0:** Expired `auth_sessions`, `search_cache`, and daily upkeep jobs rely on `worker.py`. On Vercel Hobby, scaling the daemon to `0` (to stay within 420 GB-hr/mo) halts all pruning and async resource searches silently.
5. **Sample Snapshot Overhead & Empty Tables:** `csc10014-sample.json` carries **3,328** `resource_verifications` rows for `816` resources (~4.08/resource, including retry history rows noted in `#623`), while `institutions` and `catalog_units` are both `0` rows in the committed sample.
6. **Minor Schema/Adapter Warnings Observed in Full Test Suite:** SQLite batch migration tests emit an Alembic `UserWarning` about an unnamed `CHECK` constraint on `tasks` being omitted during batch table recreation, and 4 legacy SQLite tests emit Python 3.12's `DeprecationWarning` for the default `sqlite3` datetime adapter.

---

## 5. Security & Safety Audit

### 5.1 Verified Controls
- **Password & Session Security (`security.py`, `routes_auth.py`):** Argon2id (`t=2`, `m=19 MiB`, `p=1`, OWASP minimum) runs off the asyncio event loop via `asyncio.to_thread()` with **no DB connection held** during hashing. Opaque 256-bit bearer tokens (`secrets.token_urlsafe(32)`) are stored solely as SHA-256 hashes (`AuthSession.token_hash`).
- **Anti-Enumeration Lockout:** Both registered accounts and unknown emails lock out after 5 failed attempts for 15 minutes (`UnknownLoginLockout`, capped at 10,000 rows, dummy Argon2id verification on missing email).
- **Rate Limiting & Quota Protection (`rate_limit.py`):** 11 DB-backed per-user/global buckets using sorted `pg_advisory_xact_lock` on PG and `WeakValueDictionary` locks on SQLite (`LLM_DAILY_QUOTA` wired into Compose in `#657`, 5 heavy LLM routes covered in `#647`). Verified live in this audit: the 11th call to `/api/v1/ai/chat` returned `429`.
- **Upload & Parser Hardening:** Pre-parse middleware rejects `POST .../sources` without `Content-Length` (`411`) or exceeding `MAX_UPLOAD_BYTES + 64 KiB` (`413`), with CORS headers attached. `.docx` extraction is guarded against zip bombs (`#640`).
- **SSRF, ReDoS & Piracy Defense (`src/app/vetting/`):** `SafeFetcher` validates public IPs (anti-DNS-rebinding IP pinning), strips URL `userinfo` before `Host` and `robots.txt` cache keys (`#649`), treats robots HTTP `429` as disallowed/uncached, enforces `DomainThrottle` deadlines and host eviction, caps redirects (3), size (5 MB), and timeout (10 s), and scans HTML tags in linear time via `tags.py` (`#639`).
- **PII & K-12 Safety:** `src/app/search/pii_filter.py` strips emails, VN phones, honorific names, and IDs before outbound search. Registration requires parental consent when `year - birth_year <= 18` (`#648`). Every 18+ companion gate shares `learner_today()` (`#650`). YouTube K-12 searches fail closed and record `last_error` on `videos.list` outage (`#645`). Crisis detection (`src/app/safety.py`) filters self-harm terms across VN/EN, provides Vietnamese hotlines (`111`, `096 306 1414`, `115`), and redacts raw crisis messages from chat history.
- **Container & Proxy Hardening:** Root `Dockerfile` runs as non-root `appuser` (`uid=1000`) on `python:3.11-slim` with runtime-only `requirements.txt` (`#657`). `deploy/Caddyfile` sets HSTS, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `X-Frame-Options: DENY`, `Permissions-Policy`, and strips `Server`.

### 5.2 Verified Security Gaps
1. **Browser Token Storage (`localStorage` / `sessionStorage`):** Tokens stored under `pathly.session` are readable by any JS executed via an XSS flaw (contrary to OWASP HTML5 Security & Session Management Cheat Sheets).
2. **Missing Content-Security-Policy (CSP) & Missing Vercel Security Headers:** `deploy/Caddyfile` omits `Content-Security-Policy`, and `vercel.json` defines no HTTP security headers at all for Vercel deployments.
3. **No IP/Global Rate Limit on `/auth/register`:** Verified absent (`enforce_rate_limit` is not invoked in `routes_auth.py`), leaving account creation open to automated spam/Argon2id CPU exhaustion.
4. **Consecutive vs Sliding Lockout Counter:** `routes_auth.py:313` explicitly notes login failures count consecutively since last success rather than inside a 15-minute sliding window.
5. **Per-Worker Graph Rate Limit:** `routes_graph.py:70` notes its 120/min limiter is process-local (`N` workers allow `N × 120/min` and resets on restart).
6. **Missing Account Lifecycle Defenses:** No email verification, password reset flow, active session list/revocation UI, or login MFA.
7. **Self-Reported Age/Consent:** Parental consent for minors (`<= 18` by calendar year) and adult confirmation for `girlfriend` mode rely on self-attestation rather than external verification (expected for a university capstone MVP, important to disclose).

---

## 6. AI Pipeline Audit

### 6.1 Verified Capabilities
- **Multi-Model Resilience:** `GeminiClient` defaults to `("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")` for text and `("gemini-3.1-flash-lite",)` with `thinking="MINIMAL"` for PDF vision, supporting `RetryInfo`/`Retry-After` cooldowns, 404 model removal, and token usage metering even on invalid JSON (`#649`). Mina uses `ChatProviderChain` with up to 2 backup OpenAI-compatible models (`#663`) and thread-safe refcounted `connection_pool()` (`#649`).
- **Syllabus Parsing & Validation:** 3-type classifier (`detailed_weekly`, `outcomes_or_topics`, `program_curriculum`), NFD→NFC normalization before the 120,000-character limit across both `preview_syllabus` and `validate_syllabus` (`#649`), `math.isfinite` guard on LLM `_confidence`, and robust own-file exam/answer-key extraction (`#666`, including rotated OCR images and `m:oMath` Word equations).
- **Grounding & Governance:** **816** verified catalog resources across **23** registered providers; **115** audited diagnostic questions (`#658`) enforced by `validate_diagnostic_question_source()`; ADR 004 Option B keeps `ai_formative` questions strictly in the formative lane with verifiable quotes/pages.
- **Formative Difficulty (`#668`):** Enforces reasoning question mix, drops AI MCQs missing per-choice explanations (except outline-only stages), checks numeric/negation/opposite/role-swap meaning shifts on short answers, and flags basic offline sets honestly.

### 6.2 Measured Offline Eval Results (`c75e90a9`)

| Eval Suite | Metric | Measured Result | Assessment |
| --- | --- | --- | --- |
| `eval/run_grading.py` | Grader agreement (60 cases) | **95.0%** (target 85%) | 3 misses: `'thirty'`, `'T(8) is 32'`, `'14 usable hosts (...)'` |
| `eval/run_formative_difficulty.py` | EN paraphrase right answers passed | **18/18 (100%)** | Strong |
| `eval/run_formative_difficulty.py` | VI paraphrase right answers passed | **10/14 (71.4%)** | **Regression** noted in `#668` (`10/12 -> 8/12` on `#668`'s subset) |
| `eval/run_formative_difficulty.py` | Contradiction / keyword list / swapped / number / negation wrong passed | `1/12`, `0/12`, `0/12`, `0/9`, `0/9` | Very strong false-positive rejection |
| `eval/run_formative_difficulty.py` | Held-out wrong / right passed | **2/19** wrong, **7/9** right | Good precision, slight strictness on valid answers |
| `eval/run_formative_difficulty.py` | Fresh wrong / right passed | **0/15** wrong, **8/9** right | Strong |
| `eval/run_formative_difficulty.py` | Offline verifier defects still accepted | `contradicts_quote`: **2/2** dev, **1/1** heldout; `two_right`: **1/1** dev, **1/1** heldout; `wrong_key`: **1/2** fresh | Offline check catches format/math/T-F errors, misses semantic contradictions |
| `eval/run_formative_difficulty.py` | Offline generated Bloom level shares | **100% recall**, 0% apply, 0% analyze | Expected without live LLM (`offline_sets_marked_basic: 2/2`) |

### 6.3 AI Gaps & Follow-Up Risks
1. **Vietnamese Paraphrase Grading Strictness & LLM Cost (`#668`):** Written-answer grading now calls the LLM on nearly every short answer when AI is enabled (increasing latency & quota burn), while offline VI paraphrase acceptance dropped.
2. **Unmeasured Live LLM Defect Rates:** How often Gemini writes two-correct-answer questions or misgrades real learner answers has **not** been measured via `python eval/run_formative_difficulty.py --llm --json` yet.
3. **Document Ingest Limitations (`#666`):** No Tesseract OCR on Vercel serverless (scanned PDFs return unread page names); Word automatic list numbering and legacy non-Unicode Vietnamese fonts (TCVN3/VNI) are unsupported.
4. **Follow-Ups from PR `#658` Review (`hdang-207`):**
   - `dq_dsa_1` / `dq_ml_1` (and EN pairs) have slightly off-topic `public_quote` excerpts (insertion sort snippet on binary search; `"Figure 2a"` reference on L2 regularization).
   - `_MULTI_QUESTION_COURSES` in `tests/test_diagnostic_coverage.py` is an allowlist that could silently skip newly added courses (should be inverted to a small legacy-exception set).
   - 9 K-12 VN Math `quote_kind="summary"` entries still need verification against physical *SGK Toán 11/12 Kết nối tri thức*.
   - ADR 004 `verbatim: false` flags on `rfc_editor`, `w3c`, and `green_tea_press` govern verbatim *exercises* rather than <=300-char citations — worth keeping explicitly documented.
5. **Deck-Repeat Stage-Score Gaming Risk (`#667`):** On topics with ≥10 auto-marked exercises from the learner's own files, the latest practice answer counts toward stage score — repeating a deck after seeing answers could inflate mastery.
6. **No Local LLM Adapter:** `requirements-local.txt` exists, but `src/app/llm/local.py` has not been implemented.
7. **No Explicit Prompt-Prefix Caching Discipline:** Gemini 2.5+ enables implicit caching automatically for repeated prompt prefixes; static instructions/rubrics should consistently precede dynamic learner content to maximize cache hits.

---

## 7. Latency & Performance Audit

### 7.1 Local API Latency Micro-Benchmark (`c75e90a9`)

Measured on Windows, local SQLite WAL, `LLM_PROVIDER=fake`, FastAPI `TestClient`, 1 warmup + `n=10` iterations (`n=9` for `/ai/chat` to stay under the 10/min rate limit; 11th call verified `429`), real syllabus fixture `eval/syllabus/01_csc10014_problem_framing.txt` (2,119 chars → 13 roadmap nodes):

- **Cold `create_app()` + Alembic migrate (`0001..0054`):** **822.15 ms**
- **Single-shot `POST /courses/{id}/syllabus` (confirm):** **251.57 ms**
- **Single-shot `POST /courses/{id}/roadmap:generate`:** **346.30 ms**

| Endpoint | n | min (ms) | p50 (ms) | mean (ms) | p95 (ms) | max (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `GET /api/v1/health` | 10 | 3.34 | **4.26** | 4.32 | 5.53 | 5.80 |
| `GET /api/v1/me` (SHA-256 session) | 10 | 5.86 | **7.33** | 7.20 | 8.20 | 8.40 |
| `GET /courses/{id}/materials` (`#665`) | 10 | 7.78 | **8.78** | 8.95 | 10.20 | 10.21 |
| `GET /roadmap-nodes/{id}/resources` | 10 | 8.75 | **11.19** | 11.07 | 12.62 | 12.66 |
| `GET /api/v1/program-map` | 10 | 11.55 | **12.54** | 15.26 | 26.59 | 34.95 |
| `GET /api/v1/today` | 10 | 12.41 | **14.03** | 14.58 | 16.45 | 16.72 |
| `GET /roadmap-nodes/{id}/assessment` | 10 | 13.35 | **16.07** | 15.79 | 18.42 | 19.47 |
| `GET /courses/{id}/workspace` | 10 | 16.58 | **19.84** | 21.45 | 31.23 | 38.87 |
| `GET /roadmaps/{id}/graph` | 10 | 18.82 | **23.05** | 23.04 | 25.96 | 26.07 |
| `POST /courses/{id}/syllabus:parse` (offline) | 10 | 22.72 | **26.05** | 26.45 | 28.99 | 29.30 |
| `POST /api/v1/ai/chat` (Mina offline) | 9 | 28.00 | **30.72** | 31.94 | 36.83 | 36.86 |
| `POST /api/v1/auth/login` (Argon2id) | 10 | 47.14 | **51.80** | 52.74 | 59.75 | 61.42 |
| `POST /api/v1/auth/register` (Argon2id) | 10 | 53.49 | **58.33** | 59.10 | 64.86 | 65.35 |

> **Interpretation:** Read paths are well within interactive budgets locally (p50 4–23 ms). Auth latency (~52–58 ms) is intentionally dominated by Argon2id (`m=19 MiB, t=2, p=1`) CPU work off the event loop — healthy for security, though concurrent login bursts will saturate small serverless CPU allocations faster than read traffic.

### 7.2 Recent Major Latency Wins
- **My materials fan-out eliminated (`#665`):** 40–80 sequential/parallel stage requests collapsed into **1 request** (p50 **8.78 ms** locally).
- **HTML Tag ReDoS eliminated (`#639`):** Malformed 5 MB pages dropped from ~32–47 s backtracking hangs to linear `< 1 s` (`tags.py`).
- **Auth DB pool starvation eliminated (`#233`):** Argon2id moved off the event loop and outside DB transactions.

### 7.3 Production Latency Bottlenecks (Architectural)
- **No SSE/Streaming for LLM Replies:** Mina chat (`COMPANION_LLM_TIMEOUT_SECONDS=15`) and Gemini calls (`INTERACTIVE_TIMEOUT_MS=25_000`, `TIMEOUT_MS=90_000`) block until full completion.
- **4.19 MB Mina PNG Payload:** Dominates first-load mobile transfer time compared to the 128 kB gzipped main JS bundle.
- **Vercel Serverless Cold Starts & 4.5 MB Upload Ceiling:** Cold Python invocations run Alembic migration checks on the first request (`RUN_MIGRATIONS=1`); uploads >~4.5 MB are rejected at the Vercel edge without CORS headers.
- **Continuous 2 s DB Polling:** Keeps Neon serverless Postgres awake and adds continuous round-trip overhead.
- **Per-Question BM25 Rebuild & Process Memory:** `/ask` rebuilds BM25 from every page of the course per question (`routes_learning.py:638`), while in-process caches can grow up to ~100 MB for catalog vectors (`catalog_repository.py:77`) and ~50 MB for BM25 pages (`retrieval/bm25.py:115`) per worker. `SafeFetcher`'s `robots.txt` cache drops the entire map once full at 4,096 origins (`fetch.py:391`).

---

## 8. Solved Bugs Ledger (75 Closed `bug` Issues)

Across the project lifecycle, **75 `bug`-labeled issues** have been closed. Major recent clusters resolved through `c75e90a9`:

| Category | Key Solved Issues & PRs | Summary of Fixes |
| --- | --- | --- |
| **Security & Auth** | `#488`, `#524`, `#525`, `#549`, `#625` (`#647`), `#628` (`#648`), `#629` (`#639`), `#640` (`#655`), `#642` (`#650`) | Unknown-email lockout anti-enumeration; XSS `safeUrl`; `PATCH /me` NOT NULL validation; 5 LLM route rate limits + metering; `<= 18` parental consent; linear HTML tag ReDoS scanner; `.docx` zip-bomb guard; `learner_today()` timezone alignment; task handback on account deletion (`#652`). |
| **Database & Backend** | `#504`, `#525`, `#580`, `#626` (`#660`), `#627` (`#646`), `#637` (`#657`/`#664`), `#642` (`#650`) | Re-uploading files preserves attempts/exercises; dislike feedback stops mutating shared `search_cache`; PG advisory migration lock + `requirements-dev.txt` split + PG17 alignment; `NODE_TASK_ORDER`, completed sessions counted as busy time, `WeakValueDictionary` SQLite locks; `ProgramImportIn` bounds (`500` courses, `2000` edges). |
| **AI & Assessments** | `#492`, `#494`, `#498`, `#502`, `#503`, `#526`, `#530`, `#532`, `#533`, `#554`, `#555`, `#562`, `#579`, `#582`, `#583`, `#624` (`#645`), `#630` (`#653`), `#632` (`#654`/`#668`), `#634` (`#656`/`#659`/`#666`), `#641` (`#649`) | Windows-1258/garbled PDF detection; `m:oMath` Word equations; CLO `G1.1`/`CO` parsing; YouTube `contentDetails.contentRating` + K-12 fail-closed; Mina multi-slot free/busy preservation; own-file exam & answer-key extraction + rotated OCR; reasoning MCQs & claim/math verification; NaN confidence, duration cap, cycles, `DomainThrottle` deadline/pruning, robots 429/userinfo, Gemini metering before JSON parse, NFD→NFC pre-limit check. |
| **UI/UX & QA** | `#505`, `#507`, `#514`, `#527`, `#529`, `#531`, `#565`, `#578`, `#581`, `#584`, `#633` (`#667`), `#635` (`#665`), `#636` (`#651`), `#638` (`#652`) | Classic UI retired & E2E moved to Night; 1-request `My materials`; shared `FlashCard` deck; free-time editor UI; manual date entry; cross-tab sleep/wake & full-storage sessions; `courseTitle()` preserving middle dots; milestone answer-leak & removed-quote review fixes (`#667`). |

---

## 9. Current Open Bugs, Operational Incidents & Issue Hygiene

### 9.1 Status of All 8 Open GitHub Issues (as of `c75e90a9`)

| Issue | Labels | Actual Code Status on `c75e90a9` | Remaining Action |
| --- | --- | --- | --- |
| `#638` | `bug`, `ui-ux`, `db-security` | **6/6 items fixed in code** (`#649`, `#650`, `#652`) | Verify & close issue (stayed open due to `Refs` instead of `Closes`). |
| `#641` | `bug`, `ai` | **8/8 items fixed in code** (`#649`) | Verify & close issue (stayed open due to `Refs`). |
| `#642` | `bug`, `db-security` | **5/5 items largely fixed** (`#650`, `#657`), **except** `ui/src/features/mina/access.ts:14` still uses `< 18` instead of `<= 18` | Fix 1-line `< 18` drift in `access.ts` (if `girlfriend_mode_allowed` omitted), then close `#642`. |
| `#644` | `enhancement`, `ui-ux` | **Open — unfixed** | Compress 4.19 MB Mina PNGs under `ui/public/companion-motion/` to WebP/AVIF (< 1.5 MB). |
| `#631` | `ai`, `qa-qc` | Code merged in `#658` | Physical *SGK Toán 11/12* verification for 9 summary entries + `#658` minor review follow-ups (`dq_dsa_1`/`dq_ml_1` quotes, `_MULTI_QUESTION_COURSES`). |
| `#558` | Epic (`db-security`) | Mostly filled (`816` resources, `50` pointers, `#623`/`#662`) | Confirm target topic coverage across all core IT/K-12 syllabi & real worker verification. |
| `#319` | `qa-qc`, `evaluation` | Almost complete | Final <=10-minute demo rehearsal (2 consecutive clean runs) & final live eval table (`run_formative_difficulty.py --llm --json`). |
| `#314` | Epic (`qa-qc`) | Parent tracking epic | Close once `#319` completes. |

### 9.2 Active Operational & Product Problems
1. **Vercel Hobby Daily Deployment Cap (`api-deployments-free-per-day`):** Exceeded 100 deployments/24h on `vodat2553-4664`, blocking both `pathly-cs252` and `cs252-virtual-assistant` previews and `main` deploys on `5ba2a08f` and `#664`–`#668`.
2. **Vercel Hobby Daemon Quota:** `vercel.json` runs a 1 GiB daemon 24/7; 420 GB-hr/mo exhausts in ~17.5 days, silently pausing queued jobs for the rest of the month unless scaled to `0` outside demos.
3. **Vercel Serverless Missing Tesseract & 4.5 MB Upload Cap:** Scanned PDFs/photos cannot be OCR'd on Vercel, and uploads >4.5 MB fail at the edge.
4. **VI Paraphrase Grading Regression (`#668`):** Offline VI acceptance dropped to 10/14 (8/12 on `#668` subset).
5. **Cold-Server E2E Flake:** `"every main screen renders without errors"` fails intermittently on a cold test server; `review.test.tsx` can time out under heavy parallel CPU load.
6. **Unclosed `Refs` Issues & Governance Docs:** `#638`/`#641`/`#642` need closure triage; `#632` and `#634` were already closed or await live 5-file / 3-tester checks (see `#666`/`#668` PR notes).

---

## 10. Lack of Features (Functional & Production Gaps)

- **6 Retired Classic Features Without Night UI** (backend endpoints still live, documented in `#651`):
  1. Assigning uploaded material pages directly to specific stages.
  2. Editing concepts proposed from uploaded slides.
  3. Removing wrong exercise quotes & rating exercise pointers directly in UI.
  4. Cited Q&A dialog on a stage (`/ask`).
  5. Persisted custom graph node layouts.
  6. Custom accent color preferences.
- **Auth & Account Lifecycle:** No email verification, password reset, active session management / "log out all devices", or MFA.
- **AI & Study Experience:** No streaming responses (SSE) for Mina/Q&A; AI and catalog flashcards are session-only (`#667` default); no local LLM adapter (`src/app/llm/local.py` unbuilt).
- **Collaboration & Communication:** Team/study-group UI unshipped (though backend schema & delete-account handback exist); no email/push reminders for spaced review or weekly recaps.
- **Operations & Admin UI:** No web dashboard for `/api/v1/admin/*` (review queues, cost reports, catalog health); no OpenTelemetry/Sentry error tracking or structured metrics export; no PWA/offline service worker.
- **Document Compatibility:** No legacy `.ppt`/`.doc` support, Word auto-numbering, or non-Unicode Vietnamese fonts (TCVN3/VNI); no OCR on Vercel serverless. Also note `catalog/grading.py:71` interprets commas as decimal points for Vietnamese numbers (`"1,2"`), which can misread English thousands separators (`"1,500"`).

---

## 11. Proposed Solutions for Current Problems (Prioritized)

### P0 — Unblock Deployments & Stabilize CI/Production
1. **Stop Burning Vercel's 100/day Hobby Cap:** Configure `git.deploymentEnabled` in `vercel.json` (or an **Ignored Build Step** in Vercel Project Settings checking `[[ "$VERCEL_GIT_COMMIT_REF" == "main" ]]` to exit `1` only on `main` and `0` on PR branches) so PR pushes rely on GitHub Actions `Basic CI` instead of triggering two Vercel builds per commit. *(Source: Vercel docs on `git.deploymentEnabled`, Ignored Build Step, and Hobby `api-deployments-free-per-day` limits.)*
2. **Prevent Worker Quota Drain & Neon Wake-Ups:**
   - Short term: keep Vercel Daemon scaled to `0` outside demo/test windows (`vercel daemons scale worker iad1=0`), or add exponential empty-queue backoff (e.g., `2s → 30s`) in `worker.py`.
   - Long term (on persistent container host): adopt PostgreSQL `LISTEN`/`NOTIFY` as a wakeup doorbell paired with `SELECT ... FOR UPDATE SKIP LOCKED` polling fallback — **caveat:** `LISTEN`/`NOTIFY` requires a dedicated persistent session and does not work reliably behind transaction-mode connection poolers such as Neon/PgBouncer transaction pooling. *(Source: PostgreSQL 17 docs.)*
3. **Host Backend/Worker on Container Runtime for OCR & Large Uploads:** Run the root `Dockerfile` (already includes Tesseract VI+EN, non-root `appuser`, and runtime-only deps) on a container host (Render/Fly/Railway/VPS) instead of Vercel serverless so >4.5 MB uploads, OCR, and background workers work reliably without edge caps or cold-start migration delays.

### P1 — Security, Latency & AI Quality
4. **Harden Session Storage & Security Headers:**
   - Add explicit `Content-Security-Policy` (restricting `script-src`, `object-src 'none'`, `base-uri 'self'`) to `deploy/Caddyfile`, and mirror security headers (`HSTS`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `CSP`) in Vercel config.
   - Medium-term: migrate opaque bearer sessions from `localStorage`/`sessionStorage` to `HttpOnly; Secure; SameSite=Lax` cookies (with CSRF protection on state-changing routes). *(Source: OWASP HTML5 Security, Session Management, and CSP Cheat Sheets.)*
   - Add IP-keyed rate limiting on `POST /api/v1/auth/register` to curb Argon2id CPU spam, and align `routes_auth.py` login lockouts to a sliding 15-minute window.
5. **Cut Mina Asset Payload by ~75%+ (`#644`):** Convert the 6 PNGs in `ui/public/companion-motion/` (4.19 MB) to WebP (with PNG fallback if needed) or animated spritesheets, targeting `< 1.2 MB` total, and delete unused `MinaPanel.tsx`/`frame.ts`/`panel.css` after owner sign-off.
6. **Fix Real Minor Code & Test Gaps:**
   - Align `ui/src/features/mina/access.ts:14` from `< 18` to `<= 18` to match `src/app/companion/persona.py:61`.
   - Fix `dq_dsa_1`/`dq_ml_1` `public_quote` excerpts and invert `_MULTI_QUESTION_COURSES` in `tests/test_diagnostic_coverage.py` (`#658` follow-up).
   - Add retry/readiness wait on cold server in Playwright helper and stabilize `review.test.tsx` under CPU load; close already-fixed issues `#638`, `#641`, `#642` and update `AGENTS.md`.
7. **Calibrate Vietnamese Grading & Lower LLM Cost (`#668`):** Add targeted VI synonym/paraphrase test cases to `src/app/formative/claims.py` and keep static system instructions/rubrics as the first prefix of Gemini prompts so **implicit context caching** (enabled automatically on Gemini 2.5+) cuts input token cost and TTFT. *(Source: Google Gemini API Optimization guide.)*
8. **Prevent Deck-Repeat Score Gaming (`#667`):** Require either fresh unviewed items, a cooldown window, or a capped mastery weight when counting own-file deck repeats toward stage gating score.

### P2 — Search, Observability & Maintainability
9. **Add PostgreSQL Full-Text Search (`tsvector` + GIN) & Optional `pgvector`:** Replace brute-force in-memory scanning as the catalog grows beyond ~1,000–5,000 items.
10. **Verify PG16 → 17 Migration & Snapshot Hygiene:** Execute the documented `PRODUCTION.md` dump/restore test once in staging; prune redundant verification retry history rows when regenerating `csc10014-sample.json`.
11. **Add Structured Telemetry & Lightweight Admin UI:** Integrate OpenTelemetry/Sentry for API exceptions, job queue lag, and live LLM latency/error rates; build a minimal Night Admin view over existing `/api/v1/admin/*` endpoints.

---

## 12. Future Works Roadmap

| Phase | Target | Key Deliverables |
| --- | --- | --- |
| **Phase A — Pre-Demo Closure** | Immediate (1–3 days) | Execute 2x clean <=10-min demo rehearsals (`#319`); run `eval/run_formative_difficulty.py --llm --json` and 3-tester/5-file checks (`#632`, `#634`); verify 9 K-12 physical SGK quotes (`#631`); close `#638`/`#641`/`#642`; add Vercel `Ignored Build Step`; compress Mina sprites (`#644`). |
| **Phase B — v0.6 Production Hardening** | 1–3 weeks | Move API/worker off Vercel serverless onto container runtime (restoring OCR & >4.5 MB uploads); add CSP + `/auth/register` rate limit + `HttpOnly` cookie option; fix VI paraphrase grading; add SSE streaming for Mina chat; implement persistent review history for AI/catalog cards; surface top retired Classic features in Night (`/ask` cited Q&A, material-to-stage assignment, saved graph layout). |
| **Phase C — v1.0 Scale & Ecosystem** | 1–2+ months | `LISTEN`/`NOTIFY` + `SKIP LOCKED` job worker; `tsvector` + `pgvector` hybrid retrieval; email verification & password reset; PWA/push reminders; Teams/study-group UI; optional `src/app/llm/local.py` for offline/campus-hosted open-weight models; full Admin web console & observability stack. |

---

## 13. References & Reproducible Verification Commands

### 13.1 Verified External Primary Sources
- **Vercel Limits & Deployment Controls:** [Vercel Plan Limits (`api-deployments-free-per-day`)](https://vercel.com/docs/limits), [Vercel `git.deploymentEnabled` Config](https://vercel.com/docs/project-configuration/git-configuration), [Vercel Ignored Build Step](https://vercel.com/docs/projects/overview#ignored-build-step)
- **OWASP Security Guidance:** [HTML5 Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/HTML5_Security_Cheat_Sheet.html), [Session Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html), [Content Security Policy Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Content_Security_Policy_Cheat_Sheet.html)
- **PostgreSQL 17 Concurrency & Search:** [PostgreSQL 17 `SELECT ... FOR UPDATE SKIP LOCKED` / `LISTEN` / `NOTIFY` / Full-Text Search Docs](https://www.postgresql.org/docs/17/)
- **Google Gemini API Optimization:** [Gemini API Optimization — Implicit & Explicit Context Caching](https://ai.google.dev/gemini-api/docs/caching)

### 13.2 Commands Run to Produce This Report (`c75e90a9`)
```powershell
.\.venv\Scripts\python.exe dev.py qa lint
.\.venv\Scripts\python.exe dev.py ai benchmark validate
.\.venv\Scripts\python.exe eval/run_formative_difficulty.py --json
.\.venv\Scripts\python.exe eval/run_grading.py
.\.venv\Scripts\python.exe -m pytest -q tests/
cd ui; corepack pnpm test; corepack pnpm run build
```

*API latency and codebase inventory figures were collected by a temporary script run against commit `c75e90a9` with local SQLite WAL and `LLM_PROVIDER=fake` (kept outside the repo).*
