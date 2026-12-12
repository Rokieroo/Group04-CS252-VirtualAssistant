// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useMina } from "../../shell/mina";
import { renderNight } from "../../test/renderNight";
import Catalog from "./Catalog";
import Costs from "./Costs";
import Mina from "./mina/Mina";
import Settings from "./Settings";
import { installSampleTransport } from "../../../api/backend";
import { fetchCatalogReviewQueue, rejectCatalogResource } from "../../../api/catalog";
import { installPreview, previewState } from "../../data/preview";
import { ACCENT_KEY } from "./accent";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("style");
  Element.prototype.scrollIntoView ??= () => {};
});

const adult = { id: "u1", name: "Minh Anh", email: "minh@example.edu", account_level: "university", birth_year: 2000, personality: "warm", role: "student", companion_mode: "buddy", timezone: "UTC" };
const status = (access: string) => ({ mode: "buddy", personality: "warm", girlfriend_access: access, daily_minutes_used: 0, daily_limit_minutes: 15, daily_limit_reached: false, daily_goal_met: false, streak_days: 0, triggers: [] });

function minaApi(user: Record<string, unknown>, access: string, log: string[] = []) {
  return (m: string, p: string, body: unknown) => {
    if (p === "/me") return user;
    if (p === "/courses") return [];
    if (p === "/ai/messages") return [];
    if (p === "/ai/status") return status(access);
    if (m === "POST" && p === "/ai/chat") {
      log.push(String((body as { message: string }).message));
      return { reply: "Sure!", provider: "llm", fallback_reason: null, safety_flag: false };
    }
    return undefined;
  };
}

async function openMina() {
  fireEvent.click(await screen.findByRole("button", { name: "Open Mina" }));
  return within(await screen.findByRole("group", { name: "Mina mode" }));
}

it("hides girlfriend mode when the account is not allowed", async () => {
  renderNight(<Mina />, { api: minaApi({ ...adult, girlfriend_access: "hidden" }, "hidden") });
  const modes = await openMina();
  expect(modes.getByRole("button", { name: /Study buddy/ })).toBeTruthy();
  expect(modes.getByRole("button", { name: /Mentor/ })).toBeTruthy();
  expect(modes.queryByRole("button", { name: /Girlfriend/ })).toBeNull();
});

it("never shows girlfriend mode to K-12 or under-18 accounts, even if the server says available", async () => {
  const year = new Date().getFullYear();
  renderNight(<Mina />, { api: minaApi({ ...adult, birth_year: year - 16, girlfriend_access: "available" }, "available") });
  const modes = await openMina();
  expect(modes.queryByRole("button", { name: /Girlfriend/ })).toBeNull();
  cleanup();
  renderNight(<Mina />, { api: minaApi({ ...adult, account_level: "k12", girlfriend_access: "available" }, "available") });
  fireEvent.click(await screen.findByRole("button", { name: "Mở Mina" }));
  const vi = within(await screen.findByRole("group", { name: "Chế độ của Mina" }));
  expect(vi.getByRole("button", { name: /Bạn học/ })).toBeTruthy();
  expect(vi.queryByRole("button", { name: /Girlfriend/ })).toBeNull();
});

it("shows girlfriend mode to a verified adult", async () => {
  renderNight(<Mina />, { api: minaApi({ ...adult, girlfriend_access: "available" }, "available") });
  const modes = await openMina();
  expect(modes.getByRole("button", { name: /Girlfriend/ })).toBeTruthy();
});

function Opener() {
  const mina = useMina();
  return (
    <button type="button" onClick={() => mina.open({ topic: "Merge sort", prompt: "Explain merge sort" })}>
      ask
    </button>
  );
}

