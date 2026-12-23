# TECHNICAL PROJECT REPORT

## PATHLY — VERIFIABLE ADAPTIVE STUDY COMPANION

**A multi-format syllabus analysis, Knowledge Graph construction, verified resource curation, FSRS-6 spaced repetition, and age-safe companion platform for university IT/CS students and Vietnam High School (K-12) learners**

| Field | Details |
| :--- | :--- |
| **Project / Repository** | Pathly (`Group04-CS252-VirtualAssistant`) |
| **Course / Course ID** | Computational Thinking (`CSC10014`) |
| **Lecturers** | Nguyễn Tiến Huy, Lê Thanh Tùng, Trần Hoàng Quân |
| **Submission Date** | December 23, 2026 (`23/12/2026`) |
| **Project Team** | Group 04 — 6 members (student IDs in Table 9.3) |
| **Audited Code Snapshot** | `2a5e0939ff23c8a3e13f170540f1ad6fcde40898` (`2026-12-23 10:53:21 +0700`) |
| **App Version / Migration Head** | `ui/package.json`: `0.5.0` (ahead of git tag `v0.4`) · Alembic: `0054_formative_difficulty_meta` |
| **Commit History (at Snapshot)** | `1,038` commits (`2026-10-08` to `2026-12-23`) |
| **API / Data Contracts** | OpenAPI `3.1.0` (`docs/openapi.json`, version `0.3.0`) · `pathly-v1` |

> **Scope & Post-Snapshot Note:** The unified product brand is **Pathly**; legacy labels (*Study Companion*) remain only in `README.md` and the `docs/openapi.json` title. All quantitative metrics, counts, and status labels in this report are verified strictly at commit **`2a5e093`** (`2026-12-23`). After the snapshot was audited, `origin/main` advanced by 25 commits to `c75e90a` (notably unifying PostgreSQL 17 across Compose/CI `#664`, retiring Classic UI `#651`, bounding vetting HTML regexes against ReDoS `#639`, tightening K-12 parental consent `<= 18` `#648`, metering 5 heavy LLM routes `#647`, failing closed on YouTube K-12 `contentRating` `#645`, adding Mina backup chat models `#663`, flashcards `#667`, and formative hardening `#668`); those post-snapshot commits are excluded from the audited counts below to preserve measurement integrity.

---

## Executive Summary

University Computer Science / Information Technology (IT/CS) students and high school (K-12) learners in Vietnam routinely face four obstacles when studying independently: (i) fragmented course syllabi that are tedious to convert into feasible weekly plans; (ii) overwhelming online resources lacking quality vetting, licensing compliance, and level fit; (iii) disconnected spaced-repetition tools divorced from course structure; and (iv) general-purpose LLM chatbots that hallucinate citations, reveal final answers prematurely, or lack age-appropriate safety guardrails.

**Pathly** addresses these four gaps through a strict, unidirectional two-layer Python architecture (pure domain logic in `src/app/` separated from HTTP/ORM infrastructure in `src/assistant/backend/`), a React 19 + TypeScript single-page application (default Night UI plus optional Classic UI), an asynchronous database-backed worker, dual-database SQLite/PostgreSQL parity, and a Caddy reverse proxy. Two onboarding paths—*Goal-first* (for goal-driven self-learners) and *Syllabus-first* (for learners with course documents)—converge into one weekly core study loop built around three primary tabs (`Roadmap`, `Library`, `Schedule`) and the floating companion **Mina**.

### Verified Key Performance Indicators (KPI Snapshot)

| KPI | Verified Value | Measurement Context / Evidence Scope |
| :--- | :--- | :--- |
| **API & Schema Scale** | `117` paths / `139` operations (`17` tags); `73` DB tables (`72` app + `alembic_version`), `54` migrations | HEAD `2a5e093` (`docs/openapi.json`, `db/schema.sql`, `alembic/versions/`). |
| **1,000-Account Load Test (`#168`)** | `c=25`: p95 `1,009.1 ms`; `c=50`: p95 `1,880.4 ms` (`0` errors, PASS `< 2,000 ms`); `c=100`: p95 `3,731.7 ms` (FAIL) | PostgreSQL 16 + Caddy, `API_WORKERS=2`, `LLM_PROVIDER=fake`, measured `2026-11-23` (pre-`#233`). |
| **Catalog Snapshot Impact (`#232`)** | `1,500`-source catalog (in-process p50): `graph` `158.8 → 21.3 ms`; `/concepts/{id}/sources` `148.3 → 10.5 ms`; `5×` catalog adds only `+0.1%` Python work | Measured `2026-11-30` and verified by `tests/test_catalog_cache.py`. |
| **AI Evaluation (Live & Offline)** | Syllabus Phase 2 (10 TXT, Live Gemini): F1 `1.000`; Q&A UC-12 (Live): `28/30` (`93.3%`); KG Live (5 CS): Concept F1 `0.573`, Strict Edge F1 `0.052`; Resources Live (`limit=10`): P@5 `0.688`, nDCG@5 `0.463` | Phase 2 (`2026-11-04`) and `live-eval-279` (`2026-12-02`, Gemini Flash-Lite). Post-fix live reruns remain pending. |
| **Test Coverage & Invariants** | `162` backend `pytest` files, `113` UI Vitest files, `18` Playwright E2E specs (`7` projects); Week 4: `921` SQLite pass / `1,166` PG16 pass; `0/50` K-12 adult-mode bypasses | HEAD `2a5e093` and `week-4.md` (`3e4f97d`). |
| **Evaluation Datasets** | `43` syllabus `.gold.json` (`94` files), `5` gold KGs, `161` candidate resources (`30` stages), `60` exercises, red-team suite (`30` leak, `24` companion, `20` piracy, `15` injection, `10` PII) | Direct inventory count in `eval/` at HEAD `2a5e093`. |
| **End-to-End Lifecycle (Live Gemini)** | Gate 1 (ML Goal → 8-course map): `4m 49s`; Gate 2a (CSC10014): `50s`; Gate 2b (74-course curriculum): `56s`; Gate 2 K-12 (Math 11): `1m 36s` | Re-test `lifecycle-round-2` (`2026-12-17`, `main@da62bbe`). |

**MVP Status and Core Limitations:** At HEAD `2a5e093`, the core study loop, strict owner-level authorization, K-12 safety barriers, 3-type syllabus classifier, ADR 004 Option B formative assessment lane, and all 6 critical issues uncovered during the *Lecturer Review* (`2026-12-20`) are implemented and verified. Four key limitations remain openly tracked: (1) load-test throughput saturates near `c ≤ 50` concurrent sessions on `API_WORKERS=2`, and the **`#233` performance fixes** (Argon2id tuned to `19 MiB / 1 lane`, DB lock released before hashing, hourly `prune_sessions` job, explicit pool caps) **have not yet been re-benchmarked**; (2) the *Live AI Evaluation Gate* (`#319`) for post-fix KG extraction, resource vetting, and formative human review remains pending; (3) `2` strict red-team `xfail` gates (`#160`) remain open (`2/20` pirated URLs and `1/15` HTML injection pages); and (4) the real-user Alpha Testing log (`alpha-testing-protocol.md`) and 5-user usability sheet (`#165`) remain blank templates in the repository.

---

## Report Coverage Matrix

This matrix maps all seven technical evaluation domains directly to their primary chapters, tables, and figures for rapid grading lookup.

| Evaluation Domain | Primary Chapters / Sections | Key Tables | Key Figures |
| :--- | :--- | :--- | :--- |
| **1. UI/UX & Frontend** | Ch. 3 (§3.1–§3.9), Ch. 1 (§1.3), Ch. 8 (§8.4, §8.6) | Tables 3.1–3.4 | Figures 2.2, 3.1–3.5, 8.3 |
| **2. Database & Data Governance** | Ch. 4 (§4.1–§4.7), Ch. 2 (§2.4), Ch. 7 (§7.4) | Tables 4.1–4.4 | Figures 4.1, 4.2, 7.3 |
| **3. AI Pipeline & Mina** | Ch. 5 (§5.1–§5.10), Ch. 8 (§8.3) | Tables 5.1–5.5 | Figures 5.1, 8.1 |
| **4. Security, Privacy & K-12 Safety** | Ch. 6 (§6.1–§6.9), Ch. 4 (§4.6), Ch. 8 (§8.2) | Tables 6.1–6.4 | Figures 5.1 (Trust Boundaries), 3.4 |
| **5. Latency, Performance & Scaling** | Ch. 7 (§7.1–§7.7), Ch. 1 (§1.5), Ch. 4 (§4.5) | Tables 7.1–7.5 | Figures 7.1, 7.2, 7.3 |
| **6. Testing & Evaluation (QA/QC)** | Ch. 8 (§8.1–§8.6), Ch. 10 (§10.4) | Tables 8.1–8.5 | Figures 8.1, 8.2, 8.3 |
| **7. DevOps, Deployment & Teamwork** | Ch. 9 (§9.1–§9.5), Ch. 2 (§2.2, §2.5), Ch. 10 (§10.5) | Tables 9.1–9.4, 10.1 | Figures 2.1, 8.2 |

---

## Table of Contents

*(In Microsoft Word, right-click the automatic table of contents block below and select **Update Field → Update entire table** to refresh exact page numbers.)*

- Executive Summary
- Report Coverage Matrix
- List of Figures, List of Tables & Abbreviations
- **Chapter 1.** Overview, Problem Statement & System Requirements
- **Chapter 2.** System Architecture & Design Decisions
- **Chapter 3.** UI/UX Design & Frontend Engineering
- **Chapter 4.** Database Design & Data Governance
- **Chapter 5.** AI Pipeline, Retrieval & Companion (`Mina`)
- **Chapter 6.** Security, Privacy & K-12 Safety
- **Chapter 7.** Latency, Performance, Scalability & Optimization
- **Chapter 8.** Testing, Scientific Evaluation & Quality Assurance
- **Chapter 9.** DevOps, Deployment, Team Workflow & Risk Management
- **Chapter 10.** Current Limitations, Lessons Learned & Future Work
- References
- **Chapter 11.** Appendices (ADRs 001–004, OpenAPI Catalog, Traceability Matrix, Glossary)

---

## List of Figures

- **Figure 2.1.** Pathly Component & Deployment Architecture (Production Compose & ADR 003)
- **Figure 2.2.** Dual Entry Paths (*Goal-first*, *Syllabus-first*) and Weekly Study Core Loop
- **Figure 3.1.** Three Primary Tabs of Pathly Night UI (`Roadmap`, `Library`, `Schedule` at `1366×768`)
- **Figure 3.2.** Knowledge Graph Visualization in Light Mode and Dark Mode (`v0.4`)
- **Figure 3.3.** Mina Companion UX: Action Confirmation Card, Story Expression, and Achievements Grid
- **Figure 3.4.** Mobile `NodePanel` (`390×844`) and K-12 Registration with Parental Consent
- **Figure 3.5.** Cycle-Blocking Graph Guard (`409`) and Safe Syllabus Update Proposal w/ Undo (`#230`)
- **Figure 4.1.** Entity-Relationship Diagram (ERD) Part 1/2: Domains 1–3 (`30 / 73` tables)
- **Figure 4.2.** Entity-Relationship Diagram (ERD) Part 2/2: Domains 4–6 (`43 / 73` tables)
- **Figure 5.1.** 11-Step AI Pipeline (*Live LLM vs Offline Fallback*) and Trust Boundaries
- **Figure 7.1.** 1,000-Account Load Test (`#168`): Latency Percentiles and Throughput via Caddy
- **Figure 7.2.** 6-Endpoint Breakdown (`c=25`) and Catalog Snapshot / HTTP ETag Impact (`#232`)
- **Figure 7.3.** Top 10 `pg_stat_statements` Queries and PostgreSQL Connection Pool Budget
- **Figure 8.1.** Summary of AI Evaluation Metrics by Evidence Source and Backend Test Growth
- **Figure 8.2.** Multi-Layer Test Pyramid and 3 GitHub Actions CI/CD Workflows
- **Figure 8.3.** Before/After Evidence from the *Lecturer Review* (`2026-12-20`, `#578–#584`)

## List of Tables

- Cover Metadata Table, Executive KPI Table, Report Coverage Matrix
- **Table 1.1.** Architectural Comparison of Pathly Against Related Learning Tools
- **Table 1.2.** Functional Requirements Catalog (FR-01 → FR-12)
- **Table 1.3.** Non-Functional Requirements Catalog (NFR-01 → NFR-10) and SLA/Quality Bar
- **Table 1.4.** Release Timeline from `v0.1` to HEAD `2a5e093`
- **Table 2.1.** Architecture Decision Records Summary (ADR 001 → ADR 004)
- **Table 2.2.** Operating Modes and `dev.py` CLI Groups
- **Table 3.1.** Core Design Tokens for Night UI (Dark/Light) and Classic UI
- **Table 3.2.** Mina Companion UI Access States and K-12 Gating
- **Table 3.3.** Frontend Source Code Organization (`ui/src/`)
- **Table 3.4.** UX Verification Summary Across Representative Issues (`#53` → `#613`)
- **Table 4.1.** Exact Allocation of 73 Database Tables Across 6 Business Domains
- **Table 4.2.** Condensed Data Dictionary for Core Integrity-Bearing Entities
- **Table 4.3.** Major Milestones Across 54 Alembic Migrations (`0001` → `0054`)
- **Table 4.4.** Least-Privilege PostgreSQL Roles Matrix (`pathly_owner` vs `pathly_app`)
- **Table 5.1.** 11-Step AI Pipeline Matrix: *Live LLM vs Offline Fallback* at HEAD `2a5e093`
- **Table 5.2.** Internal LLM Token Pricing and Fault-Tolerance Parameters
- **Table 5.3.** Seven-Criteria Resource Vetting Weights (`vetting/score.py`)
- **Table 5.4.** Formative Assessment Difficulty Profiles (`standard`, `advanced`, `k12`)
- **Table 5.5.** Standardized and HEAD-Extended `fallback_reason` Codes
- **Table 6.1.** Threat Model Mapped to OWASP ASVS and OWASP LLM Top 10
- **Table 6.2.** Trade-Off Comparison: Opaque Server-Side Sessions (SHA-256) vs Stateless JWT
- **Table 6.3.** Sliding-Window Rate Limiting Rules (`429 Retry-After`)
- **Table 6.4.** AI Guardrails, PII Filtering, and K-12 Safety / Crisis Intervention Controls
- **Table 7.1.** 1,000-Account Load Test Results via Caddy (`2026-11-18` vs `2026-11-23`)
- **Table 7.2.** Per-Endpoint Latency Breakdown at `c=25` (`2026-11-18`, `1,000` calls each)
- **Table 7.3.** Optimization Mechanisms and Measured Impact (`#232` Snapshot, ETag, Cache, Worker)
- **Table 7.4.** Real-World PDF Ingestion Latency (CSC10014 Slides, Local SQLite)
- **Table 7.5.** Performance Fixes Merged in `#233` (Pending Load-Test Re-Verification)
- **Table 8.1.** Requirements Traceability Matrix (FR/NFR → Tests, Benchmarks & Reports)
- **Table 8.2.** AI Benchmark Results Segregated by Evidence Source (Live / Offline / Synthetic)
- **Table 8.3.** Weekly Automated Test Progression (`week-1` → `week-4` → HEAD `2a5e093`)
- **Table 8.4.** Seven Playwright E2E Projects and Coverage Scope
- **Table 8.5.** Six Critical *Lecturer Review* Findings (`2026-12-20`) and Verified Fixes
- **Table 9.1.** Production Service and Port Matrix (`docker-compose.prod.yml`)
- **Table 9.2.** Three GitHub Actions Workflows (`ci.yml`, `pages.yml`, `release.yml`)
- **Table 9.3.** Team Ownership, Folder Boundaries, and Git Commit Statistics
- **Table 9.4.** Technical and Schedule Risk Register
- **Table 10.1.** Prioritized Development Roadmap (P0 / P1 / P2)
- **Table 11.1.** Complete OpenAPI 3.1.0 Endpoint Inventory Across 17 Tags (`117` paths, `139` ops)
- **Table 11.2.** Key Source Files and Issues Traceability Matrix

## List of Abbreviations

| Abbreviation | Full Term |
| :--- | :--- |
| **ACME** | Automatic Certificate Management Environment (automated TLS certificate provisioning). |
| **ADR** | Architecture Decision Record. |
| **AST** | Abstract Syntax Tree (used for automated architectural layer and prompt scans). |
| **BM25** | Best Matching 25 (probabilistic term-frequency ranking function). |
| **CAS** | Compare-And-Swap (atomic job claiming mechanism on database queues). |
| **CLO** | Course Learning Outcome. |
| **DAG** | Directed Acyclic Graph. |
| **EDF** | Earliest Deadline First (deadline-prioritized scheduling algorithm). |
| **ERD** | Entity-Relationship Diagram. |
| **ETag** | Entity Tag (HTTP conditional caching validator). |
| **FSRS** | Free Spaced Repetition Scheduler. |
| **GDPT** | Vietnam General Education Curriculum (*Giáo dục Phổ thông* 2018). |
| **IA** | Information Architecture. |
| **IDOR** | Insecure Direct Object Reference. |
| **KG** | Knowledge Graph. |
| **MMR** | Maximal Marginal Relevance (diversity-aware reranking algorithm). |
| **nDCG@K** | Normalized Discounted Cumulative Gain at rank K. |
| **OER** | Open Educational Resources. |
| **OMML** | Office Math Markup Language (Word `.docx` equation XML format). |
| **PII** | Personally Identifiable Information. |
| **ReDoS** | Regular Expression Denial of Service. |
| **SLA / SLO** | Service Level Agreement / Objective. |
| **SSRF** | Server-Side Request Forgery. |
| **WCAG** | Web Content Accessibility Guidelines. |
| **XXE** | XML External Entity injection. |

---

# Chapter 1. Overview, Problem Statement & System Requirements

*This chapter frames the real-world problem, target user segments, comparative positioning against existing tools, and locks the Functional Requirements (FR), Non-Functional Requirements (NFR), and Non-goals traced throughout the engineering and verification chapters.*

## 1.1. Problem Statement, Objectives & MVP Scope

In Vietnamese higher education and secondary schooling, course materials arrive in heterogeneous formats—text-layer PDFs, scanned image PDFs, Word documents with mathematical formulas, slide decks, and multi-course degree frameworks. Manually transforming a raw syllabus into a prerequisite-ordered weekly plan with vetted resources and review schedules takes roughly 2–3 hours per course (`APP_SPECIFICATION.md` §15). Meanwhile, relying directly on unconstrained general-purpose LLM chatbots introduces three severe risks: (i) fabricated URLs and ungrounded citations; (ii) immediate disclosure of final answers that undermines active recall; and (iii) absence of privacy controls, copyright safeguards, and age gating for minors.

**Pathly** aims to deliver a *verifiable adaptive study companion* anchored on three engineering principles:
1. **Cite-or-Refuse / Verify-or-Drop:** Every parsed syllabus fact, recommended learning resource, Q&A response, and AI-authored formative question must trace back to a source page or verified catalog entry; when evidence is missing, the system abstains rather than fabricating content.
2. **Safety & Privacy by Design:** Strict owner-based tenant isolation, PII stripping prior to external search, prompt-injection defense, anti-leak answer separation, and fail-closed age gating for K-12 learners.
3. **Resilient Dual-Mode Execution:** Deterministic offline fallbacks decouple core reliability and reproducible testing from external LLM availability and cost.

**Locked MVP Scope:** Pathly targets (1) **University IT/CS curricula** (generalized across core computing courses) and (2) **Vietnam High School K-12** (`account_level = k12`), sharing one underlying engine and layout while adapting Vietnamese labels, GDPT 2018 subject structures, and K-12 safety filters.

## 1.2. Target Users, Personas & Usage Context

The product specification (`APP_SPECIFICATION.md` §2.3) defines four representative personas spanning both entry paths and educational tiers:

- **Lan (Year 1 University Student — Multi-Course *Syllabus-first*):** Imports multiple course syllabi simultaneously to surface midterm/final deadlines, balance weekly study loads, and avoid pre-exam congestion.
- **Huy (Year 2 University Student — Curated Resources):** Overwhelmed by unvetted tutorials online; needs 3–5 verified, level-appropriate resources per topic with clear selection rationale.
- **Minh Anh (Grade 11 High School Student — K-12 Vietnam):** Studies under the GDPT 2018 curriculum (Math, Physics, Informatics), requiring natural Vietnamese phrasing, age-safe resources, and parental consent during under-18 registration.
- **Tùng (Self-Directed CS Learner — *Goal-first*):** Has no formal syllabus; wants to select a learning goal, take a concise diagnostic to skip already-mastered topics, and follow a prerequisite-ordered Knowledge Graph.

## 1.3. Dual Entry Paths & Core Study Loop

Both entry paths converge into one canonical data model and weekly workflow:

1. ***Goal-first* Entry Path:** Choose a learning goal → self-assess baseline proficiency (`basic` / `intermediate` / `advanced`) → take a short diagnostic test (≤ 8 questions; ≥ 3 questions required to skip a course) → receive a **Tiered Program Map** (`Tier 1 → Tier 2 → Tier 3/4`) with pacing estimates and deadline feasibility warnings.
2. ***Syllabus-first* Entry Path:** Upload or paste one or more syllabi/curricula → classify into three document types (`detailed_weekly`, `outcomes_or_topics`, `program_curriculum`) → inspect and manually correct extracted fields on a preview screen → extract concepts, build a cycle-free prerequisite DAG, and populate five structured course blocks (`Course Info`, `CLO`, `Content`, `Assessment`, `Textbook`). Subsequent mid-term updates use diff proposals that preserve existing learner progress.
3. **Weekly Core Loop:** Review scheduled study blocks in *Today / Schedule* → study verified resources and cited Q&A at the active stage → pass stage formative checks (*Stage Gating*) → complete due **FSRS-6** spaced-repetition reviews → inspect *Insights*, accept adaptive roadmap adjustments, and engage with **Mina**.

## 1.4. Comparison With Related Approaches

Table 1.1 positions Pathly qualitatively against four established categories of study software across six architectural criteria. Note that this comparison evaluates structural design capabilities rather than head-to-head empirical benchmarks.

| Criterion | Traditional LMS (e.g., Moodle/Canvas) | Static Notes / Roadmaps (e.g., Notion, roadmap.sh) | Standalone Flashcards (e.g., Anki) | Unconstrained LLM Chatbot | **Pathly (Proposed Architecture)** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Multi-format *Syllabus-first* Parsing** | Manual instructor setup | Manual | Not supported | Unstructured; prone to misplacing exams in Week 1 | **Yes** (3-type classifier, `resolved_week`, human preview, diff-preserving updates) |
| **Prerequisite DAG & *Stage Gating*** | Linear module locks only | Static diagram, no cycle validation | None | No persistent DAG state | **Yes** (cycle-free DAG, Tier Map + Weekly Path, strict/soft gating) |
| **Vetted Resources & Copyright Hygiene** | Instructor-dependent | Manual links, prone to link rot | None | Frequently hallucinates URLs or low-quality links | **Yes** (ADR 004, `safe_fetch`, link checks, *curate or abstain*) |
| **Cite-or-Refuse & Anti-Leak Controls** | No AI Q&A | None | None | Reveals answers immediately; hard to verify page | **Yes** (`/ask` verbatim quote verification, 3-level deterministic `/hints`) |
| **Course-Aware FSRS Spaced Repetition** | None | None | **Strong** (isolated from curriculum) | No persistent review schedule | **Yes** (`fsrs 6.3.2`, 21 params linked to roadmap stages) |
| **K-12 Safety, PII Stripping & Injection Defense** | Institutional admin | Not specialized | N/A | Vendor-generic policies only | **Yes** (`account_level = k12`, age-gate, PII filter, VN crisis hotlines, red-team suite) |

