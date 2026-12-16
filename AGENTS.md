# Pathly Agent & Team Guidelines (`AGENTS.md`)

> Single source of truth for AI coding agents and teammates working on Pathly (20-day Alpha Plan: 15d Build + 5d Alpha Test).
> Always read this file together with `docs/contracts/pathly-v1.md` and the active `docs/sprints/sprint-N.md` before editing code.

## 1. Product Direction (Locked)

- **2 Entry Paths → 3 Primary Tabs (`Roadmap`, `Library`, `Schedule`) + floating `Mina` button:**
  1. *Goal-first:* Goal → Self-level → Diagnostic Test → Tiered Program Map.
  2. *Syllabus-first:* Import 1+ Syllabi & Materials → 3-Type Classifier → Auto-link into Tiered Program Map.
- **2-Level Roadmap:**
  - *Level 1:* Tiered Course Map (`Tier 1 → Tier 2 → Tier 3`) — UI visual direction (`Figma Section 1–5 Light Mode` vs `Section 6 Dark Mode Living Graph`, plus optional `GraphCanvas.tsx` toggle) is **pending UI team sign-off**; implement against `docs/contracts/pathly-v1.md` regardless of theme.
  - *Level 2:* Weekly linear path (`W1..Wn`, Midterm/Final placed at `resolved_week`, never defaulted to Week 1) + **5 blocks** (`Course Info`, `CLO`, `Content`, `Assessment`, `Textbook`).
- **Scope:** MVP is **IT/CS** (generalized across the IT/CS curriculum) + **Vietnam High School K-12** (`account_level = k12`, same engine/layout with friendly Vietnamese labels and K-12 safety filters).
- **Branding & Companion (`Mina`):** Unify all UI branding as **Pathly** (never `StudyCompanion`). Companion `Mina` must reply in the learner's language (Vietnamese when prompted in Vietnamese, overriding legacy English-only prompt rules) and read live progress/test insight context.
- **UI Hygiene:** Do NOT add duplicate uploaders, legacy spec jargon (`S4/S5/S6/S10`), or duplicate Companion chats in `Workspace.tsx`.

## 2. Repository Invariants (Never Violate)

1. **ADR 003 (`tests/test_layers.py`):** `src/app/` is pure domain logic — NEVER import `fastapi` or `starlette` inside `src/app/`.
2. **Schema, API Sync & Additive-First:** Keep `db/schema.sql`, `alembic/versions/`, SQLAlchemy models, and `docs/openapi.json` synchronized (`tests/test_schema_sync.py`, `tests/test_openapi.py`). Maintain SQLite + PostgreSQL 17 parity. Add new `pathly-v1.md` routes additively without breaking existing routes/tests during the 15-day build.
3. **ADR 004 Option B (Stage Assessments):**
   - `catalog` and `user_material` exercises remain verbatim/licensed.
   - `ai_formative` questions are allowed ONLY in the dedicated formative assessment lane and MUST include verifiable `source_page` + `quote` from the learner's syllabus/material or verified catalog source.
   - Never weaken `safe_fetch` SSRF/piracy filters, PII stripping, K-12 age-gate (`account_level = k12` hides `girlfriend` mode), or secret scans.
4. **Offline Deterministic Tests:** Unit and integration tests MUST run offline and deterministically (`LLM_PROVIDER=fake`, in-memory SQLite, `clock` fixture) — never call live Gemini/external APIs inside `pytest`.
5. **Frontend Stack:** React 19 + TypeScript + `@stylexjs/stylex` / `@astryxdesign/core`. NEVER introduce Tailwind CSS, Prisma/Drizzle, Jest, or Cypress.
6. **No Test Cheating:** Never delete or weaken failing invariant tests (`test_layers.py`, `test_schema_sync.py`, `test_openapi.py`, `test_k12_safety.py`, `test_safeguards.py`) just to make CI green.

## 3. Team Folder Ownership & Git Workflow

- **UI/UX (Đạt & Mân):** `ui/src/` (use `ui/src/demo-data/pathly-v1-mock.json` for parallel dev)
- **Backend & DB (Thắng):** `src/assistant/backend/`, `db/`, `alembic/`, `docs/openapi.json`
- **AI Pipeline (Thịnh & Vĩnh):** `src/app/` (`syllabus/`, `concepts/`, `roadmap/`, `recommend/`, `catalog/`, `companion/`, `assessments/`, `formative/`, `qa/`, `llm/`, `materials/`, `vetting/`)
- **QA & Data (Đăng):** `tests/`, `eval/`, `ui/e2e/`, `data/`, `docs/contracts/`, `docs/sprints/`
- **Mina companion (Minh only, role `mina`):** Mina's look, motion and behaviour (e.g. `ui/src/components/Mina.tsx`, `ui/src/features/mina/`). Branches `mina-minh/<issue>-<short-task>`; no one else uses this role.
- **Git Rules (`docs/guidelines/GIT_WORKFLOW.md`):** Never push directly to `main`. Branch as `<role>-<name>/<issue>-<short-task>` (e.g. `uiux-man/336-ia-three-tabs`) and write English Conventional Commits (`feat(ui): ...`). Verify with `.\.venv\Scripts\python.exe dev.py devops branch` and `dev.py devops commit-msg`.

*If your ticket requires changes outside your folder, coordinate in group chat or open a small separate PR.*

## 4. Mandatory Verification Before Opening a PR

Run via standardized runners (never claim done without observing passing output):

- **Backend / AI:** `.\.venv\Scripts\python.exe dev.py qa lint` and `.\.venv\Scripts\python.exe dev.py qa test` (plus `dev.py ai benchmark validate` when editing `eval/` or prompts)
- **Frontend:** `cd ui && pnpm test && pnpm run build` (plus `.\.venv\Scripts\python.exe dev.py ui e2e` for E2E flows)
- **Full CI Gate:** `.\.venv\Scripts\python.exe dev.py devops ci`

## 5. Prompt Template for Teammates
>
> "Read `AGENTS.md`, `docs/contracts/pathly-v1.md`, and `docs/sprints/sprint-1.md`. Implement ticket `PTH-09 (#336)` strictly within my team's folders, following the JSON contract, and run the required verification commands."
