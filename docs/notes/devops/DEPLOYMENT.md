# Deployment Runbook & Operating Guide

This runbook establishes standard operating procedures for the CS252 Group 04 project team and evaluators: from spinning up local development via Docker Compose to staging deployments on the cloud.

---

## 1. Service & Port Matrix

### Local Environment

| Service | Technology | Host Port | Verification Endpoint (Health check / URL) | Notes |
| --- | --- | --- | --- | --- |
| **API Backend** | FastAPI (Python 3.11) | `8000` | `http://127.0.0.1:8000/api/v1/health` | OpenAPI docs available at `/docs` |
| **Database** | PostgreSQL 17 | `5432` | `docker compose ps` (`healthy`) | Persistent volume `pgdata` |
| **Worker** | Python (same image as the API) | — | `docker compose logs worker` (`worker started`) | Runs background jobs; starts after the API is healthy (migrations applied) |
| **UI Frontend** | Vite + React + TS | `5173` | `http://127.0.0.1:5173` | Node.js dev server |

---

## 2. Local Runbook (Docker Compose)

### Prerequisites

- **Docker Desktop** installed and running.
- **Git** installed.

> **Upgrading from PostgreSQL 16 (before 2026-12-23):** version 17 cannot read the old `pgdata` volume, so `db` stops with `database files are incompatible with server`. If your local data is disposable, `docker compose down -v` deletes it and the next start creates an empty database. To keep it, run `docker compose exec -T db pg_dump -U study_user -Fc study > study.dump` **before** pulling, then `down -v`, start `db`, and load it with `docker compose exec -T db pg_restore -U study_user -d study < study.dump`.

### A. Starting Services (Daily Workflow)

#### 🖥️ For PowerShell (Windows)

```powershell
# 1. Build images and start containers in detached mode
docker compose up --build -d

# 2. Check container status
docker compose ps

# 3. Verify backend health
Invoke-RestMethod -Uri http://127.0.0.1:8000/api/v1/health
```

#### 🐧 For Git Bash / macOS / Linux

```bash
# 1. Build images and start containers in detached mode
docker compose up --build -d

# 2. Check container status
docker compose ps

# 3. Verify backend health
curl -s http://127.0.0.1:8000/api/v1/health
```

*Expected Output:* Status `200 OK` with JSON payload:

```json
{"status": "ok", "ai_provider": "offline"}
```

---

### B. Troubleshooting & Logs

- **Inspect Backend API logs in real-time**:
  - PowerShell / Bash: `docker logs -f study_api`
- **Inspect background worker logs** (jobs, daily link check):
  - PowerShell / Bash: `docker compose logs -f worker`
- **Inspect queued and failed jobs**:
  - PowerShell / Bash: `docker compose exec db psql -U study_user -d study -c "select kind, status, attempts, error from jobs order by created_at desc limit 20;"`
- **Inspect PostgreSQL Database logs**:
  - PowerShell / Bash: `docker logs -f study_db`
- **Run Alembic migrations manually (if needed)**:
  - PowerShell / Bash: `docker compose exec api alembic upgrade head`

---

### C. Stopping Services

- Stop containers while **preserving database data**:

  ```bash
  docker compose down
  ```

- Stop containers and **wipe database clean** (reset volume):

  ```bash
  docker compose down -v
  ```

---

## 3. Staging Deployment Guide (Cloud)

In accordance with **ADR 002**, the staging infrastructure decouples frontend hosting on **Vercel** and backend services on **Render** (or Railway).

```text
          [ GitHub Repo: Rokieroo/Group04-CS252-VirtualAssistant ]
                                     │
                 ┌───────────────────┴───────────────────┐
                 ▼                                       ▼
        [ Vercel (Frontend) ]                   [ Render (Backend API) ]
        - Root: `ui`                            - Docker Environment
        - Env: VITE_BACKEND_MODE, VITE_API_URL  - Env: DATABASE_URL, JWT_SECRET
```

### Step 1: Deploy PostgreSQL Managed Database