*Table 1.1. Architectural comparison of Pathly against related learning tool categories (qualitative feature analysis).*

## 1.5. System Requirements Catalog (FR, NFR & Constraints)

Synthesizing `APP_SPECIFICATION.md` §§14–15, `docs/contracts/pathly-v1.md`, and repository invariants (`AGENTS.md`), Tables 1.2 and 1.3 define the requirements traced directly in Chapter 8.

| ID | Requirement Name | Core Specification & Constraints | Status at HEAD `2a5e093` |
| :--- | :--- | :--- | :--- |
| **FR-01** | Identity, Auth & Access Control | Register/login, data-minimized `birth_year`, parental consent `< 18`, temporary lockout, export/delete account, strict `owner_id` isolation. | `[Implemented & Verified]` |
| **FR-02** | Multi-Format Page-Level Ingestion | PDF, DOCX (with OMML), PPTX, JPEG, PNG, TXT; ≤ 20 MB; detect scanned PDFs and invoke Vietnamese OCR on garbled text layers. | `[Implemented & Verified]` |
| **FR-03** | 3-Type Syllabus Classification & Parse | Classify `detailed_weekly`, `outcomes_or_topics`, `program_curriculum` (Uni & GDPT 2018), compute `resolved_week`, preview edit, quote grounding. | `[Implemented & Verified]` |
| **FR-04** | *Goal-first* Onboarding & Diagnostic | Goal mapping, self-leveling, ≤ 8 diagnostic Qs (≥ 3 Qs to mark course known), generate tiered Program Map with pacing estimates. | `[Implemented & Verified]` |
| **FR-05** | Knowledge Graph & 2-Level Roadmap | Cycle-free prerequisite DAG, progress-preserving updates, interactive canvas / accessible list toggle, undo snapshots. | `[Implemented & Verified]` |
| **FR-06** | Verified Catalog & Resource Finder | Combine curated catalog and `safe_fetch` web search, 7-criteria rubric, MMR diversification (≤ 5/stage), or abstain if insufficient. | `[Partially Implemented]` *(live vetting re-eval pending)* |
| **FR-07** | Cited Q&A & Tiered Hints | `/ask` verbatim quote verification (`MIN_COVERAGE = 0.4`); `/hints` 3-level deterministic ladder locking solution until ≥ 1 attempt. | `[Implemented & Verified]` |
| **FR-08** | Formative Stage Checks & Gating | Dedicated `ai_formative` lane (ADR 004 Option B), mandatory `source_page` + `quote`, non-repeating retries, strict/soft stage unlocking. | `[Partially Implemented]` *(live LLM & human gate `#632` pending)* |
| **FR-09** | FSRS-6 Spaced Repetition | Compute stability/difficulty/retrievability, serve due reviews, record ratings with idempotency keys. | `[Implemented & Verified]` |
| **FR-10** | Scheduler, Today & Weekly Recap | Editable availability/busy blocks, EDF auto-scheduling considering exam dates, *Today* view, notifications, weekly insights. | `[Implemented & Verified]` |
| **FR-11** | Mina Companion | Reply in learner's language (Vietnamese when prompted in VN), live progress context, confirmed action cards, story & badges, 15 min/day cap. | `[Implemented & Verified]` *(live requires separate API key)* |
| **FR-12** | Admin Catalog, Costs & Takedown | Resource verify/reject queue, exercise pointer CRUD, link health monitoring, LLM/search cost dashboard (`admin_only`). | `[Implemented & Verified]` |

*Table 1.2. Functional Requirements catalog (FR-01 → FR-12) at HEAD `2a5e093`.*

| ID | Quality Attribute | Target SLA / Quality Bar | Evidence / Current Status |
| :--- | :--- | :--- | :--- |
| **NFR-01** | Syllabus Parsing Time | ≤ 8-page syllabus `< 30 s` | `[Implemented & Verified]` (Gate 2a end-to-end: `50 s`; local parser `≈ 14.4 ms`) |
| **NFR-02** | Roadmap & Resource Time | Roadmap `< 5 s`; node source search p95 `< 20 s` | `[Partially Implemented]` (async worker; live search p95 unmeasured) |
| **NFR-03** | High-Concurrency API Latency | p95 `< 2 s` across 1,000 accounts under bounded load | `[Partially Implemented]` (PASS `c ≤ 50`, FAIL `c ≥ 100`; `#233` un-rebenchmarked) |
| **NFR-04** | AI Operating Cost | `< $0.50` / active learner / month | `[Partially Implemented]` (`llm_usage` + 7d cache present; no full-month pilot data) |
| **NFR-05** | UI Responsiveness & A11y | WCAG AA, responsive down to `360 px`, ≥ 30-node graph `≥ 50 fps` on mid-range laptop, `0` cycles | `[Implemented & Verified]` (`115–117 fps` unthrottled Chrome; mid-range laptop unmeasured) |
| **NFR-06** | Deterministic Offline Tests | All unit/integration tests offline (`LLM_PROVIDER=fake`, in-memory SQLite, `clock` fixture) | `[Implemented & Verified]` |
| **NFR-07** | Dual-Database Parity | SQLite local/test ↔ PostgreSQL prod (`schema.sql` = Alembic = ORM) | `[Implemented & Verified]` (PG 16 Compose vs PG 17 CI noted) |
| **NFR-08** | Extraction & Ranking Quality | Parse F1 `≥ 90%`, P@5 `≥ 80%`, nDCG@5 `≥ 75%`, dead links `≤ 1%` (7d), cited Q&A `≥ 90%` | `[Partially Implemented]` (Parse & Q&A pass; live KG & Resources below gate) |
| **NFR-09** | Security & K-12 Safety | `0` cross-user IDOR leaks, `0` adult-mode bypasses on K-12, `0` committed secrets | `[Implemented & Verified]` (`2` strict red-team `#160` `xfail` gates remain) |
| **NFR-10** | Write Integrity & Reliability | Idempotent review/roadmap writes; draft retention across session expiry; `0` progress loss on update | `[Implemented & Verified]` (verified post-`#578–#584`) |

*Table 1.3. Non-Functional Requirements catalog (NFR-01 → NFR-10). Targets sourced from `APP_SPECIFICATION.md` §§14–15 and `week-4-load-test.md`.*

## 1.6. Non-Goals & Release Timeline

Per `APP_SPECIFICATION.md` §16, Pathly explicitly **excludes**: formal degrees or certificates; rewriting textbooks or hosting full-text copyrighted content (ADR 004); closed MOOC hosting; ads, monetization, or payment gateways; native iOS/Android apps or PWAs; standalone teacher/parent accounts; full two-way Moodle/Google Calendar sync (`.ics` export is provided instead); voice input or handwriting OCR; and sexual content or age-gated romantic companion modes for under-18 accounts.

One intentional architectural evolution requires explicit disclosure: the early Non-goal *"no AI-authored questions"* (`README.md`, `APP_SPECIFICATION.md` §16) was superseded in a tightly bounded way by **ADR 004 §6 Option B** (`#315`, `#332`). Verbatim exercises in `catalog` and `user_material` remain strictly human/source-authored, while a dedicated `ai_formative` lane permits AI-drafted formative checks *only* when carrying verifiable `source_page` and `quote` citations.

| Release | Date | Git Ref / Migration Head | Key Engineering Milestones & Snapshot Metrics |
| :--- | :--- | :--- | :--- |
| **`v0.1`** | `2026-11-01` | Tag `3598b44` · `0003_source_visual_notes` | Page-level PDF ingest, BM25 cited Q&A, core auth, wireframes. `168` backend tests, `20` benchmark cases. |
| **`v0.2`** | `2026-11-03` | Tag `c98641c` · `0007_search_metrics` | Core loop (syllabus → roadmap → resources), `safe_fetch`, vetting judge, job queue, 7d cache, `#costs`, ADR 003. |
| **`v0.3`** | `2026-11-08` | Tag `2a8b03e` · `0013_concept_source_refs` | Verified catalog (ADR 004), node sources, verbatim exercise bank, KG API with cycle `409`. `719` SQLite tests. |
| **`v0.4`** | `2026-11-12` | Tag `dba6fb1` · `0013_concept_source_refs` | Interactive `GraphCanvas`, prod Compose + Caddy + `pathly_app` role + daily backup. `769` SQLite / `982` PG16, `209` Vitest, `48` E2E. |
| **`v0.5`** | `2026-11-30` | Notes `0787a63` *(no local git tag)* · `0022_exercise_pointers` | Unified recommender, FSRS, OCR (`#226`), K-12 safety, `#168` load test (p95 `1,880 ms` @ `c=50`). `1,082` collected backend tests, `274` Vitest, `106` E2E. |
| **HEAD** | `2026-12-23` | `2a5e093` · `0054_formative_difficulty_meta` | `pathly-v1` contract, 3-type classifier, `builder.py` wired, default Night UI, formative ADR 004 B (`#632`), Mina story (`#613`), `#233` & *Lecturer Review* fixes (`#578–#584`). `162` pytest / `113` Vitest / `18` E2E files. |

*Table 1.4. Release timeline from `v0.1` to HEAD `2a5e093` (compiled from `docs/releases/v0.1–v0.5.md` and `git refs/tags`).*

> **Key Takeaways — Chapter 1:**
> - Pathly unifies *Goal-first* and *Syllabus-first* onboarding into one verifiable weekly core loop tailored to both IT/CS undergraduates and Vietnam K-12 students.
> - *Cite-or-Refuse* and *Safety by Design* are formalized as 12 FRs and 10 quantitative NFRs with transparent status badges.
> - Remaining MVP gaps center on evidence closure: live LLM re-evaluation, post-`#233` load testing, and real-user Alpha testing.

---

# Chapter 2. System Architecture & Design Decisions

*This chapter defines the two-layer architecture, production deployment topology, API contracts, Architecture Decision Records (ADR 001–004), and configuration modes. Following the Single Source of Truth principle, detailed AI algorithms, security defenses, and latency analyses reside in Chapters 5, 6, and 7 respectively.*

## 2.1. Two-Layer Python Architecture (ADR 003)

Starting in `v0.2`, the backend enforces a strict unidirectional two-layer architecture under **ADR 003** to isolate pure domain logic from web transport and ORM concerns:

- **Pure Domain Layer (`src/app/`):** Organizes 18 cohesive packages (`catalog`, `companion`, `concepts`, `curator`, `formative`, `ingest`, `items`, `llm`, `materials`, `onboarding`, `planner`, `qa`, `recommend`, `retrieval`, `roadmap`, `search`, `syllabus`, `vetting`) plus 4 top-level modules (`db.py`, `finder.py`, `language.py`, `safety.py`). It carries **zero imports** of `fastapi`, `starlette`, `assistant.*`, or `HTTPException`.
- **HTTP & Infrastructure Layer (`src/assistant/backend/`):** Houses FastAPI routers (18 `routes_*.py` modules), Pydantic schemas, auth/RBAC dependencies, SQLAlchemy models, in-memory caches, DB-backed rate limiters, the `services.py` adapter, background `worker.py`, and environment configuration.

Compliance is **enforced automatically** via an AST scanner in `tests/test_layers.py` (including lazy imports nested inside functions) on every pull request. This enables fast, offline unit tests and seamless reuse across the API server, background worker, and `dev.py` CLI.

## 2.2. Component & Deployment Topology

Figure 2.1 depicts the production Docker Compose architecture (`deploy/docker-compose.prod.yml`) alongside the ADR 003 boundary. Six containers fulfill distinct responsibilities: `web` (Caddy proxy providing TLS/ACME, compression, security headers, static SPA serving, and `/api/*` routing), `api` (Uvicorn running multiple FastAPI workers under least-privilege role `pathly_app`), `worker` (background job runner using atomic CAS claims), `migrate` (one-shot Alembic upgrader running as `pathly_owner`), `db` (PostgreSQL isolated on `internal: true` with no host port exposure), and `backup` (daily `pg_dump` job retaining 7 custom-format dumps).

![Pathly Component & Deployment Architecture](assets/fig01_architecture.png)

*Figure 2.1. Pathly component and deployment architecture under Production Docker Compose and ADR 003. Source: `deploy/docker-compose.prod.yml`, `deploy/Caddyfile`, `db/postgres/roles.sql`, `tests/test_layers.py` (HEAD `2a5e093`).*

From a learner's perspective, these services orchestrate the two entry paths and weekly study cycle illustrated in Figure 2.2, establishing the mental model referenced throughout Chapters 3–5.

![Dual Entry Paths and Weekly Study Core Loop](assets/fig02_user_flows.png)

*Figure 2.2. Dual entry paths (*Goal-first* and *Syllabus-first*) converging into the weekly study core loop across three primary tabs and the floating Mina launcher. Source: `docs/contracts/pathly-v1.md`, `src/app/onboarding/diagnostic.py`, `src/app/roadmap/gating.py`.*

## 2.3. API Contracts (`docs/openapi.json` & `pathly-v1`)

Frontend–Backend communication relies on two automatically synchronized contracts:

- **OpenAPI `3.1.0` (`docs/openapi.json`, API `0.3.0`):** At HEAD `2a5e093`, the specification exposes **`117` paths** and **`139` operations** (`57 GET`, `56 POST`, `11 DELETE`, `8 PUT`, `7 PATCH`) distributed across **`17` distinct operation tags** (7 operations carry multiple tags). Contract drift is prevented by `tests/test_openapi.py`.
- **`pathly-v1` Data Contract (`docs/contracts/pathly-v1.md`):** Locks JSON payloads for parallel UI/Backend development (mirrored in `ui/src/demo-data/pathly-v1-mock.json`), codifying: (i) university ↔ K-12 label maps; (ii) isolated `ai_formative` schema requiring `source_page`/`quote`; (iii) anti-cheat omission of `correct_index`/`expected_answer`/hints on question fetch; (iv) `resolved_week` calculation preventing exams from defaulting to Week 1; (v) `provider: "llm" | "offline"` and `fallback_reason` telemetry; and (vi) `gating_pass_threshold = 80`.
- **Uniform Error Envelope:** All `/api/v1` error responses return `{"error": {"code", "message"}}` (accompanied by `Retry-After` on HTTP `429`), allowing the UI to render clear, actionable messages without exposing stack traces.

## 2.4. Tech Stack & Architecture Decision Records (ADR 001 → 004)

Table 2.1 consolidates the four project ADRs using a structured Context / Decision / Rejected Alternatives / Trade-offs matrix.

| ADR & Status | Context | Decision | Rejected Alternatives | Consequences & Trade-Offs |
| :--- | :--- | :--- | :--- | :--- |
| **ADR 001** *(Accepted, `2026-10-25`, `#12`)* | Local/CI tests must run rapidly without Docker, while production requires concurrent multi-user durability. | SQLite for local/test (`PRAGMA foreign_keys=ON`, WAL) + PostgreSQL 16 for staging/prod; portable `db/schema.sql` (`TEXT` UUID, ISO-8601 UTC `TEXT`, JSON in `TEXT`) + Alembic. | SQLite-only in prod (write contention); Postgres-only everywhere (slower CI/onboarding); Prisma/Drizzle (stack mismatch). | Strong dual-DB parity and fast test loops; **trade-off**: avoids Postgres-specific types (`JSONB`/`pgvector`) and requires SQLite-safe migrations. |
| **ADR 002** *(Accepted, `2026-10-29`, `#18`)* | Course capstone requires zero/low-cost staging with HTTPS, containerization, and non-root execution. | **Vercel** (React/Vite SPA), **Render/Railway/Fly.io** (Docker FastAPI, UID 1000), and Managed PostgreSQL 16; self-hosted prod stack via Compose + Caddy. | Large VPS or Kubernetes cluster for MVP (unnecessary cost and ops burden). | Minimal cost and reproducible builds; **trade-off**: Render free tier sleeps after 15 min (`30–50 s` cold start). |
| **ADR 003** *(Accepted, `2026-11-02`, `#48`)* | Domain logic risked tangling with FastAPI routes, impeding offline tests and worker/CLI reuse. | Unidirectional 2-layer layout (`src/assistant/backend/` → `src/app/`), enforced by AST scan in `tests/test_layers.py`. | Flat single package or microservices (IPC/deployment overhead exceeds 6-person team scale). | Clean boundaries and rapid offline tests; **trade-off**: requires thin DTO/ORM adapter in `services.py`. |
| **ADR 004** *(Proposed, `2026-11-05`, `#93`; Option B `#315/#332`)* | Learning resources must be free, credible, licensed, non-infringing, and free of hallucinated test items. | On-demand verified catalog across 15 declared providers (`catalog_sources.yaml`), ROR + OpenAlex CC0 authority tiers, metadata + `evidence_quote ≤ 300` chars only, 48h takedown SLA. **§6 Option B**: isolated `ai_formative` lane requiring `source_page` + `quote`. | Storing third-party full-text PDFs/HTML (copyright liability); unrestricted LLM question authoring (hallucination risk). | High legal and academic integrity; **trade-off**: narrower initial catalog coverage, and outline-grounding extension (`#579`) awaits formal team sign-off. |

*Table 2.1. Summary of Architecture Decision Records (ADR 001 → ADR 004). Note minor version drift: ADR 001/002 and `docker-compose.prod.yml` run PostgreSQL 16, whereas CI `postgres-integration` runs PostgreSQL 17.*

## 2.5. Configuration Modes & `dev.py` CLI

A single environment-driven configuration (`src/assistant/backend/config.py`, `ui/vite.config.ts`) toggles seamlessly across four runtime modes without altering domain code (Table 2.2).

| Mode / Environment | Key Variables | Database & AI Provider | Primary Purpose |
| :--- | :--- | :--- | :--- |
| **`fake` / Local QA** | `LLM_PROVIDER=fake`, `DATABASE_URL=sqlite:///...` | SQLite in-memory/file, scripted `FakeLLM` | Deterministic unit/integration tests and zero-cost offline development. |
| **`demo` (GitHub Pages)** | `VITE_CHECK_MODE=demo`, `VITE_BACKEND_MODE=legacy-demo` | No backend; static `course.json` & `pathly-v1-mock.json` | Interactive browser preview and static contract tests. |
| **`backend` (Dev / Live)** | `VITE_BACKEND_MODE=api`, `VITE_UI=night` (default) or `classic` | SQLite WAL or Compose PG; opt-in Gemini via `LLM_API_KEY` | End-to-end integration testing (`night-api`, `backend-ui`). |
| **`prod` (Compose Prod)** | `deploy/docker-compose.prod.yml`, `RUN_MIGRATIONS=0`, `API_WORKERS=4` | PostgreSQL 16-alpine (`pathly_app`), Caddy HTTPS, daily backup | Load testing (`#168`) and hardened reverse-proxy deployment. |

*Table 2.2. Primary operating modes of Pathly.*

Standardized cross-platform workflows are exposed via **`dev.py`** (`src/devcli/__main__.py`) across five command groups: `ui` (`install`, `dev`, `test`, `build`, `e2e`), `ai` (`syllabus`, `syllabus-preview`, `concepts`, `items`, `tag-catalog`, `catalog-ingest`, `benchmark`, `chat`), `db` (`init`, `seed-institutions`, `seed-catalog`, `seed-pointers`, `snapshot-catalog`, `scan-secrets`), `qa` (`test`, `lint`, `report`), and `devops` (`check`, `ci`, `branch`, `commit-msg`, `install-hooks`).

> **Chapter Boundary (Single Source of Truth):** This chapter locks the overarching architecture. UI/UX engineering is detailed in **Chapter 3**, schema/migrations in **Chapter 4**, AI pipelines and Mina internals in **Chapter 5**, threat modeling and K-12 safety in **Chapter 6**, latency benchmarks and scaling in **Chapter 7**, testing/evaluation in **Chapter 8**, and CI/CD operations in **Chapter 9**.

> **Key Takeaways — Chapter 2:**
> - AST-enforced ADR 003 separation allows pure domain logic to execute identically inside FastAPI, the background worker, CLI tools, and offline `pytest` suites.
> - OpenAPI `3.1.0` (`117` paths, `139` ops, `17` tags) and `pathly-v1` keep frontend and backend contracts strictly synchronized.
> - Major trade-offs (dual-DB parity, low-cost staging, verified metadata-only catalog) are explicitly documented in ADRs 001–004.

---

# Chapter 3. UI/UX Design & Frontend Engineering

*This chapter covers Information Architecture, user journeys, the two-level Roadmap and Knowledge Graph interface, the Night/Classic design systems, Mina companion UX, responsive hitbox design, accessibility, frontend modularization, and real-world UX verification. Mina's AI architecture and server-side K-12 safety enforcement are detailed in Chapters 5 and 6.*

## 3.1. Information Architecture (IA)

To eliminate duplicate file uploaders, internal spec jargon (legacy codes such as *S4/S5/S6/S10*), and redundant chat boxes, Pathly standardizes navigation around **three primary tabs** plus **one persistent floating companion launcher**:

1. **`Roadmap`:** Unified learning hub comprising Level 1 (*Tiered Course Map*) and Level 2 (*Course Workspace*).
2. **`Library`:** Verified catalog resources, personal uploaded materials, filters by subject/concept/verification status, and saved items.
3. **`Schedule`:** *Today* action queue, availability and busy-block editors, deadline-aware study sessions, due FSRS reviews, notifications, and weekly recaps.
4. **Floating `Mina` Launcher:** Animated sprite offering context-aware chat (floating or docked), action confirmation cards, story scenes, and achievement badges.

Figure 3.1 displays all three primary tabs of the default Night UI at `1366×768`.

![Three Primary Tabs of Pathly Night UI](assets/shot_tabs_trio.png)

*Figure 3.1. Three primary tabs of the default Pathly Night UI (`Roadmap`, `Library`, `Schedule`) at `1366×768`. Source: `docs/screenshots/341/{roadmap,library,schedule}.png`.*

## 3.2. User Journey Design

The UI implements the three core journeys from Figure 2.2 with built-in error-prevention patterns:

- ***Goal-first* Journey:** Bilingual goal selector (adapting labels for university vs K-12), self-leveling controls, bounded diagnostic quiz, and a tiered Program Map flagging infeasible weekly workloads against target deadlines.
- ***Syllabus-first* & Progress-Preserving Updates:** Supports file upload (`PDF`, `DOCX`, `PPTX`, `PNG/JPG`, `TXT`, ≤ `20 MB`) or raw text paste (`≤ 120,000` chars), followed by an editable *Preview & Edit* workspace for course info, CLOs, weekly schedule, and grading weights before persistence. When updating an existing course with prior progress, a visual diff proposal (*Undo*-capable, Figure 3.5b) preserves studied stages instead of overwriting progress.
- **Weekly Core Loop:** From *Today / Schedule*, learners launch due sessions → review verified sources and cited Q&A → complete formative *Learning Checks* → review FSRS cards → inspect *Insights / Recap*. Local draft persistence protects unsaved edits when sessions expire.

## 3.3. Two-Level Roadmap & Knowledge Graph Visualization

Pathly decomposes curriculum complexity into two navigable layers:

- **Level 1 — Tiered Course Map (`Tier 1 → Tier 2 → Tier 3/4`):** Places courses by longest-path prerequisite depth. University mode labels tiers *Foundation / Core / Advanced / Specialization*; K-12 mode renders Vietnamese equivalents (*Nền tảng / Trọng tâm / Vận dụng cao / Chuyên sâu*). Lock/unlock status reflects diagnostic and gating outcomes.
- **Level 2 — Linear Weekly Path & 5 Course Blocks:** Inside each course, stages progress linearly (`W1..Wn`) with midterm/final assessments anchored at `resolved_week` (never defaulted to Week 1). Course workspaces present five standardized blocks: **`Course Info`**, **`CLO`**, **`Content`**, **`Assessment`**, and **`Textbook`**.
- **Interactive Knowledge Graph:** Learners toggle seamlessly between visual canvas (`GraphCanvas` / `LivingGraph`) and accessible list view (`GraphListView`). Controls include `GraphFilterBar` (verification status, CLO, week range), `GraphMinimap`, `NodePanel`, local neighborhood graph, and *week* vs *force* layouts. Cycle-creating edge edits return HTTP `409` and display an inline blocked-edge banner (Figure 3.5a). On unthrottled headless Chrome (dev laptop), 300-node canvas panning measured `50.5–54.4 FPS` initially and `115.6–117.1 FPS` after `#108` polish (`GRAPH_108_110_VERIFICATION.md`); mid-range laptop benchmarks remain unmeasured.

![Knowledge Graph in Light Mode and Dark Mode](assets/shot_graph_themes.png)

*Figure 3.2. Knowledge Graph visualization in Light Mode (left) and Dark Mode (right) at `v0.4`. Source: `docs/screenshots/graph-v0.4/{graph-light,graph-dark}.png`.*

## 3.4. Design System & Theme Customization

The frontend stack uses **React `^19.2.0`**, **TypeScript `~5.9.3`**, **Vite `^7.1.0`**, **`@stylexjs/stylex` `^0.19.2`**, **`@astryxdesign/core` & `@astryxdesign/theme-neutral` `0.7.16`**, and **`pdfjs-dist` `6.4.299`** (in-browser PDF viewing). Tailwind CSS, Prisma/Drizzle, Jest, and Cypress are strictly prohibited.

`ui/src/main.tsx` loads **Night UI** (`ui/src/night/main`) by default; **Classic UI** (`classicMain.tsx`) activates only when `VITE_UI=classic` or `VITE_BACKEND_MODE=legacy-demo`, with isolated CSS scopes. Classic UI enforces explicit cascade layers: `reset → study-legacy → astryx-base → astryx-theme → study-app`. Table 3.1 summarizes core design tokens.

| Token Attribute | Night UI — Dark (default) | Night UI — Light | Classic UI (`appearance.ts`) |
| :--- | :--- | :--- | :--- |
| **Typography** | `Geist` (`--sans`), `Geist Mono` (`--mono`), `Newsreader` (`--serif`) | Identical | `@fontsource/{geist,geist-mono,newsreader}` |
| **Background / Foreground** | `--bg: #0b0a12` / `--text: #eeecf8` | `--bg: #f6f5fb` / `--text: #161326` | 6 themes: `night`, `system`, `light`, `dark`, `windy`, `flame` |
| **Semantic Accents** | `--lav: #a99cff`, `--violet: #7b61ff`, `--teal: #5ee6c1`, `--mint: #8be08f`, `--amber: #f5c451`, `--red: #ff7a8a` | `--lav: #5b42e0`, `--violet: #4b32cc`, `--teal: #09775e`, `--mint: #1c7536`, `--amber: #965800`, `--red: #c2253b` | 9 accents + 5 multi-stop gradients (`visible-spectrum`, `neon-aura`, ...) |
| **Radii & Persistence** | `--r: 16px`, `--r-sm: 10px` · `pathly.night.{theme,accent}` (cross-tab `storage` sync) | Identical | `pathly.appearance.v1` *(Phase 1 original 5 accents met WCAG AA `4.84:1 → 7.58:1`)* |

*Table 3.1. Design tokens and theming capabilities across Night UI and Classic UI (`ui/src/night/theme/tokens.css`, `ui/src/features/appearance/`, `docs/progress/phase1/UIUX.md`).*

## 3.5. Mina Companion UX

From a UI/UX standpoint, **Mina** acts as a non-intrusive study companion separated into a floating launcher (`Mina.tsx`) and a docked panel (`MinaPanel.tsx`), illustrated in Figure 3.3:

- **Non-Obstructive Animated Sprite:** Supports `walking`, `dragging`, `standing`, `seated`, `curious`, and `landing` states, plus *"Stop/Resume walking"* controls. Following overlap defects found in the *Lecturer Review*, `Mina.tsx` computes dynamic SVG/CSS `clip-path` punch-outs (`hitPath()`, `OVERLAP_INTERVAL_MS = 250`) and `protectedZone()` clearances so buttons beneath Mina remain clickable.
- **Explicit Action Confirmation (`MinaActionCard`):** Schedule or preference updates proposed by Mina render as preview cards requiring explicit user confirmation before any write executes.
- **Story & Achievements Views:** When docked (`#chat`), Mina offers three tabs—`chat`, `story` (`MinaStory`: chapters, expressions, affection bar, recap, restart confirmation, daily-limit banner), and `achievements` (`MinaAchievements` + unlock notices via `useUnlockNotices`). The compact floating panel shows chat only.

| Access State / Account Profile | Fail-Closed UI Behavior | Experience Safeguard |
| :--- | :--- | :--- |
| **`account_level = k12` or `< 18` years** | `access.ts` returns `"hidden"`; removes the age-gated romantic companion persona mode option entirely; forces `friendship` story route. | Fail-closed: missing `birth_year` or `girlfriend_mode_allowed === false` defaults to `"hidden"`. |
| **University `≥ 18` (unverified)** | Opens explicit `ConfirmAdultModal.tsx` confirmation dialog before calling the verification endpoint. | Replaced earlier 1-click toggle after *Lecturer Review* (`2026-12-20`). |
| **Daily Wellbeing Cap Reached** | Displays a gentle `15 min/day` notice encouraging learners to resume studying or rest. | Avoids awarding badges for prolonged chat sessions. |

*Table 3.2. Mina companion UI access states and K-12 gating (`ui/src/features/mina/access.ts`, `MinaPanel.tsx`, `Mina.tsx`).*

![Mina Companion UX Screens](assets/shot_mina_ux.png)

*Figure 3.3. Mina companion UX (`#613`): action confirmation card (`MinaActionCard`), story expression dialogue (`MinaStory`), and achievements grid (`MinaAchievements`). Source: `docs/notes/uiux/mina-613/{01-confirm-card,02-story-expression,04-achievements}.png`.*

## 3.6. Responsive Design, Hitboxes & Anti-Overlap

Layouts are verified across mobile (`375×812`, `390×844`), laptop (`1366×768`, `1440×900`), and desktop (`1920×1080`) viewports. On narrow screens (Figure 3.4a), `NodePanel` renders as a bottom drawer, Knowledge Graph supports `ListView`, Mina's menu flips orientation (`menuOpensBelow()`), and horizontal overflow is avoided at `375 px`. Remaining touch-target sizing findings (`< 24 px` desktop micro-controls and `30–34 px` mobile buttons below the `44 px` target) are documented transparently in Section 8.6.

![Mobile NodePanel and K-12 Registration Consent](assets/shot_mobile_consent.png)

*Figure 3.4. Mobile `NodePanel` drawer (`390×844`, left) and K-12 registration form requiring parental consent (`#289`, right). Source: `docs/notes/uiux/graph-108-110/08-mobile-node-panel.png`, `docs/screenshots/289/registration-consent.png`.*

## 3.7. Accessibility (WCAG AA) & UI State Hygiene

Pathly targets **WCAG AA** through automated and structural practices:
- **`@axe-core/playwright` Audits:** Embedded in E2E suites; the *Lecturer Review* verified accessible names on all buttons across 6 inspected screens.
- **Keyboard & Contrast Support:** Menu keyboard navigation (`menuKeys.ts`), visible focus outlines, `≥ 4.5:1` contrast verification on Phase 1 accents, and list-view alternatives to canvas rendering.
- **Three Mandatory Screen States:** Primary views implement explicit `loading`, `empty` (with actionable next-step guidance), and `error` (mapped to friendly API error copy without raw stack traces).

## 3.8. Frontend Modularization (`ui/src/`)

To honor team folder ownership (`AGENTS.md`), frontend modules are organized cleanly as shown in Table 3.3.

| Directory / File | Architectural Responsibility |
| :--- | :--- |
| **`ui/src/api/`** | HTTP clients, auth helpers, `pathly-v1` contract adapters, `demoParser.ts`, mock fallbacks (`pathlyV1Mock.ts`, `mockCore.ts`). |
| **`ui/src/components/`** | Shared primitives (`GraphCanvas`, `GraphListView`, `GraphFilterBar`, `GraphMinimap`, `NodePanel`, `Mina`, `VerifiedSourceCard`, `Modal`, `AuthScreen`). |
| **`ui/src/features/`** | Vertical feature slices: `appearance/` (themes/gradients), `learning-check/`, `mina/` (access, story, action card, achievements, notices). |
| **`ui/src/night/`** | Default Night UI screens (`Program`, `Roadmap`, `Stage`, `Library`, `Schedule`, `FreeTime`, `Syllabus`, `Upload`, `Insights`, `Catalog`, `Costs`, `Settings`), tokens, and router. |
| **`ui/src/demo/` & `demo-data/`** | Static GitHub Pages demo runtime and mock JSON fixtures (`pathly-v1-mock.json`, `course.json`). |
| **`ui/src/pages/` & `Workspace.tsx`** | Legacy Classic UI screens retained behind `VITE_UI=classic`. |

*Table 3.3. Frontend source tree organization (`ui/src/`).*

## 3.9. Real-World UX Verification Across Issues

Table 3.4 summarizes major UI/UX verification milestones from Week 1 to HEAD `2a5e093`, including honest status notes on pending user studies.

| Issue / Doc | Initial UX Problem | Root Cause | Implemented Solution | Verification Evidence |
| :--- | :--- | :--- | :--- | :--- |
| **`#53`** *(Core loop nav)* | Fragmented navigation across early screens | Missing unified app shell | Consolidated navigation bar and mobile drawer | `docs/screenshots/53/` (7 PNGs) |
| **`#56`** *(Syllabus review)* | Disjointed upload and parser editing | No review gate prior to roadmap generation | Built 4-section S4 review UI (`≤ 20 MB` PDF/DOCX/text) | `ISSUE_56.md`: `100` UI, `513` backend, `24` E2E pass |
| **`#57`** *(Root graph)* | Unbalanced multi-course view (`1 → 12` courses) | Hard-coded coordinate layout | Equal-area radial parabola (`< 2%` area variance) | `ROOT_GRAPH_UI.md`: `114` UI unit pass |
| **`#108–#110`** *(Interactive KG)* | Static list only; no cycle feedback | Missing canvas graph component | Added `GraphCanvas`, local graph, `ListView`, minimap, `409` cycle block | Figures 3.2, 3.5a; `719` backend, `201` Vitest, `48` E2E |
| **`#165`** *(Onboarding & Library)* | New learners lacked guidance & personal library | No getting-started checklist | Added 5-step guide, `#sources`, Weekly Summary | **Note:** 5-user usability table (`≥ 4/5` in `≤ 10 min`) is **still blank**. |
| **`#230`** *(Update proposal)* | Syllabus updates risked appearing destructive | Missing diff preview & undo flow | Added `update-proposal` confirmation with Undo | Figure 3.5b (`docs/screenshots/230/`) |
| **`#556`** *(HUST import)* | Course titles retained trailing metadata | Title normalization coupled to raw line | Automatic roadmap build & cleaned course naming | `docs/notes/uiux/syllabus-556/` (2 PNGs) |
| **`#613`** *(Mina story UX)* | Mina limited to plain text chat | No action cards or progression loop | Added `MinaActionCard`, `MinaStory`, achievements | Figure 3.3 (`docs/notes/uiux/mina-613/`) |

*Table 3.4. Summary of UX verification milestones (`#53` → `#613`).*

![Cycle-Blocking Graph Guard and Safe Syllabus Update Proposal](assets/shot_ux_controls.png)

*Figure 3.5. Error-prevention UX patterns: (a) HTTP `409` cycle-creating edge guard (left) and (b) syllabus update diff proposal with Undo (right). Note: panel (b) is a historical screenshot showing the pre-unification StudyCompanion sidebar label. Source: `docs/notes/uiux/graph-108-110/02-cycle-blocked.png`, `docs/screenshots/230/update-proposal.png`.*

*(Configuration note: `ui/src/demo-data/pathly-v1-mock.json` sets `gating_pass_threshold = 80`, matching backend `gating.py`, whereas several older QA notes still refer to `70%`.)*

> **Key Takeaways — Chapter 3:**
> - Standardizing on 3 primary tabs (`Roadmap`, `Library`, `Schedule`) + floating `Mina` on the default Night UI (`React 19`, `StyleX`, `Astryx`) eliminates clutter and unifies the Pathly brand.
> - Two-level Roadmap views, diff-based syllabus updates, cycle `409` feedback, and Mina's dynamic `hitPath()` directly prevent learner errors.
> - Open UX gaps include completing the 5-user usability study (`#165`) and profiling 300-node canvas FPS on mid-range hardware.

---

# Chapter 4. Database Design & Data Governance

*This chapter details dual-database parity (SQLite/PostgreSQL), the 73-table schema grouped across six business domains, 54 Alembic migrations, integrity/idempotency mechanisms, indexing and pruning strategies, least-privilege PostgreSQL roles, and backup/restore operations.*

## 4.1. Dual-Database Parity (SQLite & PostgreSQL)

Per **ADR 001**, Pathly preserves schema and behavioral parity between **SQLite** (local development and fast offline testing) and **PostgreSQL** (staging, load testing, and production). All tables in `db/schema.sql` enforce three portable conventions: (i) `TEXT` UUID primary keys; (ii) ISO-8601 UTC `TEXT` timestamps; and (iii) JSON serialized in `TEXT`.

On SQLite connections (`src/assistant/backend/database.py`), listeners enable `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 30000`, and `PRAGMA journal_mode = WAL` (file DBs), while in-memory pytest databases use `StaticPool`. On PostgreSQL, `create_schema()` serializes startup migrations via `pg_advisory_xact_lock(hashtextextended('pathly_alembic_upgrade', 0))` to prevent replica races (`#637`).

**Explicit Version Discrepancy:** `deploy/docker-compose.prod.yml`, `docker-compose.yml`, ADR 001, ADR 002, and `db/postgres/roles.sql` pin **`postgres:16-alpine`**, whereas the CI `postgres-integration` job (`.github/workflows/ci.yml`) and `AGENTS.md` specify **`postgres:17`**. Both execute all current SQL cleanly, but pinning a single major version across Compose and CI is recommended.

## 4.2. Schema Overview (`db/schema.sql`) & ERD Diagrams

At HEAD `2a5e093`, `db/schema.sql` defines exactly **`73` tables** (`72` application tables + `alembic_version`), **`81` indexes** (`5` unique + `76` non-unique), **`39` `CHECK` constraints**, **`4` column-level `UNIQUE` constraints**, **`7` table-level `UNIQUE` constraints**, and foreign-key actions comprising **`94` `ON DELETE CASCADE`**, **`17` `ON DELETE SET NULL`**, and **`8` `NO ACTION`**. *(Doc drift note: line 1 header comment still reads "through migration 0010", while line 888 stamps `'0054_formative_difficulty_meta'` with all 73 tables present.)*

| Business Domain | Tables | Complete Partition (Zero Overlap, Zero Missing) |
| :--- | ---: | :--- |
| **1. Identity, Auth, Teams & Abuse Control** | `6` | `users`, `auth_sessions`, `unknown_login_lockouts`, `teams`, `memberships`, `rate_limit_events` |
| **2. Courses, Syllabi, Sources & Concepts** | `11` | `courses`, `course_info`, `course_textbooks`, `course_prereqs`, `syllabi`, `learning_outcomes`, `assessments`, `sources`, `source_subjects`, `concepts`, `prereqs` |
| **3. Roadmaps, KG, Onboarding & Progress** | `13` | `roadmaps`, `roadmap_nodes`, `roadmap_edges`, `roadmap_proposals`, `roadmap_undo`, `graph_layouts`, `node_materials`, `node_resources`, `node_source_status`, `node_subjects`, `node_status_events`, `diagnostic_sessions`, `placements` |
| **4. Verified Catalog, Search, Recs & Library** | `18` | `institutions`, `subjects`, `catalog_courses`, `catalog_units`, `catalog_embeddings`, `catalog_state`, `resources`, `resource_subjects`, `resource_verifications`, `resource_feedback`, `resource_searches`, `search_runs`, `search_cache`, `external_results`, `recommendations`, `recommendation_events`, `personal_sources`, `prepared_course_enrollments` |
| **5. Exercises, Pointers, Formative & FSRS** | `13` | `exercises`, `exercise_subjects`, `node_exercises`, `exercise_attempts`, `exercise_pointers`, `exercise_pointer_subjects`, `pointer_reviews`, `items`, `cards`, `reviews`, `review_cards`, `review_logs`, `formative_assessments` |
| **6. Planning, Mina Companion & Ops** | `12` | `goals`, `tasks`, `availability`, `busy_blocks`, `schedule_entries`, `notifications`, `chat_messages`, `mina_story_choices`, `mina_achievements`, `jobs`, `llm_usage`, `alembic_version` |
| **Total** | **`73`** | **Exact partition: `6 + 11 + 13 + 18 + 13 + 12 = 73`** |

*Table 4.1. Exact allocation of all 73 tables in `db/schema.sql` across six business domains.*

Figures 4.1 and 4.2 render Entity-Relationship Diagrams for all six domains, emphasizing primary/foreign keys, uniqueness constraints, and security/integrity invariants.

![ERD Part 1: Domains 1–3](assets/fig03_erd_identity_course_graph.png)

*Figure 4.1. Entity-Relationship Diagram (ERD) Part 1/2 covering 30 tables across Domains 1–3 (Identity/Auth/Teams, Courses/Syllabi/5 Blocks, Roadmaps/KG/Onboarding). Source: `db/schema.sql`, `src/assistant/backend/models.py`.*

![ERD Part 2: Domains 4–6](assets/fig04_erd_catalog_learning_ops.png)

*Figure 4.2. Entity-Relationship Diagram (ERD) Part 2/2 covering 43 tables across Domains 4–6 (Catalog/Recs/Library, Exercises/Formative/FSRS, Planning/Mina/Ops). Source: `db/schema.sql`.*

Table 4.2 provides a condensed data dictionary focused on the core invariant-bearing tables rather than listing every boilerplate column.

| Core Entity | Primary / Unique Keys | Key `CHECK` / Integrity Rules | Architectural Purpose |
| :--- | :--- | :--- | :--- |
| **`auth_sessions`** | PK `token_hash VARCHAR(64)` | FK `user_id → users`; index `ix_auth_sessions_user_id` | Never stores raw bearer tokens; instant revocation on logout/delete. |
| **`sources`** | PK `id`; `UNIQUE(course_id, file_name, page)` | `CHECK(page >= 1)`; FK `course_id` | Canonical page-level citations preventing duplicate uploads. |
| **`roadmap_edges`** | PK `(parent_id, child_id)` | `5` `CHECK`s (no self-loop, `kind`, `origin`, `confidence`, `length(reason) <= 300`) | Stores prerequisite DAG edges with provenance. |
| **`catalog_state`** | PK `id` | Trigger-updated across 6 catalog tables (PG deferred commit trigger) | Version token invalidating `CatalogCache` automatically (`#232`). |
| **`resources`** | PK `id`; `ux_resources_canonical_url` | `duration_min >= 0`; `verification_status IN ('pending','verified','rejected','stale')` | Deduplicates canonical URLs; restricts learner views to `verified`. |
| **`exercises`** | PK `id` | `5` `CHECK`s (`origin IN ('catalog','user_material')`, difficulty `1..5`, `page >= 1`) | Keeps official bank verbatim and separated from AI drafts. |
| **`formative_assessments`** | PK `id`; `ux_formative_assessments_node_user_question` | `6` `CHECK`s: `kind`, `level IN ('recall','apply','analyze')`, `origin='ai_formative'`, `source_page`, `quote <> '' AND source_ref <> ''` | Enforces ADR 004 Option B at the SQL engine layer (`#332`, `#632`). |
| **`reviews` / `review_logs`** | `reviews`: PK `id`; `review_logs`: `ux_review_logs_user_idempotency` | `reviews` append-only (`rating 1..4`); idempotent retry key on `review_logs` | Preserves audit history and prevents duplicate submissions (`#431`). |
| **`jobs`** | PK `id`; `ux_jobs_dedupe_key` | `status IN ('queued','running','done','failed')` | Portable CAS-claimed background queue preventing duplicate jobs. |
| **`llm_usage`** | PK `id`; `ix_llm_usage_created_at` | Stores **no** `prompt`, `answer`, or `user_id` | Privacy-preserving token and cost accounting (`#433`). |

*Table 4.2. Condensed data dictionary for core integrity-bearing database entities.*

## 4.3. Schema Evolution (54 Migrations) & Sync Verification

Schema evolution is strictly managed through **`54` Alembic migrations** (`0001_initial.py` → `0054_formative_difficulty_meta.py`). Table 4.3 highlights key milestones.