it("sends a screen's prompt once per request", async () => {
  const sent: string[] = [];
  renderNight(
    <>
      <Mina />
      <Opener />
    </>,
    { api: minaApi({ ...adult, girlfriend_access: "hidden" }, "hidden", sent) },
  );
  fireEvent.click(await screen.findByRole("button", { name: "ask" }));
  expect(await screen.findByText("Sure!")).toBeTruthy();
  expect(sent).toEqual(["Explain merge sort"]);
  // Minimise and reopen from the launcher: nothing is sent again.
  fireEvent.click(screen.getAllByRole("button", { name: "Minimise Mina" })[0]);
  fireEvent.click(await screen.findByRole("button", { name: "Open Mina" }));
  await new Promise((r) => setTimeout(r, 50));
  expect(sent).toEqual(["Explain merge sort"]);
  // A new request with the same text is sent again.
  fireEvent.click(screen.getByRole("button", { name: "ask" }));
  await waitFor(() => expect(sent).toEqual(["Explain merge sort", "Explain merge sort"]));
});

it("saves study time and the weekly reminder, and applies the accent", async () => {
  const patches: unknown[] = [];
  let prefs = { guide_enabled: true, weekly_reminder: true };
  renderNight(<Settings />, {
    route: "settings",
    api: (m, p, body) => {
      if (p === "/me") return adult;
      if (p === "/courses") return [];
      if (p === "/me/learning-preferences") {
        if (m === "PATCH") {
          patches.push(body);
          prefs = { ...prefs, ...(body as object) };
        }
        return prefs;
      }
      return undefined;
    },
  });
  const weekly = await screen.findByRole("slider", { name: "Free hours per week" });
  fireEvent.change(weekly, { target: { value: "10" } });
  fireEvent.click(screen.getByRole("button", { name: "Save study time" }));
  await waitFor(() => expect(patches).toContainEqual({ weekly_hours: 10, max_daily_minutes: 120 }));

  const reminder = await screen.findByRole("switch", { name: "Weekly messages" });
  await waitFor(() => expect(reminder.getAttribute("aria-checked")).toBe("true"));
  fireEvent.click(reminder);
  await waitFor(() => expect(patches).toContainEqual({ weekly_reminder: false }));
  await waitFor(() => expect(reminder.getAttribute("aria-checked")).toBe("false"));

  fireEvent.click(screen.getByRole("button", { name: "Ocean" }));
  expect(localStorage.getItem(ACCENT_KEY)).toBe("ocean");
  expect(document.documentElement.style.getPropertyValue("--violet")).toBe("#3b82f6");
  expect(screen.getByRole("button", { name: "Ocean" }).getAttribute("aria-pressed")).toBe("true");
  expect(await screen.findByText("minh@example.edu")).toBeTruthy();
});

it("saves Mina's personality from Settings", async () => {
  const patches: unknown[] = [];
  renderNight(<Settings />, {
    route: "settings",
    api: (m, p, body) => {
      if (p === "/me" && m === "PATCH") {
        patches.push(body);
        return { ...adult, ...(body as object) };
      }
      if (p === "/me") return adult;
      if (p === "/courses") return [];
      if (p === "/me/learning-preferences") return { guide_enabled: true, weekly_reminder: false };
      return undefined;
    },
  });
  const group = within(await screen.findByRole("radiogroup", { name: "Mina's personality" }));
  fireEvent.click(group.getByRole("radio", { name: "Direct" }));
  await waitFor(() => expect(patches).toContainEqual({ personality: "direct" }));
  const modes = within(screen.getByRole("radiogroup", { name: "Mina's mode" }));
  expect(modes.queryByRole("radio", { name: /Girlfriend/ })).toBeNull();
});

it("says study time is kept on this device only when the server ignores it, and fails when the browser can't store it", async () => {
  renderNight(<Settings />, {
    route: "settings",
    api: (_m, p) => {
      if (p === "/me") return adult;
      if (p === "/courses") return [];
      // The live endpoint drops weekly_hours / max_daily_minutes (#428).
      if (p === "/me/learning-preferences") return { guide_enabled: true, weekly_reminder: true };
      return undefined;
    },
  });
  const weekly = await screen.findByRole("slider", { name: "Free hours per week" });
  fireEvent.change(weekly, { target: { value: "10" } });
  fireEvent.click(screen.getByRole("button", { name: "Save study time" }));
  expect(await screen.findByText(/saved on this device only/)).toBeTruthy();
  expect(JSON.parse(localStorage.getItem("pathly.night.studyTime")!)).toMatchObject({ weeklyHours: 10 });

  const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("full", "QuotaExceededError");
  });
  try {
    fireEvent.change(weekly, { target: { value: "12" } });
    fireEvent.click(screen.getByRole("button", { name: "Save study time" }));
    expect(await screen.findByText(/couldn't store your study time/)).toBeTruthy();
  } finally {
    setItem.mockRestore();
  }
});

