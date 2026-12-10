// Per-device look (accent + light/dark). Kept apart from the demo state so resetting the demo keeps it.
// Preset colours live in styles.css ([data-accent="…"]); this module only names them.
import { GRADIENTS } from "./gradients";
export const ACCENTS = [
  { id: "violet", label: "Violet" },
  { id: "ocean", label: "Ocean" },
  { id: "forest", label: "Forest" },
  { id: "sunset", label: "Sunset" },
  { id: "slate", label: "Slate" },
  { id: "neon-yellow", label: "Neon Yellow" },
  { id: "neon-cyan", label: "Neon Cyan" },
  { id: "glower-yellow", label: "Glower Yellow" },
  { id: "glower-cyan", label: "Glower Cyan" },
] as const;
export const THEMES = [
  { id: "night", label: "Night" },
  { id: "system", label: "Match device" },
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
  { id: "windy", label: "Windy" },
  { id: "flame", label: "Flame" },
] as const;

export type Accent =
  (typeof ACCENTS)[number]["id"] | (typeof GRADIENTS)[number]["id"];
export type Theme = (typeof THEMES)[number]["id"];
export type Appearance = { accent: Accent; theme: Theme };

/** Lit accents (appearance.css keys off data-glow): neon adds a halo, glower a white face with a glowing rim. */
const GLOWS: Partial<Record<Accent, "neon" | "glower">> = {
  "neon-yellow": "neon",
  "neon-cyan": "neon",
  "neon-aura": "neon",
  "glower-yellow": "glower",
  "glower-cyan": "glower",
};
export const glowOf = (accent: Accent) => GLOWS[accent];

export const DEFAULT_APPEARANCE: Appearance = {
  accent: "violet",
  theme: "night",
};
const KEY = "pathly.appearance.v1";

/** Stored text is untrusted: unknown or malformed values fall back to the defaults. */
export function parseAppearance(raw: string | null): Appearance {
  let x: Partial<Record<keyof Appearance, unknown>> = {};
  try {
    const parsed: unknown = JSON.parse(raw ?? "null");
    if (parsed && typeof parsed === "object") x = parsed;
  } catch {
    // keep defaults
  }
  return {
    accent: [...ACCENTS, ...GRADIENTS].some((a) => a.id === x.accent)
      ? (x.accent as Accent)
      : DEFAULT_APPEARANCE.accent,
    theme: THEMES.some((t) => t.id === x.theme)
      ? (x.theme as Theme)
      : DEFAULT_APPEARANCE.theme,
  };
}

export interface AppearanceStore {
  load(): Appearance;
  save(appearance: Appearance): void;
}

type KeyValueStorage = Pick<Storage, "getItem" | "setItem">;

/** Storage is resolved lazily: reading `localStorage` itself can throw (private mode, blocked site data). */
export function createAppearanceStore(
  getStorage: () => KeyValueStorage,
): AppearanceStore {
  return {
    load() {
      try {
        return parseAppearance(getStorage().getItem(KEY));
      } catch {
        return DEFAULT_APPEARANCE;
      }
    },
    save(appearance) {
      try {
        getStorage().setItem(KEY, JSON.stringify(appearance));
      } catch {
        // storage unavailable: the choice lasts for this visit
      }
    },
  };
}

export const localAppearanceStore = createAppearanceStore(
  () => window.localStorage,
);

// In-memory mode also works when localStorage is unavailable.
export const APPEARANCE_EVENT = "study-companion:appearance";
let appliedTheme: Theme | undefined;
export const currentAppearanceTheme = () =>
  appliedTheme ?? localAppearanceStore.load().theme;

/** styles.css keys off data-accent / data-theme; "system" removes the override so prefers-color-scheme applies. */
export function applyAppearance(
  appearance: Appearance,
  root: HTMLElement = document.documentElement,
) {
  root.dataset.accent = appearance.accent;
  const glow = glowOf(appearance.accent);
  if (glow) root.dataset.glow = glow;
  else delete root.dataset.glow;
  const gradient = GRADIENTS.find((item) => item.id === appearance.accent);
  if (gradient) {
    const colors: readonly string[] = gradient.colors;
    const fullGradient = `linear-gradient(90deg, ${colors.join(", ")})`;
    const surfaceColors = colors.map(
      (color) =>
        `light-dark(color-mix(in oklab, ${color} 10%, white), color-mix(in oklab, ${color} 14%, #182238))`,
    );
    // Bound every sRGB channel so interpolated text stays readable between stops.
    const textColors = colors.map(
      (color) =>
        `light-dark(color-mix(in srgb, ${color} 30%, #10151e), color-mix(in srgb, ${color} 35%, white))`,
    );
    const iconColors = colors.map(
      (color) => `color-mix(in srgb, ${color} 48%, white)`,
    );
    root.dataset.gradient = "true";
    root.style.setProperty("--gradient-brand", fullGradient);
    root.style.setProperty(
      "--gradient-vertical",
      `linear-gradient(180deg, ${colors.join(", ")})`,
    );
    // The veil keeps white button text readable even over yellow and cyan stops.
    root.style.setProperty(
      "--gradient-action",
      `linear-gradient(#0009, #0009), ${fullGradient}`,
    );
    root.style.setProperty(
      "--gradient-wash",
      `linear-gradient(90deg, ${surfaceColors.join(", ")})`,
    );
    root.style.setProperty(
      "--gradient-text",
      `linear-gradient(90deg in srgb, ${textColors.join(", ")})`,
    );
    root.style.setProperty(
      "--gradient-icon",
      `linear-gradient(135deg in srgb, ${iconColors.join(", ")})`,
    );
    root.style.setProperty(
      "--accent-a",
      `color-mix(in oklab, ${colors[0]} 40%, #101828)`,
    );
    root.style.setProperty(
      "--accent-b",
      `color-mix(in oklab, ${colors[colors.length - 1]} 40%, #101828)`,
    );
  } else {
    delete root.dataset.gradient;
    for (const token of [
      "--gradient-brand",
      "--gradient-vertical",
      "--gradient-action",
      "--gradient-wash",
      "--gradient-text",
      "--gradient-icon",
      "--accent-a",
      "--accent-b",
    ])
      root.style.removeProperty(token);
  }
  if (appearance.theme === "system") delete root.dataset.theme;
  else root.dataset.theme = appearance.theme;
  if (root === document.documentElement) {
    appliedTheme = appearance.theme;
    window.dispatchEvent(new Event(APPEARANCE_EVENT));
  }
}