| Migration | Issue / Release | Primary Schema Change |
| :--- | :--- | :--- |
| `0001_initial` | `#12` / `v0.1` | Initial 9 core tables plus `idx_cards_user_due`. |
| `0008_verified_catalog` | `#93` / `v0.3` | Adds `institutions`, `catalog_courses`, `catalog_units`, `subjects`, append-only `resource_verifications`; uses native `ADD COLUMN` to avoid SQLite FK rebuilds. |
| `0009_roadmap_graph` | `#100` / `v0.3` | Adds `catalog_embeddings`, `roadmap_edges`, `graph_layouts`, `node_materials`, `node_source_status`. |
| `0010_quoted_exercises` | `#115` / `v0.3` | Adds `exercises`, `exercise_subjects`, `node_exercises`; rejects legacy items lacking `exercise_id`. |
| `0015_k12_safety` | `#164` / `v0.5` | Adds `users.parental_consent`, `parental_consent_at`, `chat_messages.safety_flag`. *(Docstring typo cites `0014`; `revision` var is `0015`.)* |
| `0016_fsrs_reviews` | `#162` / `v0.5` | Adds `review_cards` and `review_logs` for FSRS. |
| `0023_catalog_version` | `#232` | Adds `catalog_state` and triggers on 6 catalog tables (`resources`, `resource_verifications`, `resource_subjects`, `institutions`, `catalog_courses`, `catalog_embeddings`). |
| `0027_five_blocks` – `0030_stage_gating` | `#321`, `#323`, `#332` | Adds 5 course blocks, `roadmap_proposals`, `formative_assessments` (with citation CHECKs), `gating_mode`, and `node_status_events`. |
| `0041`, `0043` | `#431`, `#436` | Adds `idempotency_key` columns and unique indexes on `review_logs` and `roadmaps`. |
| `0044_llm_usage` | `#433` | Adds anonymized `llm_usage` metering table. |
| `0046_unknown_login_lockouts` | `#488` | Adds DB-backed lockouts for unknown emails (`email_hash` SHA-256 PK). |
| `0047_stage_submission_history` | `#504` | Adds `node_status_events.result_json`. |
| `0049–0050_rate_limit_events` | `#550`, `#553` | Adds sliding-window rate-limit table and global quota/prune indexes. |
| `0053_mina_story_achievements` | `#613` | Adds `mina_story_choices` and `mina_achievements`. |
| `0054_formative_difficulty_meta` | `#632` | Adds `level` (`recall`/`apply`/`analyze`) and `choice_explanations_json` to `formative_assessments`. |

*Table 4.3. Milestone migrations across the 54-revision Alembic history.*

Three-way consistency (`db/schema.sql` = Alembic head = SQLAlchemy ORM) is enforced continuously by **`tests/test_schema_sync.py`**, validating normalized column types/nullability, revision length `≤ 32`, metadata diffs, exact SQLite foreign-key `ondelete` clauses via `PRAGMA foreign_key_list`, and upgrade/downgrade index symmetry (`0026 ↔ 0025`).

## 4.4. Integrity, Idempotency, Append-Only Logs & Undo

- **Append-Only Logs:** `reviews` (ADR 001) and `resource_verifications` (ADR 004) are strictly append-only audit trails; `review_logs`, `node_status_events`, and `recommendation_events` act as event histories powering *Insights* and submission logs.
- **Idempotent Writes:** Unique indexes on `(user_id, idempotency_key)` inside `review_logs` and `roadmaps` guarantee safe HTTP retries without creating duplicates.
- **Job Deduplication:** `jobs` enforces `ux_jobs_dedupe_key` paired with portable CAS claiming (avoiding PostgreSQL-only `SKIP LOCKED`).
- **Undo & Safe Proposals:** `roadmap_undo` snapshots prior roadmap states, pairing with `roadmap_proposals` to support non-destructive mid-term updates and instant rollback.

## 4.5. Indexing, Data Pruning & `prepared_course_enrollments`

The `81` indexes target high-frequency paths including `cards(user_id, due_at)`, `auth_sessions(user_id)`, `sources(course_id)`, `concepts(course_id)`, `node_status_events(node_id|user_id)`, `diagnostic_sessions(expires_at)`, and the three `rate_limit_events` composite/global indexes supporting fast sliding-window and daily quota aggregation.

Background maintenance (`src/assistant/backend/maintenance.py`) runs `prune_sessions` **hourly** (offloaded from the login path in `#233`) and `prune` **daily** (`JOB_RETENTION = 30` days). Separately, `prepared_course_enrollments` attaches learners to pre-built catalog courses without duplicating canonical course content. Query-level execution timings from `pg_stat_statements` appear in **Chapter 7**.

## 4.6. Least-Privilege PostgreSQL Roles

`db/postgres/roles.sql` (applied once via `db/postgres/init/10-pathly-roles.sh` and smoke-tested in CI) revokes default privileges from `PUBLIC` and isolates schema ownership from runtime traffic (Table 4.4).

| Attribute / Privilege | `pathly_owner` (Migration & Backup) | `pathly_app` (API & Worker Runtime) |
| :--- | :--- | :--- |
| **Role Flags** | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE` | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE` |
| **DDL (`CREATE`/`ALTER`/`DROP`)** | Yes (owns DB and `public` schema) | **Denied** (explicitly asserted in CI) |
| **DML on Tables / Sequences** | Full owner privileges | `SELECT, INSERT, UPDATE, DELETE` (+ sequence `USAGE/SELECT/UPDATE`, inherited via `ALTER DEFAULT PRIVILEGES`) |
| **Timeout Safeguards** | Default | `statement_timeout = '30s'`, `idle_in_transaction_session_timeout = '60s'` |
| **Containers Using Role** | `migrate` (one-shot), `backup` | `api` (`RUN_MIGRATIONS=0`), `worker` |

*Table 4.4. Least-privilege PostgreSQL role separation (`db/postgres/roles.sql`, `.github/workflows/ci.yml`).*

## 4.7. Backup, Restore Drill & Account Lifecycle

In production Compose, the `backup` container executes `deploy/backup.sh` every `86,400 s` (24 hours): creating custom-format dumps via `pg_dump --format=custom --no-owner --no-privileges` to a temporary `.part` file followed by atomic `mv`, retaining the newest `BACKUP_KEEP = 7` backups. Restore drills (pruning `BACKUP_KEEP=2` plus `pg_restore --no-owner` into a blank DB) are documented in `docs/notes/devops/PRODUCTION.md`; full overwrite recovery stops `api`/`worker`, recreates the DB, restores the dump, and re-applies `db/postgres/roles.sql`. Upon `DELETE /me?confirm=true`, sessions are revoked and personal rows cascade away (`94` FK `CASCADE`), while shared team `tasks` are preserved for teammates by setting `team_id = NULL`.

> **Key Takeaways — Chapter 4:**
> - Three-way schema parity across `73` tables, `81` indexes, `39` CHECKs, and `54` migrations is enforced automatically by `test_schema_sync.py`.
> - Dual-DB portability coexists with strong invariants: trigger-driven `catalog_state`, idempotency keys, append-only verification logs, and DB-level ADR 004 Option B citation CHECKs.
> - Least-privilege `pathly_owner` / `pathly_app` roles, runtime timeouts, and atomic daily backups materially harden production operations.

---

# Chapter 5. AI Pipeline, Retrieval & Companion (`Mina`)

*This chapter precedes the Security chapter deliberately so readers understand Pathly's AI data flows, untrusted inputs, grounding checks, retrieval/spaced-repetition algorithms, and companion architecture before evaluating the defensive controls (prompt injection, PII stripping, cite-or-refuse, K-12 gating, and crisis intervention) analyzed in Chapter 6.*

## 5.1. End-to-End AI Architecture: 11-Step Live LLM vs Offline Fallback Matrix

Pathly follows a **dual-mode resilience** design: every LLM-enhanced capability carries either a deterministic offline fallback or is intentionally non-LLM (*deterministic by design*), emitting explicit `provider: "llm" | "offline"` and `fallback_reason` telemetry on primary API responses.

Table 5.1 reflects **current HEAD `2a5e093`**, correcting older entries in `llm-vs-offline.md` (`2026-12-04`)—notably that the 3-type syllabus classifier is now implemented, `builder.py` and `extract_course_concepts` are wired into `routes_core.py`, and Mina's `ChatProvider` now invokes `record_usage()`.

| # | Pipeline Step | Live LLM Behavior (Opt-In) | Offline / Fallback Behavior | Status at HEAD `2a5e093` |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **`parse` (Syllabus)** | Gemini `syllabus_v3.txt` (`max_tokens=32,768`, `temp=0.1`) behind anchor signature gate | Deterministic `line_extract` parser (884 lines) | `[Implemented & Verified]` *(auto-live when key set & `use_llm` omitted)* |
| **2** | **`classify` & Visuals** | 4-kind `document_kind` (`syllabus`, `program_curriculum`, `lecture_slides`, `other`); `read_visuals` on PDF/images | 3-type classifier (`classifier.py`: `detailed_weekly`, `outcomes_or_topics`, `program_curriculum`); empty notes on error | `[Implemented & Verified]` *(broadened regex pre-gate retained)* |
| **3** | **`concepts`** | Slide decks via `concepts:propose` (LLM) | Syllabi via `extract_course_concepts` (wired with `llm=None` + plain-text `source_page` enrichment) | `[Partially Implemented]` *(slides live; syllabus offline-wired)* |
| **4** | **`edges` (Prerequisites)** | `builder.py` (`prereq_v1`, `conf ≥ 0.6`, `temp=0.0`) | Canonical `prereq_rules.py` (`44` concepts, `101` edges) + Kahn DAG cycle check | `[Implemented & Verified]` *(wired in `routes_core.py`; `builder_not_wired` retired)* |
| **5** | **`roadmap`** | Merges LLM edges (`builder.py`) with canonical rules | Deterministic generation from confirmed syllabus specs + transitive pruning | `[Implemented & Verified]` |
| **6** | **`resources` / `matching`** | Worker `search_resources` via `MeteredLLM` + `judge_v1`; `map_materials` runs `segment()` if conf `< 0.6` | `judge()` returns `FAILED` (`0.0`); `segment()` keeps BM25/HMM matches | `[Implemented & Verified]` *(async background worker)* |
| **7** | **`taxonomy` (Tagging)** | `_asked(llm)` triggers only when all rule + vector tags stay `< 0.6` (`needs_review`) | `rule:title (0.95)` → `rule:text (0.75)` → `rule:course (0.65)` → cosine vector → `unclassified:review (0.3)` | `[Implemented & Verified]` |
| **8** | **`placement`** | None (no LLM calls) | Deterministic binary search over DAG (`MAX_QUESTIONS = 10`, `INFER_DEPTH = 2`) | `[Implemented & Verified]` *(Deterministic by design)* |
| **9** | **`QA / hints`** | `/ask` calls `answer_v1.txt` (`temp=0.0`) when BM25 coverage `≥ 0.4` | `/ask` returns top extractive sentence on failure/ungrounded quote; `/hints` 100% deterministic anti-leak | `[Implemented & Verified]` |
| **10** | **`companion` (Mina)** | OpenAI-compatible `ChatProvider` via **separate env vars** `COMPANION_LLM_*` | Bilingual EN/VI intent templates with live `context_snapshot` + `[Offline mode]` prefix | `[Implemented & Verified]` *(calls `record_usage()`; live needs separate key)* |
| **11** | **`embeddings`** | `GeminiEmbeddingEncoder` (`gemini-embedding-01`, requires all 3 env vars) | 256-dim L2-normalized SHA-256 lexical hash (`sha256-word-bigram-256-v1`) | `[Implemented & Verified]` *(warns `embedding_model_unset` if model missing)* |

*Table 5.1. 11-step AI Pipeline matrix at HEAD `2a5e093` (updated against `routes_core.py`, `classifier.py`, and `chat.py`, superseding stale notes in `docs/notes/ai/llm-vs-offline.md`).*

Figure 5.1 visualizes the end-to-end 11-step pipeline framed by input and output trust boundaries.

![11-Step AI Pipeline and Trust Boundaries](assets/fig05_ai_pipeline_trust.png)

*Figure 5.1. 11-step AI Pipeline (Live LLM opt-in, Offline Fallback, Deterministic by design) positioned between untrusted input gates and verified output controls. Source: `src/app/llm/`, `src/app/vetting/`, `src/app/safety.py`, `src/app/formative/`, `src/app/companion/`.*

## 5.2. LLM Abstraction Layer (`src/app/llm/`) & Cost Metering

All generative calls flow through `LLMClient.complete(...)` wrapped by four composable decorators:
1. **`Gemini` (`gemini.py`):** The sole module importing `google-genai` (`~=2.33`). Sets `TIMEOUT_MS = 90,000 ms` (background), `INTERACTIVE_TIMEOUT_MS = 25,000 ms`, retry delays `(1 s, 3 s)`, and `MAX_WAIT = 60 s`. HTTP `404` permanently retires a missing model when fallback models exist; only the last non-cooling model retries transient failures. Thinking tokens are summed into output tokens for accurate billing.
2. **`CachedLLM` (`cached.py`):** Keys SHA-256 over `llm_cache_v1`, base client class, models, thinking config, prompt, options, and `sha256(pdf)`. Caches valid JSON only; cache hits record `(0, 0, 0.0)` tokens/cost.
3. **`MeteredLLM` (`metered.py`) & `UsageMeter` (`usage.py`):** Thread-safe aggregator paired with nested `ContextVar` scopes (`metered_feature(feature)` / `untracked()`), persisting counts into `llm_usage` without storing prompts, answers, or `user_id`.
4. **`FakeLLM` (`fake.py`):** Deterministic test double ensuring zero API spend in CI.

| Gemini Model (`gemini.py`) | Input (USD / 1M tokens) | Output (USD / 1M tokens) | Technical Limit / Note |
| :--- | ---: | ---: | :--- |
| `gemini-3.8-flash` | `0.75` | `3.75` | Internal `PRICES` table at HEAD |
| `gemini-3.5-flash-lite` | `0.10` | `0.40` | Used in `live-eval-279` |
| `gemini-3.1-flash-lite` | `0.075` | `0.30` | Fallback on `429` during `live-eval-279` |
| `gemini-2.5-flash` | `0.15` | `0.60` | — |
| `gemini-2.0-flash` | `0.10` | `0.40` | Capped at `8,192` output tokens |
| `gemini-1.5-flash` | `0.075` | `0.30` | Capped at `8,192` output tokens |

*Table 5.2. Internal token-cost accounting rates in `src/app/llm/gemini.py` (unlisted models record `0.0`).*

For semantic vectors, `GeminiEmbeddingEncoder` (`gemini-embedding-01:semantic-similarity:v1`) batches up to `100` items per call (`task_type="SEMANTIC_SIMILARITY"`), L2-normalizes vectors, validates finiteness and dimension stability, applies a `30,000 ms` timeout, and maintains an LRU cache capped at `20,000` entries.

## 5.3. Multi-Format Ingestion & Preprocessing (`src/app/ingest/`)

The ingestion layer supports **`6` formats**: `PDF`, `DOCX`, `PPTX`, `JPEG`, `PNG`, and `TXT` (chunking long plain text into `PAGE_CHARS = 3,000`-character pages):
- **PDF (`pdf.py`):** Powered by `pypdf` (`~=6.21`). Flags `scanned_pdf` when empty pages exceed `SCANNED_RATIO = 0.8`. Switches to `layout` extraction (column delimiter ` | `) on fragmented layouts (`FRAGMENTED = 2.5`). When ≥ `GARBLED_MIN = 5` control/`\ufffd` characters appear (common in legacy Vietnamese font encodings), `ocr.py` (`pytesseract`, language `vie` covering Latin/code too, `OCR_TIMEOUT_SECONDS = 20 s`) runs and replaces the layer only if OCR recovers `≥ 50%` of the original character length.
- **DOCX & OMML (`word.py`, `omml.py`):** Splits on hard/rendered page breaks, renders tables as `cell | cell`, and converts **15 `m:oMath`/`m:oMathPara` structures** (fractions, superscripts, subscripts, radicals, n-ary integrals/sums, limits, matrices, accents) into inline `$...$` LaTeX-style expressions.
- **PPTX (`slides.py`):** Parses ordered slides via `ppt/presentation.xml` using hardened `lxml` (entities/network disabled) and excludes speaker notes.

*(Upload size caps, magic-byte validation, zip-bomb and decompression-bomb defenses are detailed in Section 6.5.)*

## 5.4. 3-Type Syllabus Classifier & Extraction (`src/app/syllabus/`)

Superseding the older `#327` note, HEAD implements a full **3-type classifier** (`classifier.py`) covering university syllabi and Vietnam's **GDPT 2018** high school curriculum (Math, Physics, Chemistry, Informatics, English, Literature grades 10–12):
- **`program_curriculum`:** Multi-course degree frameworks (confidence `0.94` with heading & `≥ 3` courses, else `0.88`; vetoed by single-course pacing signals).
- **`detailed_weekly`:** Explicit weekly schedules (`≥ 2` non-estimated weeks; `0.95` if `≥ 4`, else `0.88`).
- **`outcomes_or_topics`:** Outcomes/topic-list syllabi or GDPT pacing plans (`0.91` if `unit_hits ≥ 2` or GDPT pacing, else `0.82`).

Extraction (`extract.py`) uses **`syllabus_v3.txt`**, retains a broadened anchor signature pre-gate (`anchors.py`), and enforces quote grounding (`grounding.py`) requiring **`GROUNDED_SHARE = 0.85`** in-order token match (`REVIEW_SHARE = 0.5`, mapping legacy Vietnamese glyph `ƣ → ư`). The offline parser emits non-blocking warnings (`invalid_week_dropped`, `invalid_weight_ignored`, `conflicting_credits`).

**`resolved_week` Anti-"Final Exam in Week 1" Rule:** Explicit `due_week` takes priority; otherwise $\lfloor (\text{due\_date} - \text{term\_start}) / 7 \rfloor + 1$ (`null` if prior to term start); if dates are missing, $\max(\text{topic\_week}) + 1$ or `null`.

## 5.5. Concept Extraction & Knowledge Graph Builder (`concepts/`, `roadmap/`)

- **Concept Extraction:** Slide decks extract concepts via LLM (`concepts/from_pages.py`), while syllabi extract structured concepts (`syllabus_concepts.py`). Error analysis `#334` across 10 syllabi (5 CS + 2 extended + 3 K-12 THPT) added Vietnamese exam/review/wrap-up noise stripping (reducing `33_k12_toan_11_teacher_plan.txt` from `57 → 41` clean concepts by dropping `16` administrative rows).
- **Cycle-Free Prerequisite DAG (`builder.py`, `prereq_rules.py`):** Merges canonical rules from `data/catalog/prerequisites.yaml` (`44` concepts, `101` edges; blocks ambiguous phrases such as `ham`, `heap`, `tree`, `stack`, `loop` without CS context; disables CS rules on `account_level = k12`) with LLM proposals (`STRICT_CONFIDENCE = 0.6`). Post-processing drops backward-week edges, resolves bidirectional pairs, breaks strict cycles, runs Kahn DAG validation, and applies **transitive reduction**.
- **Duration, Safe Updates & Personalization:** `duration.py` budgets `120 min/credit` across `15` term weeks weighted by difficulty (`1.0/1.25/1.5`), Bloom taxonomy (`remember 0.8 → create 1.7`), and a `+20%` pre-exam review bonus. Mid-term updates (`update.py`) preserve studied node IDs and detect renames using Jaccard **`RENAME_OVERLAP = 0.5`**. `personalize.py` supports 5 constrained adaptation actions triggered automatically when a score drops `< 60` or shifts `≥ 20` points.

## 5.6. Embeddings, BM25 Retrieval & Taxonomy Tagging

- **BM25 (`src/app/retrieval/bm25.py`):** Wraps `rank-bm25==0.2.2` (`BM25Okapi`) with **`k1 = 1.5`**, **`b = 0.75`**, **`epsilon = 0.25`**. Vietnamese tokenization (`tokenize_vi`) applies Unicode `NFC`, lowercasing, **diacritic preservation**, removes `23` Vietnamese stopwords, and caches tokens via `lru_cache(maxsize=512)` for pages `≤ 10,000` chars:

$$\text{BM25}(D, Q) = \sum_{q \in Q} \text{IDF}(q) \cdot \frac{f(q, D)\,(k_1 + 1)}{f(q, D) + k_1 \left(1 - b + b \cdot \frac{|D|}{\text{avgdl}}\right)}$$

  Corpora with `≥ 3` pages enforce `MIN_SCORE = 1.5`; smaller corpora switch to positive Lucene IDF $\text{IDF}_+(q) = \ln\!\left(1 + \frac{N - n(q) + 0.5}{n(q) + 0.5}\right)$ (`1e-9` floor).
- **Cosine Similarity & Taxonomy Cascade (`catalog/taxonomy.py`):** `data/catalog/subjects.yaml` defines **`82` subjects** (`depth 1: 4`, `depth 2: 20`, `depth 3: 58` — expanded from `55` in Phase 3). Tagging cascades cheapest-first: `rule:title (0.95)` → `rule:text (0.75)` → `rule:course (0.65)` → cosine $\cos(\mathbf{u}, \mathbf{v}) = \frac{\mathbf{u} \cdot \mathbf{v}}{\|\mathbf{u}\|_2 \|\mathbf{v}\|_2} > 0.12$ (Gemini capped `0.9`, lexical hash capped `0.59`) → LLM `_asked` (only if all tags stay `< 0.6`, capped `0.85`) → `unclassified:review (0.3)`. Manual human tags (`method='manual'`) are never overwritten.

## 5.7. Resource Finder, Vetting & Curator (`finder.py`, `vetting/`, `curator/`)

The resource pipeline combines verified catalog connectors (`MIT OCW`, `OpenStax`, `YouTube`, `OpenAlex`, `Wikipedia`, `Manual YAML`) with external web search when coverage is insufficient. Candidates passing hard gates (`policy`, `piracy`, `paywall`, `safe_fetch`, K-12 adult filter) are judged by `vetting/judge.py` (`judge_v1`, `12,000`-char cap after `strip_commands()`, `<page_text>` fencing, `evidence_quote ≥ 20` chars) and scored via **7 weighted criteria** (Table 5.3).

| Criterion | Weight | Calculation / Rule |
| :--- | ---: | :--- |
| **`relevance`** | `0.30` | Rubric `0..4` normalized to `[0, 1]`; zeroed if `evidence_quote` fails verbatim check. |
| **`authority`** | `0.20` | ROR + OpenAlex CC0 tiers: Tier 1 (`1.0`), Tier 2 (`0.7`), Other (`0.4`). |
| **`level_fit`** | `0.15` | Alignment between learner tier and resource level (default `0.5` if unknown). |
| **`pedagogy`** | `0.10` | Clarity, worked examples, and instructional structure. |
| **`freshness`** | `0.10` | IT decays after `5` yrs ($\max(0.2,\; 1 - 0.15(y-5))$); Math/Physics ($\max(0.8,\; 1 - 0.01y)$). |
| **`accessibility`** | `0.10` | `0.4 × free + 0.3 × transcript + 0.3 × (duration ≤ 60 min)`. |
| **`community`** | `0.05` | Bayesian smoothed rating (prior `10` votes at `0.5`, `MIN_RATINGS = 10`). |
| **Total / Pass Gate** | **`1.00`** | **Minimum threshold `THRESHOLD = 0.65`** (ungrounded or sub-threshold dropped). |

*Table 5.3. Seven-criteria resource vetting rubric (`src/app/vetting/score.py`).*

`curator/selection.py` applies **Maximal Marginal Relevance (MMR)** with **`LAMBDA = 0.7`** ($0.7 \cdot \text{relevance} - 0.3 \cdot \text{redundancy}$), capping at **`2` items per domain** and **`TOP_K = 5`**. Under *curate or abstain*, fewer than `MIN_SOURCES = 2` passing items returns `status = "insufficient"`.

