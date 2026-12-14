// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ACCENTS,
  ACCENT_KEY,
  THEME_COLORS,
  THEME_KEY,
  applySavedTheme,
  readAccent,
  readThemeMode,
  resetThemeCache,
  setAccent,
  setThemeMode,
  toggleThemeMode,
} from "./theme";

function srgbToLin(c: number) {
  const n = c / 255;
  return n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4;
}

function contrastRatio(fgHex: string, bgHex: string) {
  const lum = (hex: string) => {
    const h = hex.replace("#", "");
    const r = parseInt(h.slice(0, 2), 16);
    const g = parseInt(h.slice(2, 4), 16);
    const b = parseInt(h.slice(4, 6), 16);
    return 0.2126 * srgbToLin(r) + 0.7152 * srgbToLin(g) + 0.0722 * srgbToLin(b);
  };
  const [l1, l2] = [lum(fgHex), lum(bgHex)].sort((a, b) => b - a);
  return (l1 + 0.05) / (l2 + 0.05);
}

beforeEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("style");
  delete document.documentElement.dataset.theme;
  document.head.innerHTML = '<meta name="theme-color" content="#0b0a12" />';
  resetThemeCache();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("theme mode and accent controller", () => {
  it("defaults to dark and persists light/dark switches with theme-color meta sync", () => {
    expect(readThemeMode()).toBe("dark");
    setThemeMode("light");
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.content).toBe(THEME_COLORS.light);

    expect(toggleThemeMode()).toBe("dark");
    expect(localStorage.getItem(THEME_KEY)).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.content).toBe(THEME_COLORS.dark);
  });

  it("re-calibrates active accents between dark and light pairs when toggling theme mode", () => {
    setThemeMode("dark");
    setAccent("ocean");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#7cc4ff");
    expect(document.documentElement.style.getPropertyValue("--violet")).toBe("#3b82f6");

    setThemeMode("light");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#1d5fd1");
    expect(document.documentElement.style.getPropertyValue("--violet")).toBe("#164cb0");

    // Returning to default violet clears inline overrides so CSS :root / [data-theme="light"] rules govern.
    setAccent("violet");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("");
    expect(document.documentElement.style.getPropertyValue("--violet")).toBe("");
  });

  it("restores saved theme and accent before first render and tolerates blocked storage", () => {
    localStorage.setItem(THEME_KEY, "light");
    localStorage.setItem(ACCENT_KEY, "forest");
    applySavedTheme();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#19753f");

    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    expect(() => setThemeMode("dark")).not.toThrow();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(readAccent()).toBe("forest");
  });

  it("keeps all four light-mode accents above WCAG AA 4.5:1 on the light canvas", () => {
    for (const accent of ACCENTS) {
      expect(contrastRatio(accent.light.lav, THEME_COLORS.light), `${accent.id} light.lav`).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(accent.light.violet, THEME_COLORS.light), `${accent.id} light.violet`).toBeGreaterThanOrEqual(4.5);
    }
  });
});
