import { installSampleTransport } from "../../api/backend";

/**
 * Preview data for the Night UI when no backend is configured (VITE_BACKEND_MODE ≠ api).
 *
 * Every screen talks to the real API functions in src/api. In preview those requests go to
 * this transport: first to routes registered here by screens (for endpoints the recording
 * does not cover, such as the course workspace or the program map), then to the recorded
 * sample course (src/demo-data/course.json via sampleRequest).
 *
 * `?fresh=1` starts the preview with no courses, to show the first-run flow.
 */
type Handler = (ctx: {
  method: string;
  path: string;
  match: RegExpMatchArray;
  body: Record<string, unknown> | FormData | null;
  url: URL;
}) => Response | Promise<Response> | undefined;

const routes: { method: string; re: RegExp; fn: Handler }[] = [];

/** Serve `method path` (path after /api/v1, e.g. /program-map) in preview. First match wins. */
/** The recorded sample course, loaded on first use so a live (api) build never downloads it. */
export const recordedRequest = async (url: string, init?: RequestInit) =>
  (await import("../../demo/sampleRequest")).sampleRequest(url, init);

export function previewRoute(method: string, re: RegExp, fn: Handler) {
  routes.push({ method: method.toUpperCase(), re, fn });
}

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

async function previewTransport(input: string, init: RequestInit = {}): Promise<Response> {
  const url = new URL(input, location.origin);
  const path = url.pathname.split("/api/v1")[1] ?? url.pathname;
  const method = (init.method || "GET").toUpperCase();
  let body: Record<string, unknown> | FormData | null = null;
  if (init.body instanceof FormData) body = init.body;
  else if (typeof init.body === "string") {
    try {
      body = JSON.parse(init.body);
    } catch {
      body = null;
    }
  }
  const res = await answer(input, init, { method, path, body, url });
  return method === "GET" && ROADMAP_READ.test(path) ? withStageStatus(res) : res;
}

async function answer(
  input: string,
  init: RequestInit,
  req: { method: string; path: string; body: Record<string, unknown> | FormData | null; url: URL },
): Promise<Response> {
  for (const r of routes) {
    if (r.method !== req.method) continue;
    const match = req.path.match(r.re);
    if (!match) continue;
    const res = await r.fn({ ...req, match });
    if (res) return res;
  }
  // A fresh preview has no recorded course until the learner uploads one.
  if (isFreshPreview() && req.method === "GET" && req.path === "/courses") return Response.json(previewState.read("courses", []));
  return recordedRequest(input, init);
}

/** Roadmap and graph reads: they show the stage statuses the Stage page saved in this tab. */
const ROADMAP_READ = /^\/(courses\/[^/]+\/roadmaps|roadmaps\/[^/]+(\/graph)?)$/;

async function withStageStatus(res: Response): Promise<Response> {
  const status = previewState.read<Record<string, string>>("stage.status", {});
  if (!res.ok || Object.keys(status).length === 0) return res;
  const data: unknown = await res.clone().json().catch(() => undefined);
  if (data === undefined) return res;
  const patch = (map: unknown) => {
    const nodes = (map as { nodes?: { id: string; status?: string; stage_status?: string }[] } | null)?.nodes;
    nodes?.forEach((n) => {
      // The graph route carries the saved stage status separately, like the server's.
      if (status[n.id]) n.status = n.stage_status = status[n.id];
    });
  };
  if (Array.isArray(data)) data.forEach(patch);
  else patch(data);
  return Response.json(data, { status: res.status, headers: res.headers });
}

/**
 * Registers every screen's preview routes, then serves requests from them. The route modules
 * load only here, so a live (api) build neither downloads nor runs them.
 */
export async function installPreview() {
  if (new URLSearchParams(location.search).has("fresh")) {
    previewState.reset();
    previewState.write("fresh", true);
  }
  await Promise.all([
    import("../screens/account/preview"),
    import("../screens/entry/preview"),
    import("../screens/graph/preview"),
    import("../screens/plan/preview"),
    import("../screens/program/preview"),
    import("../screens/roadmap/preview"),
    import("../screens/stage/preview"),
  ]);
  installSampleTransport(previewTransport, true);
}
