/**
 * Theme mode (dark / light) and theme-aware accents for the Pathly UI (ui/src/night).
 *
 * Single switching mechanism: sets `data-theme="dark" | "light"` on `<html>` so CSS custom
 * properties in `night.css` repoint every surface, border, status colour and graph primitive
 * without duplicating component styles. Accents carry separate WCAG AA pairs for dark and light
 * backgrounds and automatically re-apply when the theme mode changes.
 */
import { useSyncExternalStore } from "react";

export type ThemeMode = "dark" | "light";
export type AccentId = "violet" | "ocean" | "forest" | "sunset";

export interface AccentPair {
  lav: string;
  violet: string;
}

export interface AccentPreset {
  id: AccentId;
  label: string;
  vi: string;
  /** Default (dark) pair kept at top level for backward compatibility. */
  lav: string;
  violet: string;
  dark: AccentPair;
  light: AccentPair;
}

export const THEME_KEY = "pathly.night.theme";
export const ACCENT_KEY = "pathly.night.accent";

export const THEME_COLORS: Record<ThemeMode, string> = {
  dark: "#0b0a12",
  light: "#f6f5fb",
};

export const ACCENTS: AccentPreset[] = [
  {
    id: "violet",
    label: "Violet",
    vi: "Tím",
    lav: "#a99cff",
    violet: "#7b61ff",
    dark: { lav: "#a99cff", violet: "#7b61ff" },
    light: { lav: "#5b42e0", violet: "#4b32cc" },
  },
  {
    id: "ocean",
    label: "Ocean",
    vi: "Biển",
    lav: "#7cc4ff",
    violet: "#3b82f6",
    dark: { lav: "#7cc4ff", violet: "#3b82f6" },
    light: { lav: "#1d5fd1", violet: "#164cb0" },
  },
  {
    id: "forest",
    label: "Forest",
    vi: "Rừng",
    lav: "#8be08f",
    violet: "#22a05a",
    dark: { lav: "#8be08f", violet: "#22a05a" },
    light: { lav: "#19753f", violet: "#145e32" },
  },
  {
    id: "sunset",
    label: "Sunset",
    vi: "Hoàng hôn",
    lav: "#ffb38a",
    violet: "#f2683c",
    dark: { lav: "#ffb38a", violet: "#f2683c" },
    light: { lav: "#b84318", violet: "#963410" },
  },
];

const listeners = new Set<() => void>();
let currentTheme: ThemeMode | null = null;
let currentAccent: AccentId | null = null;

function notify() {
  for (const fn of listeners) fn();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function readThemeMode(): ThemeMode {
  try {
    const stored = localStorage.getItem(THEME_KEY);
    if (stored === "dark" || stored === "light") return stored;
  } catch {
    /* storage blocked */
  }
  return "dark";
}

export function readAccent(): AccentId {
  try {
    const v = localStorage.getItem(ACCENT_KEY);
    return ACCENTS.some((a) => a.id === v) ? (v as AccentId) : "violet";
  } catch {
    return "violet";
  }
}

export function accentPair(id: AccentId, mode: ThemeMode): AccentPair {
  const preset = ACCENTS.find((x) => x.id === id) ?? ACCENTS[0];
  return preset[mode];
}

export function applyThemeMode(mode: ThemeMode) {
  currentTheme = mode;
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.dataset.theme = mode;
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.content = THEME_COLORS[mode];
  // Re-apply active accent so its light/dark WCAG pair stays in sync with the new canvas.
  applyAccent(currentAccent ?? readAccent(), mode);
}

export function applyAccent(id: AccentId, mode?: ThemeMode) {
  currentAccent = id;
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  const resolvedMode: ThemeMode =
    mode ?? (root.dataset.theme === "light" ? "light" : currentTheme ?? readThemeMode());
  if (id === "violet") {
    root.style.removeProperty("--lav");
    root.style.removeProperty("--violet");
    return;
  }
  const pair = accentPair(id, resolvedMode);
  root.style.setProperty("--lav", pair.lav);
  root.style.setProperty("--violet", pair.violet);
}

/** Save and apply a theme mode (`dark` or `light`). */
export function setThemeMode(mode: ThemeMode) {
  try {
    localStorage.setItem(THEME_KEY, mode);
  } catch {
    /* storage blocked: choice lasts for this page only */
  }
  applyThemeMode(mode);
  notify();
}

/** Toggle between `dark` and `light` modes and return the next mode. */
export function toggleThemeMode(): ThemeMode {
  const next: ThemeMode = getThemeSnapshot() === "light" ? "dark" : "light";
  setThemeMode(next);
  return next;
}

/** Save and apply an accent preset. */
export function setAccent(id: AccentId) {
  try {
    localStorage.setItem(ACCENT_KEY, id);
  } catch {
    /* storage blocked: choice lasts for this page only */
  }
  applyAccent(id);
  notify();
}

/** Apply saved theme mode and accent before first render so there is no flash. */
export function applySavedTheme() {
  if (typeof document === "undefined") return;
  const mode = readThemeMode();
  const accent = readAccent();
  currentTheme = mode;
  currentAccent = accent;
  applyThemeMode(mode);
}

/** Backward-compatible startup helper used by tests and legacy callers. */
export function applySavedAccent() {
  if (typeof document === "undefined") return;
  const id = readAccent();
  currentAccent = id;
  if (id !== "violet") applyAccent(id);
}

function getThemeSnapshot(): ThemeMode {
  if (typeof document !== "undefined" && (document.documentElement.dataset.theme === "light" || document.documentElement.dataset.theme === "dark")) {
    return document.documentElement.dataset.theme;
  }
  return currentTheme ?? readThemeMode();
}

function getAccentSnapshot(): AccentId {
  return currentAccent ?? readAccent();
}

/** Reset module cache between unit tests when localStorage/DOM are cleared directly. */
export function resetThemeCache() {
  currentTheme = null;
  currentAccent = null;
}

export function useThemeMode(): ThemeMode {
  return useSyncExternalStore(subscribe, getThemeSnapshot, () => "dark");
}

export function useAccent(): AccentId {
  return useSyncExternalStore(subscribe, getAccentSnapshot, () => "violet");
}
