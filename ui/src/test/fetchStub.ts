import { vi } from "vitest";

type Handler = (
  path: string,
  init: RequestInit,
) => Response | Promise<Response> | undefined;

export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

/** A reply that never settles, to hold a screen in its loading state. */
export const pending = () => new Promise<Response>(() => {});

/** Answer fetch by URL path, e.g. "/api/v1/me/library"; unmatched paths get a 404. */
export function stubFetch(handler: Handler) {
  const fetch = vi.fn(
    async (url: string, init: RequestInit = {}) =>
      (await handler(new URL(url).pathname, init)) ??
      json({ detail: "Not found" }, 404),
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
