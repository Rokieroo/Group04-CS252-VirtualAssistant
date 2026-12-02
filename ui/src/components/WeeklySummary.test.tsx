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

  it("renders activity stats, milestone/review links, goal selector, availability, and reminder toggle (#295)", () => {
    const onGoal = vi.fn();
    const onAvailability = vi.fn();
    const onReminder = vi.fn();
    const activeReport: Report = {
      ...emptyWeek,
      total_tasks: 4,
      completed_tasks: 3,
      planned_minutes: 240,
      completed_minutes: 180,
      completed_nodes: 3,
      overdue_nodes: 1,
      review_count: 5,
      reminder_due: true,
      reminder_enabled: false,
      next_week_deadline: "2026-12-06T23:59:59Z",
      upcoming_milestones: [{ id: "m1", title: "Midterm", roadmap_id: "rm-1" }],
      review_nodes: [{ id: "n2", title: "Limits", roadmap_id: "rm-1" }],
    };

    render(
      <WeeklySummary
        report={activeReport}
        goals={[
          { id: "g-in", title: "Finish limits", description: "", due_at: "2026-12-03T12:00:00Z" },
          { id: "g-late", title: "Too far out", description: "", due_at: "2026-12-20T12:00:00Z" },
        ]}
        onGoal={onGoal}
        onAvailability={onAvailability}
        onReminder={onReminder}
      />,
    );

    expect(screen.getByRole("status").textContent).toContain("review your study week");
    expect(screen.getByText(/3 stages completed · 1 stages overdue · 5 reviews\./)).toBeTruthy();
    expect(screen.getByText(/180 \/ 240 planned minutes\./)).toBeTruthy();

    const midtermLink = screen.getByRole("link", { name: "Midterm" });
    expect(midtermLink.getAttribute("href")).toContain("kg_roadmap=rm-1");
    expect(midtermLink.getAttribute("href")).toContain("kg_node=m1");
    expect(screen.getByRole("link", { name: "Limits" }).getAttribute("href")).toContain("kg_node=n2");

    // Out-of-window goal is filtered out; selecting an in-window goal pre-fills Goal name
    expect(screen.queryByRole("option", { name: "Too far out" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Next week's goal"), { target: { value: "g-in" } });
    const titleInput = screen.getByLabelText("Goal name") as HTMLInputElement;
    expect(titleInput.value).toBe("Finish limits");

    fireEvent.change(titleInput, { target: { value: "  Revised goal  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save goal" }));
    expect(onGoal).toHaveBeenCalledWith("g-in", "Revised goal", expect.any(HTMLFormElement));

    fireEvent.click(screen.getByRole("button", { name: "Adjust availability" }));
    expect(onAvailability).toHaveBeenCalledOnce();

    const reminderBtn = screen.getByRole("button", { name: /Sunday 7:00 PM summary reminder/ });
    expect(reminderBtn.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(reminderBtn);
    expect(onReminder).toHaveBeenCalledWith(true);
  });
});
