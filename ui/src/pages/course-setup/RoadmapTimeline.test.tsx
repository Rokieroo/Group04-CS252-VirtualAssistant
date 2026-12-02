// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import type { RoadmapDraft } from "../../api/core";
import { RoadmapTimeline } from "./RoadmapTimeline";

afterEach(cleanup);

const roadmap: RoadmapDraft = {
  id: "rm",
  nodes: [
    {
      id: "a",
      roadmap_id: "rm",
      type: "topic",
      kind: "topic",
      title: "Recursion",
      week: 1,
      duration_minutes: 60,
      est_minutes: 60,
      due_at: null,
      covers: [],
    },
  ],
  edges: [],
  overloaded_weeks: [],
};

it("closes a week's details from the week card or the Close button (#292)", async () => {
  render(<RoadmapTimeline roadmap={roadmap} draft={null} weekly={300} onWeeklyChange={() => {}} />);
  const week = screen.getByRole("button", { name: /Week 1/ });
  await userEvent.click(week);
  expect(screen.getByRole("region", { name: "Week 1 details" })).toBeTruthy();
  await userEvent.click(week);
  expect(screen.queryByRole("region", { name: "Week 1 details" })).toBeNull();
  await userEvent.click(week);
  await userEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("region", { name: "Week 1 details" })).toBeNull();
});

it("says a weekly study time above a whole week is not accepted (#292)", () => {
  render(<RoadmapTimeline roadmap={roadmap} draft={null} weekly={99999} onWeeklyChange={() => {}} />);
  const input = screen.getByLabelText("Weekly study time (minutes)");
  expect(input.getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByText(/a week has 10,080/).id).toBe(input.getAttribute("aria-describedby"));
});