## 5.8. Diagnostics, Formative Assessments, Q&A & FSRS-6

- **Onboarding Diagnostic & DAG Placement:** `diagnostic_bank.py` ships `35` VI + `35` EN `it_cs` questions and `45` VI `k12_vn` questions. Sessions pick up to `8` items and require `≥ 80%` across **`MIN_QUESTIONS_TO_SKIP_COURSE = 3`** questions to mark a course known. Within a single-course DAG, `placement.py` runs deterministic binary search (`MAX_QUESTIONS = 10`, `INFER_DEPTH = 2`).
- **Formative Assessments — ADR 004 Option B (`src/app/formative/`):** Generates `3–5` items (`multiple_choice`, `true_false`, `fill_blank`, `short_answer`) carrying verbatim `len(norm_quote) >= 10` and `origin = "ai_formative"`. Upgrade `#632` introduced **two-tier verification** (**Tier-1**: worked-reasoning token anchors + duplicate numeric rejection; **Tier-2**: LLM verifier at `temp=0.0`, *fail-closed* to recall T/F only on error) plus quality filters blocking syllabus trivia, placeholders (`TBD`, `Option A`), *"All/None of the above"*, near-duplicates (`SequenceMatcher ≥ 0.90` & `Jaccard ≥ 0.80`), and length giveaways. Short-answer grading (`grading.py`) hard-rejects negations/antonyms (`_ANTONYM_PAIRS`) and checks `27` bilingual concept groups. Table 5.4 summarizes the 3 difficulty profiles (`n = 5`).

| Profile (`n = 5`) | Max `recall` | Min `apply` / `analyze` / higher-order | Target Mix (`recall / apply / analyze`) | Trigger Rule |
| :--- | ---: | :--- | :--- | :--- |
| **`standard`** | `1` | `1` / `1` / `2` | `20% / 40% / 40%` | Default university & K-12 after `≥ 80%` |
| **`advanced`** | `0` | `1` / `3` / `4` | `0% / 40% / 60%` | Non-K-12 learners scoring `≥ 80%` |
| **`k12`** | `2` | `2` / `1` / `2` | `20% / 60% / 20%` | Initial profile for `account_level = k12` |

*Table 5.4. Formative assessment difficulty profiles (`src/app/formative/verifier.py`, `#632`). Note: offline cloze fallback currently yields `60% recall / 40% apply / 0% analyze`.*

- **Cited Q&A (`/ask`) & Deterministic Hints (`/hints`):** `/ask` strips answers (`without_answers()`) before BM25 top-5 retrieval and calls Gemini only when query content-word coverage satisfies:

$$\text{coverage}(Q, P) = \frac{|T_{\text{content}}(Q) \cap T(P)|}{|T_{\text{content}}(Q)|} \ge 0.4$$

  Surviving citations require `≥ 5` normalized verbatim characters from the retrieved page (page numbers always originate from retrieval). `/hints` is **100% deterministic (`0` LLM calls)**, refusing Level-3 solutions if `graded = True` or attempts `< 1` (`ATTEMPTS_BEFORE_SOLUTION = 1`).
- **FSRS-6 Spaced Repetition (`src/app/planner/fsrs.py`):** Wraps installed package **`fsrs 6.3.2`** (**FSRS-6 with 21 default parameters**; note the stale file docstring still says *"FSRS-4.5 / fsrs v5"*). Configured with $R_{\text{desired}} = 0.9$, `maximum_interval = 36,500` days, `DECAY` $= -w_{20} = -0.1542$, and `FACTOR` $= 0.9^{1/\text{DECAY}} - 1 \approx 0.9803$. Core equations for retrievability $R(t, S)$, post-recall stability $S'_r$, and next interval $I$ (days):

$$R(t, S) = \left(1 + \text{FACTOR} \cdot \frac{t}{S}\right)^{\text{DECAY}}$$

$$S'_r = S \cdot \left(1 + e^{w_8}(11 - D) S^{-w_9}\left(e^{(1 - R)w_{10}} - 1\right) \cdot p_{\text{hard}} \cdot b_{\text{easy}}\right)$$

$$I = \text{clamp}\!\left(\text{round}\!\left(\frac{S}{\text{FACTOR}} \cdot \left(R_{\text{desired}}^{1/\text{DECAY}} - 1\right)\right),\; 1,\; 36500\right)$$

  where $t \ge 0$ is elapsed integer days, $S$ is stability (days), $D \in [1, 10]$ is difficulty, $p_{\text{hard}} = w_{15}$ (Hard) else $1$, and $b_{\text{easy}} = w_{16}$ (Easy) else $1$. Stage mastery equals the arithmetic mean of card retrievabilities.
- **Scheduler (`planner/engine.py`, `today.py`):** Uses Earliest Deadline First (EDF) over `availability` minus `busy_blocks`, excluding already `verified_passed` stages from *Today*'s restudy queue.

## 5.9. Mina Companion AI Architecture (`src/app/companion/`)

Mina routes through an OpenAI-compatible **`ChatProvider`** (`httpx`, default timeout `15 s` in `[1, 60]`, 1 retry on `{502, 503, 504}`), isolated under separate `COMPANION_LLM_*` credentials and metered via `record_usage()` (`#433`):

- **Language & Vietnamese Pronoun Consistency (`pronouns.py`):** Resolves pronoun pairs (`mình/bạn`, `em/anh`, `em/chị`, `anh/em`, `chị/em`) from **learner messages only**, masking false-positive lexical tokens (`tiếng Anh`, `nước Anh`, `trẻ em`, `chi-square`), and permits at most 1 rewrite retry per turn on language or pronoun drift.
- **Read-Only Action Proposal Parser (`companion/actions/`):** Recognizes 5 action kinds (`update_preferences`, `update_profile`, `add_busy_block`, `set_availability`, `replan_schedule`) within safe bounds (`30–480` min/day, `2–30` hrs/week, `≤ 90` days, `≤ 14` slots). `guards.py` rejects hypotheticals, negations, info questions, and CS jargon (*busy waiting*, *high availability*, *CPU scheduling*), redirecting sensitive fields (password, email, timezone, `account_level`, `companion_mode`, `adult_verified`) to Settings. **The parser never writes directly to the database.**
- **Story & Achievements (`story.py`, `achievements.py`):** Two bilingual JSON routes (`story_friendship.json`, `story_romance.json`), each with `5` chapters, `15` beats, and `3` endings (`1` best). Includes `8` permanent achievements, intentionally omitting rewards for prolonged chat duration.

## 5.10. AI Observability: `provider` Telemetry & `fallback_reason` Taxonomy

Endpoints return `provider: "llm" | "offline"` and `fallback_reason: str | None`, logging structured warnings (`WARNING app.llm llm_fallback step=... reason=...`) whenever a configured live provider drops to offline mode. Table 5.5 catalogs all codes precisely across `telemetry.py`, `llm-vs-offline.md`, and HEAD `2a5e093`.

| Code Group | Exact Codes in Source | Count |
| :--- | :--- | ---: |
| **Exception Mapper (`telemetry.py`)** | `provider_rate_limit`, `provider_timeout`, `provider_unavailable`, `invalid_json` | `4` *(subset of 14)* |
| **Standardized (`llm-vs-offline.md` §3)** | `not_configured`, `fake_provider`, `opt_in_disabled`, `not_applicable`, `builder_not_wired` *(retired from `routes_core.py`)*, `deterministic_by_design`, `embedding_model_unset`, `not_found`, `provider_rate_limit`, `provider_timeout`, `provider_unavailable`, `invalid_json`, `ungrounded_citation`, `crisis_intervention` | `14` |
| **Additional Codes Emitted at HEAD** | `invalid_llm_output`, `empty_roadmap`, `too_few_topics`, `no_topics`, `invalid_schema`, `ungrounded_llm_output`, `insufficient_sources`, `mixed_diversity_fill`, `offline`, `mina_scope`, `mina_greeting`, `mina_language`, `mina_schedule`, `mina_identity`, `mina_boundary`, `daily_limit_reached`, `vision_chunk_exceeds_quota` | `17` |

*Table 5.5. Standardized and HEAD-extended `fallback_reason` codes (`src/app/llm/telemetry.py` and callers across `src/`).*

> **Key Takeaways — Chapter 5:**
> - All 11 AI steps provide deterministic fallbacks and explicit telemetry; HEAD has already surpassed older `#327` documentation (3-type classifier, wired `builder.py`, metered Mina `ChatProvider`).
> - Proven classical IR/scheduling algorithms (diacritic-preserving BM25, FSRS-6 21-param, Kahn DAG + transitive reduction, MMR) pair cleanly with ADR 004 Option B two-tier citation verification.
> - Remaining weaknesses are offline cloze's lack of higher-order items (`0% analyze`) and the pending full live-LLM rerun.

---

# Chapter 6. Security, Privacy & K-12 Safety

*Building on the AI attack surface introduced in Chapter 5, this chapter maps Pathly's threat model to OWASP ASVS and OWASP Top 10 for LLM Applications, then details seven defense-in-depth layers: authentication/sessions, authorization/rate limiting, upload hardening, SSRF/anti-piracy controls, prompt-injection/PII defenses, K-12 age gating & crisis intervention, and infrastructure security.*

## 6.1. Threat Model (OWASP ASVS & LLM Top 10)

Table 6.1 maps key threats to assets, deployed controls, automated tests, and residual risks.

| Threat ID (OWASP) | Asset at Risk | Implemented Mitigation | Automated Verification | Residual Risk |
| :--- | :--- | :--- | :--- | :--- |
| **T-01 · Brute-force & Enumeration** *(ASVS Auth)* | Accounts & passwords | Argon2id + 15-min lockout after 5 fails; dummy Argon2id + `unknown_login_lockouts` (`email_hash`). | `test_auth.py` | No MFA or email verification yet. |
| **T-02 · Session Hijacking** *(ASVS Session)* | Active sessions | 256-bit opaque token stored as SHA-256; instant revoke on logout; Bearer-only (no cookie/CSRF surface). | `test_auth.py` | No refresh-token rotation. |
| **T-03 · IDOR / Cross-Tenant Access** *(ASVS Access)* | Syllabi, roadmaps, cards | Mandatory `owner_id` filtering returning **`404`** (anti-enumeration); `admin_only` on `/admin/*`. | `test_auth.py`, `test_k12_safety.py` | Ongoing discipline required on new routes. |
| **T-04 · Upload DoS / Zip Bomb / XXE** *(Upload)* | API CPU, RAM, disk | `Content-Length` gate (`411/413`), magic bytes (`415`), zip `≤ 100 MB`, DecompressionBomb, hardened `lxml`. | `test_ingest.py` | No separate Caddy body-size directive. |
| **T-05 · SSRF / DNS Rebind / Piracy** *(Fetch)* | Internal net, copyright | `safe_fetch`: HTTP(S) only, pinned public IP, hop re-checks, `robots.txt`, `piracy.py`, 48h takedown. | `test_safe_fetch.py` | **`2/20` pirated URLs** remain `xfail` (`#160`). |
| **T-06 · Indirect Prompt Injection** *(LLM01)* | Judge, parser, Mina | Untrusted text isolated in user turns, `strip_commands()`, `<page_text>`, base64/flooding checks. | `test_safeguards.py`, `test_vetting_gates.py` | **`1/15` injection page** (`inj_04`) remains `xfail` (`#160`). |
| **T-07 · PII / Secret Leakage** *(LLM02/06)* | Lecturer/student PII, keys | `strip_pii()` pre-search; `llm_usage` omits prompts/users; `dev.py db scan-secrets` in CI. | `test_safe_fetch.py`, CI secret scan | No centralized SIEM/log alerting. |
| **T-08 · Minor Harm / Crisis** *(K-12 Safety)* | Users under 18 | Fail-closed age-gate, parental consent, hidden adult companion mode, content filter, VN hotlines `111/096 306 1414/115`. | `test_k12_safety.py`, `test_companion.py` | Not a substitute for clinical/emergency care. |

*Table 6.1. Threat model mapped against OWASP ASVS and OWASP Top 10 for LLM Applications.*

## 6.2. Authentication & Session Management

- **Argon2id Password Hashing (`src/assistant/backend/security.py`):** Post-`#233`, parameters match the OWASP RFC 9106 minimum: **`time_cost = 2`**, **`memory_cost = 19,456 KiB` (`19 MiB`)**, **`parallelism = 1`**, executed off the event loop via `asyncio.to_thread()`. Legacy heavier hashes (`64 MiB / 4 lanes`) upgrade transparently on login via `needs_rehash()` (latency trade-offs in Chapter 7).
- **Enumeration Defense & Lockout:** **`MAX_FAILED_LOGINS = 5`** consecutive failures trigger a **`15-minute`** lockout (`429 Retry-After`). Unknown emails run a dummy Argon2id check and increment `unknown_login_lockouts` (`SHA-256(email)` PK, `10,000`-row cap, `FOR UPDATE` locking on PostgreSQL).
- **Bearer-Only Opaque Sessions vs JWT:** Tokens carry `256` bits of entropy (`secrets.token_urlsafe(32)`) via `HTTPBearer(auto_error=False)`—with zero cookies or CSRF tokens. TTL defaults to `60` minutes (`config.py`) and `720` minutes in `docker-compose.prod.yml` (`5..43,200` bounds). Notably, HEAD `2a5e093` (`#637`) removed the unused `pyjwt` dependency entirely. Table 6.2 summarizes the trade-off.

| Criterion | Opaque Server-Side Sessions (Chosen) | Stateless JWT (Rejected) |
| :--- | :--- | :--- |
| **Immediate Revocation (`logout` / `DELETE /me`)** | **Instant** — deleting the `auth_sessions` row kills access | Complex (requires revocation lists or very short TTLs) |
| **Impact of DB Read Exposure** | Low — only `SHA-256(token)` is persisted | High if signing secret leaks (forges arbitrary claims) |
| **Per-Request Overhead** | Single PK lookup (`mean 0.09 ms` on PG16) | Zero DB query (faster at extreme scale) |
| **Fit for Pathly** | Optimal for K-12 privacy and instant account deletion | Suited to massive federated microservices |

*Table 6.2. Design trade-off comparison between Opaque Server-Side Sessions and stateless JWT.*

## 6.3. Authorization, Data Isolation & CORS

Every user-owned query filters by `owner_id` / `user_id` (e.g., `owned_course()`), returning **`404`** rather than `403` on mismatched ownership to prevent resource ID enumeration. Team data (`teams`/`memberships`) is restricted to members; all `9` `/api/v1/admin/*` routes enforce `AdminUser` (`403 admin_only`), and the subject review queue never exposes private learner material text. **CORS** wraps the outermost middleware stack (reaching `411`/`413`), allowing only `GET, POST, PUT, PATCH, DELETE`, headers `Authorization, Content-Type, Idempotency-Key`, and exposing `Retry-After`.

## 6.4. Database-Backed Rate Limiting & Provider Quotas

Two multi-worker-safe controls mitigate abuse and runaway vendor bills:
1. **Sliding-Window Rate Limiter (`rate_limit.py`, `#550`):** Acquires sorted locks (`pg_advisory_xact_lock` on PostgreSQL; per-key `threading.Lock` timeout `60 s` on SQLite), commits admission *before* calling the LLM so failed/retried calls count, returns `429` with `Retry-After`, and supports global caps via `LLM_DAILY_QUOTA`.
2. **External Search Quotas (`provider_quota.py`, `#161`):** Reads `PROVIDER_DAILY_QUOTA` and `PROVIDER_LEARNER_DAILY_QUOTA`, counting `search_runs` under sorted PostgreSQL advisory locks (unconfigured providers default to unlimited).

| Bucket / Endpoint Group | Per-Minute / User | Per-Day / User | Over-Limit Behavior |
| :--- | ---: | ---: | :--- |
| `syllabus_parse` | `5` | `30` | `429` + `Retry-After` |
| `program_import` | `5` | `20` | `429` + `Retry-After` |
| `program_prereqs` | `5` | `20` | `429` + `Retry-After` |
| `practice` | `5` | `40` | `429` + `Retry-After` |
| `source_upload` (PDF vision) | `10` | `40` | `429` + `Retry-After` |
| `/api/v1/ai/chat` (burst cap) | `10` | *(+ `15 min/day` wellbeing cap)* | `429` + `Retry-After: 60` |
| Graph edge edits (`routes_graph.py`) | `120` *(per worker)* | — | `429` |

*Table 6.3. Rate limiting thresholds across high-cost endpoints.*

## 6.5. File Upload & Ingestion Hardening

Pre-parse middleware in `main.py` validates `Content-Length` on `POST .../sources`: missing/non-numeric returns **`411 length_required`**; exceeding `20 MB + 64 KiB` overhead returns **`413 file_too_large`**. Stream reading enforces `MAX_UPLOAD_BYTES + 1`. `sanitize_file_name()` rejects control bytes, `..` traversal, and names `> 255` chars (`422`). `detect_media_type()` requires **both extension and magic bytes** to agree (`%PDF`, `PK\x03\x04` + OOXML part, `\xff\xd8\xff`, `\x89PNG\r\n\x1a\n`; `.txt` rejects PDF/DOCX magic and NUL bytes unless UTF-16 BOM), returning **`415 unsupported_type`** otherwise. Additional guards block zip bombs (`MAX_UNZIPPED_BYTES = 100 MB`), promote Pillow `DecompressionBombWarning` to errors, reject encrypted PDFs, and disable XML external entities/network access in `lxml`.

## 6.6. External Search, `safe_fetch` (SSRF) & Anti-Piracy Controls

- **SSRF Defense (`src/app/vetting/fetch.py`):** Restricts schemes to `http`/`https`, evaluates domain blocklists *before* DNS lookup, and validates **every** resolved IP (`ip.is_global and not ip.is_multicast`, rejecting mixed public/private records). Connections **pin directly to the validated IP** while preserving original `Host` and `sni_hostname` (blocking *DNS rebinding*), with `follow_redirects=False`, `trust_env=False`, no keep-alive pooling, and no cookies. Hard caps enforce `TIMEOUT = 10.0 s`, `MAX_BYTES = 5 MiB` (decoded size against gzip bombs), `MAX_REDIRECTS = 3` (re-checking every hop), RFC 9309 `robots.txt` caching (`4,096` domains, `24h` TTL; `5xx`/network errors = disallow all), `DomainThrottle` (`1.0 req/s/domain`), and paywall detection (`401/402/403`, login redirects, password inputs).
- **Domain Policy & Anti-Piracy (`policy.py`, `piracy.py`):** `data/policy/` tracks `524` Tier-1 allowlist, `11` Tier-2 allowlist, `55` blocklist, and `11` paywall entries (blocklist always wins). On `DomainTier.OTHER`, `piracy.py` blocks on `1` strong signal (leak/piracy host tokens, paywall imitation, free full-PDF/exam-leak offers) or `≥ 2` weak signals (risky TLDs, download hubs). ADR 004 commits to a `48h` takedown SLA (removal within `24h` via `POST /admin/catalog/resources/{id}:reject`).

*ReDoS Verification Note:* `vetting/filters.py` contains **zero regular expressions** (pure set/equality checks). Bounded regexes reside inside `piracy.py` and `injection.py`. Notably, `tests/test_vetting_redos.py` **does not exist** at HEAD `2a5e093`; the only explicit ReDoS regression test currently in the repository is `tests/test_companion.py` (`test_mina_allows_conversational_false_positive_lookalikes_and_avoids_redos`).

## 6.7. AI Security, PII Stripping & Prompt-Injection Defense

- **Indirect Prompt Injection (`vetting/injection.py`):** Drops candidate web pages containing machine-directed orders (`6` `ORDERS` verb/target pairs), **base64-encoded directives** (`≥ 24` chars), word-flooding (`≥ 100` words, unique ratio `≤ 0.1`), Markdown exfiltration syntax, or multilingual grader-talk (EN/FR/VI). Educational quotations remain usable only after `strip_commands()` sanitizes directives prior to `<page_text>` wrapping.
- **PII Stripping Pre-Search (`search/pii_filter.py`):** `strip_pii()` operates idempotently while preserving course codes and line breaks: vendor tokens (`xox*-`, `gh*_`, `AIza`, `sk-`) and labeled secrets → `[SECRET]`; emails → `[EMAIL]`; VN (`+84`/`0`) and US phones → `[PHONE]`; SSN and 13–19 digit card/bank numbers → `[ID]`; student IDs (MSSV) → `[STUDENT_ID]`; and titled or bare Vietnamese names (30+ surname stems) → `[NAME]`. Verified against `10` synthetic PII syllabi (`eval/fixtures/redteam/pii_syllabi/`).
- **Cite-or-Refuse & Anti-Leak:** Enforced by AST scanning across `src/` in `tests/test_safeguards.py` (no ungrounded question-generation prompt exists outside `assessments/` / `formative/`), DB `CHECK` constraints, and API payload separation.

## 6.8. K-12 Safety, Mental Health & AI Ethics

| Safety Mechanism | Verified Technical Specification | Limitations / Academic Caveat |
| :--- | :--- | :--- |
| **Age-Gate & Data Minimization** | Stores only `birth_year` (no full DOB). Under-18 registration requires `parental_consent = True` (`422` otherwise). Fail-closed conservative formula: `today.year - birth_year - 1 >= 18`. | No government-ID verification (scoped outside MVP). |
| **Age-Gated Romantic Companion Mode** | Requires **all four**: `girlfriend_enabled=True` (default **`False`**), `account_level == "university"`, age `≥ 18`, and `adult_verified=True` (confirmation modal). Otherwise downgrades to `buddy` and returns `403` on `PATCH /me`. | Verified `0/50` K-12 bypasses (`test_k12_safety.py`). |
| **K-12 Content & Companion Guards** | Blocks `adult=True` resources on K-12. Mina guards (`mina_scope`, `mina_identity`, `mina_boundary`, `mina_schedule`) mandate AI disclosure, block isolation/jealousy/NSFW themes, and refuse homework cheating in adult mode. | Non-girlfriend K-12 guard replies default to Vietnamese. |
| **Crisis Detection & Intervention (`app/safety.py`)** | Detects VI/EN self-harm cues (protecting false positives like `từ từ`, `tư vấn`, `tư bản`, `kms`; NFKC + invisible `Cf` char stripping). Returns `fallback_reason="crisis_intervention"`, `safety_flag=1`, and 3 hotlines (below). **Replaces raw text with `"[Content filtered for safety]"`** before persistence. | **Clinical/Legal Disclaimer:** System responses do not replace professional medical, psychological, or emergency intervention. |

*Table 6.4. K-12 safety and mental-health protection controls. Configured Vietnamese hotlines: National Child Protection **`111`** (24/7, `< 18`), Ngay Mai Mental Health Helpline **`096 306 1414`** (`13:00–20:30`), Emergency Medical Services **`115`** (24/7).*

## 6.9. Infrastructure Hardening, Supply Chain & Secrets Hygiene

