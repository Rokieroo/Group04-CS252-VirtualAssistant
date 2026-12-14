// Guards for the Night stylesheets (#342, #415): no !important, no orientation queries, one
// reduced-motion rule that reaches pseudo-elements, and accent-aware tints.
import { afterEach, expect, it, vi } from "vitest";
import { prefersReducedMotion, scrollBehavior } from "../ui/motion";

// Read from disk: Vitest blanks CSS imports (even ?raw ones) of files outside css.include.
type Fs = { readdirSync(dir: URL, o: { recursive: true }): string[]; readFileSync(file: URL, enc: "utf8"): string };
const fs = (globalThis as unknown as { process: { getBuiltinModule(id: "node:fs"): Fs } }).process.getBuiltinModule("node:fs");
const ROOT = new URL("../", import.meta.url);
const SRC_ROOT = new URL("../../", import.meta.url);
const readSheets = (base: URL) =>
  fs
    .readdirSync(base, { recursive: true })
    .filter((f) => f.endsWith(".css"))
    .map((f) => ({ path: f.replace(/\\/g, "/"), text: fs.readFileSync(new URL(f.replace(/\\/g, "/"), base), "utf8").replace(/\/\*[\s\S]*?\*\//g, "") }));
const sheets = readSheets(ROOT);
const allSheets = readSheets(SRC_ROOT);
const theme = () => sheets.find((s) => s.path.endsWith("theme/night.css"))!.text;

afterEach(() => vi.unstubAllGlobals());

it("finds the Night stylesheets", () => {
  expect(sheets.some((s) => s.path.endsWith("night.css"))).toBe(true);
  expect(sheets.length).toBeGreaterThan(3);
});

it("uses no !important and no orientation media queries anywhere in ui/src (#342)", () => {
  expect(allSheets.length).toBeGreaterThan(sheets.length);
  for (const s of allSheets) {
    expect(s.text, s.path).not.toMatch(/!\s*important/);
    expect(s.text, s.path).not.toMatch(/orientation\s*:/);
  }
});

it("switches off CSS motion, including on ::before/::after, for reduced motion", () => {
  const rule = theme().match(/@media \(prefers-reduced-motion:reduce\)\{([^{}]+)\{([^}]*)\}\}/);
  expect(rule).not.toBeNull();
  const [, selector, body] = rule!;
  expect(selector).toContain("::before");
  expect(selector).toContain("::after");
  expect(body).toMatch(/animation:none/);
  expect(body).toMatch(/transition:none/);
  expect(body).toMatch(/scroll-behavior:auto/);
});

it("tints the theme with the accent tokens, not fixed violet", () => {
  const fixed = theme().split("\n").filter((l) => /rgb\((169 156 255|123 97 255)\//.test(l) && !/^\s*\.(brand|mina)/.test(l));
  expect(fixed).toEqual([]);
});

it("scrolls without animation when reduced motion is on", () => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q }));
  expect(prefersReducedMotion()).toBe(true);
  expect(scrollBehavior()).toBe("auto");
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q }));
  expect(scrollBehavior()).toBe("smooth");
});

it("uses Newsreader for Vietnamese serif support and hides the backdrop on syllabus review (#441)", () => {
  expect(theme()).toContain("--serif:'Newsreader',Georgia,serif");
  expect(theme()).not.toContain("Instrument Serif");
  expect(theme()).toContain('body:not(.building)[data-screen="syllabus"] .backdrop{opacity:0}');
});

it("defines a complete token-driven light theme block without hardcoded dark panels in screen CSS", () => {
  const lightBlock = theme().match(/:root\[data-theme="light"\]\{([^}]*)\}/);
  expect(lightBlock).not.toBeNull();
  const body = lightBlock![1];
  for (const token of ["--bg:", "--glass:", "--surface-panel:", "--surface-menu:", "--text:", "--muted:", "--faint:", "--lav:", "--pill:", "--ink:", "color-scheme:light"]) {
    expect(body).toContain(token);
  }
  const screenSheets = sheets.filter((s) => !s.path.endsWith("theme/night.css"));
  for (const s of screenSheets) {
    expect(s.text, s.path).not.toMatch(/rgb\((?:14 12 24|16 14 28|20 18 32)\//);
  }
});
