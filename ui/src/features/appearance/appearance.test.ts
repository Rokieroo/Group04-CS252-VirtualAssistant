// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import {
  applyAppearance,
  createAppearanceStore,
  DEFAULT_APPEARANCE,
  parseAppearance,
} from "./appearance";
import nightCss from "./night.css?raw";

describe("parseAppearance", () => {
  it("reads a valid saved choice", () => {
    expect(parseAppearance('{"accent":"ocean","theme":"dark"}')).toEqual({
      accent: "ocean",
      theme: "dark",
    });
    expect(parseAppearance('{"accent":"violet","theme":"windy"}')).toEqual({
      accent: "violet",
      theme: "windy",
    });
    expect(parseAppearance('{"accent":"sunset","theme":"flame"}')).toEqual({
      accent: "sunset",
      theme: "flame",
    });
  });
  it("falls back for missing, malformed or unknown values", () => {
    expect(parseAppearance(null)).toEqual(DEFAULT_APPEARANCE);
    expect(parseAppearance("{not json")).toEqual(DEFAULT_APPEARANCE);
    expect(parseAppearance('"violet"')).toEqual(DEFAULT_APPEARANCE);
    expect(parseAppearance('{"accent":"neon","theme":"sepia"}')).toEqual(
      DEFAULT_APPEARANCE,
    );
  });
  it("keeps the valid half of a partly bad value", () => {
    expect(parseAppearance('{"accent":"slate","theme":42}')).toEqual({
      accent: "slate",
      theme: "night",
    });
  });
  it("starts new devices on the night theme and still reads older saved themes", () => {
    expect(DEFAULT_APPEARANCE.theme).toBe("night");
    expect(parseAppearance('{"accent":"violet","theme":"system"}').theme).toBe("system");
  });
});

describe("night tokens", () => {
  const token = (name: string) =>
    nightCss.match(new RegExp(`${name}:\\s*(#[0-9a-f]{6});`))![1];
  const luminance = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const contrast = (a: string, b: string) => {
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };

  it("keeps body and muted text at WCAG AA (4.5:1) on every night surface", () => {
    for (const surface of ["--color-bg", "--color-surface", "--color-surface-alt"])
      for (const text of ["--color-text", "--color-muted"])
        expect(contrast(token(text), token(surface))).toBeGreaterThanOrEqual(4.5);
  });
});

describe("appearance store", () => {
  it("round-trips through the injected storage", () => {
    const data = new Map<string, string>();
    const store = createAppearanceStore(() => ({
      getItem: (k) => data.get(k) ?? null,
      setItem: (k, v) => void data.set(k, v),
    }));
    store.save({ accent: "forest", theme: "light" });
    expect(store.load()).toEqual({ accent: "forest", theme: "light" });
  });
  it("degrades to defaults when storage is unavailable", () => {
    const store = createAppearanceStore(() => {
      throw new Error("SecurityError");
    });
    expect(() => store.save({ accent: "ocean", theme: "dark" })).not.toThrow();
    expect(store.load()).toEqual(DEFAULT_APPEARANCE);
  });
});

describe("applyAppearance", () => {
  it("sets the accent and forces or releases the theme", () => {
    const root = document.createElement("html");
    applyAppearance({ accent: "sunset", theme: "dark" }, root);
    expect(root.dataset).toMatchObject({ accent: "sunset", theme: "dark" });
    applyAppearance({ accent: "sunset", theme: "windy" }, root);
    expect(root.dataset).toMatchObject({ accent: "sunset", theme: "windy" });
    applyAppearance({ accent: "sunset", theme: "flame" }, root);
    expect(root.dataset).toMatchObject({ accent: "sunset", theme: "flame" });
    applyAppearance({ accent: "sunset", theme: "system" }, root);
    expect(root.dataset.theme).toBeUndefined();
  });

  it("marks lit accents and clears the mark for plain ones", () => {
    const root = document.createElement("html");
    applyAppearance({ accent: "neon-cyan", theme: "dark" }, root);
    expect(root.dataset).toMatchObject({ glow: "neon" });
    expect(root.dataset.gradient).toBeUndefined();
    applyAppearance({ accent: "neon-aura", theme: "dark" }, root);
    expect(root.dataset).toMatchObject({ glow: "neon", gradient: "true" });
    applyAppearance({ accent: "glower-yellow", theme: "dark" }, root);
    expect(root.dataset.glow).toBe("glower");
    applyAppearance({ accent: "violet", theme: "dark" }, root);
    expect(root.dataset.glow).toBeUndefined();
  });
});

describe("gradient appearance", () => {
  it("reads saved gradients and preserves middle stops in each treatment", () => {
    expect(
      parseAppearance('{"accent":"neon-aura","theme":"light"}').accent,
    ).toBe("neon-aura");
    const root = document.createElement("html");
    applyAppearance({ accent: "visible-spectrum", theme: "light" }, root);
    for (const token of [
      "--gradient-brand",
      "--gradient-vertical",
      "--gradient-action",
      "--gradient-wash",
      "--gradient-text",
      "--gradient-icon",
    ]) {
      expect(root.style.getPropertyValue(token)).toContain("#00ff76");
      expect(root.style.getPropertyValue(token)).toContain("#fff200");
    }
    expect(root.style.getPropertyValue("--gradient-vertical")).toContain(
      "180deg",
    );
    expect(root.dataset.gradient).toBe("true");
    applyAppearance({ accent: "violet", theme: "system" }, root);
    expect(root.dataset.gradient).toBeUndefined();
    for (const token of [
      "--gradient-brand",
      "--gradient-vertical",
      "--gradient-action",
      "--gradient-wash",
      "--gradient-text",
      "--gradient-icon",
    ]) {
      expect(root.style.getPropertyValue(token)).toBe("");
    }
  });
});
