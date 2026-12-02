import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  testMatch: "pages-built.spec.ts",
  workers: 2,
  use: {
    baseURL: "http://127.0.0.1:5184/course-demo/",
    channel: process.env.PLAYWRIGHT_CHANNEL,
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    {
      name: "mobile",
      use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } },
    },
  ],
  webServer: {
    command:
      "npx --no-install vite preview --base /course-demo/ --host 127.0.0.1 --port 5184 --strictPort",
    url: "http://127.0.0.1:5184/course-demo/",
  },
});
