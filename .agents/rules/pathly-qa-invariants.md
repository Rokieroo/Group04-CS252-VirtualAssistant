---
trigger: always_on
description: Core QA, architecture, security, and verification invariants for Pathly.
---

# Pathly QA & Architecture Invariants

Always enforce these repository invariants before editing or completing any task:

1. **Standardized Runners & Offline Determinism**
   - Run project checks via `.\.venv\Scripts\python.exe dev.py ...` (`qa test`, `qa lint`, `devops ci`, `ai benchmark validate`, `ui test`, `ui build`, `ui e2e`) rather than ad-hoc commands.
   - Unit and integration tests must remain offline and deterministic (`LLM_PROVIDER=fake`, in-memory SQLite, controllable `clock` fixture).

2. **Architecture, Schema & Dual-DB Parity**
   - **ADR 003 (`tests/test_layers.py`):** `src/app/` must stay pure domain logic; never import `fastapi` or `starlette` inside `src/app/`.
   - **Schema & API Sync:** Keep `db/schema.sql`, Alembic migrations, and SQLAlchemy ORM models in sync (`tests/test_schema_sync.py`), and keep `docs/openapi.json` synced with FastAPI (`tests/test_openapi.py`).
   - **SQLite / PostgreSQL 17 Parity:** Ensure migrations, queries, and batch operations work on both SQLite and Postgres (`PATHLY_TEST_DATABASE_URL`).

3. **AI Groundedness, Security & K-12 Safety**
   - Keep `catalog` and `user_material` exercises verbatim/licensed (`ADR 004`). AI-authored `ai_formative` questions are allowed ONLY in the dedicated formative assessment lane (`src/app/assessments/` or `src/app/formative/`) and MUST carry verifiable `source_page` + `quote` citations.
   - Never weaken K-12 age-gate protections (`account_level = k12`), `safe_fetch` SSRF/domain controls, PII stripping before external search, or secret-scan rules (`dev.py db scan-secrets`).
   - Any changes to retrieval, vetting, syllabus/graph extraction, or prompts must pass `dev.py ai benchmark validate` and safeguard/red-team tests (`tests/test_safeguards.py`, `tests/test_k12_safety.py`).

4. **Frontend Stack & Multi-Mode E2E**
   - Use **React 19 + TypeScript + StyleX (`@stylexjs/stylex`) + `@astryxdesign/core` / `@astryxdesign/theme-neutral`**. Never introduce Tailwind CSS, Prisma/Drizzle, Jest, or Cypress.
   - Respect the 5 isolated Playwright projects (`desktop-demo`, `mobile-demo`, `api-contract`, `backend-ui`, `backend-ui-mobile`) and `VITE_BACKEND_MODE` boundaries; keep `@axe-core/playwright` accessibility checks clean.

5. **Verification Before Completion**
   - Never claim a fix or feature is complete without running the relevant `dev.py` checks (`qa test`, `qa lint`, `ui test`, `ui build`, or `devops ci`) after the final edit and observing them pass.
