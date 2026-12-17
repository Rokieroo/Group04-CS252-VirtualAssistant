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
      name: "desktop-demo",
      testMatch: /(?:^|[\\/])demo\.spec\.ts$/,
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        baseURL: "http://127.0.0.1:5178",
      },
    },
    {
      name: "mobile-demo",
      testMatch: /(?:^|[\\/])demo\.spec\.ts$/,
      use: {
        ...devices["Pixel 7"],
        viewport: { width: 390, height: 844 },
        baseURL: "http://127.0.0.1:5178",
      },
    },
    {
      name: "api-contract",
      testMatch: /(?:^|[\\/])api\.spec\.ts$/,
      use: { ...devices["Desktop Chrome"], baseURL: "http://127.0.0.1:5179" },
    },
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
      name: "night-api",
      testMatch: /(?:^|[\\/])night\.api\.spec\.ts$/,
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        baseURL: "http://127.0.0.1:5182",
      },
    },
    {
      name: "backend-ui",
      testMatch: /(?:^|[\\/])(concepts|syllabus|graph|courses|root|mina\.courses|study-tabs\.courses)\.spec\.ts$/,
      use: { ...devices["Desktop Chrome"], baseURL: "http://127.0.0.1:5180" },
    },
    {
      name: "backend-ui-mobile",
      testMatch: /(?:^|[\\/])(syllabus|graph|courses|root|study-tabs\.courses)\.spec\.ts$/,
      use: {
        ...devices["Pixel 7"],
        viewport: { width: 390, height: 844 },
        baseURL: "http://127.0.0.1:5180",
      },
    },
  ],
  webServer: [
    {
      command:
        "npx --no-install vite --host 127.0.0.1 --port 5178 --strictPort",
      url: "http://127.0.0.1:5178",
      reuseExistingServer: false,
      // Explicit modes: a developer's ui/.env.local must not switch the suites.
      env: {
        VITE_CHECK_MODE: "demo",
        VITE_BACKEND_MODE: "legacy-demo",
        VITE_CACHE_DIR: "node_modules/.vite-e2e-demo",
      },
    },
    {
      command:
        "npx --no-install vite --host 127.0.0.1 --port 5179 --strictPort",
      url: "http://127.0.0.1:5179",
      reuseExistingServer: false,
      env: {
        VITE_CHECK_MODE: "api",
        VITE_API_BASE_URL: "http://127.0.0.1:5179/api/v1",
        VITE_BACKEND_MODE: "legacy-demo",
        VITE_CACHE_DIR: "node_modules/.vite-e2e-api",
      },
    },
    {
      command:
        "npx --no-install vite --host 127.0.0.1 --port 5180 --strictPort",
      url: "http://127.0.0.1:5180",
      reuseExistingServer: false,
      env: {
        VITE_BACKEND_MODE: "api",
        VITE_API_URL: "http://127.0.0.1:5180",
        VITE_CACHE_DIR: "node_modules/.vite-e2e-backend",
        // These suites cover the previous UI; the Night UI has its own spec.
        VITE_UI: "classic",
      },
    },
    {
      // The Night UI in preview mode: no backend, recorded sample data.
      command:
        "npx --no-install vite --host 127.0.0.1 --port 5181 --strictPort",
      url: "http://127.0.0.1:5181",
      reuseExistingServer: false,
      env: {
        VITE_BACKEND_MODE: "",
        VITE_UI: "night",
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
        VITE_UI: "night",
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
        DATABASE_URL: nightApiDbUrl,
        CORS_ORIGINS: "http://127.0.0.1:5182,http://localhost:5182",
        PYTHONPATH: resolve(repoRoot, "src"),
      },
    },
  ],
});
