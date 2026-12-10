// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { useMina } from "../../shell/mina";
import { renderNight } from "../../test/renderNight";
import Catalog from "./Catalog";
import Costs from "./Costs";
import Mina from "./mina/Mina";
import Settings from "./Settings";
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
      if (p === "/admin/catalog/review-queue") return { resources: [queueItem("a", "Alpha notes"), queueItem("b", "Beta video"), queueItem("c", "Mirror", true)] };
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
    api: (_m, p) => (p === "/me" ? adult : p === "/courses" ? [] : p === "/admin/costs" ? Response.json({ detail: "boom" }, { status: 500 }) : undefined),
  });
  expect(await screen.findAllByRole("button", { name: "Retry" })).toBeTruthy();
});
