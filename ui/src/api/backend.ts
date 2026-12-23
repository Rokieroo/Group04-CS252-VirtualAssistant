/** The real backend (src/assistant/backend) for sign-in and course materials.
 * On when VITE_BACKEND_MODE=api; otherwise the demo mocks run with no server. */
export const backendEnabled = import.meta.env.VITE_BACKEND_MODE === "api";

export const API_ORIGIN = String(
  import.meta.env.VITE_API_URL || "http://127.0.0.1:8000",
).replace(/\/$/, "");
const BASE = API_ORIGIN + "/api/v1";
const SESSION = "pathly.session"; // shared with Workspace, so one sign-in serves both

type Transport = (url: string, init?: RequestInit) => Promise<Response>;
let sampleTransport: Transport | undefined;
let sampleAuthenticated = false;
// Overrides storage until a storage write or removal succeeds (storage may be blocked or full).
let memoryToken: string | undefined;
// True once this tab has seen the token in localStorage, so a missing key there means another
// tab signed out rather than localStorage being unavailable (#529). Kept beside this tab's copy of
// the token, so a tab the browser discards and reloads still knows (#638).
const SHARED = SESSION + ".shared";
let shared = false;
try {
  shared = sessionStorage.getItem(SHARED) !== null;
} catch {
  /* sessionStorage unavailable or blocked */
}
function setShared(value: boolean) {
  shared = value;
  try {
    if (value) sessionStorage.setItem(SHARED, "1");
    else sessionStorage.removeItem(SHARED);
  } catch {
    /* sessionStorage unavailable or blocked */
  }
}
/** Fired when a 401 ends the current session, so the app shell can sign out. */
export const SESSION_ENDED = "pathly:session-ended";

export function installSampleTransport(
  transport?: Transport,
  authenticated = Boolean(transport),
) {
  sampleTransport = transport;
  sampleAuthenticated = authenticated;
}

export function apiFetch(url: string, init?: RequestInit) {
  return sampleTransport ? sampleTransport(url, init) : fetch(url, init);
}

export const session = {
  /** Reconcile on wake or storage events without signing out a tab-only session (#638). */
  readShared(fallback: () => string | null): string | null {
    try {
      if (typeof localStorage !== "undefined") {
        const token = localStorage.getItem(SESSION);
        return token || shared ? token : session.get();
      }
    } catch {
      /* localStorage unavailable or blocked */
    }
    return fallback();
  },
  get(): string {
    if (sampleAuthenticated) return "sample-session";
    if (sampleTransport) return "";
    if (memoryToken !== undefined) return memoryToken;
    // The shared (localStorage) sign-in wins over this tab's copy: a tab that slept or was
    // discarded while another tab signed in again still holds the old token, and its 401 would
    // otherwise clear the new sign-in and sign every tab out (#529).
    try {
      if (typeof localStorage !== "undefined") {
        const l = localStorage.getItem(SESSION);
        if (l) {
          if (!shared) setShared(true);
          try {
            if (typeof sessionStorage !== "undefined") sessionStorage.setItem(SESSION, l);
          } catch {
            /* ignore */
          }
          return l;
        }
        if (shared) {
          try {
            if (typeof sessionStorage !== "undefined") sessionStorage.removeItem(SESSION);
          } catch {
            /* ignore */
          }
          return "";
        }
      }
    } catch {
      /* ignore */
    }
    try {
      const s = typeof sessionStorage !== "undefined" ? sessionStorage.getItem(SESSION) : null;
      if (s) return s;
    } catch {
      /* ignore */
    }
    return "";
  },
  set(token: string) {
    if (sampleTransport) return;
    memoryToken = token;
    let sessionStored = false;
    let localStored = false;
    try {
      if (typeof sessionStorage !== "undefined") {
        sessionStorage.setItem(SESSION, token);
        sessionStored = true;
      }
    } catch {
      /* memory-only session */
    }
    try {
      if (typeof localStorage !== "undefined") {
        localStorage.setItem(SESSION, token);
        localStored = true;
        if (typeof sessionStorage === "undefined") sessionStored = true;
      }
    } catch {
      // Storage is full: an older sign-in left there would win over this one.
      try {
        localStorage.removeItem(SESSION);
      } catch {
        /* localStorage blocked */
      }
    }
    setShared(localStored);
    if (sessionStored) memoryToken = undefined;
  },
  /** Update only this tab's copy when mirroring a change made in another tab (#529). */
  setLocal(token: string | null) {
    if (sampleTransport) return;
    memoryToken = token ?? "";
    setShared(true);
    try {
      if (typeof sessionStorage !== "undefined") {
        if (token) sessionStorage.setItem(SESSION, token);
        else sessionStorage.removeItem(SESSION);
        memoryToken = undefined;
      }
    } catch {
      /* memory-only session */
    }
  },
  clear() {
    if (sampleTransport) return;
    memoryToken = "";
    let sessionCleared = false;
    try {
      if (typeof sessionStorage !== "undefined") {
        sessionStorage.removeItem(SESSION);
        sessionCleared = true;
      }
    } catch {
      /* memory-only session */
    }
    try {
      if (typeof localStorage !== "undefined") {
        localStorage.removeItem(SESSION);
        if (typeof sessionStorage === "undefined") sessionCleared = true;
      }
    } catch {
      /* ignore */
    }
    if (sessionCleared) {
      memoryToken = undefined;
      setShared(false);
    }
  },
};

