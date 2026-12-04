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

it.each([99999, 25.5, 24])("says a weekly study time of %s is not accepted (#292)", (weekly) => {
  render(<RoadmapTimeline roadmap={roadmap} draft={null} weekly={weekly} onWeeklyChange={() => {}} />);
  const input = screen.getByLabelText("Weekly study time (minutes)");
  expect(input.getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByText(/a week has 10,080/).id).toBe(input.getAttribute("aria-describedby"));
});

it.each([25, 10080])("accepts a weekly study time of %s minutes", (weekly) => {
  render(<RoadmapTimeline roadmap={roadmap} draft={null} weekly={weekly} onWeeklyChange={() => {}} />);
  expect(screen.getByLabelText("Weekly study time (minutes)").getAttribute("aria-invalid")).toBe("false");
});

it.each([
  { due_at: null, week: null, expected: 13 },
  { due_at: "2026-12-18", week: null, resolved_week: 13, expected: 13 },
  { due_at: null, week: 8, expected: 8 },
  { due_at: null, week: null, expected: 53 },
])("places an assessment in week $expected in both roadmap views", async timing => {
  const topic = { ...roadmap.nodes[0], week: timing.expected === 53 ? 52 : 12 };
  const milestone = { ...topic, ...timing, id: "assessment", title: "Exam", type: "milestone" as const };
  const nodes = [topic, milestone];
  const { normalizeGraph } = await import("../../api/graph");
  const graph = normalizeGraph({ nodes: nodes.map(n => ({ ...n, est_minutes: 60 })), edges: [] });
  expect(graph.nodes.find(n => n.id === "assessment")?.week).toBe(timing.expected);
  render(<RoadmapTimeline roadmap={{ ...roadmap, nodes }} draft={null} weekly={300} onWeeklyChange={() => {}} />);
  const card = screen.getByRole("button", { name: new RegExp(`Week ${timing.expected} · Milestone`) });
  await userEvent.click(card);
  expect(screen.getByRole("region", { name: `Week ${timing.expected} details` }).textContent).toContain("Exam");
});
