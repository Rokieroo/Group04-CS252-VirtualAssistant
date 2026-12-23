import { expect, it } from "vitest";

// Every module's source, keyed like "./api/courses.ts".
const sources = import.meta.glob(["./**/*.{ts,tsx}", "!./**/*.test.{ts,tsx}"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

// Static `from "…"` and side-effect `import "…"`; a lazy `import("…")` is not followed.
const STATIC = /(?:from|import)\s*["'](\.{1,2}\/[^"']+)["']/g;

/** Every relative path the app loads up front from ``entry``. */
function loaded(entry: string): string[] {
  const seen = new Set([entry]);
  for (const from of seen)
    for (const [, specifier] of (sources[from] ?? "").matchAll(STATIC)) {
      const base = new URL(specifier, `file:///${from.slice(2)}`).pathname.replace(/^\//, "./");
      seen.add([base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`].find((p) => p in sources) ?? base);
    }
  return [...seen];
}

it("the app loads the recorded sample course only lazily, never up front (#53)", () => {
  const modules = loaded("./night/main.tsx");
  expect(modules).toContain("./api/backend.ts"); // the walk does follow imports
  expect(modules.filter((path) => /^\.\/demo\/|\/course\.json$/.test(path))).toEqual([]);
});
