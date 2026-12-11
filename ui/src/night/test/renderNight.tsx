import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { installSampleTransport } from "../../api/backend";
import { AppDataProvider } from "../data/AppData";
import { LivingGraphProvider } from "../graph/LivingGraph";
import { MinaProvider } from "../shell/mina";
import { Shell } from "../shell/Shell";
import { ToastProvider } from "../ui/kit";
import type { RouteId } from "../router";

/**
 * Render a Night screen with every provider, answering API calls with `api(method, path, body)`
 * (path after /api/v1). Unanswered calls get a 404. Signed in as a sample learner.
 *
 *   renderNight(<Stage arg="n1" />, { route: "stage", api: (m, p) => p === "/me" ? me : undefined })
 */
export function renderNight(
  ui: ReactElement,
  {
    api = () => undefined,
    route = "courses",
  }: { api?: (method: string, path: string, body: unknown) => unknown; route?: RouteId } = {},
) {
  installSampleTransport(async (url, init = {}) => {
    const path = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const method = (init.method || "GET").toUpperCase();
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body ?? null;
    const out = await api(method, path, body);
    if (out instanceof Response) return out;
    return out === undefined ? Response.json({ detail: "not_found" }, { status: 404 }) : Response.json(out);
  }, true);
  if (typeof window.matchMedia !== "function")
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  return render(
    <AppDataProvider>
      <LivingGraphProvider>
        <MinaProvider>
          <ToastProvider>
            <Shell route={route} roadmapHref="#roadmap" exploreAllowed={false}>
              {ui}
            </Shell>
          </ToastProvider>
        </MinaProvider>
      </LivingGraphProvider>
    </AppDataProvider>,
  );
}