const queueItem = (id: string, title: string, fail = false) => ({
  id,
  title,
  url: `https://example.edu/${id}`,
  provider: "mit_ocw",
  license: "CC-BY-4.0",
  verification_status: "pending",
  checks: [{ check: "robots_and_domain", result: fail ? "fail" : "pass", reason: "ok", checked_at: "2026-12-01T00:00:00Z" }],
});

it("approves with V and rejects with R on the focused row", async () => {
  const calls: string[] = [];
  renderNight(<Catalog />, {
    route: "catalog",
    api: (m, p) => {
      if (p === "/me") return { ...adult, role: "admin" };
      if (p === "/courses") return [];
      // Decided sources leave the server's queue.
      if (p === "/admin/catalog/review-queue")
        return { resources: [queueItem("a", "Alpha notes"), queueItem("b", "Beta video"), queueItem("c", "Mirror", true)].filter((r) => !calls.some((c) => c.includes(`/${r.id}:`))) };
      if (p === "/admin/catalog/health") return { days: 7, insufficient_nodes: 0, gaps: [], resources: { verified: 10, rejected: 2 }, connectors: [{ connector: "openstax", runs: 4, errors: 2, created: 0, last_run_at: null, last_error: "timeout" }], dead_links: 0, dead: [], gap_runs: [] };
      if (p === "/admin/catalog/exercise-pointers") return [];
      if (m === "POST" && p.startsWith("/admin/catalog/resources/")) {
        calls.push(p);
        return { id: "x", verification_status: "ok", license: null };
      }
      return undefined;
    },
  });
  expect(await screen.findByText(/openstax connector failed 2 of 4 runs/)).toBeTruthy();
  const alpha = (await screen.findByText("Alpha notes")).closest("tr")!;
  alpha.focus();
  fireEvent.keyDown(alpha, { key: "v" });
  await waitFor(() => expect(calls).toEqual(["/admin/catalog/resources/a:verify"]));
  await waitFor(() => expect(screen.queryByText("Alpha notes")).toBeNull());
  const beta = screen.getByText("Beta video").closest("tr")!;
  fireEvent.keyDown(beta, { key: "R" });
  await waitFor(() => expect(calls).toEqual(["/admin/catalog/resources/a:verify", "/admin/catalog/resources/b:reject"]));
  // A source that fails a check can't be approved.
  const mirror = (await screen.findByText("Mirror")).closest("tr")!;
  fireEvent.keyDown(mirror, { key: "v" });
  await new Promise((r) => setTimeout(r, 20));
  expect(calls).toHaveLength(2);
  fireEvent.keyDown(mirror, { key: "r" });
  expect(await screen.findByText("Queue is clear")).toBeTruthy();
});

