// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import CoreApp from "./CoreApp";
import { json, stubFetch } from "./test/fetchStub";

beforeEach(() => {
  sessionStorage.setItem("pathly.session", "tok");
  history.replaceState(null, "", "/#chat");
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  window.scrollTo = () => {};
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

it("offers a retry on #chat when the profile does not load, then opens Mina", async () => {
  let meDown = true;
  const fetch = stubFetch(path => {
    if (path === "/api/v1/me")
      return meDown ? json({ detail: "Unavailable" }, 503)
        : json({ id: "u1", name: "An", email: "an@example.test", timezone: "UTC", personality: "warm",
          role: "student", account_level: "university", birth_year: 2000, companion_mode: "buddy",
          girlfriend_access: "hidden" });
    if (path === "/api/v1/ai/messages") return json([]);
    if (path === "/api/v1/ai/status") return json({ mode: "buddy", personality: "warm", girlfriend_access: "hidden",
      daily_minutes_used: 0, daily_limit_minutes: 15, daily_limit_reached: false, daily_goal_met: false,
      streak_days: 0, triggers: [] });
    if (path.startsWith("/api/v1/")) return json([]);
  });

  render(<CoreApp />);
  // Not a blank page: the learner can retry or go back.
  expect((await screen.findByRole("alert")).textContent).toMatch(/could not load your profile/);
  expect(screen.getByRole("button", { name: "Back" })).toBeTruthy();

  meDown = false;
  const before = fetch.mock.calls.filter(([u]) => String(u).endsWith("/api/v1/me")).length;
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByLabelText("Message")).toBeTruthy();
  expect(fetch.mock.calls.filter(([u]) => String(u).endsWith("/api/v1/me")).length).toBeGreaterThan(before);
  expect(screen.queryByText(/could not load your profile/)).toBeNull();
});