/** `code` is the backend's `detail`, e.g. "not_pdf" or "concepts_unavailable". */
export class BackendError extends Error {
  constructor(
    public status: number,
    public code: string,
    public detail?: { code?: string; path?: string[] },
  ) {
    super(
      status === 0
        ? "Cannot reach Pathly. Check your connection and try again."
        : status === 401
          ? "Your session has ended. Please sign in again."
          : code,
    );
  }
}

/** What to show for a caught error: its message, never `String(e)`'s "Error: " prefix. */
export function errorMessage(
  e: unknown,
  fallback = "Something went wrong. Please try again.",
): string {
  return e instanceof Error && e.message ? e.message : fallback;
}

/** FastAPI's `detail`: a code string, or a 422's list of validation messages. */
export async function errorDetail(response: Response): Promise<string> {
  const body = await response.json().catch(() => ({}));
  return typeof body.detail === "string"
    ? body.detail
    : Array.isArray(body.detail)
      ? body.detail.map((d: { msg: string }) => d.msg).join("; ")
      : `Request failed (${response.status})`;
}

/** No timeout: concept extraction can take minutes while the AI works. */
export async function call<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const token = session.get();
  const json = typeof init.body === "string";
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(json ? { "Content-Type": "application/json" } : {}),
  };
  if (init.headers) {
    // Merge case-insensitively so custom headers cannot create duplicate keys (e.g. Content-Type + content-type).
    const existingByLower = new Map(
      Object.keys(headers).map((key) => [key.toLowerCase(), key]),
    );
    new Headers(init.headers).forEach((value, name) => {
      const canonical = existingByLower.get(name.toLowerCase());
      if (canonical) delete headers[canonical];
      headers[name] = value;
    });
  }
  if (token) {
    for (const key of Object.keys(headers)) {
      if (key.toLowerCase() === "authorization") delete headers[key];
    }
    headers.Authorization = `Bearer ${token}`;
  }
  let response: Response;
  try {
    response = await apiFetch(BASE + path, {
      ...init,
      headers,
    });
  } catch {
    throw new BackendError(0, "unreachable");
  }
  if (!response.ok) {
    const code = await errorDetail(response.clone());
    const body = await response.json().catch(() => ({}));
    // A late 401 for an older token must not end the session that replaced it.
    if (response.status === 401 && token && !sampleTransport && session.get() === token) {
      session.clear();
      globalThis.dispatchEvent?.(new Event(SESSION_ENDED));
    }
    throw new BackendError(
      response.status,
      code,
      body.detail &&
        !Array.isArray(body.detail) &&
        typeof body.detail === "object"
        ? body.detail
        : undefined,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}
