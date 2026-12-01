// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { CoreJourney } from "./CoreJourney";
import * as backend from "../api/backend";
import * as syllabusApi from "../api/syllabus";
import * as updateApi from "../api/syllabusUpdate";
import { liveCoreService, type SyllabusDraft } from "../api/core";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const confirmed: SyllabusDraft = {
  id: "s1",
  course_id: "c1",
  file_name: "Pasted content",
  pages: 1,
  raw_text: "Week 1: Recursion",
  status: "confirmed",
  course: {},
  outcomes: [],
  weeks: [{ week: 1, topics: ["Recursion"] }],
  assessments: [],
  textbooks: [],
  warnings: [],
  source_pages: { 1: "Week 1: Recursion" },
} as unknown as SyllabusDraft;

it("#230: a confirmed syllabus updates the course's roadmap instead of generating a new one", async () => {
  vi.spyOn(syllabusApi, "fetchSavedSyllabus").mockResolvedValue(confirmed);
  const latest = vi.spyOn(updateApi, "latestRoadmapId").mockResolvedValue("r1");
  vi.spyOn(updateApi, "fetchSyllabusChanges").mockResolvedValue({
    roadmap_id: "r1",
    changes: [],
    schedule: { moved: [], added: [], dropped: [] },
    can_undo: false,
  });
  const generate = vi.spyOn(liveCoreService, "generate");
  const call = vi
    .spyOn(backend, "call")
    .mockImplementation(async (path: string) =>
      path.endsWith("/edges") ? [] : { id: "r1", course_id: "c1", nodes: [] },
    );
  const go = vi.fn();
  render(<CoreJourney page="Library" go={go} courseId="c1" resumeSyllabus />);
  const user = userEvent.setup();

  await user.click(await screen.findByRole("button", { name: "Generate roadmap →" }));
  expect(await screen.findByText("Your roadmap already matches this syllabus.")).toBeTruthy();
  expect(latest).toHaveBeenCalledWith("c1");
  expect(updateApi.fetchSyllabusChanges).toHaveBeenCalledWith("r1");
  expect(generate).not.toHaveBeenCalled();

  // Nothing was applied, so the roadmap is loaded before the Roadmap page opens.
  await user.click(screen.getByRole("button", { name: "View roadmap →" }));
  await vi.waitFor(() => expect(go).toHaveBeenCalledWith("Roadmap"));
  expect(call).toHaveBeenCalledWith("/roadmaps/r1");
});
