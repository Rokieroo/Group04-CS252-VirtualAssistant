import { installSampleTransport } from "../../api/backend";
import { sampleRequest } from "../../demo/sampleRequest";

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
export function previewRoute(method: string, re: RegExp, fn: Handler) {
  routes.push({ method: method.toUpperCase(), re, fn });
}

const STATE_KEY = "pathly.night.preview";
/** Small sessionStorage store for preview-only state (uploaded courses, flags…). */
export const previewState = {
  read<T>(key: string, fallback: T): T {
    try {
      const all = JSON.parse(sessionStorage.getItem(STATE_KEY) || "{}");
      return key in all ? (all[key] as T) : fallback;
    } catch {
      return fallback;
    }
  },
  write(key: string, value: unknown) {
    try {
      const all = JSON.parse(sessionStorage.getItem(STATE_KEY) || "{}");
      all[key] = value;
      sessionStorage.setItem(STATE_KEY, JSON.stringify(all));
    } catch {
      /* storage blocked: preview state lasts for this page only */
    }
  },
  reset() {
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
  for (const r of routes) {
    if (r.method !== method) continue;
    const match = path.match(r.re);
    if (!match) continue;
    const res = await r.fn({ method, path, match, body, url });
    if (res) return res;
  }
  // A fresh preview has no recorded course until the learner uploads one.
  if (isFreshPreview() && method === "GET" && path === "/courses") return Response.json(previewState.read("courses", []));
  return sampleRequest(input, init);
}

export function installPreview() {
  if (new URLSearchParams(location.search).has("fresh")) {
    previewState.reset();
    previewState.write("fresh", true);
  }
  installSampleTransport(previewTransport, true);
}
