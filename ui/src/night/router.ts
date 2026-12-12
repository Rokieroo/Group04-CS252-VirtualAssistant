import { useEffect, useState } from "react";

/**
 * Night routes live in the #hash: `#roadmap`, `#stage/<nodeId>`, `#syllabus/<courseId>`…
 * The first segment picks the screen; the rest is its argument.
 */
export type RouteId =
  | "signin"
  | "start"
  | "courses"
  | "upload"
  | "program"
  | "roadmap"
  | "syllabus"
  | "stage"
  | "graph"
  | "schedule"
  | "insights"
  | "library"
  | "review"
  | "recap"
  | "settings"
  | "chat"
  | "catalog"
  | "costs";

export const ROUTES: RouteId[] = [
  "signin",
  "start",
  "courses",
  "upload",
  "program",
  "roadmap",
  "syllabus",
  "stage",
  "graph",
  "schedule",
  "insights",
  "library",
  "review",
  "recap",
  "settings",
  "chat",
  "catalog",
  "costs",
];

/** Old (classic UI) hashes that still open the matching Night screen. */
const ALIASES: Record<string, RouteId> = {
  home: "courses",
  sources: "library",
  workspace: "schedule",
  progress: "graph",
  companion: "chat",
};

export interface Route {
  id: RouteId;
  arg?: string;
}

/** A malformed escape (`#stage/%E0%A4`) must not throw while rendering: keep it as typed. */
function safeDecode(s: string) {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

export function parseHash(hash: string): Route | null {
  const raw = hash.replace(/^#\/?/, "");
  if (!raw) return null;
  const [head, ...rest] = raw.split("/");
  const id = (ROUTES as string[]).includes(head) ? (head as RouteId) : ALIASES[head];
  if (!id) return null;
  const arg = rest.length ? safeDecode(rest.join("/")) : undefined;
  return { id, arg };
}

export const href = (id: RouteId, arg?: string) => `#${id}${arg ? "/" + encodeURIComponent(arg) : ""}`;

export function navigate(id: RouteId, arg?: string, replace = false) {
  const next = href(id, arg);
  if (replace) {
    history.replaceState(null, "", next);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  } else location.hash = next;
}

/** The current route; `fallback` is used while the hash is empty or unknown. */
export function useRoute(fallback: Route): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(location.hash) ?? fallback);
  useEffect(() => {
    const sync = () => setRoute(parseHash(location.hash) ?? fallback);
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, [fallback]);
  return route;
}
