/**
 * Accent colours for the Night theme (Settings → Appearance). The choice lives in localStorage
 * and is applied by setting --lav and --violet on <html>.
 */
export type AccentId = "violet" | "ocean" | "forest" | "sunset";
export const ACCENTS: { id: AccentId; label: string; vi: string; lav: string; violet: string }[] = [
  { id: "violet", label: "Violet", vi: "Tím", lav: "#a99cff", violet: "#7b61ff" },
  { id: "ocean", label: "Ocean", vi: "Biển", lav: "#7cc4ff", violet: "#3b82f6" },
  { id: "forest", label: "Forest", vi: "Rừng", lav: "#8be08f", violet: "#22a05a" },
  { id: "sunset", label: "Sunset", vi: "Hoàng hôn", lav: "#ffb38a", violet: "#f2683c" },
];
export const ACCENT_KEY = "pathly.night.accent";

export function readAccent(): AccentId {
  try {
    const v = localStorage.getItem(ACCENT_KEY);
    return ACCENTS.some((a) => a.id === v) ? (v as AccentId) : "violet";
  } catch {
    return "violet";
  }
}

export function applyAccent(id: AccentId) {
  const a = ACCENTS.find((x) => x.id === id) ?? ACCENTS[0];
  const root = document.documentElement;
  root.style.setProperty("--lav", a.lav);
  root.style.setProperty("--violet", a.violet);
}

/** Save and apply an accent. */
export function setAccent(id: AccentId) {
  try {
    localStorage.setItem(ACCENT_KEY, id);
  } catch {
    /* storage blocked: the accent lasts for this page only */
  }
  applyAccent(id);
}

/** Apply the saved accent (call once at startup). The default violet needs no change. */
export function applySavedAccent() {
  if (typeof document === "undefined") return;
  const id = readAccent();
  if (id !== "violet") applyAccent(id);
}
