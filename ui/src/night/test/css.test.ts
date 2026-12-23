// Guards for the Night stylesheets (#342, #415): no !important, no orientation queries, one
// reduced-motion rule that reaches pseudo-elements, accent-aware tints, 1:1 dark/light token
// parity, CSS-to-TS token sync, and zero custom-property self-cycles.
import { afterEach, expect, it, vi } from "vitest";
import { ACCENTS, THEME_COLORS, THEMES } from "../theme/presets";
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
const tokens = () => sheets.find((s) => s.path.endsWith("theme/tokens.css"))!.text;

const STATIC_TOKENS = new Set(["--sans", "--mono", "--serif", "--r", "--r-sm", "--ease-out"]);

function parseTokenMap(blockBody: string): Map<string, string> {
  const map = new Map<string, string>();
  for (const match of blockBody.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/gi)) {
    map.set(match[1], match[2].trim());
  }
  return map;
}

afterEach(() => vi.unstubAllGlobals());

it("finds the Night stylesheets", () => {
  expect(sheets.some((s) => s.path.endsWith("theme/tokens.css"))).toBe(true);
  expect(sheets.some((s) => s.path.endsWith("theme/night.css"))).toBe(true);
  expect(sheets.length).toBeGreaterThan(4);
});

it("uses no !important and no orientation media queries anywhere in ui/src (#342)", () => {
  expect(allSheets.length).toBeGreaterThan(sheets.length);
  for (const s of allSheets) {
    expect(s.text, s.path).not.toMatch(/!\s*important/);
    expect(s.text, s.path).not.toMatch(/orientation\s*:/);
  }
});

it("has no self-referential CSS custom property cycles anywhere in ui/src", () => {
  for (const s of allSheets) {
    for (const match of s.text.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;{}]+)/gi)) {
      const [, name, value] = match;
      expect(value, `${s.path} defines ${name}: ${value}`).not.toMatch(new RegExp(`var\\(\\s*${name}(?![a-z0-9-])`, "i"));
    }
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
  expect(tokens()).toMatch(/--serif:\s*'Newsreader',\s*Georgia,\s*serif/);
  expect(tokens()).not.toContain("Instrument Serif");
  expect(theme()).not.toContain("Instrument Serif");
  expect(theme()).toContain('body:not(.building)[data-screen="syllabus"] .backdrop{opacity:0}');
});

it("keeps 1:1 semantic token parity between dark and light themes and stays synced with TS presets", () => {
  const darkBlock = tokens().match(/:root\s*\{([^}]*)\}/);
  const lightBlock = tokens().match(/:root\[data-theme="light"\]\s*\{([^}]*)\}/);
  expect(darkBlock).not.toBeNull();
  expect(lightBlock).not.toBeNull();

  const darkTokens = parseTokenMap(darkBlock![1]);
  const lightTokens = parseTokenMap(lightBlock![1]);
  const darkColorKeys = [...darkTokens.keys()].filter((k) => !STATIC_TOKENS.has(k)).sort();
  const lightColorKeys = [...lightTokens.keys()].sort();
  expect(lightColorKeys).toEqual(darkColorKeys);

  expect(darkBlock![1]).toMatch(/color-scheme:\s*dark/);
  expect(lightBlock![1]).toMatch(/color-scheme:\s*light/);

  // Keep TS theme presets and default violet accent synchronized with tokens.css.
  const defaultAccent = ACCENTS.find((a) => a.id === "violet")!;
  expect(darkTokens.get("--bg")).toBe(THEME_COLORS.dark);
  expect(lightTokens.get("--bg")).toBe(THEME_COLORS.light);
  expect(darkTokens.get("--lav")).toBe(defaultAccent.dark.lav);
  expect(darkTokens.get("--violet")).toBe(defaultAccent.dark.violet);
  expect(lightTokens.get("--lav")).toBe(defaultAccent.light.lav);
  expect(lightTokens.get("--violet")).toBe(defaultAccent.light.violet);

  // Every non-default theme declared in THEMES must have a matching token block in tokens.css.
  for (const preset of THEMES) {
    if (preset.id === "dark") continue;
    const block = tokens().split(`:root[data-theme="${preset.id}"] {`)[1]?.split("}")[0];
    expect([...parseTokenMap(block ?? "").keys()].sort()).toEqual(darkColorKeys);
    expect(tokens(), `missing :root[data-theme="${preset.id}"]`).toContain(`:root[data-theme="${preset.id}"]`);
  }
});

it("keeps screen stylesheets free of hardcoded dark panels or raw alpha greys", () => {
  const screenSheets = sheets.filter((s) => !s.path.startsWith("theme/"));
  for (const s of screenSheets) {
    expect(s.text, s.path).not.toMatch(/rgb\((?:14 12 24|16 14 28|20 18 32|255 255 255|0 0 0)\//);
  }
});

function srgbToLin(c: number) {
  const n = c / 255;
  return n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4;
}

function contrastRatio(fgHex: string, bgHex: string) {
  const lum = (hex: string) => {
    const h = hex.replace("#", "");
    const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h;
    const r = parseInt(full.slice(0, 2), 16);
    const g = parseInt(full.slice(2, 4), 16);
    const b = parseInt(full.slice(4, 6), 16);
    return 0.2126 * srgbToLin(r) + 0.7152 * srgbToLin(g) + 0.0722 * srgbToLin(b);
  };
  const [l1, l2] = [lum(fgHex), lum(bgHex)].sort((a, b) => b - a);
  return (l1 + 0.05) / (l2 + 0.05);
}

it("keeps light-mode foreground, status, pill, and switch tokens above WCAG AA contrast", () => {
  const lightBlock = tokens().match(/:root\[data-theme="light"\]\s*\{([^}]*)\}/)?.[1] ?? "";
  const lightTokens = parseTokenMap(lightBlock);
  const bg = lightTokens.get("--bg")!;
  for (const name of ["--text", "--muted", "--faint", "--excerpt", "--lav", "--violet", "--teal", "--mint", "--amber", "--red"]) {
    expect(contrastRatio(lightTokens.get(name)!, bg), `light ${name} on ${bg}`).toBeGreaterThanOrEqual(4.5);
  }
  expect(contrastRatio(lightTokens.get("--ink")!, lightTokens.get("--pill")!)).toBeGreaterThanOrEqual(7);
  expect(contrastRatio(lightTokens.get("--switch-knob")!, lightTokens.get("--violet")!)).toBeGreaterThanOrEqual(4.5);
});
