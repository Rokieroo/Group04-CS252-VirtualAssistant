// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ACCENTS,
  ACCENT_KEY,
  THEMES,
  THEME_COLORS,
  THEME_KEY,
  accentSwatch,
  applyAccent,
  applySavedTheme,
  applyThemeMode,
  createThemeController,
  readAccent,
  readThemeMode,
  resetThemeCache,
  setAccent,
  setThemeMode,
  toggleThemeMode,
  type ThemeStorage,
} from "./theme";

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

function memoryStorage(initial: Record<string, string> = {}): ThemeStorage {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => {
      data.set(key, value);
    },
  };
}

beforeEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("style");
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.accent;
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

  it("persists Cyber and preserves custom accents on theme changes", () => {
    setThemeMode("cyber");
    expect(readThemeMode()).toBe("cyber");
    expect(document.documentElement.dataset.theme).toBe("cyber");
    expect(accentSwatch(ACCENTS[0], "cyber")).toBe("#1ccfe5");
    setAccent("yellow");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#ffe477");
    setThemeMode("light");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#896600");
  });

  it("keeps yellow selected when switching from day to night", () => {
    setThemeMode("light");
    setAccent("yellow");
    const root = document.documentElement;
    expect(root.style.getPropertyValue("--lav")).toBe("#896600");
    setThemeMode("dark");
    expect(root.dataset.accent).toBe("yellow");
    expect(root.style.getPropertyValue("--lav")).toBe("#ffe477");
  });

  it("re-calibrates active accents between dark and light pairs and tracks data-accent", () => {
    setThemeMode("dark");
    setAccent("ocean");
    expect(document.documentElement.dataset.accent).toBe("ocean");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#7cc4ff");
    expect(document.documentElement.style.getPropertyValue("--violet")).toBe("#3b82f6");

    setThemeMode("light");
    expect(document.documentElement.dataset.accent).toBe("ocean");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#1d5fd1");
    expect(document.documentElement.style.getPropertyValue("--violet")).toBe("#164cb0");

    // Returning to default violet clears inline overrides so CSS :root / [data-theme="light"] rules govern.
    setAccent("violet");
    expect(document.documentElement.dataset.accent).toBe("violet");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("");
    expect(document.documentElement.style.getPropertyValue("--violet")).toBe("");
  });

  it("resolves explicit data-theme='dark' on the DOM when applying accents programmatically", () => {
    setThemeMode("light");
    // Simulate external DOM update back to dark without going through setThemeMode.
    document.documentElement.dataset.theme = "dark";
    applyAccent("ocean");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#7cc4ff");
    expect(document.documentElement.style.getPropertyValue("--violet")).toBe("#3b82f6");
  });

  it("restores saved theme and accent before first render and tolerates blocked storage", () => {
    localStorage.setItem(THEME_KEY, "light");
    localStorage.setItem(ACCENT_KEY, "forest");
    applySavedTheme();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.documentElement.dataset.accent).toBe("forest");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#19753f");

    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    expect(() => setThemeMode("dark")).not.toThrow();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(readAccent()).toBe("forest");
  });

  it("notifies subscribers on programmatic updates and cross-tab storage events, then detaches cleanly", () => {
    const storage = memoryStorage({ [THEME_KEY]: "dark", [ACCENT_KEY]: "violet" });
    const controller = createThemeController({ getStorage: () => storage });
    const addSpy = vi.spyOn(window, "addEventListener");
    const removeSpy = vi.spyOn(window, "removeEventListener");
    const onChange = vi.fn();

    const unsubscribe = controller.subscribe(onChange);
    expect(addSpy).toHaveBeenCalledWith("storage", expect.any(Function));

    controller.applyThemeMode("light");
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(controller.getThemeSnapshot()).toBe("light");

    // Re-applying the same mode after an external DOM drift still notifies subscribers.
    document.documentElement.dataset.theme = "dark";
    controller.applyThemeMode("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(onChange).toHaveBeenCalledTimes(2);

    // Cross-tab accent change updates DOM and notifies mounted subscribers.
    window.dispatchEvent(new StorageEvent("storage", { key: ACCENT_KEY, newValue: "sunset" }));
    expect(document.documentElement.dataset.accent).toBe("sunset");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#b84318");
    expect(onChange).toHaveBeenCalledTimes(3);

    // Cross-tab theme change updates DOM and re-calibrates active accent to dark pair.
    window.dispatchEvent(new StorageEvent("storage", { key: THEME_KEY, newValue: "dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.documentElement.style.getPropertyValue("--lav")).toBe("#ffb38a");
    expect(onChange).toHaveBeenCalledTimes(4);

    // Unsubscribing the last listener removes the window storage listener.
    unsubscribe();
    expect(removeSpy).toHaveBeenCalledWith("storage", expect.any(Function));
  });

  it("ignores unknown stored values and exposes declarative presets for all themes", () => {
    const controller = createThemeController({
      getStorage: () => memoryStorage({ [THEME_KEY]: "sepia", [ACCENT_KEY]: "neon" }),
    });
    expect(controller.readThemeMode()).toBe("dark");
    expect(controller.readAccent()).toBe("violet");
    expect(THEMES.map((t) => t.id)).toEqual(["dark", "light", "cyber"]);
    expect(accentSwatch(ACCENTS[0], "dark")).toBe(ACCENTS[0].dark.violet);
    expect(accentSwatch(ACCENTS[0], "light")).toBe(ACCENTS[0].light.lav);
  });

  it("keeps all accents above WCAG AA 4.5:1 on both dark and light canvases", () => {
    for (const accent of ACCENTS) {
      expect(contrastRatio(accent.dark.lav, THEME_COLORS.dark), `${accent.id} dark.lav`).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(accent.dark.violet, THEME_COLORS.dark), `${accent.id} dark.violet`).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(accent.light.lav, THEME_COLORS.light), `${accent.id} light.lav`).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(accent.light.violet, THEME_COLORS.light), `${accent.id} light.violet`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe("default singleton compatibility", () => {
  it("applies mode directly via applyThemeMode without throwing", () => {
    applyThemeMode("light");
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});