1. Navigate to the [Render Dashboard](https://dashboard.render.com).
2. Create: **New +** -> **PostgreSQL**.
3. Configuration:
   - **Name**: `study-companion-db`
   - **Database**: `study`
   - **User**: `study_user`
   - **Plan**: `Free`
4. Once provisioned, copy the **Internal Database URL** (or External URL if connecting remotely).

---

### Step 2: Deploy Backend API on Render

1. On Render Dashboard: **New +** -> **Web Service**.
2. Connect repository: `Rokieroo/Group04-CS252-VirtualAssistant`.
3. Configuration:
   - **Name**: `study-companion-api`
   - **Runtime**: **Docker** (Render automatically picks up the root `Dockerfile`).
   - **Branch**: `main`
   - **Instance Type**: `Free`
4. Configure **Environment Variables** (Secret - never commit to Git):
   - `DATABASE_URL`: Connection string from Step 1 (must use `postgresql+psycopg://...`).
   - `CORS_ORIGINS`: `https://<your-vercel-app>.vercel.app,http://localhost:5173`
   - `JWT_SECRET`: Random 32+ character secure secret string.
   - `LLM_PROVIDER`: `gemini` (or `fake` for mock responses).
   - `LLM_API_KEY`: Google Gemini API Key.
   - `YOUTUBE_API_KEY`: YouTube Data API v3 key for live video search and the `youtube_university` catalog connector (optional; empty disables them; `GOOGLE_API_KEY` is ignored so Gemini keys cannot misfire).
   - `WEB_SEARCH_API_KEY`: Serper API key for Google web search (optional; empty disables web search; legacy `SEARCH_API_KEY` is still accepted at lowest priority).
   - `WEB_SEARCH_API_URL`: optional Serper-compatible endpoint (empty defaults to `https://google.serper.dev/search`).
   - `PROVIDER_DAILY_QUOTA` / `PROVIDER_LEARNER_DAILY_QUOTA`: daily calls per provider across all learners / per learner, e.g. `youtube=80,web=2000` (optional; unset is unlimited). Past a quota the worker answers from the catalog only; the admin cost dashboard shows each provider's calls, error rate and p95 latency, and warns when one fails more than 20% of its calls in an hour.
   - `COMPANION_LLM_BASE_URL`, `COMPANION_LLM_API_KEY`, `COMPANION_LLM_MODEL`: Mina's chat model, any OpenAI-compatible service. Separate from `LLM_*`.
   - `COMPANION_LLM_BACKUP_BASE_URL`, `COMPANION_LLM_BACKUP_API_KEY`, `COMPANION_LLM_BACKUP_MODEL`: optional backup chat model, asked only when the main one fails (timeout, 429, 5xx, empty reply). `COMPANION_LLM_BACKUP2_*` is a second one, asked when both fail. Set all three of a group or none: the API does not start with only some of them. `COMPANION_LLM_TIMEOUT_SECONDS` applies to each model, so a turn that needs all three can wait three times as long. A backup receives the same data as the main model (name, progress, recent chat), K-12 learners included, so check its privacy terms first.
5. Set **Health Check Path**: `/api/v1/health`.
6. Click **Create Web Service**. Render builds the image, executes database migrations, and exposes an endpoint such as `https://study-companion-api.onrender.com`.

### Step 2b: Deploy the Background Worker on Render

Slow work (syllabus parsing, resource search) and the daily link check run in the worker, never inside an HTTP request. The queue is the `jobs` table in the same database, so there is no broker to provision.

1. On Render Dashboard: **New +** -> **Background Worker**, same repository and branch, **Runtime: Docker**.
2. **Docker Command**: `python -m assistant.backend.worker`.
3. **Environment Variables**: the same values as the API (at least `DATABASE_URL`, plus `LLM_*`, `YOUTUBE_API_KEY`, `WEB_SEARCH_API_KEY`, `WEB_SEARCH_API_URL`, `PROVIDER_*_QUOTA`). An Environment Group shared by both services keeps them in one place.
4. Deploy the API first: it applies migrations, the worker does not.
5. Scale by adding instances; workers claim jobs atomically, and the daily link check is enqueued once per day however many run.

### Step 2c: Run the Background Worker on Vercel (alternative to 2b)

When the API runs on Vercel, `vercel.json` runs the same worker as a [Vercel Daemon](https://vercel.com/docs/daemons) (public beta) built from the root `Dockerfile`, in `iad1` next to the API and the database. It starts with each production deployment, never with a preview, and gets the production environment variables. On a redeploy or stop it has 10 minutes (the job lease) to finish its current job. This is a bridge for tests and demos on the free plan, not an always-on setup.

- **Free (Hobby) quota**: 420 GB-hours a month, counted while idle too. One 1 GiB instance uses it up in about 17 days; Vercel then stops the worker until the 1st of the next month (UTC), and queued searches and material matching wait with no warning in the app. Keep it at `0` outside test windows. The worker also polls the database every 2 seconds, which can keep a Neon database from suspending.
- **Search keys**: without `YOUTUBE_API_KEY` and `WEB_SEARCH_API_KEY` only YouTube and Google web search stay off; the catalog, Wikipedia, Wikibooks, OpenStax, OpenAlex and AI-suggested pages still run.
- **LLM quota**: while it runs, the upkeep (nightly search refresh, catalog rematching) can spend the `LLM_API_KEY` quota even when no learner is active.
- **After merging a migration**: the API migrates on its first request, not at deploy, and the worker never migrates. Open `/api/v1/health` once after the deployment, or worker jobs can fail until someone uses the API.
- **Stop it between tests, start it again, check it** (an override stays in force across deployments until `--reset`):

  ```bash
  vercel daemons scale worker iad1=0
  vercel daemons scale worker --reset
  vercel daemons ls
  ```

---

### Uploads on Vercel

When the API itself runs on Vercel (`index.py`), two things differ from the Docker image (#634):

- **No OCR.** The Python runtime installs `requirements.txt` only: `pytesseract` is there, the `tesseract` program and its Vietnamese data are not. They are in the root `Dockerfile`, but on Vercel that image runs only the background worker, and pictures are read during the upload request. Photos, scans and slides or Word pages made of pictures are stored without text. The upload answers `warning: "scanned_pdf"` or `"unreadable_pages"` with the page numbers, and the app names those pages.
- **4.5 MB per upload, not 20 MB.** Vercel refuses a larger request body (`413 FUNCTION_PAYLOAD_TOO_LARGE`) before it reaches our code, so no backend change can answer it. That reply has no CORS headers, so from a UI on another origin the browser reports a lost connection. `postSource` (`ui/src/api/uploads.ts`) then asks `/health`: if Pathly answers, the learner is told that the file is too large for the server.

Docker hosts (Render, Railway, Compose) have neither limit.

### Step 3: Deploy Frontend on Vercel

1. Navigate to the [Vercel Dashboard](https://vercel.com).
2. Click **Add New...** -> **Project** -> Select `Rokieroo/Group04-CS252-VirtualAssistant`.
3. Project Configuration:
   - **Framework Preset**: `Vite`
   - **Root Directory**: Click `Edit` and select **`ui`**
   - **Build Command**: `npm run build`
   - **Output Directory**: `dist`
4. Environment Variables:
   - `VITE_BACKEND_MODE`: `api`.
   - `VITE_API_URL`: The backend URL created in Step 2 (e.g., `https://study-companion-api.onrender.com`).
   - Set both for **Production and Preview**. A preview built without them is the offline demo: sign-in is skipped and Mina only gives sample answers. With them, a PR preview uses the same API and the same learner data as production.
   - Every preview has its own address, so also set `CORS_ORIGIN_REGEX` on the backend to match them all, e.g. `https://<project>-[a-z0-9-]+-<team>\.vercel\.app`.
5. Click **Deploy**. Vercel provisions a production domain: `https://<project-name>.vercel.app`.

---

### Step 4: Verification & Smoke Testing

1. Test API health: `curl https://<api-service>.onrender.com/api/v1/health` should return `200 OK`.
2. Access the frontend URL on browser: Verify registration, login flow, and course creation.
3. Validate Continuous Deployment: Merging a PR into `main` automatically updates both frontend and backend within 10 minutes.

### Step 5: Cost & Quota Dashboard (admins)

Every resource search the worker runs (job `search_resources`) is logged: one `resource_searches` row per node search (queries, candidates, kept sources, LLM and search cost, duration) and one `search_runs` row per provider call (latency, cost). Admins read it at `GET /api/v1/admin/costs?days=7`, or in the app at `https://<frontend>/#costs`.

1. Promote an operator once (SQL console of the staging database):

   ```sql
   UPDATE users SET role = 'admin' WHERE email = '<operator email>';
   ```

2. Sign in as that user and open `#costs`. Other users get `403 admin_only`.
3. Watch `LLM calls today` against the Gemini free tier (about 20 requests per model per day) and each provider's `Today` column against its quota.

### Step 6: Catalog Jobs and Snapshots (#105)

The worker grows the shared catalog where roadmaps lack sources; nothing runs inside an API request.

| Job | When | What it does |
| --- | --- | --- |
| `fill_gaps` | nightly, 19:00 UTC (02:00 in Vietnam) | Re-matches `insufficient` nodes, then queues `ingest_catalog` per connector and subject they still lack (dedupe: connector + subject + day) |
| `ingest_catalog` | from `fill_gaps`; monthly for every connector and subject | Reads one connector for one subject, at most ~8 minutes; a failing connector only fails its own jobs; queues `verify_catalog` for new sources |
| `verify_catalog` | daily and after an ingest | Marks verified sources older than 30 days `stale` and re-checks them; its last batch queues `rematch_sources` |
| `rematch_sources` | after verification | Selects sources again for `insufficient` nodes and records the gap count before and after |

Requests are spaced per domain at `rate_limit_per_sec` and capped at 1,200 per domain per hour for each worker; a job that hits the cap stops and the rest waits for the next run.

- **Health**: `GET /api/v1/admin/catalog/health?days=7` (also under `#costs`): insufficient nodes per subject, sources per status, connector failures, dead links and each gap run's before/after count.
- **Copy the catalog to staging**: `python dev.py db snapshot-catalog --out catalog.json` on a machine with a verified catalog, then `python -m devcli db seed-catalog --file catalog.json` on staging (`docker compose exec api ...` locally). Only shared rows travel; a load merges by natural key and is safe to repeat. Sources whose checks are older than 30 days arrive as they are and the worker re-verifies them.
- **Dev and CI**: `python dev.py db seed-catalog --sample` (Compose service `catalog-seed` runs it) loads `data/catalog/snapshots/csc10014-sample.json`, re-stamped as freshly checked by `seed:sample`. Never use `--sample` on staging.

### Step 7: Enabling YouTube & Google Web Search (`YOUTUBE_API_KEY`, `WEB_SEARCH_API_KEY`)

Out of the box, Pathly runs offline-safe with its internal catalog plus keyless open APIs (MIT OCW, OpenStax, Wikipedia, Wikibooks, OpenAlex). Set two optional keys to activate live Google web search, live YouTube search, and the `youtube_university` verified catalog connector:

1. **YouTube Data API v3 (`YOUTUBE_API_KEY`)**
   - In Google Cloud Console, enable **YouTube Data API v3** on a project and create an API key restricted to that API.
   - Set `YOUTUBE_API_KEY` in `.env` (local Docker), `deploy/.env` (production Compose), or the shared Render Environment Group so **both** `api` and `worker` receive it.
   - `GOOGLE_API_KEY` is intentionally **not** read by YouTube providers so a Gemini / `google-genai` key cannot misfire as a configured YouTube key.
2. **Google Web Search via Serper (`WEB_SEARCH_API_KEY`)**
   - **Why Serper (not Google Custom Search JSON API):** Google's Custom Search JSON API accepts no new customers and shuts down on **2027-01-01**. Pathly uses [Serper](https://serper.dev) (`https://google.serper.dev/search`) as its Google search provider.
   - Create an API key at Serper and set `WEB_SEARCH_API_KEY` (optionally override the endpoint with `WEB_SEARCH_API_URL`). The legacy `SEARCH_API_KEY` name is still accepted at lowest priority, but prefer `WEB_SEARCH_API_KEY`.
3. **Quotas**
   - **YouTube Data API v3:** default free quota is **10,000 units/day**. Live `search.list` costs **100 units/call** (~100 calls/day max), whereas the `youtube_university` catalog connector uses `channels.list` + `playlists.list` + `playlistItems.list` + `videos.list` (**1 unit/call**, ~3 units per 50 videos). Set e.g. `PROVIDER_DAILY_QUOTA=youtube=80,web=2000` to keep daily headroom for catalog ingest.
   - **Serper:** metered per query (~$0.001/query at list price after starter credits); bound spend with `PROVIDER_DAILY_QUOTA` and `PROVIDER_LEARNER_DAILY_QUOTA`.
4. **Ingesting official university YouTube channels into the verified catalog**
   - First review `data/catalog/youtube_channels.yaml` (confirm each `@handle` resolves to the official university channel, pin its `channel_id`, and set `verified: true`).
   - Run the ingest command (locally or via `docker compose exec api ...`):

     ```bash
     python dev.py ai catalog-ingest --benchmark --connector youtube_university
     ```

     (Replace `--benchmark` with `--syllabus <syllabus_id_or_gold.json>` for one syllabus, or omit `--connector` to run all connectors. Without `YOUTUBE_API_KEY`, `youtube_university` is skipped cleanly with `missing_api_key`.)
   - Once `YOUTUBE_API_KEY` is set, the worker's nightly `fill_gaps` and monthly refresh jobs also schedule `youtube_university` automatically and re-verify within 30 days (per YouTube Developer Policies III.E.4).
   - Check which providers are active in worker/health logs (`catalog_providers ... web=yes/no youtube=yes/no youtube_university=yes/no`); keys are never printed.

## 4. Releases (#69)

Every release is an annotated tag `vX.Y` (or `vX.Y.Z`) with a GitHub Release. To cut one:

1. Write the notes in `docs/releases/vX.Y.md` (highlights, numbers at the tag, upgrade notes, demo script).
2. Set `version` in `ui/package.json` to `X.Y.0`, and merge both to `main`.
3. Tag the merge commit and push the tag: `git tag -a vX.Y -m "Pathly vX.Y" && git push origin vX.Y`.

`.github/workflows/release.yml` then runs the full CI, checks that the tag matches `ui/package.json` (and, unless it is a pre-release, that it sits on `main`), builds the UI and publishes the Release with those notes and `pathly-ui-vX.Y.zip` (the built `ui/dist`) attached. A tag with a suffix such as `v0.5.0-rc.1` becomes a pre-release; a tag without a notes file gets GitHub's generated notes. `v0.1`–`v0.4` were tagged after the fact, at the commits named in their notes.