it("fetches the next batch of the review queue before saying it is clear", async () => {
  const decided: string[] = [];
  const queueCalls: string[] = [];
  // The server sends at most `limit` rows: here a batch of one, with a second source behind it.
  const waiting = [queueItem("a", "Alpha notes"), queueItem("b", "Beta video")];
  renderNight(<Catalog />, {
    route: "catalog",
    api: (m, p) => {
      if (p === "/me") return { ...adult, role: "admin" };
      if (p === "/courses") return [];
      if (p === "/admin/catalog/review-queue") {
        queueCalls.push(p);
        return { resources: waiting.filter((r) => !decided.includes(r.id)).slice(0, 1) };
      }
      if (p === "/admin/catalog/health") return { days: 7, insufficient_nodes: 0, gaps: [], resources: { verified: 0, rejected: 0 }, connectors: [], dead_links: 0, dead: [], gap_runs: [] };
      if (p === "/admin/catalog/exercise-pointers") return [];
      if (m === "POST" && p.startsWith("/admin/catalog/resources/")) {
        decided.push(p.split("/").pop()!.split(":")[0]);
        return { id: "x", verification_status: "ok", license: null };
      }
      return undefined;
    },
  });
  const alpha = (await screen.findByText("Alpha notes")).closest("tr")!;
  fireEvent.keyDown(alpha, { key: "r" });
  const beta = (await screen.findByText("Beta video")).closest("tr")!;
  expect(screen.queryByText("Queue is clear")).toBeNull();
  // The keyboard lands on the next batch's first row, so V/R keep working.
  await waitFor(() => expect(document.activeElement).toBe(beta));
  fireEvent.keyDown(beta, { key: "r" });
  expect(await screen.findByText("Queue is clear")).toBeTruthy();
  expect(decided).toEqual(["a", "b"]);
  expect(queueCalls).toHaveLength(3);
});

it("renders costs per day, feature and provider with catalog health", async () => {
  renderNight(<Costs />, {
    route: "costs",
    api: (_m, p) => {
      if (p === "/me") return { ...adult, role: "admin" };
      if (p === "/courses") return [];
      if (p === "/admin/costs")
        return {
          days: 7,
          since: "2026-12-04T00:00:00Z",
          totals: { searches: 100, cache_hits: 60, llm_calls: 200, llm_calls_today: 12, llm_cost_usd: 3, search_cost_usd: 1, cost_usd: 4, cost_per_search_usd: 0.04 },
          nodes: [{ node_id: "n1", node_title: "Merge sort", searches: 40, cache_hits: 20, llm_calls: 80, llm_cost_usd: 1, search_cost_usd: 0.5, cost_usd: 1.5, last_search_at: "2026-12-09T00:00:00Z" }],
          providers: [{ provider: "youtube", calls: 50, errors: 15, calls_today: 4, error_rate: 0.3, avg_latency_ms: 300, p95_latency_ms: 900, max_latency_ms: 1200, cost_usd: 0.4 }],
          daily: [{ day: "2026-12-09", searches: 30, cost_usd: 1.25 }],
          alerts: [{ provider: "youtube", calls: 10, errors: 3, error_rate: 0.3 }],
        };
      if (p === "/admin/catalog/health") return { days: 7, insufficient_nodes: 3, gaps: [{ subject_id: "cs.graphs", name: "Graph theory", nodes: 3 }], resources: { verified: 5, pending: 1, stale: 0, rejected: 1 }, connectors: [], dead_links: 0, dead: [], gap_runs: [] };
      return undefined;
    },
  });
  expect(await screen.findByText("$4.00")).toBeTruthy();
  expect(screen.getByText("60%")).toBeTruthy();
  expect(screen.getByText("2026-12-09")).toBeTruthy();
  expect(screen.getByText("Merge sort")).toBeTruthy();
  expect(screen.getAllByText("youtube").length).toBeGreaterThan(0);
  expect(await screen.findByText("Graph theory")).toBeTruthy();
});

it("shows a readable error with retry when costs fail", async () => {
  renderNight(<Costs />, {
    route: "costs",
    api: (_m, p) => (p === "/me" ? { ...adult, role: "admin" } : p === "/courses" ? [] : p === "/admin/costs" ? Response.json({ detail: "boom" }, { status: 500 }) : undefined),
  });
  expect(await screen.findAllByRole("button", { name: "Retry" })).toBeTruthy();
});