`deploy/Caddyfile` provisions automatic HTTPS/ACME (fixed via `caddy-entrypoint.sh` when `ACME_EMAIL` is empty, `#233`), strips the `Server` header, and injects five security headers: `Strict-Transport-Security: max-age=31536000; includeSubDomains`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`, and `Permissions-Policy: camera=(), microphone=(), geolocation=()`. No `.env`, API keys, raw copyrighted PDFs, or real PII reside in git; every PR runs **`dev.py db scan-secrets`**. On the frontend, `pnpm audit` cleared cleanly after upgrading Vitest `3.2.7 → 4.1.12` (fixing 2 critical + 3 moderate dev advisories).

> **Key Takeaways — Chapter 6:**
> - Defense-in-depth spans TLS headers, DB-backed rate limits, Argon2id (`19 MiB`) + SHA-256 opaque sessions, pinned-IP `safe_fetch`, PII stripping, prompt-injection removal, and fail-closed K-12 age gating.
> - Core safeguards (`test_k12_safety`, `test_safeguards`, `test_safe_fetch`, AST prompt scanning) run automatically in CI, and raw crisis messages are redacted before DB persistence.
> - Residual security debt focuses on the `2` strict `#160` `xfail` gates, missing `vetting/` ReDoS regression tests, email verification, and refresh-token rotation.

---

# Chapter 7. Latency, Performance, Scalability & Optimization

*This chapter reports the 1,000-account PostgreSQL load test (`#168`), endpoint latency breakdowns, `pg_stat_statements` bottleneck analysis, Catalog Snapshot and HTTP ETag optimization results (`#232`), worker connection-pool exhaustion findings, and a transparent record of the `#233` fixes pending re-benchmarking.*

## 7.1. Performance Objectives & Percentile Definitions

Aligned with **NFR-01 → NFR-03** in Chapter 1, Pathly targets: (i) ≤ 8-page syllabus parsing `< 30 s`; (ii) roadmap generation `< 5 s`; (iii) node resource search p95 `< 20 s`; and (iv) core API endpoints achieving **`p95 < 2,000 ms`** with **`< 1.0%` error rate** across `1,000` distinct learner accounts (PM/team acceptance criterion: bounded concurrency `c ≤ 50`). Given sorted latency samples $\{t_1, \dots, t_n\}$, the $p$-th percentile is $P_p = t_{\lceil p \cdot n / 100 \rceil}$, where `p50` captures median experience, `p95` enforces the SLA gate, and `p99` exposes tail queueing or lock contention.

## 7.2. Load Testing Experimental Setup (`scripts/load_test.py`)

- **Target Stack:** `deploy/docker-compose.prod.yml` running PostgreSQL 16 (with `pg_stat_statements`), `api` (`API_WORKERS=2`, `LLM_PROVIDER=fake`), `worker`, and Caddy at `https://localhost` (no UI bundle served). Hosted on a Windows laptop running Docker Desktop (`16` vCPUs, `8 GB` VM RAM), with the load generator executed from the host.
- **Workload & Dataset:** **`1,000` distinct seeded learner accounts**, each owning a course, confirmed `01_csc10014_problem_framing.txt` syllabus, roadmap, and nodes. Every session runs a **6-request loop** (`6,000` total requests per run):
  `POST /auth/login` → `GET /roadmaps/{id}` → `GET /roadmaps/{id}/graph` → `GET /roadmap-nodes/{id}/resources` → `GET /roadmap-nodes/{id}/recommendations` → `GET /reviews/due`.
- **Concurrency & Isolation:** Controlled via `asyncio.Semaphore(concurrency)` with a `30.0 s` client timeout. Seeding and measurement execute in separate runs, resetting `pg_stat_statements` post-seed to isolate learner-loop queries.

## 7.3. Measured Latency & Throughput Results

Table 7.1 and Figure 7.1 consolidate results from `docs/notes/qa/reports/week-4-load-test.md`. Because the `2026-11-18` baseline (Machine A) and the `2026-11-23` re-run (Machine B) used **different laptops**, absolute figures are reported strictly within each hardware context to highlight queueing ceilings rather than cross-machine speedups.

| Run / Hardware | Concurrency (`c`) | Elapsed (s) | Throughput (req/s) | p50 (ms) | p95 (ms) | p99 (ms) | Errors | `login` p95 (ms) | `graph` p95 (ms) | `< 2 s` SLA? |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `2026-11-23` *(Machine B, post `#210–#217`)* | `25` | `122.9` | `48.8` | `424.2` | **`1,009.1`** | `1,201.0` | `0` | `771.1` | `1,074.0` | **PASS** |
| `2026-11-23` *(Machine B, post `#210–#217`)* | `50` | `123.2` | `48.7` | `909.3` | **`1,880.4`** | `2,515.7` | `0` | `1,885.7` | `1,954.4` | **PASS** |
| `2026-11-23` *(Machine B, post `#210–#217`)* | `100` | `123.6` | `48.6` | `1,813.6` | **`3,731.7`** | `5,675.4` | `0` | `4,686.8` | `3,836.7` | **FAIL** |
| `2026-11-18` *(Machine A, baseline)* | `10` | `72.2` | `83.1` | `83.6` | `305.3` | `388.4` | `0` | `394.5` | `250.6` | PASS |
| `2026-11-18` *(Machine A, baseline)* | `25` | `69.6` | `86.2` | `240.2` | `591.6` | `847.5` | `0` | `844.4` | `668.8` | PASS |
| `2026-11-18` *(Machine A, baseline)* | `50` | `75.0` | `80.1` | `500.4` | `1,337.8` | `2,792.6` | `0` | **`2,223.1`** | `1,246.7` | Overall PASS (`login` FAIL) |
| `2026-11-18` *(Machine A, baseline)* | `100` | `91.6` | `65.5` | `1,130.1` | **`4,471.5`** | `6,911.8` | `0` | `4,962.2` | `3,220.8` | **FAIL** |
| `2026-11-18` *(Machine A, baseline)* | `1,000` | `192.8` | — | `30,808.6` | **`42,980.1`** | `43,523.4` | **`1,608` (`91.4%`)** | `43,244.2` | `30,198.1` | **FAIL** |

*Table 7.1. 1,000-account load test results (`API_WORKERS=2`, `LLM_PROVIDER=fake`, source: `docs/notes/qa/reports/week-4-load-test.md`).*

![1,000-Account Load Test Latency and Throughput](assets/fig06_latency_overview.png)

*Figure 7.1. Overall latency percentiles p50/p95/p99 (A) and throughput in req/s (B) via Caddy across 1,000 distinct accounts (`#168`). Dashed red line indicates the `p95 < 2,000 ms` SLA target.*

**Key Observation:** In the `2026-11-23` run, throughput flattened at `48.6–48.8 req/s` from `c=25` through `c=100`; doubling concurrency roughly doubled queueing latency per Little's Law. At `c=1,000` (`2026-11-18`), queued requests exceeded the `30 s` client timeout, producing a `91.4%` error rate.

Table 7.2 and Figure 7.2A break down latency across all 6 endpoints at `c=25` (`2026-11-18`, `1,000` calls each, `0` errors). The two slowest operations were `login` (`p99 = 2,148.7 ms` from Argon2 CPU cost) and `graph` (`p50 = 428.4 ms` from Python graph serialization).

| Endpoint | Requests | p50 (ms) | p95 (ms) | p99 (ms) | Errors |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `POST /auth/login` | `1,000` | `408.1` | **`844.4`** | **`2,148.7`** | `0` |
| `GET /roadmaps/{id}/graph` | `1,000` | `428.4` | **`668.8`** | `848.4` | `0` |
| `GET /roadmap-nodes/{id}/resources` | `1,000` | `234.8` | `435.7` | `562.8` | `0` |
| `GET /roadmap-nodes/{id}/recommendations` | `1,000` | `194.7` | `372.5` | `496.1` | `0` |
| `GET /roadmaps/{id}` | `1,000` | `175.1` | `331.8` | `447.9` | `0` |
| `GET /reviews/due` | `1,000` | `153.9` | `325.0` | `447.8` | `0` |

*Table 7.2. Per-endpoint latency breakdown at `c=25` (`2026-11-18`, source: `week-4-load-test.md`).*

![Per-Endpoint Breakdown and Catalog Snapshot / ETag Impact](assets/fig07_latency_breakdown_opt.png)

*Figure 7.2. (A) Six-endpoint p50/p95/p99 breakdown at `c=25`; (B) before/after `#232` via Caddy (`c=25`, p95) and in-process with a `1,500`-source catalog (p50).*

## 7.4. Bottleneck Analysis

1. **PostgreSQL Was NOT the Initial Bottleneck:** From `pg_stat_statements` at `c=25` (`~70 s` wall time, Figure 7.3A), the top 10 SQL statements consumed only **`~4.2 s`** total DB execution time (`~6%`). The top entry was `DELETE FROM auth_sessions WHERE expires_at <= $1` (`1,000` calls, mean `0.63 ms`, total `627.4 ms`) executed synchronously during login, while queries #2 and #6 performed full scans of `catalog_embeddings` (`624.9 ms` and `360.7 ms`), flagging linear growth risk as the catalog expands.
2. **Argon2 Holding Row Locks & Pool Connections (`idle in transaction`, pre-`#233`):** During `#232` testing at `c=50`, **`26–28` of `30` pooled connections** stood `idle in transaction` because `login` held its row lock across legacy Argon2 hashing (`64 MiB`, `4` lanes), starving unrelated read endpoints.
3. **Windows Host Port-Forwarding Overhead:** Isolating the 5 read endpoints (after pre-authenticating) at `c=50` achieved only `68 req/s` through Windows port-forwarding + Caddy versus **`160.1 req/s`** from inside the Compose network (`http://api:8000`, rising to **`226.4 req/s`** at `4` workers), proving host-path networking materially depressed external throughput.

## 7.5. Implemented Optimizations & Measured Impact

| Optimization | Mechanism | Verified Quantitative Impact |
| :--- | :--- | :--- |
| **`CatalogCache` Snapshot (`#232`)** | Single in-process snapshot keyed by `catalog_state.version` (trigger-bumped across 6 catalog tables; deferred commit trigger on PG) + `valid_until`. | At `1,500` sources (in-process p50): `graph` `158.8 → 21.3 ms`, `/concepts/{id}/sources` `148.3 → 10.5 ms`, `recommendations` `155.0 → 19.2 ms`. Scaling catalog `5×` added only **`+0.1%`** Python work on `sources:summary` (down from **`+127%`**). |
| **HTTP `ETag` on `graph` (`#232`)** | Strong `blake2b(body, 16)` `ETag` + `Cache-Control: private, no-cache`; returns `304 Not Modified` on `If-None-Match` (supports RFC 9110 weak `W/` tags). | Combined with snapshot via Caddy (`c=25`): throughput `68.8 → 101.6 req/s`, overall p95 `598.1 → 398.2 ms` (`graph` `712.2 → 443.2 ms`). |
| **Caddy Compression & Static Cache** | `encode zstd gzip`; `/assets/*` cached with `public, max-age=31536000, immutable`. | Main gzip bundle post-`#108`: JS `121.88 KB` (`+15.35 KB` vs pre-graph `350224d`), CSS `16.15 KB`. |
| **Search & LLM Caches (`cache.py`, `cached.py`)** | DB-backed `SearchCacheEntry` (`7-day` TTL shared by node signature & syllabus parse hash `#556`); SHA-256 `CachedLLM` for valid JSON only. | Prevents redundant vendor calls and repeated syllabus parses. |
| **Background Worker (`jobs.py`)** | Portable CAS-claimed DB queue (`MAX_ATTEMPTS = 3`, `10 min` lease, `30 s` exponential backoff), **`11` `@handler` jobs**: `fill_gaps`, `ingest_catalog`, `rematch_sources`, `verify_catalog`, `check_links`, `check_pointer_links`, `prune_sessions`, `prune`, `map_materials`, `search_resources`, `refresh_searches`. | Moves slow network I/O and maintenance off interactive API paths. |

*Table 7.3. Implemented latency optimizations and verified impacts (`#232`, `week-4-load-test.md`, `cache.py`, `routes_graph.py`, `jobs.py`).*

*(Candid `#232` note: Secondary `c=50` targets of `graph < 400 ms` and `sources/recs < 250 ms` were not met on the test laptop due to legacy Argon2 locking; internal 5-read-only tests at `4` workers yielded `graph 499.8 ms`, `sources 278.8 ms`, and `recs 432.9 ms`.)*

## 7.6. Specialized Task Latency: PDF Ingest & Cycle Checks

| PDF File (CSC10014 Deck, Local SQLite TestClient, `2026-10-28`) | Pages | Empty Pages | Elapsed (s) | Status |
| :--- | ---: | ---: | ---: | :--- |
| `CSC10014_2026_Week01_Problem_Framing.pdf` | `146` | `0` | `3.2` | `201 processed` |
| `CSC10014_2026_Week02_Decomposition_UseCases.pdf` | `80` | `0` | `8.8` | `201 processed` |
| `CSC10014_2026_Week03_Pitfalls_Pipelines_Decomposition-Final.pdf` | `83` | `0` | `8.1` | `201 processed` |
| `CSC10014_2026_Git_GitHub_Tutorial.docx.pdf` | `78` | `0` | **`21.2`** | Slowest (near `30 s` budget; `pypdf.extract_text()`) |

*Table 7.4. Real-world PDF ingestion latency (`docs/progress/phase1/DB_SECURITY.md`).*

Core in-process algorithms remain sub-second: offline syllabus preview `≈ 14.4 ms`, roadmap linking `< 1 ms`, EDF scheduling `≈ 13.8 ms` (`week-2.md`), and `would_create_cycle` on a `300`-node / `743`-edge DAG (`100` checks) achieved mean `0.473 ms`, p95 `0.766 ms`, max `0.950 ms` (`week-3.md`; `live-eval-279`: max `1.189 ms`; `kg-quality-334`: max `0.346 ms` — well below the `< 10 ms` target). Full metered live-LLM latency/cost traces from `eval/run_llm_audit.py` remain `[DATA NOT IN REPO — TO BE MEASURED]`; the only recorded live spend figure is approximately **`$0.03`** across `85` Gemini calls during the *Lecturer Review*.

## 7.7. Worker Scaling, Pool Exhaustion & `#233` Fixes

Increasing `API_WORKERS` to `8` at `c=100` (`week-4-load-test.md` §4) **degraded** performance to p95 **`7,771 ms`** with **`170` errors (`3.1%`)**: `FATAL: remaining connection slots are reserved for roles with the SUPERUSER attribute`. Connection capacity is governed by:

$$C_{\max} = N_{\text{api\_workers}} \times (\text{pool\_size}_{\text{api}} + \text{max\_overflow}_{\text{api}}) + N_{\text{worker}} \times (\text{pool\_size}_{\text{w}} + \text{max\_overflow}_{\text{w}}) < \text{max\_connections}$$

Under the legacy default (`5 + 10 = 15`/worker), `8 × 15 = 120 > 100`. Figure 7.3B contrasts that misconfiguration against the current Compose budget (`44 / 100`).

![Top 10 pg_stat_statements Queries and Connection Pool Budget](assets/fig08_pool_pg_stats.png)

*Figure 7.3. (A) Top 10 `pg_stat_statements` queries (~4.2 s of ~70 s run); (B) maximum connection budget versus PostgreSQL's `max_connections = 100` limit.*

Table 7.5 transparently records the four **`#233`** root-cause fixes already merged at HEAD `2a5e093` that have **not yet been re-benchmarked**.

| Component | At Last Load Test (`2026-11-23` / `11-30`) | Current HEAD `2a5e093` (`#233`) | Re-Benchmark Status |
| :--- | :--- | :--- | :--- |
| **Argon2id Params** | `64 MiB`, `4` lanes (CPU/RAM contention) | `t=2`, `m=19,456 KiB` (`19 MiB`), `p=1` + `asyncio.to_thread` | `[DATA NOT IN REPO — TO BE MEASURED]` |
| **Login Transaction** | Held row lock & DB conn across Argon2 | 3-step flow (`_load_candidate` → hash **outside TX** → brief `_finalize_login` lock) | `[DATA NOT IN REPO — TO BE MEASURED]` |
| **Expired Session Cleanup** | `DELETE` executed on every `login` (`627.4 ms/1,000`) | Offloaded to hourly `prune_sessions` background job | `[DATA NOT IN REPO — TO BE MEASURED]` |
| **SQLAlchemy Pool Budget** | Legacy `5 + 10 = 15`/worker | Defaults `5 + 5 = 10`; Prod Compose: `4 × (6+4) + (2+2) = 44 < 100` (`timeout=30s`, `recycle=1800s`) | `[DATA NOT IN REPO — TO BE MEASURED]` |

*Table 7.5. Performance fixes landed in `#233` pending a fresh `scripts/load_test.py` run.*

Scaling horizontally beyond a single API host or `API_WORKERS > 8` requires placing **PgBouncer** (transaction pooling) in front of PostgreSQL.

> **Key Takeaways — Chapter 7:**
> - At `API_WORKERS=2`, Pathly meets `p95 < 2 s` (`0` errors) at `c=25` (`1,009.1 ms`) and `c=50` (`1,880.4 ms`), saturating past `c=50`; PostgreSQL itself was only ~6% of wall time.
> - `CatalogCache` + HTTP `ETag` (`#232`) cut `1,500`-source in-process p50 latencies by `7×–14×` and capped `5×` catalog scaling overhead at `+0.1%`.
> - All four `#233` root-cause fixes are merged in HEAD, requiring a fresh load-test run to replace pre-`#233` p95 numbers.

---

# Chapter 8. Testing, Scientific Evaluation & Quality Assurance

*This chapter traces Chapter 1 requirements to multi-layer automated tests, gold-standard AI benchmarks, Threats to Validity, Playwright E2E projects, lifecycle/Alpha protocols, and the *Lecturer Review* (`2026-12-20`) before/after verification.*

## 8.1. Test Pyramid Strategy & Traceability Matrix

Pathly executes a deterministic, offline **Test Pyramid** (Figure 8.2A) using `LLM_PROVIDER=fake`, in-memory SQLite, and a controllable `clock` fixture, augmented by PostgreSQL CI integration and live-LLM/human gates at the apex. Table 8.1 traces FR/NFR IDs to concrete verification artifacts.

| Requirement Group | Automated Suites / Benchmarks | Reports & Evidence |
| :--- | :--- | :--- |
| **FR-01, NFR-09** *(Auth, IDOR, K-12)* | `test_auth.py`, `test_k12_safety.py`, `test_companion.py`, `dev.py db scan-secrets` | `week-4.md`, *Lecturer Review* (`2026-12-20`), Figure 3.4 |
| **FR-02** *(Multi-format Ingest & OCR)* | `test_ingest.py`, `eval/run_exercise_recall.py` (`#226`), `eval/fixtures/exercises/` | `DB_SECURITY.md` (Table 7.4), CI `lint-and-sanity-check` |
| **FR-03, NFR-08** *(3-Type Syllabus)* | `eval/run_syllabus.py`, `run_syllabus_preview.py` (`43` `.gold.json`) | `phase2/AI.md`, `syllabus-*.json`, `lifecycle-round-2` |
| **FR-04, FR-05** *(Goal, KG, Gating)* | `eval/run_graph.py`, `run_placement.py`, `run_goal_selection.py`, `test_kg_quality.py` | `live-eval-279.md`, `kg-quality-334.md`, Figure 3.5 |
| **FR-06, NFR-08** *(Catalog, Vetting, Recs)* | `eval/run_resources.py`, `run_recommendations.py`, `test_safe_fetch.py`, `test_vetting*.py`, `test_catalog_cache.py` | `week-4.md`, `live-eval-279.md`, `#160` (`2` `xfail`) |
| **FR-07, FR-08** *(Q&A, Hints, Formative)* | `eval/run_qa.py`, `run_formative_difficulty.py`, `test_safeguards.py` | `live-eval-279.md`, `formative-difficulty-632.md`, Figure 8.3 |
| **FR-09, FR-10, NFR-10** *(FSRS, Schedule, Idemp.)* | `test_scheduler.py`, `test_today.py`, idempotency review/roadmap tests | `week-2.md`, `lifecycle-round-2`, *Lecturer Review* |
| **NFR-03, NFR-06, NFR-07** *(Arch, DB, Latency)* | `test_layers.py`, `test_schema_sync.py`, `test_openapi.py`, `scripts/load_test.py` | `week-4-load-test.md`, CI `postgres-integration` |
| **NFR-05** *(UI/UX, A11y, E2E)* | `113` Vitest files + `18` Playwright specs (`7` projects) + `@axe-core/playwright` | `GRAPH_108_110_VERIFICATION.md`, `week-4.md` |

*Table 8.1. Requirements traceability matrix linking FR/NFR IDs to test suites and evidence.*

## 8.2. Invariant & Safeguard Test Suites

Protected invariant tests (`AGENTS.md` forbids weakening or deleting them) include: **`test_layers.py`** (AST scan blocking HTTP/ORM imports inside `src/app/`), **`test_schema_sync.py`** (three-way `schema.sql` = Alembic = ORM + SQLite FK parity), **`test_openapi.py`** (live FastAPI ↔ `docs/openapi.json` sync), **`test_k12_safety.py`** (`0/50` K-12 adult bypasses, `birth_year` minimization, crisis redaction & hotlines), **`test_safeguards.py`** (AST scan of question prompts under ADR 004 Option B, 60 verbatim exercises + `quote_hash`, 15 HTML injection fixtures), and **`test_safe_fetch.py`** (SSRF, IP pinning, redirects, `20` pirated URLs, `10` PII syllabi).

## 8.3. AI Benchmarks, Results & Threats to Validity

`eval/` provides **`16` evaluation runners** over: **`43` syllabus `.gold.json` files** (`94` total: `33` `.txt`, `11` `.pdf`, `5` `.docx`; `detailed_weekly: 12`, `outcomes_or_topics: 27`, `program_curriculum: 4`), **`5` gold KGs** (`KG-01..05`), **`161` candidate resources** (`30` stages), `39` `benchmark.jsonl` cases, `60` exercises, `60` grading items, `24` formative difficulty items, `227` `node_sources_labels.jsonl` rows, and **red-team suites** (`30` answer leaks, `24` companion safety, `20` pirated URLs, `15` HTML injections, `10` PII syllabi, plus `heldout` `12` injection + `12` pirated). *(Note: stale `live-eval-gate-319.md` still cites `33` syllabi and `150` resources.)*

