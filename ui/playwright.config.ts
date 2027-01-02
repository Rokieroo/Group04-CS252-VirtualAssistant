import { existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, devices } from "@playwright/test";

const uiDir = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(uiDir, "..");
const venvPython = [
  resolve(repoRoot, ".venv", "Scripts", "python.exe"),
  resolve(repoRoot, ".venv", "bin", "python"),
].find((p) => existsSync(p));
const pythonBin = process.env.PYTHON || venvPython || "python";
const nightApiDbUrl = `sqlite:///${resolve(tmpdir(), "pathly-night-api-e2e.db").replace(/\\/g, "/")}`;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: 2,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    channel: process.env.PLAYWRIGHT_CHANNEL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "night",
      testMatch: /(?:^|[\\/])(night|gate1|gate2|gating|custom-topic|schedule|companion)\.spec\.ts$/,
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        baseURL: "http://127.0.0.1:5181",
      },
    },
    {
      // The real FastAPI backend with a fake LLM, on a desktop and (below) a phone.
      name: "night-api",
      testMatch: /\.api\.spec\.ts$/,
      timeout: 60_000,
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        baseURL: "http://127.0.0.1:5182",
      },
    },
    {
      name: "night-api-mobile",
      testMatch: /(?:^|[\\/])(syllabus|graph|courses|study-tabs)\.api\.spec\.ts$/,
      timeout: 60_000,
      use: {
        ...devices["Pixel 7"],
        viewport: { width: 390, height: 844 },
        baseURL: "http://127.0.0.1:5182",
      },
    },
  ],
  webServer: [
    {
      // Preview mode: no backend, recorded sample data. Explicit, so a developer's
      // ui/.env.local cannot switch the suite.
      command:
        "npx --no-install vite --host 127.0.0.1 --port 5181 --strictPort",
      url: "http://127.0.0.1:5181",
      reuseExistingServer: false,
      env: {
        VITE_BACKEND_MODE: "",
        VITE_CACHE_DIR: "node_modules/.vite-e2e-night",
      },
    },
    {
      // Night UI in API mode against the real FastAPI backend.
      command:
        "npx --no-install vite --host 127.0.0.1 --port 5182 --strictPort",
      url: "http://127.0.0.1:5182",
      reuseExistingServer: false,
      env: {
        VITE_BACKEND_MODE: "api",
        VITE_API_URL: "http://127.0.0.1:8012",
        VITE_CACHE_DIR: "node_modules/.vite-e2e-night-api",
      },
    },
    {
      command: `"${pythonBin}" -m uvicorn assistant.backend.main:app --app-dir src --host 127.0.0.1 --port 8012`,
      cwd: repoRoot,
      url: "http://127.0.0.1:8012/api/v1/health",
      reuseExistingServer: false,
      env: {
        LLM_PROVIDER: "fake",
        COMPANION_LLM_API_KEY: "",
        COMPANION_LLM_MODEL: "",
        APP_ENV: "e2e",
        AUTH_REGISTER_IP_PER_MINUTE: "0",
        AUTH_LOGIN_IP_PER_MINUTE: "0",
        DATABASE_URL: nightApiDbUrl,
        CORS_ORIGINS: "http://127.0.0.1:5182,http://localhost:5182",
        PYTHONPATH: resolve(repoRoot, "src"),
      },
    },
  ],
});
