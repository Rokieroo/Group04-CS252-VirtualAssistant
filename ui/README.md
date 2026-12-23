# Pathly interactive UI

React + TypeScript frontend for the CS252 study assistant. There is one UI, the Night UI in `src/night/`; the older Classic UI and its offline demo were removed in #636.

## Platform

Pathly is a responsive browser application built with React, TypeScript, and Vite. Development is supported on Windows, macOS, and Linux. The finished static build runs in current versions of Chrome, Edge, Firefox, and Safari, including mobile browsers. It is not currently a native Windows, Android, or iOS application.

`VITE_BACKEND_MODE` picks where the data comes from:

- **Unset (preview):** no server. Screens run on sample data recorded in `src/demo-data/`, and changes last for the browser session. Add `?fresh=1` to start with no courses.
- **`api`:** the real FastAPI backend at `VITE_API_URL` (default `http://127.0.0.1:8000`).

## Requirements

- Node.js 24.22.1 LTS or a newer Node 24 LTS security patch
- npm, which is included with the standard Node.js installer
- A modern web browser
- Internet access for the initial download and dependency installation
- Git only when cloning; it is not required when using a ZIP download

Python, Docker, API keys, and a database are not required for the UI.

## Download

### Option 1: Git

```bash
git clone https://github.com/MorganConsort/Group04-CS252-VirtualAssistant.git
cd Group04-CS252-VirtualAssistant/ui
```

### Option 2: ZIP

Open the GitHub repository, choose **Code → Download ZIP**, extract it, and open a terminal in the extracted `ui` folder.

## Install and run

From the repo root, use the project CLI:

```bash
python dev.py ui install
python dev.py ui dev
```

Open `http://127.0.0.1:5173`. The preview opens directly on sample data; in API mode, sign in first. To run the project's checks, use `python dev.py ui test` and `python dev.py ui build` from the repo root.

From the `ui` folder:

```bash
npm install
npm run dev
```

Open the URL printed by Vite, normally `http://127.0.0.1:5173`.

Windows users who already installed the dependencies can alternatively run the Command Prompt launcher. It also works when PowerShell script execution is disabled:

```bat
start.cmd
```

The repository also includes `start.ps1`, but Windows may block unsigned PowerShell scripts depending on the computer's execution policy. The `.cmd` launcher avoids requiring an execution-policy change. macOS and Linux users should use `npm run dev`.

## Build for deployment

```bash
npm run build
npm run preview
```

`npm run build` type-checks the project and writes deployable static files to `dist/`. The `dist/` folder can be served by a static web host. Run `npm test` for the unit tests. Maintainers can use pnpm 11.25.0 with the included lockfile instead of npm.

### Hosted demo (GitHub Pages)

Every push to `main` that touches `ui/` runs `.github/workflows/pages.yml`, which publishes the offline demo (no backend, no AI calls) to `https://<owner>.github.io/<repo>/`. `npm run build:pages` builds the same thing with relative asset paths, so `dist/` works from any sub-folder of any static host; the app's `#hash` routes need no server rewrites. Build it without `VITE_BACKEND_MODE=api` (remove it from `.env.local`, or run `VITE_BACKEND_MODE=demo npm run build:pages`) so the page never calls a server.

### Run against the real backend

Run two terminals from the repository root. Install the backend dependencies first, using your project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn assistant.backend.main:app --app-dir src --port 8000
```

In the second terminal:

```powershell
$env:VITE_BACKEND_MODE="api"
.\.venv\Scripts\python.exe dev.py ui dev
```

Open the URL Vite prints and register or sign in. Restart Vite after changing the mode. The settings can also go in `.env.local`; copy `check-config.example` to start.

To parse syllabi with Gemini, set `LLM_PROVIDER=gemini` and `LLM_API_KEY` in the backend environment and `VITE_SYLLABUS_USE_LLM=true` in the frontend environment, then restart both.

## Troubleshooting

- `node` or `npm` is not recognized: install Node.js 24 LTS, close the terminal, and open a new one.
- PowerShell reports that scripts are disabled: run `.\start.cmd` instead of `.\start.ps1`.
- PowerShell blocks `npm.ps1`: use `npm.cmd` or `npx.cmd` in place of `npm` or `npx`.
- `pnpm.cmd` is not recognized: use `npx.cmd --yes pnpm@11.25.0` in its place, from the `ui` folder. This runs the project's pinned pnpm version without a global installation; the first run needs internet access.
- Dependencies are missing: run `npm install` again in the `ui` folder.
- Port 5173 is busy: run `npm run dev -- --port 5174` and open the printed URL.
- To reset the preview: clear the site's session storage, or open it in a new tab.

## Code map

- `src/night/main.tsx`: the entry point. `NightApp.tsx` signs in and draws the shell; `router.ts` holds the `#hash` routes. Older hashes such as `#workspace` still open the matching screen.
- `src/night/screens/`: one folder per area. `entry` (sign-in, goals, uploads), `program` (Program Map), `roadmap` (weekly path, syllabus review), `stage` (sources, practice, reviews), `graph`, `plan` (Schedule, Library, recap), `insights` and `account` (settings, Mina, admin).
- `src/night/ui/`, `src/night/theme/`, `src/night/shell/`: shared controls, design tokens and navigation.
- `src/night/data/preview.ts`: answers requests when there is no backend, first from each screen's own `preview.ts`, then from the recorded course (`src/demo/sampleRequest.ts`). `src/boundary.test.ts` fails if the recorded course starts loading up front. Re-record it from the repo root with `python scripts/export_demo_course.py`.
- `src/api/`: backend calls and types. `contract.test.ts` checks them against `docs/openapi.json`.
- `src/components/`, `src/features/mina/`: Mina, the logo, and the date and link controls.

## Tests

- `src/**/*.test.*`: unit and component tests (`pnpm test`).
- `e2e/`: browser tests (`pnpm run test:e2e`), in three Playwright projects:
  - `night`: preview mode on a desktop.
  - `night-api` (`*.api.spec.ts`): the real FastAPI backend with a fake LLM, on a desktop.
  - `night-api-mobile`: the syllabus, graph, courses and study-tab flows again on a phone.
- `e2e/pages-built.spec.ts`: the built GitHub Pages site (`playwright.pages.config.ts`).

The browser tests start their own servers on ports 5181, 5182 and 8012, so leave those free. They need Python with the backend requirements: the repo's `.venv` is used, or set `PYTHON`. Set `PLAYWRIGHT_CHANNEL=chrome` to use an installed Chrome.

```powershell
npx.cmd --yes pnpm@11.25.0 install --frozen-lockfile
npx.cmd --yes pnpm@11.25.0 exec playwright install chromium
npx.cmd --yes pnpm@11.25.0 check
```

`pnpm check` runs the unit tests, the production build and the browser tests. The Python `devops ci` command also runs `ui test` and `ui build` when `ui/node_modules` is present, but not the browser tests.

## Design source

https://www.figma.com/design/VG4biz9VR4o9dDg24Gl0BI