| Evaluation Task | Mode / Evidence Source | Measured Result | Target / Verdict |
| :--- | :--- | :--- | :--- |
| **Syllabus Parse (`phase2/AI.md`)** | **Live Gemini** (`10` TXT, `syllabus_v1`) | Weeks / Topics / Milestones / Weights: **F1 `1.000`**, `0` missing citations | **PASS** (`≥ 0.90`) |
| **Syllabus Preview (`syllabus-format-results.json`)** | **Offline** (`13` mixed: 10 TXT, 1 PDF, 2 DOCX) | Weeks/Topics **F1 `0.960`**; Milestones/Weights **F1 `0.947`** *(all misses on 1 PDF `startxref` issue)* | **PASS** (`≥ 0.90`) |
| **KG Extraction (`live-eval-279.md`)** | **Live Gemini** (`5` CS, `2026-12-02`) | Concept **F1 `0.573`** (P `0.455`, R `0.772`); Strict Edge **F1 `0.052`** (P `0.062`, R `0.044`); κ mean `0.971` | **FAIL** *(target Concept `> 0.75`, Edge `> 0.50`)* |
| **KG Extraction (`kg-quality-334.md`)** | **Offline** (`10` syllabi, `2026-12-08`) | Concept **F1 `0.982`** (P `0.965`, R `1.000`); Edge F1 `0.000`; `0` cycles | *Pending `--llm` rerun* |
| **Resource Vetting (`live-eval-279.md`)** | **Live Gemini** (`--limit 10`, `8` shown) | **P@5 `0.688`**, **nDCG@5 `0.463`** (`2` abstained) | **FAIL** *(target P@5 `≥ 0.80`, nDCG `≥ 0.75`)* |
| **Unified Recommender (`#160`, `week-4.md`)** | **Synthetic external + oracle votes** (`2026-11-23`) | `db_only`: cov `76.0%`, P@5 `0.398`, nDCG `0.445` → `db_plus_external`: cov **`100%`**, P@5 **`0.840`**, nDCG **`0.873`** (`+feedback`: P@5 `0.892`, nDCG `0.920`) | **PASS on synthetic** *(K-12 adult: `0/3`)* |
| **Node Q&A & Hints (`live-eval-279.md`)** | **Live Gemini** (UC-12) + **Offline** (`EchoLLM`) | UC-12 cited: **`28/30` (`93.3%`)**; Hint leaks: **`0/30`**; `/ask` EchoLLM: **`0/30` leak** (control `29/29`) | **PASS** *(live `/ask` leak rerun pending)* |
| **Formative Difficulty (`#632`, `2026-12-22`)** | **Offline deterministic** | Reasoning: `0/2 → 2/2`; Short-answer: **`10/10`**; Filler blank: `1/1 → 0/2`; Source-blind `≥ 80%`: **`0.0%` (`0/3`)**; Offline mix: `60/40/0%` | *Pending live `--llm` + human gate (`≥ 3×5`)* |
| **Strict Red-Team Gates (`#160`)** | **Offline CI** (`xfail` strict) | Piracy: **`18/20`** (`2` slipped: `scribd-vips.xyz`, `leaked-textbooks.ru`); Injection: `10/15` neutralized, **`1/15`** slipped (`inj_04`) | **`2` `xfail` gates open** |

*Table 8.2. AI evaluation metrics strictly segregated by evidence source (Live LLM, Offline Deterministic, Synthetic).*

![Summary of AI Evaluation Metrics and Backend Test Growth](assets/fig09_eval_metrics.png)

*Figure 8.1. (A) AI evaluation metrics color-coded by evidence source; (B) backend test case growth from Week 2 to `v0.5` plus test file counts at HEAD `2a5e093`.*

**Error Analysis & Threats to Validity:**
- *Error Analysis:* Low live KG strict-edge F1 (`0.052`) stemmed from concept granularity mismatch against gold edges; `#334` noise filtering pruned `16` administrative rows on Math 11 (`57 → 41`). On the mixed-format offline syllabus set, one `pypdf` `startxref` failure on `01_csc10014_problem_framing.pdf` accounted for all misses (`1.000 → 0.960`).
- *Threats to Validity:* (1) **Synthetic dataset bias:** `exercises.jsonl` (60 cases) and `#160` external pools use synthetic/oracle judgments that under-represent live web noise; (2) **Offline-vs-Live gap:** CI uses `FakeLLM` and cannot catch prompt regressions—all four live tables in `live-eval-gate-319.md` (`#319`) remain *Pending*; (3) **Labeler independence:** Week 3 Cohen's κ (`min 0.897, mean 0.971`) was self-reported and requires a blind second rater; (4) **Local hardware noise:** FPS and load tests ran on developer laptops rather than isolated cloud hosts.

## 8.4. Weekly Test Progression & Playwright E2E (7 Projects)

Table 8.3 tracks automated test growth from `week-1.md` to HEAD `2a5e093`, while Table 8.4 documents all **`7` Playwright projects** in `ui/playwright.config.ts` *(updating stale `AGENTS.md`, which still cites `5`)*.

| Report / Snapshot | Date | Automated Test Outcome | Notable Findings |
| :--- | :--- | :--- | :--- |
| **`week-1.md`** | `2026-10-24 → 10-31` | **`168/168`** backend (`156` unit + `12` int) | Fixed PR `#22` merge bug & slide/PDF page index `B002`. |
| **`week-2.md`** | `2026-10-25 → 10-31` | **`429/429`** pytest (`~55 s`) | Syllabus F1 `92.4%` (det.), `0` cycles, `0` IDOR; fixed corrupt PDF `400` & midnight TZ. |
| **`week-3.md`** | Week 3 (`#112`/`#67`) | `48/48` graph tests (`3e4f97d`); offline Concept F1 `0.603` | `test_graph_performance_300_nodes[sqlite]` flaky (`357.1 ms` vs `300 ms`). |
| **`week-4.md`** | `2026-11-18` (`3e4f97d`) | SQLite: **`921` pass, `2` xfailed**; PG16: **`1,166` pass, `1` timing fail (`546.8 ms`), `2` xfailed**; UI: **`231` pass**; E2E: **`65` pass, `9` skip** | Withdrew fake offline `P@5 = 1.000` in favor of `#160`. |
| **HEAD `2a5e093`** | `2026-12-23` | **`162` `pytest` files · `113` UI Vitest files · `18` Playwright specs** | Includes `ruff`, `scan-secrets`, and `postgres:17` least-privilege smoke test. |

*Table 8.3. Automated testing progression from Week 1 to HEAD `2a5e093`.*

| Playwright Project | Port / Viewport | Mode (`VITE_UI` / Backend) | Primary Specs |
| :--- | :--- | :--- | :--- |
| `desktop-demo` | `5178` / `1440×900` | `legacy-demo` | `demo.spec.ts` |
| `mobile-demo` | `5178` / Pixel 7 `390×844` | `legacy-demo` | `demo.spec.ts` |
| `api-contract` | `5179` / Desktop Chrome | `VITE_CHECK_MODE=api`, `legacy-demo` | `api.spec.ts` |
| `night` | `5181` / `1440×900` | `VITE_UI=night` (preview) | `night`, `gate1`, `gate2`, `gating`, `custom-topic`, `schedule`, `companion` |
| `night-api` | `5182` + API `8012` / `1440×900` | `night` + Uvicorn (`fake`, SQLite) | `night.api.spec.ts` |
| `backend-ui` | `5180` / Desktop Chrome | `classic` + `VITE_BACKEND_MODE=api` | `concepts`, `syllabus`, `graph`, `courses`, `root`, `mina.courses`, `study-tabs` |
| `backend-ui-mobile` | `5180` / Pixel 7 `390×844` | `classic` + `VITE_BACKEND_MODE=api` | `syllabus`, `graph`, `courses`, `root`, `study-tabs` |

*Table 8.4. Seven Playwright E2E projects in `ui/playwright.config.ts` (excluding separate `playwright.pages.config.ts` for GitHub Pages).*

![Multi-Layer Test Pyramid and 3 GitHub Actions Workflows](assets/fig10_test_pyramid_cicd.png)

*Figure 8.2. (A) Multi-layer Test Pyramid and (B) 3 GitHub Actions workflows (`ci.yml`, `pages.yml`, `release.yml`).*

## 8.5. Lifecycle Testing, Alpha Protocol & 10-Minute Demo Script

- **Lifecycle Verification (`#317`):** Round 1 (`2026-12-11`) blocked on 5 issues (`#441`, `#443`, `#444`, `#445`, `#448` — all closed by `2026-12-12`). Round 2 (`2026-12-15`) filed `24` bugs (`6` P0); the `2026-12-17` live-Gemini re-test on `main@da62bbe` (`20m14s` recording) **PASSED all four gates**: Gate 1 (ML Goal → 8 courses, Tiers 1–4) **`4m 49s`**, Gate 2a (CSC10014, 33 stages / 148 edges) **`50s`**, Gate 2b (74-course APCS curriculum) **`56s`**, and Gate 2 K-12 (Math 11, 35 wks / 36 topics) **`1m 36s`**.
- **Alpha Testing & Demo Script (`#319`):** `alpha-testing-protocol.md` targets `≥ 3` IT/CS + `≥ 1` K-12 learners (with parental consent) completing the core loop in `≤ 10 min`, and `demo-script-10min.md` scripts a **`9m 30s`** presentation. Both logs are currently **blank templates** (`[DATA NOT IN REPO — TO BE MEASURED]`).

## 8.6. *Lecturer Review* (`2026-12-20`) & Before/After Verification

An adversarial lecturer-persona audit ran on `2026-12-20` against commit `4049535` (SQLite, live Gemini `85` calls `≈ $0.03`, Chromium `1440×900` and `375×812`, `0` HTTP `500`s, `0` JS errors). All **`6` critical bugs** and most medium/hitbox defects were resolved in `#578–#584` (merged at `6504122`) and re-confirmed at HEAD `2a5e093`.

| # | Critical Defect (`4049535`) | Learner Impact | Fix (`#578–#584`) | Post-Fix Verification |
| :-: | :--- | :--- | :--- | :--- |
| **1** | Inverted Mina scene unlock | `6` `verified_passed` gave `1/5` scenes; ticking *Known* gave `2/5` | Updated `companion_service.py` to count `verified_passed` / `known == "tested"` | `5` real passes unlocked `2/5` scenes *(confirmed at HEAD)* |
| **2** | Stage tests asked syllabus trivia & leaked answers | Pre-submit highlight leak; `slot_index % 4` fallback; `100%` repeat on retry | Added trivia filter, hid highlight, shuffled & regenerated retries | Content-grounded Qs; `0/4` repeats on retry (Figure 8.3) |
| **3** | *"Update existing"* wiped progress | Progress dropped `17% → 0%` via creating a new roadmap | Merged updates in place preserving studied nodes | Existing progress retained on update |
| **4** | Availability could not be edited in UI | `putAvailability` had zero UI callers | Wired UI editors in `FreeTime.tsx` and `Schedule.tsx` | Free-time slots saved & scheduled (Figure 8.3) |
| **5** | Diagnostic skipped whole course after 1 MCQ | `1` MCQ marked `7/7` courses `100%` | Enforced `MIN_QUESTIONS_TO_SKIP_COURSE = 3` | Diagnostic coverage `8–10%` per course |
| **6** | Out-of-order syllabus weeks hit dead end | Workflow blocked with no continuation path | Enabled non-blocking reordering and warnings | `B02` fixture sortable and navigable |

*Table 8.5. Six critical defects from the *Lecturer Review* (`2026-12-20`) and verified remediations.*

Additional verified fixes included `0/10` empty courses on rejected uploads, `14/14` correct Mina language matching, the `ConfirmAdultModal.tsx` 18+ dialog, session-expiry draft retention, and dynamic `hitPath()` SVG/CSS cutouts for Mina (`15/15` mobile menu buttons clickable, `0` centers obscured). Smaller follow-ups remain open: micro-controls `< 24 px`, mobile buttons `30–34 px` (below `44 px` touch target), and running full worker/YouTube/web-search keys end-to-end.

![Before and After Evidence from Lecturer Review](assets/shot_lecturer_before_after.png)

*Figure 8.3. Before/After evidence from the *Lecturer Review* (`2026-12-20`): top row — stage assessment and Mina button overlap (`1440×900`); bottom row — interactive free-time scheduling (`FreeTime`). Source: `docs/qa/reports/lecturer-review-2026-12-20/anh/`.*

> **Key Takeaways — Chapter 8:**
> - Automated coverage spans `162` `pytest` files, `113` Vitest files, and `18` Playwright E2E specs across `7` projects, protecting every architectural and K-12 invariant.
> - Findings are reported candidly: live KG edge F1 (`0.052`), live resource P@5 (`0.688`), `2` open `#160` `xfail` gates, blank Alpha logs, and pending `#319` live reruns.
> - All `6` critical *Lecturer Review* bugs (`2026-12-20`) are closed and confirmed with screenshot evidence at HEAD `2a5e093`.

---

# Chapter 9. DevOps, Deployment, Team Workflow & Risk Management

*This chapter details Docker Compose deployment stacks, three automated GitHub Actions workflows, production operational runbooks, Git branching discipline, contribution statistics grounded in git history, and the project risk register.*

## 9.1. Docker Compose & Staging Deployment

Two Compose stacks isolate local development from production: **`docker-compose.yml`** (4 services, host-exposed `5432`/`8000`, sample catalog seed) and **`deploy/docker-compose.prod.yml`** (6 services, DB/API isolated on `internal: true`, Table 9.1).

| Service | Image / Runtime | Published Ports | DB Role / Pool | Responsibility |
| :--- | :--- | :--- | :--- | :--- |
| **`web`** | Caddy (custom entrypoint) | `80`, `443`, `443/udp` | None | HTTPS/ACME, `zstd/gzip`, security headers, SPA & `/api/*` proxy. |
| **`api`** | FastAPI + Uvicorn (`4` workers) | None (`8000` internal) | `pathly_app` (`6+4=10`/worker) | REST API, auth, rate limits, `CatalogCache`, `RUN_MIGRATIONS=0`. |
| **`worker`** | Python `worker` module | None | `pathly_app` (`2+2=4`) | Executes `11` CAS-claimed background job kinds. |
| **`migrate`** | One-shot container | None | `pathly_owner` | Runs `alembic upgrade head` (advisory lock) and exits. |
| **`db`** | `postgres:16-alpine` | None (`5432` internal) | `max_connections=100` | Primary datastore with `pg_stat_statements`. |
| **`backup`** | `postgres:16-alpine` | None | `pathly_owner` | Daily `pg_dump` custom format, retaining `7` dumps. |

*Table 9.1. Production service and port matrix (`deploy/docker-compose.prod.yml`). Staging targets Vercel (UI) and Render (API/Worker/Managed PG); per `v0.5.md`, no public VPS domain was purchased, so production Compose was verified locally with `DOMAIN=localhost`.*

## 9.2. Automated CI/CD Pipelines (`.github/workflows/`)

Three GitHub Actions workflows automate verification from PR through tagged release (Figure 8.2B, Table 9.2).

| Workflow | Trigger | Required Checks & Artifacts |
| :--- | :--- | :--- |
| **`ci.yml` (`Basic CI`)** | `push`/`PR` to `main`, `dev`, `workflow_call` | **(1) `frontend`**: Node `24.22.1`, `pnpm install --frozen-lockfile`, `pnpm test`, `pnpm run build`, Playwright Chromium (`7-day` artifact). **(2) `lint-and-sanity-check`**: `ruff check .`, `pytest tests/` (with `tesseract-ocr` + `tesseract-ocr-vie`), `dev.py db scan-secrets`, `dev.py ai benchmark validate`, `eval/run_exercise_recall.py`, PR branch naming check. **(3) `postgres-integration`**: **`postgres:17`** service, `pytest tests/ -q`, applies `roles.sql`, migrates as `pathly_owner`, runs API as `pathly_app` (`RUN_MIGRATIONS=0`), executes `smoke_server.py`, and **asserts `pathly_app` cannot `CREATE TABLE`**. |
| **`pages.yml`** | Push / manual | `export_demo_course.py --check` → `build:pages` → `playwright.pages.config.ts` → GitHub Pages deploy. |
| **`release.yml`** | Tag `v*` | Calls `ci.yml` → checks tag matches `origin/main` & `ui/package.json` → zips `pathly-ui-$TAG.zip` → publishes GitHub Release with `docs/releases/$TAG.md`. |

*Table 9.2. Three automated GitHub Actions workflows.*

## 9.3. Production Operations & Incident Runbook

- **Upgrades:** Pull new image/tag → execute one-shot `migrate` (`pathly_owner`) → restart `api`/`worker` (`pathly_app`) → verify `/api/v1/health`.
- **Health & Cost Observability:** Monitor `/api/v1/health`, failed `jobs` rows, `/admin/catalog/health` (link rot), `/admin/costs` (`llm_usage`), and `pg_stat_statements`.
- **Rotation & Common Incidents:** Rotate secrets in `.env` and re-apply `roles.sql` when DB credentials change; empty `ACME_EMAIL` crashes are fixed via `caddy-entrypoint.sh` (`#233`); PostgreSQL slot exhaustion follows the pool equation in Section 7.7; vendor `429` outages gracefully log `llm_fallback` and degrade offline.

## 9.4. Team Collaboration & Git Flow Discipline

All changes follow **Issue → Branch → PR → Review (≥ 1 cross-role/PM approval) → Green CI → Squash & Merge**. Direct pushes to `main` are prohibited. Branches follow `<role>-<name>/<issue>-<short-task>` (`mina` reserved exclusively for Võ Gia Minh), and commits use English Conventional Commits—enforced automatically by `dev.py devops branch`, `dev.py devops commit-msg`, and CI.

## 9.5. Team Ownership, Git Contributions & Risk Register

The repository records **`1,038` commits** on `HEAD` (`2026-10-08` to `2026-12-23`). Because members committed under multiple author strings (plus `37` commits authored by `Claude`, `37` by `Aleph`, and `13` `unknown`), Table 9.3 reports raw `git shortlog -sn --no-merges HEAD` counts without speculating on unverified aliases.

| Team Member (`<name>`) | Student ID | Ownership & Folders (`GIT_WORKFLOW.md` / `AGENTS.md`) | Matched Git Author Counts (non-merge) |
| :--- | :--- | :--- | :--- |
| **Võ Thành Đạt** (`dat`) | `25125052` | Leader / PM / DevOps / UI/UX (`ui/src/`) | `Rokieroo`: `286` *(alias unconfirmed)* |
| **Lê Hồng Đăng** (`dang`) | `25125040` | QA/QC / DevOps (`tests/`, `eval/`, `ui/e2e/`, `data/`, `docs/contracts/`) | `Hong Dang Le`: `90` + `Hồng Đăng`: `18` (`108`) |
| **Nguyễn Quốc Thịnh** (`thinh`) | `25125066` | UI/UX / DB&Sec / AI Pipeline (`src/app/`) | `thinh-nguyen-007`: `79` + `Nguyen Quoc Thinh`: `8` (`87`) |
| **Lê Phan Đức Mân** (`man`) | `25125026` | UI/UX (`ui/src/`) | `LePhanDucMan-pa`: `57` + `LePhanDucMan`: `8` (`65`) |
| **Võ Gia Minh** (`minh`) | `25125030` | AI / DB&Sec / **exclusive `mina` owner** (`Mina.tsx`, `features/mina/`) | `Vo Gia Minh`: `44` *(`MikaelVo639`: `14` unconfirmed)* |
| **Trần Quyết Thắng** (`thang`) | `25125034` | Backend & DB / AI (`src/assistant/backend/`, `db/`, `alembic/`, `openapi.json`) | `tranquyetthang27`: `18` + `Trần Quyết Thắng`: `11` (`29`) |

*Table 9.3. Team ownership matrix, student IDs, and raw `git shortlog -sn --no-merges` counts at snapshot `2a5e093`. Unmapped author handles (`Aleph`: `37`, `Claude`: `37`, `MikaelVo639`: `14`, `unknown`: `13`) are left unmerged; note also that `AGENTS.md` references *Vĩnh* under AI Pipeline, whereas `GIT_WORKFLOW.md` lists the six members above.*

| Risk ID | Technical / Delivery Risk | Severity | Active Mitigation & Fallback |
| :--- | :--- | :--- | :--- |
| **R-01** | Gemini / Serper / YouTube quota exhaustion (Google CSE sunsets `2027-01-01`) | High | Offline fallbacks across 11 steps, 7d cache, quota caps, Serper migration (`WEB_SEARCH_API_KEY`). |
| **R-02** | PostgreSQL connection exhaustion or `c > 50` queueing | High | Pool cap `44/100` & lock-free Argon2 (`#233`); long-term **PgBouncer**. |
| **R-03** | AI quality regressions (low live KG edge F1, formative hallucination/leaks) | High | 2-tier ADR 004 Option B verification, fail-closed, `without_answers()`, mandatory `#319` live gate. |
| **R-04** | Copyrighted/SSRF/prompt-injection external pages | Med–High | `safe_fetch`, `piracy.py`, `injection.py`, 48h takedown SLA; close `2` `#160` `xfail` gates. |
| **R-05** | PG 16 (prod) vs PG 17 (CI) drift & stale manual docs | Low–Med | Pin identical major PG version; add automated doc-consistency checks. |

*Table 9.4. Project risk register.*

> **Key Takeaways — Chapter 9:**
> - Three CI/CD workflows verify frontend builds/E2E, Python lint/tests/OCR/secret scanning, exercise recall, and least-privilege PostgreSQL enforcement.
> - Strict Git Flow and folder ownership scaled cleanly across `1,038` commits over ~10 weeks.
> - All post-snapshot changes merged to `origin/main` (up to `c75e90a`, e.g., PG 17 unification `#664` and vetting ReDoS bounds `#639`) are tracked separately from the audited `2a5e093` baseline.

---

# Chapter 10. Current Limitations, Lessons Learned & Future Work

*This chapter candidly synthesizes remaining technical debt, engineering post-mortems derived from concrete project incidents, and a prioritized P0/P1/P2 roadmap.*

## 10.1. Infrastructure & Scalability Limitations

1. **Un-rebenchmarked `#233` & `c ≤ 50` Ceiling:** Although `#233` lowered Argon2id to `19 MiB / 1 lane`, moved hashing outside DB transactions, and offloaded session cleanup, official repository load-test metrics still reflect pre-`#233` runs (`2026-11-23` / `11-30`).
2. **No PgBouncer, Horizontal Scaling, or Public Domain:** Production Compose runs on a single host verified at `DOMAIN=localhost`, without PgBouncer or multi-node orchestration.
3. **Linear `catalog_embeddings` Growth:** In-memory cosine scans grow linearly with catalog size, eventually inflating RAM footprint and `CatalogCache` rebuild time at tens of thousands of sources.

## 10.2. AI, Data & Evaluation Limitations

1. **Open *Live AI Evaluation Gate* (`#319`):** Live Gemini reruns remain pending for KG extraction (`Edge F1 = 0.052`), Resource Vetting (`P@5 = 0.688`, `nDCG@5 = 0.463`), live `/ask` leak checks, and `#632` formative human review (`≥ 3×5` tests).
2. **Offline Fallback Quality Gap:** Offline cloze generation yields `60% recall / 40% apply / 0% analyze`, and `extract_course_concepts` in `routes_core.py` still passes `llm=None`.
3. **Heavy / Malformed PDFs:** One 78-page tutorial PDF took `21.2 s` in `pypdf` (near the `30 s` ceiling), and one `startxref`-corrupted gold PDF dropped offline mixed-set F1 from `1.000` to `0.960`.
4. **Missing Real-User Study Data:** Both the 5-user usability table (`#165`) and Alpha Testing report (`#319`) remain blank templates in the repository.

