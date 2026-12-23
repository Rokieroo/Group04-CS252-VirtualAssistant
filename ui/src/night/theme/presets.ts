/**
 * Pure declarative theme & accent registry for the Pathly UI (ui/src/night).
 *
 * Adding a new theme mode or accent requires only extending `THEMES` or `ACCENTS` here
 * (plus the matching `:root[data-theme="..."]` block in `tokens.css` for new theme modes).
 * Keeping this module side-effect-free lets UI controls, Settings, tests, and contrast guards
 * all consume one canonical source of truth.
 */

export type ThemeMode = "dark" | "light" | "cyber";
export type AccentId = "violet" | "ocean" | "forest" | "sunset" | "yellow";

export interface ThemePreset {
  readonly id: ThemeMode;
  readonly label: string;
  readonly vi: string;
  readonly desc: string;
  readonly descVi: string;
  /** Matches `--bg` in `tokens.css` so `<meta name="theme-color">` stays in sync. */
  readonly themeColor: string;
  /** Accessible label used when a toggle button switches *into* this theme. */
  readonly switchLabel: string;
  readonly switchLabelVi: string;
  readonly tooltip: string;
  readonly tooltipVi: string;
}

export interface AccentPair {
  readonly lav: string;
  readonly violet: string;
}

export interface AccentPreset {
  readonly id: AccentId;
  readonly label: string;
  readonly vi: string;
  readonly dark: AccentPair;
  readonly light: AccentPair;
}

export const DEFAULT_THEME: ThemeMode = "dark";
export const DEFAULT_ACCENT: AccentId = "violet";

export const THEMES: readonly ThemePreset[] = [
  {
    id: "dark",
    label: "Night",
    vi: "Tối",
    desc: "Constellation dark.",
    descVi: "Nền tối chòm sao.",
    themeColor: "#0b0a12",
    switchLabel: "Switch to dark theme",
    switchLabelVi: "Chuyển sang giao diện tối",
    tooltip: "Dark theme",
    tooltipVi: "Giao diện tối",
  },
  {
    id: "light",
    label: "Light",
    vi: "Sáng",
    desc: "Clean daylight.",
    descVi: "Nền sáng dịu mắt.",
    themeColor: "#f6f5fb",
    switchLabel: "Switch to light theme",
    switchLabelVi: "Chuyển sang giao diện sáng",
    tooltip: "Light theme",
    tooltipVi: "Giao diện sáng",
  },
  {
    id: "cyber",
    label: "Cyber",
    vi: "Cyber",
    desc: "Orbital academy.",
    descVi: "Học viện quỹ đạo.",
    themeColor: "#060f24",
    switchLabel: "Switch to Cyber theme",
    switchLabelVi: "Chuyển sang giao diện Cyber",
    tooltip: "Cyber theme",
    tooltipVi: "Giao diện Cyber",
  },
];

export const THEME_COLORS: Readonly<Record<ThemeMode, string>> = {
  dark: THEMES[0].themeColor,
  light: THEMES[1].themeColor,
  cyber: THEMES[2].themeColor,
};

export const ACCENTS: readonly AccentPreset[] = [
  {
    id: "violet",
    label: "Violet",
    vi: "Tím",
    dark: { lav: "#a99cff", violet: "#7b61ff" },
    light: { lav: "#5b42e0", violet: "#4b32cc" },
  },
  {
    id: "ocean",
    label: "Ocean",
    vi: "Biển",
    dark: { lav: "#7cc4ff", violet: "#3b82f6" },
    light: { lav: "#1d5fd1", violet: "#164cb0" },
  },
  {
    id: "forest",
    label: "Forest",
    vi: "Rừng",
    dark: { lav: "#8be08f", violet: "#22a05a" },
    light: { lav: "#19753f", violet: "#145e32" },
  },
  {
    id: "yellow",
    label: "Yellow",
    vi: "Vàng",
    dark: { lav: "#ffe477", violet: "#ffca16" },
    light: { lav: "#896600", violet: "#715200" },
  },
  {
    id: "sunset",
    label: "Sunset",
    vi: "Hoàng hôn",
    dark: { lav: "#ffb38a", violet: "#f2683c" },
    light: { lav: "#b84318", violet: "#963410" },
  },
];

const THEME_BY_ID: Readonly<Record<ThemeMode, ThemePreset>> = Object.fromEntries(
  THEMES.map((preset) => [preset.id, preset]),
) as Record<ThemeMode, ThemePreset>;

const ACCENT_BY_ID: Readonly<Record<AccentId, AccentPreset>> = Object.fromEntries(
  ACCENTS.map((preset) => [preset.id, preset]),
) as Record<AccentId, AccentPreset>;

export function isThemeMode(value: unknown): value is ThemeMode {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(THEME_BY_ID, value);
}

export function isAccentId(value: unknown): value is AccentId {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(ACCENT_BY_ID, value);
}

export function themePreset(mode: ThemeMode): ThemePreset {
  return THEME_BY_ID[mode] ?? THEME_BY_ID[DEFAULT_THEME];
}

export function oppositeThemeMode(mode: ThemeMode): ThemeMode {
  return mode === "light" ? "dark" : "light";
}

export function accentPair(id: AccentId, mode: ThemeMode): AccentPair {
  const preset = ACCENT_BY_ID[id] ?? ACCENT_BY_ID[DEFAULT_ACCENT];
  if (mode === "cyber" && preset.id === DEFAULT_ACCENT) return { lav: "#59f5ff", violet: "#1ccfe5" };
  return preset[mode === "cyber" ? "dark" : mode];
}

/** Saturated representative swatch colour for the accent picker in the active theme mode. */
export function accentSwatch(preset: AccentPreset, mode: ThemeMode): string {
  return mode === "light" ? preset.light.lav : accentPair(preset.id, mode).violet;
}