it("keeps girlfriend access after a PATCH /me that omits it, and restores the last mode when Mina comes back on", async () => {
  const patches: unknown[] = [];
  let me: Record<string, unknown> = { ...adult, companion_mode: "mentor", girlfriend_access: "available" };
  renderNight(<Settings />, {
    route: "settings",
    api: (m, p, body) => {
      if (p === "/me" && m === "PATCH") {
        patches.push(body);
        // UserOut: no girlfriend_access.
        const { girlfriend_access: _drop, ...rest } = { ...me, ...(body as object) };
        me = { ...me, ...(body as object) };
        return rest;
      }
      if (p === "/me") return me;
      if (p === "/courses") return [];
      if (p === "/me/learning-preferences") return { guide_enabled: true, weekly_reminder: true };
      return undefined;
    },
  });
  const personality = within(await screen.findByRole("radiogroup", { name: "Mina's personality" }));
  fireEvent.click(personality.getByRole("radio", { name: "Direct" }));
  await waitFor(() => expect(patches).toContainEqual({ personality: "direct" }));
  await waitFor(() => expect(within(screen.getByRole("radiogroup", { name: "Mina's mode" })).getByRole("radio", { name: /Girlfriend/ })).toBeTruthy());

  const power = screen.getByRole("switch", { name: "Mina on" });
  fireEvent.click(power);
  await waitFor(() => expect(patches).toContainEqual({ companion_mode: "off" }));
  await waitFor(() => expect(power.getAttribute("aria-checked")).toBe("false"));
  fireEvent.click(power);
  await waitFor(() => expect(patches[patches.length - 1]).toEqual({ companion_mode: "mentor" }));
});

it("does not call staff routes for a learner and shows a staff-only notice", async () => {
  const calls: string[] = [];
  const api = (_m: string, p: string) => {
    if (p.startsWith("/admin/")) calls.push(p);
    return p === "/me" ? adult : p === "/courses" ? [] : undefined;
  };
  renderNight(<Catalog />, { route: "catalog", api });
  expect(await screen.findByText("Staff only")).toBeTruthy();
  cleanup();
  renderNight(<Costs />, { route: "costs", api });
  expect(await screen.findByText("Staff only")).toBeTruthy();
  await new Promise((r) => setTimeout(r, 20));
  expect(calls).toEqual([]);
});

