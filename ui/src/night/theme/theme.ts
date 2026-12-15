/**
 * Theme mode (dark / light) and theme-aware accent controller for the Pathly UI (ui/src/night).
 *
 * Architecture:
 *   - `presets.ts` holds pure declarative theme & accent metadata.
 *   - `tokens.css` owns the CSS custom properties keyed off `:root` and `:root[data-theme="..."]`.
 *   - `createThemeController()` encapsulates persistence, DOM synchronization, cross-tab `storage`
 *     reconciliation, and `useSyncExternalStore` subscriptions behind injectable ports so both
 *     production and unit tests share one deterministic state machine.
 */
import { useSyncExternalStore } from "react";
import {
  DEFAULT_ACCENT,
  DEFAULT_THEME,
  THEME_COLORS,
  accentPair,
  isAccentId,
  isThemeMode,
  oppositeThemeMode,
  type AccentId,
  type ThemeMode,
} from "./presets";

export {
  ACCENTS,
  DEFAULT_ACCENT,
  DEFAULT_THEME,
  THEMES,
  THEME_COLORS,
  accentPair,
  accentSwatch,
  isAccentId,
  isThemeMode,
  oppositeThemeMode,
  themePreset,
  type AccentId,
  type AccentPair,
  type AccentPreset,
  type ThemeMode,
  type ThemePreset,
} from "./presets";

export const THEME_KEY = "pathly.night.theme";
export const ACCENT_KEY = "pathly.night.accent";

export interface ThemeStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export interface ThemeControllerOptions {
  /** Resolved lazily because accessing `window.localStorage` itself can throw under strict policies. */
  getStorage?: () => ThemeStorage | null;
  getDocument?: () => Document | null;
  getWindow?: () => Window | null;
}

export interface ThemeController {
  readThemeMode(): ThemeMode;
  readAccent(): AccentId;
  getThemeSnapshot(): ThemeMode;
  getAccentSnapshot(): AccentId;
  applyThemeMode(mode: ThemeMode): void;
  applyAccent(id: AccentId, mode?: ThemeMode): void;
  setThemeMode(mode: ThemeMode): void;
  toggleThemeMode(): ThemeMode;
  setAccent(id: AccentId): void;
  applySavedTheme(): void;
  subscribe(listener: () => void): () => void;
  reset(): void;
}

const defaultGetStorage = (): ThemeStorage | null =>
  typeof localStorage === "undefined" ? null : localStorage;
const defaultGetDocument = (): Document | null =>
  typeof document === "undefined" ? null : document;
const defaultGetWindow = (): Window | null =>
  typeof window === "undefined" ? null : window;

