import { defineConfig } from "vitest/config";
export default defineConfig({
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    // Other CSS is stubbed; the night tokens are read raw by the contrast test.
    css: { include: [/night\.css/] },
  },
});
