const STATE_KEY = "pathly.night.preview";
// Writes the browser refused to store (sessionStorage blocked or full), kept as JSON for this
// page so preview mutations still take effect, e.g. a catalog decision really leaves the queue.
let unsaved = new Map<string, string>();
function stored(): Record<string, unknown> {
  try {
    const all = JSON.parse(sessionStorage.getItem(STATE_KEY) || "{}");
    return all && typeof all === "object" ? all : {};
  } catch {
    return {};
  }
}

/** Small sessionStorage store for preview-only state (uploaded courses, flags…). */
export const previewState = {
  read<T>(key: string, fallback: T): T {
    const kept = unsaved.get(key);
    // "" marks an unsaved `undefined`, which storage would drop: the caller's fallback applies.
    if (kept !== undefined) return kept === "" ? fallback : (JSON.parse(kept) as T);
    const all = stored();
    return key in all ? (all[key] as T) : fallback;
  },
  write(key: string, value: unknown) {
    try {
      const all = stored();
      all[key] = value;
      sessionStorage.setItem(STATE_KEY, JSON.stringify(all));
      unsaved.delete(key);
    } catch {
      /* storage blocked: preview state lasts for this page only */
      unsaved.set(key, value === undefined ? "" : JSON.stringify(value));
    }
  },
  reset() {
    unsaved = new Map();
    try {
      sessionStorage.removeItem(STATE_KEY);
    } catch {
      /* ignore */
    }
  },
};

export const isFreshPreview = () => previewState.read("fresh", false);