it("asks catalog health for at most 30 days when the 90-day cost window is picked", async () => {
  const asked: string[] = [];
  const cost = (days: number) => ({
    days,
    since: "2026-09-01T00:00:00Z",
    totals: { searches: 0, cache_hits: 0, llm_calls: 0, llm_calls_today: 0, llm_cost_usd: 0, search_cost_usd: 0, cost_usd: 0, cost_per_search_usd: 0 },
    nodes: [
      { node_id: null, node_title: "Deleted A", searches: 1, cache_hits: 0, llm_calls: 0, llm_cost_usd: 0, search_cost_usd: 0, cost_usd: 0, last_search_at: "2026-12-09T00:00:00Z" },
      { node_id: null, node_title: "Deleted B", searches: 1, cache_hits: 0, llm_calls: 0, llm_cost_usd: 0, search_cost_usd: 0, cost_usd: 0, last_search_at: "2026-12-09T00:00:00Z" },
    ],
    providers: [],
    daily: [],
    alerts: [],
  });
  const health = (days: number) => ({ days, insufficient_nodes: 0, gaps: [], resources: {}, connectors: [], dead_links: 0, dead: [], gap_runs: [] });
  renderNight(<Costs />, {
    route: "costs",
    api: (_m, p) => (p === "/me" ? { ...adult, role: "admin" } : p === "/courses" ? [] : p === "/admin/costs" ? cost(7) : p === "/admin/catalog/health" ? health(7) : undefined),
  });
  expect(await screen.findByText("Connectors (last 7 days)")).toBeTruthy();
  // renderNight drops the query string; read `days` with a transport of our own from here on.
  installSampleTransport(async (url) => {
    const u = new URL(url, "http://x");
    const p = u.pathname.split("/api/v1")[1] ?? "";
    const days = Number(u.searchParams.get("days"));
    if (p.startsWith("/admin/")) asked.push(`${p}?days=${days}`);
    if (p === "/admin/costs") return Response.json(cost(days));
    if (p === "/admin/catalog/health") return days > 30 ? Response.json({ detail: "days must be <= 30" }, { status: 422 }) : Response.json(health(days));
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);
  fireEvent.click(await screen.findByRole("radio", { name: "90 days" }));
  await waitFor(() => expect(asked).toContain("/admin/costs?days=90"));
  expect(asked).toContain("/admin/catalog/health?days=30");
  expect(asked).not.toContain("/admin/catalog/health?days=90");
  expect(await screen.findByText("Connectors (last 30 days)")).toBeTruthy();
  expect(screen.getByText("Deleted B")).toBeTruthy();
});

it("labels the backend's check names and filters by its review reason codes", async () => {
  const item = (id: string, title: string, check: string, reason: string) => ({
    id,
    title,
    url: `https://example.edu/${id}`,
    provider: "web",
    license: null,
    verification_status: "pending",
    checks: [{ check, result: "review", reason, checked_at: "2026-12-01T00:00:00Z" }],
  });
  renderNight(<Catalog />, {
    route: "catalog",
    api: (_m, p) => {
      if (p === "/me") return { ...adult, role: "admin" };
      if (p === "/courses") return [];
      if (p === "/admin/catalog/review-queue") return { resources: [item("a", "Licence item", "license", "license_unknown"), item("b", "Tags item", "metadata", "uncertain_subjects")] };
      if (p === "/admin/catalog/health") return { days: 7, insufficient_nodes: 0, gaps: [], resources: {}, connectors: [], dead_links: 0, dead: [], gap_runs: [] };
      if (p === "/admin/catalog/exercise-pointers") return [];
      return undefined;
    },
  });
  expect(await screen.findByText("Licence item")).toBeTruthy();
  expect(screen.getByText(/\? Topic tags/)).toBeTruthy();
  fireEvent.change(screen.getByRole("combobox", { name: "Review reason" }), { target: { value: "uncertain_subjects" } });
  await waitFor(() => expect(screen.queryByText("Licence item")).toBeNull());
  expect(screen.getByText("Tags item")).toBeTruthy();
});

it("lists Catalog and Costs in the rail for staff only", async () => {
  const api = (role: string) => (_m: string, p: string) => (p === "/me" ? { ...adult, role } : p === "/courses" ? [] : p === "/me/learning-preferences" ? { guide_enabled: true, weekly_reminder: true } : undefined);
  renderNight(<Settings />, { route: "settings", api: api("student") });
  const rail = await screen.findByRole("complementary", { name: "Primary" });
  await screen.findByText("Minh Anh");
  expect(rail.querySelector('[data-nav="catalog"]')).toBeNull();
  expect(rail.querySelector('[data-nav="costs"]')).toBeNull();
  cleanup();
  renderNight(<Settings />, { route: "settings", api: api("admin") });
  const staffRail = await screen.findByRole("complementary", { name: "Primary" });
  await waitFor(() => expect(staffRail.querySelector('[data-nav="catalog"]')?.getAttribute("href")).toBe("#catalog"));
  expect(staffRail.querySelector('[data-nav="costs"]')?.getAttribute("href")).toBe("#costs");
});

it("shows the AI share of each roadmap step's spend", async () => {
  renderNight(<Costs />, {
    route: "costs",
    api: (_m, p) => {
      if (p === "/me") return { ...adult, role: "admin" };
      if (p === "/courses") return [];
      if (p === "/admin/costs")
        return {
          days: 7,
          since: "2026-12-04T00:00:00Z",
          totals: { searches: 1, cache_hits: 0, llm_calls: 2, llm_calls_today: 0, llm_cost_usd: 0.75, search_cost_usd: 0.5, cost_usd: 1.25, cost_per_search_usd: 1.25 },
          nodes: [{ node_id: "n1", node_title: "Merge sort", searches: 1, cache_hits: 0, llm_calls: 2, llm_cost_usd: 0.75, search_cost_usd: 0.5, cost_usd: 1.25, last_search_at: "2026-12-09T00:00:00Z" }],
          providers: [],
          daily: [],
          alerts: [],
        };
      return undefined;
    },
  });
  const table = (await screen.findByRole("heading", { name: "Per roadmap step" })).parentElement!;
  const row = within(table).getByText("Merge sort").closest("tr")!;
  expect(within(row).getByText("$0.75")).toBeTruthy();
  expect(within(row).getByText("$1.25")).toBeTruthy();
});

const quietHealth = { days: 7, insufficient_nodes: 0, gaps: [], resources: { verified: 0, rejected: 0 }, connectors: [{ connector: "openstax", runs: 4, errors: 1, created: 0, last_run_at: null, last_error: "timeout" }], dead_links: 0, dead: [], gap_runs: [] };

it("keeps rows a refresh brought in while a decision was pending", async () => {
  let refreshed = false;
  let answer: (r: Response) => void = () => {};
  renderNight(<Catalog />, {
    route: "catalog",
    api: (m, p) => {
      if (p === "/me") return { ...adult, role: "admin" };
      if (p === "/courses") return [];
      if (p === "/admin/catalog/review-queue")
        return { resources: [queueItem("a", "Alpha notes"), queueItem("b", "Beta video"), ...(refreshed ? [queueItem("c", "Gamma slides")] : [])] };
      if (p === "/admin/catalog/health") return quietHealth;
      if (p === "/admin/catalog/exercise-pointers") return [];
      if (m === "POST" && p === "/admin/catalog/resources/a:reject") return new Promise<Response>((r) => (answer = r));
      return undefined;
    },
  });
  const alpha = (await screen.findByText("Alpha notes")).closest("tr")!;
  fireEvent.keyDown(alpha, { key: "r" });
  refreshed = true;
  fireEvent.click(screen.getByRole("button", { name: "Retry now" }));
  expect(await screen.findByText("Gamma slides")).toBeTruthy();
  answer(Response.json({ id: "a", verification_status: "rejected", license: null }));
  await waitFor(() => expect(screen.queryByText("Alpha notes")).toBeNull());
  expect(screen.getByText("Beta video")).toBeTruthy();
  expect(screen.getByText("Gamma slides")).toBeTruthy();
});

it("keeps preview catalog decisions when session storage refuses writes", async () => {
  previewState.reset();
  installPreview();
  const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("full", "QuotaExceededError");
  });
  try {
    expect((await fetchCatalogReviewQueue()).map((i) => i.id)).toContain("cat-2");
    await rejectCatalogResource("cat-2", "takedown");
    expect((await fetchCatalogReviewQueue()).map((i) => i.id)).not.toContain("cat-2");
  } finally {
    setItem.mockRestore();
    previewState.reset();
    installSampleTransport();
  }
});