export function createThemeController(options: ThemeControllerOptions = {}): ThemeController {
  const getStorage = options.getStorage ?? defaultGetStorage;
  const getDocument = options.getDocument ?? defaultGetDocument;
  const getWindow = options.getWindow ?? defaultGetWindow;

  const listeners = new Set<() => void>();
  let currentTheme: ThemeMode | null = null;
  let currentAccent: AccentId | null = null;
  let detachStorageSync: (() => void) | null = null;

  function safeRead(key: string): string | null {
    try {
      return getStorage()?.getItem(key) ?? null;
    } catch {
      return null;
    }
  }

  function safeWrite(key: string, value: string): void {
    try {
      getStorage()?.setItem(key, value);
    } catch {
      /* storage blocked: choice lasts for this session only */
    }
  }

  function notify(): void {
    for (const fn of listeners) fn();
  }

  function readThemeMode(): ThemeMode {
    const stored = safeRead(THEME_KEY);
    return isThemeMode(stored) ? stored : DEFAULT_THEME;
  }

  function readAccent(): AccentId {
    const stored = safeRead(ACCENT_KEY);
    return isAccentId(stored) ? stored : DEFAULT_ACCENT;
  }

  function readDomTheme(root: HTMLElement | undefined): ThemeMode | null {
    const attr = root?.dataset.theme;
    return isThemeMode(attr) ? attr : null;
  }

  function getThemeSnapshot(): ThemeMode {
    const domTheme = readDomTheme(getDocument()?.documentElement);
    return domTheme ?? currentTheme ?? readThemeMode();
  }

  function getAccentSnapshot(): AccentId {
    return currentAccent ?? readAccent();
  }

  function writeAccentToDom(id: AccentId, mode: ThemeMode): void {
    const root = getDocument()?.documentElement;
    if (!root) return;
    root.dataset.accent = id;
    if (id === DEFAULT_ACCENT) {
      root.style.removeProperty("--lav");
      root.style.removeProperty("--violet");
      return;
    }
    const pair = accentPair(id, mode);
    root.style.setProperty("--lav", pair.lav);
    root.style.setProperty("--violet", pair.violet);
  }

  function applyAccent(id: AccentId, mode?: ThemeMode): void {
    const changed = currentAccent !== id;
    currentAccent = id;
    const resolvedMode = mode ?? getThemeSnapshot();
    writeAccentToDom(id, resolvedMode);
    if (changed) notify();
  }

  function applyThemeMode(mode: ThemeMode): void {
    const doc = getDocument();
    const prevTheme = currentTheme;
    const prevDomTheme = readDomTheme(doc?.documentElement);
    const prevAccent = currentAccent;
    const accent = currentAccent ?? readAccent();
    currentTheme = mode;
    currentAccent = accent;

    if (doc) {
      const root = doc.documentElement;
      root.dataset.theme = mode;
      const meta = doc.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
      if (meta) meta.content = THEME_COLORS[mode];
      writeAccentToDom(accent, mode);
    }

    if (prevTheme !== mode || prevDomTheme !== mode || prevAccent !== accent) notify();
  }

  function setThemeMode(mode: ThemeMode): void {
    safeWrite(THEME_KEY, mode);
    applyThemeMode(mode);
  }

  function toggleThemeMode(): ThemeMode {
    const next = oppositeThemeMode(getThemeSnapshot());
    setThemeMode(next);
    return next;
  }

  function setAccent(id: AccentId): void {
    safeWrite(ACCENT_KEY, id);
    applyAccent(id);
  }

  function applySavedTheme(): void {
    if (!getDocument()) return;
    currentAccent = readAccent();
    applyThemeMode(readThemeMode());
  }

  function onStorageEvent(event: StorageEvent): void {
    if (event.key === null) {
      applySavedTheme();
      return;
    }
    if (event.key === THEME_KEY) {
      applyThemeMode(isThemeMode(event.newValue) ? event.newValue : DEFAULT_THEME);
    } else if (event.key === ACCENT_KEY) {
      applyAccent(isAccentId(event.newValue) ? event.newValue : DEFAULT_ACCENT);
    }
  }

  function ensureStorageSync(): void {
    if (detachStorageSync) return;
    const win = getWindow();
    if (!win?.addEventListener) return;
    win.addEventListener("storage", onStorageEvent);
    detachStorageSync = () => {
      win.removeEventListener("storage", onStorageEvent);
      detachStorageSync = null;
    };
  }

  function subscribe(listener: () => void): () => void {
    listeners.add(listener);
    ensureStorageSync();
    return () => {
      listeners.delete(listener);
      if (listeners.size === 0) detachStorageSync?.();
    };
  }

  function reset(): void {
    currentTheme = null;
    currentAccent = null;
    detachStorageSync?.();
    listeners.clear();
  }

  return {
    readThemeMode,
    readAccent,
    getThemeSnapshot,
    getAccentSnapshot,
    applyThemeMode,
    applyAccent,
    setThemeMode,
    toggleThemeMode,
    setAccent,
    applySavedTheme,
    subscribe,
    reset,
  };
}

/** Shared browser theme controller instance used by the Night UI shell and screens. */
export const themeController = createThemeController();

export const readThemeMode = () => themeController.readThemeMode();
export const readAccent = () => themeController.readAccent();
export const applyThemeMode = (mode: ThemeMode) => themeController.applyThemeMode(mode);
export const applyAccent = (id: AccentId, mode?: ThemeMode) => themeController.applyAccent(id, mode);
export const setThemeMode = (mode: ThemeMode) => themeController.setThemeMode(mode);
export const toggleThemeMode = () => themeController.toggleThemeMode();
export const setAccent = (id: AccentId) => themeController.setAccent(id);
export const applySavedTheme = () => themeController.applySavedTheme();
export const resetThemeCache = () => themeController.reset();

export function useThemeMode(): ThemeMode {
  return useSyncExternalStore(
    themeController.subscribe,
    themeController.getThemeSnapshot,
    () => DEFAULT_THEME,
  );
}

export function useAccent(): AccentId {
  return useSyncExternalStore(
    themeController.subscribe,
    themeController.getAccentSnapshot,
    () => DEFAULT_ACCENT,
  );
}
