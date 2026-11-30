// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { WeeklySummary } from "./WeeklySummary";
import Workspace from "../Workspace";
import { json, pending, stubFetch } from "../test/fetchStub";
import type { Report } from "../api";

// Synthetic API contract fixture: a week with nothing recorded.
const emptyWeek: Report = {
  start_date: "2026-11-23",
  end_date: "2026-11-29",
  total_tasks: 0,
  completed_tasks: 0,
  planned_minutes: 0,
  completed_minutes: 0,
  missed_sessions: 0,
  completion_percent: 0,
  review_count: 0,
  reminder_enabled: true,
};
const user = { id: "u", name: "Mai", timezone: "Asia/Ho_Chi_Minh", personality: "warm" };

describe("WeeklySummary states (#165, UC-16)", () => {
  beforeEach(() => sessionStorage.setItem("pathly.session", "fixture-token"));
  afterEach(() => {
    cleanup();
    sessionStorage.clear();
    vi.unstubAllGlobals();
  });

  it("says when the week has no activity instead of showing zeroes alone", () => {
    render(
      <WeeklySummary
        report={emptyWeek}
        goals={[]}
        onGoal={() => {}}
        onAvailability={() => {}}
        onReminder={() => {}}
      />,
    );
    expect(screen.getByText("No study activity recorded this week yet.")).toBeTruthy();
    expect(screen.getAllByText("No stages yet.")).toHaveLength(2);
  });

  it("shows loading while the workspace and report load", () => {
    stubFetch(() => pending());
    render(<Workspace />);
    expect(screen.getByText("Loading weekly summary…")).toBeTruthy();
  });

  it("reports a failed weekly report and recovers on retry", async () => {
    let down = true;
    stubFetch((path) => {
      if (path === "/api/v1/reports/weekly")
        return down ? json({ detail: "Report unavailable" }, 503) : json(emptyWeek);
      if (path === "/api/v1/me") return json(user);
      return json([]);
    });
    render(<Workspace />);
    expect((await screen.findByRole("alert")).textContent).toContain("Report unavailable");
    expect(await screen.findByText("Mai's workspace")).toBeTruthy();
    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry weekly summary" }));
    expect(await screen.findByRole("region", { name: "Weekly summary" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