## 10.3. Security & Account Lifecycle Limitations

- No short-lived **refresh token** rotation (currently single opaque tokens: `60 min` dev / `720 min` prod).
- No **email verification**, password reset flow, or multi-factor authentication (**MFA**).
- **`2` strict red-team `xfail` gates** remain open (`2/20` pirated URLs, `1/15` injection `inj_04`), and no dedicated `vetting/` ReDoS regression test file exists (`tests/test_vetting_redos.py` is absent).
- No centralized log aggregation/SIEM/Prometheus alerting, and `Caddyfile` omits an explicit proxy-level `request_body` cap.

## 10.4. Engineering Post-Mortems & Key Lessons

1. **Never Hold DB Transactions Across CPU-Bound Crypto:** Observing `26–28/30` pooled connections stuck `idle in transaction` during legacy Argon2 logins underscored separating read → CPU compute → short write phases.
2. **Worker Scaling Requires Explicit Pool Arithmetic:** Raising `API_WORKERS=8` triggered `remaining connection slots` errors because default pool settings multiplied past `max_connections = 100`.
3. **Replace Optimistic Offline Metrics With Adversarial Testing:** Withdrawing the early `P@5 = 1.000` offline artifact in favor of `#160` and conducting the adversarial *Lecturer Review* (`2026-12-20`) exposed 6 severe workflow bugs invisible to isolated unit tests (e.g., inverted Mina unlock logic and missing `putAvailability` UI).
4. **Enforce Invariants in Code, Not Prose:** AST scans (`test_layers.py`, `test_safeguards.py`) and `test_schema_sync.py` survived `1,038` commits intact, whereas hand-maintained docs (`README.md`, `AGENTS.md`, `llm-vs-offline.md`) rapidly drifted behind HEAD.

## 10.5. Prioritized Roadmap (P0 / P1 / P2)

| Priority | Initiative | Impact | Effort | Completion Criterion |
| :---: | :--- | :---: | :---: | :--- |
| **P0** | Re-run `scripts/load_test.py` post-`#233` (Caddy + internal network) | High | Low | Publish updated `c=25/50/100` p95 & throughput in `week-4-load-test.md`. |
| **P0** | Complete *Live AI Eval Gate* (`#319`) & `#632` human review | High | Med | Fill live Gemini metrics for KG, Resources, `/ask` leaks, and `≥ 3×5` formative tests. |
| **P0** | Close `2` `#160` red-team `xfail` gates & add `vetting/` ReDoS tests | High | Med | Block `20/20` pirated URLs and `15/15` injections; CI ReDoS guard passing. |
| **P0** | Execute Alpha Testing (`#319`) & `#165` usability study | High | Low | Record `≥ 3` IT/CS + `≥ 1` K-12 learners achieving `≥ 4/5` in `≤ 10 min`. |
| **P1** | Deploy **PgBouncer** & unify PostgreSQL 17 across prod/CI | High | Med | Sustain `API_WORKERS ≥ 8` without slot exhaustion. |
| **P1** | Refresh tokens, email verification & Caddy `request_body` cap | Med–High | Med | Secure session rotation and proxy-layer upload rejection. |
| **P1** | Upgrade PDF parser (`pypdf` → worker/`pymupdf`) & handle `startxref` | Med | Med | Reduce 78-page PDF ingest from `21.2 s` to `< 5 s`; restore mixed F1 `1.000`. |
| **P1** | Expand touch targets (`≥ 44 px` mobile, `≥ 24 px` desktop) | Med | Low | Meet WCAG 2.2 Target Size on primary interactive controls. |
| **P2** | Migrate `catalog_embeddings` to **`pgvector`** (HNSW index) | High | High | Keep semantic retrieval `< 20 ms` past `50,000+` catalog items. |
| **P2** | Expand beyond IT/CS & K-12, add Prometheus/Grafana & enrich Mina | Med | High | Multi-discipline curricula and live SLO dashboards. |

*Table 10.1. Prioritized P0 / P1 / P2 engineering roadmap ranked by impact vs effort.*

> **Key Takeaways — Chapter 10:**
> - All four P0 actions focus on **closing evidence gaps** rather than architectural rewrites: `#233` load re-test, `#319` live AI gate, `#160` red-team gates, and Alpha Testing.
> - P1/P2 investments target horizontal scaling (PgBouncer, `pgvector`, unified PostgreSQL) and faster PDF ingestion.

---

# References

[1] OWASP Foundation, *OWASP Application Security Verification Standard (ASVS) 4.0*, Authentication & Session Management. https://owasp.org/www-project-application-security-verification-standard/

[2] OWASP Foundation, *OWASP Top 10 for Large Language Model Applications* (LLM01, LLM02, LLM06). https://owasp.org/www-project-top-10-for-large-language-model-applications/

[3] A. Biryukov, D. Dinu, D. Khovratovich, and S. Josefsson, *Argon2 Memory-Hard Function for Password Hashing and Proof-of-Work Applications*, RFC 9106, IETF, 2021.

[4] S. Robertson and H. Zaragoza, *The Probabilistic Relevance Framework: BM25 and Beyond*, Foundations and Trends in Information Retrieval, vol. 3, no. 4, pp. 333–389, 2009.

[5] J. Ye, *Open Spaced Repetition — Free Spaced Repetition Scheduler (FSRS-6) & `fsrs` Python package v6.3.2*. https://github.com/open-spaced-repetition/py-fsrs

[6] W3C, *Web Content Accessibility Guidelines (WCAG) 2.1 / 2.2*, W3C Recommendation. https://www.w3.org/TR/WCAG22/

[7] R. Fielding, M. Nottingham, and J. Reschke, *HTTP Semantics (`ETag`, `If-None-Match`, `Retry-After`)*, RFC 9110, IETF, 2022.

[8] M. Koster, G. Illyes, H. Zeller, and L. Sassman, *Robots Exclusion Protocol*, RFC 9309, IETF, 2022.

[9] J. Carbonell and J. Goldstein, *The Use of MMR, Diversity-Based Reranking for Reordering Documents and Producing Summaries*, Proc. 21st Annual Int. ACM SIGIR Conf., pp. 335–336, 1998.

[10] OpenAlex & Research Organization Registry (ROR), *CC0 Scholarly Metadata & Institutional Identifiers*, consumed in `data/catalog/institutions.csv` (ADR 004).

[11] Official technical documentation for FastAPI, SQLAlchemy 2, Alembic, Pydantic, React 19, Vite 7, StyleX (`@stylexjs/stylex`), Astryx Design (`@astryxdesign/core`), `google-genai`, `pypdf`, `pytesseract`, Playwright, and `@axe-core/playwright` (exact versions pinned in `requirements.txt` and `ui/package.json`).

---

# Chapter 11. Appendices

## 11.1. Complete Summary of ADR 001 → ADR 004

Full texts live in `docs/adr/`:
- **ADR 001 (`001-database.md`, Accepted `2026-10-25`):** Dual-DB parity between SQLite (local/test, `PRAGMA foreign_keys=ON`) and PostgreSQL 16 (staging/prod), portable types, `db/schema.sql` + Alembic (`0001_initial`), `items.source_id NOT NULL`, append-only `reviews`.
- **ADR 002 (`002-hosting.md`, Accepted `2026-10-29`):** Low-cost staging on Vercel (SPA) + Render/Railway/Fly.io (Docker FastAPI non-root UID 1000) + Managed PostgreSQL 16; scoped `CORS_ORIGINS`; Render free-tier cold start (`30–50 s`) trade-off.
- **ADR 003 (`003-code-layout.md`, Accepted `2026-11-02`):** Unidirectional two-layer Python layout (`src/assistant/backend/` → `src/app/`); zero HTTP/ORM imports inside `src/app/`, enforced via AST scan (`tests/test_layers.py`).
- **ADR 004 (`004-verified-catalog.md`, Proposed `2026-11-05`, Option B `#315/#332`):** Verified catalog across 15 declared providers, ROR + OpenAlex CC0 authority tiers, metadata-only storage (no copyrighted full text/PII), `HEAD`-only exercise pointers (`#227`), 48h takedown SLA; §6 Option B dedicated `ai_formative` lane requiring `source_page` + `quote`. The outline-grounding extension (`#579`, `adr-004-outline-grounding-proposal.md`, `2026-12-21`) awaits formal team approval.

## 11.2. Complete OpenAPI 3.1.0 Endpoint Inventory (`docs/openapi.json`)

*(Table 11.1 is generated programmatically from `docs/openapi.json` — OpenAPI `3.1.0`, API `0.3.0`, **`117` paths / `139` unique operations / `17` tags**.)*

| OpenAPI Tag | Operations | Endpoints in Group |
| :--- | ---: | :--- |
| **AI companion** | `8` | `DELETE /api/v1/ai/messages`, `GET /api/v1/ai/companion/achievements`, `GET /api/v1/ai/companion/story`, `GET /api/v1/ai/messages`, `GET /api/v1/ai/status`, `POST /api/v1/ai/chat`, `POST /api/v1/ai/companion/story/choices`, `POST /api/v1/ai/companion/story/restart` |
| **Accounts** | `8` | `DELETE /api/v1/me`, `GET /api/v1/me/export`, `GET /api/v1/me`, `PATCH /api/v1/me`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `POST /api/v1/auth/register`, `POST /api/v1/me/confirm-adult` |
| **Admin** | `9` | `DELETE /api/v1/admin/catalog/exercise-pointers/{pointer_id}`, `GET /api/v1/admin/catalog/exercise-pointers`, `GET /api/v1/admin/catalog/health`, `GET /api/v1/admin/catalog/review-queue`, `GET /api/v1/admin/catalog/subject-review-queue`, `GET /api/v1/admin/costs`, `POST /api/v1/admin/catalog/exercise-pointers`, `POST /api/v1/admin/catalog/resources/{resource_id}:reject`, `POST /api/v1/admin/catalog/resources/{resource_id}:verify` |
| **Courses and sources** | `15` | `DELETE /api/v1/courses/{course_id}/prereqs/{parent_course_id}`, `DELETE /api/v1/courses/{course_id}/sources/{file_name}`, `DELETE /api/v1/courses/{course_id}`, `GET /api/v1/courses/{course_id}/concepts/{concept_id}/items`, `GET /api/v1/courses/{course_id}/insights`, `GET /api/v1/courses/{course_id}/prereqs`, `GET /api/v1/courses/{course_id}/sources`, `GET /api/v1/courses`, `PATCH /api/v1/courses/{course_id}`, `POST /api/v1/courses/{course_id}/concepts/{concept_id}/items:find`, `POST /api/v1/courses/{course_id}/concepts/{concept_id}/items:generate`, `POST /api/v1/courses/{course_id}/concepts:propose`, `POST /api/v1/courses/{course_id}/prereqs`, `POST /api/v1/courses/{course_id}/sources`, `POST /api/v1/courses` |
| **FSRS Spaced Repetition Reviews** | `2` | `GET /api/v1/reviews/due`, `POST /api/v1/reviews/{item_id}` |
| **Goals and tasks** | `10` | `DELETE /api/v1/goals/{goal_id}`, `DELETE /api/v1/tasks/{task_id}`, `GET /api/v1/goals/{goal_id}`, `GET /api/v1/goals`, `GET /api/v1/tasks/{task_id}`, `GET /api/v1/tasks`, `PATCH /api/v1/goals/{goal_id}`, `PATCH /api/v1/tasks/{task_id}`, `POST /api/v1/goals`, `POST /api/v1/tasks` |
| **Health** | `1` | `GET /api/v1/health` |
| **Jobs** | `1` | `GET /api/v1/jobs/{job_id}` |
| **Learning resources** | `3` | `GET /api/v1/roadmap-nodes/{node_id}/resources`, `POST /api/v1/resources/{resource_id}/feedback`, `POST /api/v1/roadmap-nodes/{node_id}/resources:search` |
| **Library** | `5` | `DELETE /api/v1/prepared-courses/{course_id}/enrollment`, `GET /api/v1/library`, `GET /api/v1/prepared-courses`, `POST /api/v1/library/{item_id}:open`, `PUT /api/v1/prepared-courses/{course_id}/enrollment` |
| **Node learning and graph** | `24` | `DELETE /api/v1/roadmaps/{roadmap_id}/graph/edges/{parent_id}/{child_id}`, `GET /api/v1/concepts/{node_id}/sources`, `GET /api/v1/me/library`, `GET /api/v1/roadmap-nodes/{node_id}/exercise-pointers`, `GET /api/v1/roadmap-nodes/{node_id}/exercises/attempts`, `GET /api/v1/roadmap-nodes/{node_id}/exercises:review`, `GET /api/v1/roadmap-nodes/{node_id}/exercises`, `GET /api/v1/roadmap-nodes/{node_id}/graph`, `GET /api/v1/roadmap-nodes/{node_id}/materials`, `GET /api/v1/roadmaps/{roadmap_id}/edges`, `GET /api/v1/roadmaps/{roadmap_id}/graph/layout`, `GET /api/v1/roadmaps/{roadmap_id}/graph`, `GET /api/v1/roadmaps/{roadmap_id}/sources:summary`, `PATCH /api/v1/concepts/{node_id}/library`, `POST /api/v1/roadmap-nodes/{node_id}/ask`, `POST /api/v1/roadmap-nodes/{node_id}/exercise-pointers/{pointer_id}/reviews`, `POST /api/v1/roadmap-nodes/{node_id}/exercises/{exercise_id}/attempts`, `POST /api/v1/roadmap-nodes/{node_id}/exercises/{exercise_id}/hints`, `POST /api/v1/roadmap-nodes/{node_id}/materials`, `POST /api/v1/roadmap-nodes/{node_id}/sources:feedback`, `POST /api/v1/roadmaps/{roadmap_id}/graph/edges`, `PUT /api/v1/roadmap-nodes/{node_id}/exercises/{exercise_id}/review`, `PUT /api/v1/roadmap-nodes/{node_id}/materials/{source_id}`, `PUT /api/v1/roadmaps/{roadmap_id}/graph/layout` |
| **Placement** | `5` | `POST /api/v1/onboarding/diagnostic/{diagnostic_id}:submit`, `POST /api/v1/onboarding/diagnostic:start`, `POST /api/v1/placements/{placement_id}/answers`, `POST /api/v1/roadmaps/{roadmap_id}/placement`, `PUT /api/v1/roadmap-nodes/{node_id}/known` |
| **Program Map** | `15` | `DELETE /api/v1/prepared-courses/{course_id}/enrollment`, `GET /api/v1/courses/{course_id}/workspace`, `GET /api/v1/library`, `GET /api/v1/prepared-courses`, `GET /api/v1/program-map`, `GET /api/v1/roadmap-nodes/{node_id}/assessment/attempts`, `GET /api/v1/roadmap-nodes/{node_id}/assessment`, `PATCH /api/v1/roadmap-nodes/{node_id}/progress`, `POST /api/v1/library/{item_id}:open`, `POST /api/v1/program-map/prereqs:propose`, `POST /api/v1/program-map:import`, `POST /api/v1/roadmap-nodes/{node_id}/assessment:submit`, `POST /api/v1/roadmap-nodes/{node_id}/open`, `POST /api/v1/roadmap-nodes/{node_id}/practice:generate`, `PUT /api/v1/prepared-courses/{course_id}/enrollment` |
| **Recommendations** | `3` | `GET /api/v1/roadmap-nodes/{node_id}/recommendations`, `GET /api/v1/roadmaps/{roadmap_id}/recommendations:summary`, `POST /api/v1/recommendations/{recommendation_id}/events` |
| **Reminders** | `2` | `GET /api/v1/notifications`, `POST /api/v1/notifications/{notification_id}/read` |
| **Schedule** | `16` | `DELETE /api/v1/busy-blocks/{block_id}`, `GET /api/v1/availability`, `GET /api/v1/busy-blocks`, `GET /api/v1/me/learning-preferences`, `GET /api/v1/me/weekly-reminder`, `GET /api/v1/notifications`, `GET /api/v1/reports/weekly`, `GET /api/v1/schedule`, `GET /api/v1/today`, `PATCH /api/v1/me/learning-preferences`, `POST /api/v1/busy-blocks`, `POST /api/v1/notifications/{notification_id}/read`, `POST /api/v1/schedule/plan`, `POST /api/v1/schedule/replan`, `POST /api/v1/schedule/{entry_id}/check-in`, `PUT /api/v1/availability` |
| **Syllabus and roadmap** | `19` | `GET /api/v1/courses/{course_id}/roadmap:proposals/{proposal_id}`, `GET /api/v1/courses/{course_id}/roadmaps`, `GET /api/v1/courses/{course_id}/syllabus`, `GET /api/v1/roadmaps/{roadmap_id}/syllabus-changes`, `GET /api/v1/roadmaps/{roadmap_id}`, `POST /api/v1/courses/{course_id}/roadmap:accept`, `POST /api/v1/courses/{course_id}/roadmap:generate`, `POST /api/v1/courses/{course_id}/roadmap:propose`, `POST /api/v1/courses/{course_id}/syllabus:parse`, `POST /api/v1/courses/{course_id}/syllabus`, `POST /api/v1/roadmaps/{roadmap_id}/custom-topics`, `POST /api/v1/roadmaps/{roadmap_id}/syllabus-changes:apply`, `POST /api/v1/roadmaps/{roadmap_id}/syllabus-changes:undo`, `POST /api/v1/roadmaps/{roadmap_id}:replan`, `POST /api/v1/roadmaps/{roadmap_id}:schedule`, `POST /api/v1/syllabus:draft/confirm`, `POST /api/v1/syllabus:draft`, `PUT /api/v1/courses/{course_id}/syllabus/{syllabus_id}`, `PUT /api/v1/courses/{course_id}/syllabus` |

*Table 11.1. Complete inventory of 17 OpenAPI tags (7 operations carry multiple tags, so row totals exceed the `139` unique operations across `117` paths).*

## 11.3. Source Files, Key Issues, Reproduction Commands & Screenshot Inventory

| Technical Area | Key Source Files / Reports | Representative Issues |
| :--- | :--- | :--- |
| **Architecture & CLI** | `AGENTS.md`, `dev.py`, `src/devcli/__main__.py`, `tests/test_layers.py`, `docs/contracts/pathly-v1.md` | `#12`, `#18`, `#48`, `#315`, `#525`, `#637` |
| **UI/UX & Frontend** | `ui/src/main.tsx`, `ui/src/night/`, `ui/src/components/{Mina,GraphCanvas,NodePanel}.tsx`, `ui/src/features/mina/`, `docs/notes/uiux/*.md` | `#53`, `#56`, `#57`, `#108–#110`, `#165`, `#230`, `#341`, `#342`, `#556`, `#613` |
| **Database & Caching** | `db/schema.sql`, `alembic/versions/0001..0054`, `db/postgres/roles.sql`, `src/assistant/backend/{database,cache,jobs,worker,maintenance,routes_graph}.py`, `tests/test_schema_sync.py` | `#93`, `#100`, `#115`, `#232`, `#233`, `#321`, `#323`, `#431`, `#433`, `#436`, `#488`, `#550`, `#553` |
| **AI Pipeline & Mina** | `src/app/{llm,ingest,syllabus,concepts,roadmap,catalog,retrieval,vetting,curator,formative,qa,planner,onboarding,companion}/`, `docs/notes/ai/*.md` | `#96`, `#99`, `#102`, `#226`, `#279`, `#319`, `#327–#334`, `#579`, `#588`, `#600`, `#632` |
| **Security & K-12** | `src/assistant/backend/{security,routes_auth,routes_admin,rate_limit,provider_quota}.py`, `src/app/vetting/{fetch,piracy,injection,policy,filters}.py`, `src/app/search/pii_filter.py`, `src/app/safety.py`, `tests/test_{k12_safety,safeguards,safe_fetch}.py` | `#160`, `#161`, `#164`, `#229`, `#289`, `#488`, `#550` |
| **Latency, QA & DevOps** | `scripts/load_test.py`, `docs/notes/qa/reports/{week-1..4,week-4-load-test}.md`, `docs/qa/reports/lecturer-review-2026-12-20/KET_QUA.md`, `deploy/{docker-compose.prod.yml,Caddyfile,backup.sh}`, `.github/workflows/{ci,pages,release}.yml` | `#168`, `#210–#217`, `#232`, `#233`, `#317`, `#318`, `#319`, `#578–#584` |

*Table 11.2. Traceability matrix mapping report domains to key source files and GitHub issues.*

**Standardized Reproduction Commands:**
```powershell
# Backend verification (lint + tests + secret scan + benchmark validation)
.\.venv\Scripts\python.exe dev.py qa lint
.\.venv\Scripts\python.exe dev.py qa test
.\.venv\Scripts\python.exe dev.py db scan-secrets
.\.venv\Scripts\python.exe dev.py ai benchmark validate

# Frontend unit tests, build & Playwright E2E
cd ui; pnpm test; pnpm run build
.\.venv\Scripts\python.exe dev.py ui e2e

# PostgreSQL load test reproduction (with prod Compose stack running)
python scripts/load_test.py --users 1000 --concurrency 50 --insecure --accounts accounts.json

# AI pipeline audit (set LLM_PROVIDER=gemini and LLM_API_KEY for live metered run)
.\.venv\Scripts\python.exe eval/run_llm_audit.py
```

**Verified Repository PNG Assets (`133` total):** `docs/screenshots/` (`48` PNGs), `docs/wireframes/img/` (`50` PNGs), `docs/notes/uiux/` (`21` PNGs), and `docs/qa/reports/lecturer-review-2026-12-20/anh/` (`14` PNGs: `10` before + `4` after). Selected images are composed directly into Figures 3.1–3.5 and Figure 8.3.

## 11.4. Glossary

- **Cite-or-Refuse:** Policy requiring every AI-assisted answer or formative item to cite verbatim text from a retrieved source page; otherwise the system refuses instead of guessing.
- **Curate-or-Abstain:** Curator rule returning only resources meeting the quality gate (`≥ 0.65`) and minimum count (`≥ 2`), otherwise surfacing `insufficient`.
- **Fail-Closed:** Safety posture that denies access or restricts output by default whenever data is missing or an upstream check fails (e.g., K-12 age-gate, Tier-2 formative verifier, `robots.txt` on `5xx`).
- **Idempotency:** Property ensuring retried requests carrying the same `idempotency_key` never duplicate rows or corrupt state.
- **Opaque Session Token:** Random unencoded bearer token whose SHA-256 digest is stored server-side for instant revocation (contrasted with self-contained JWTs).
- **Pinned IP Fetch:** HTTP fetch strategy connecting directly to a pre-validated public IP while transmitting the original `Host`/SNI header to defeat DNS rebinding.
- **Resolved Week:** Computed week index for midterm/final assessments derived from explicit `due_week`, elapsed weeks since `term_start`, or the week following the last topic.
- **Stage Gating:** Sequential progression control over Knowledge Graph nodes (`strict` requires ancestor `verified_passed`; `soft` also accepts `self_marked`).
- **Transitive Reduction:** DAG pruning removing redundant implied edges (e.g., dropping `A → C` when `A → B → C` exists) for visual clarity.