it("keeps a study-time edit made while the save was pending", async () => {
  const patches: unknown[] = [];
  let fail: (r: Response) => void = () => {};
  renderNight(<Settings />, {
    route: "settings",
    api: (m, p, body) => {
      if (p === "/me") return adult;
      if (p === "/courses") return [];
      if (p === "/me/learning-preferences") {
        if (m === "PATCH") {
          patches.push(body);
          return new Promise<Response>((r) => (fail = r));
        }
        return { guide_enabled: true, weekly_reminder: true };
      }
      return undefined;
    },
  });
  const weekly = await screen.findByRole("slider", { name: "Free hours per week" });
  fireEvent.change(weekly, { target: { value: "10" } });
  fireEvent.click(screen.getByRole("button", { name: "Save study time" }));
  await waitFor(() => expect(patches).toHaveLength(1));
  fireEvent.change(weekly, { target: { value: "12" } });
  fail(Response.json({ detail: "server_error" }, { status: 500 }));
  expect(await screen.findByText(/saved on this device only/)).toBeTruthy();
  expect(JSON.parse(localStorage.getItem("pathly.night.studyTime")!)).toMatchObject({ weeklyHours: 10 });
  expect((weekly as HTMLInputElement).value).toBe("12");
  await waitFor(() => expect((screen.getByRole("button", { name: "Save study time" }) as HTMLButtonElement).disabled).toBe(false));
});
