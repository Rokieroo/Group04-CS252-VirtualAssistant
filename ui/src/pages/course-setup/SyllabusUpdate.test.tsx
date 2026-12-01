// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { describeChange, SyllabusUpdate } from "./SyllabusUpdate";
import * as updateApi from "../../api/syllabusUpdate";
import { BackendError } from "../../api/backend";
import type { SyllabusChange, SyllabusChanges } from "../../api/syllabusUpdate";
import type { Roadmap } from "../../api/types";

const change = (overrides: Partial<SyllabusChange>): SyllabusChange => ({
  key: "n1",
  action: "update",
  kind: "topic",
  title: "Recursion and backtracking",
  week: 1,
  node_id: "n1",
  before_title: "Recursion",
  before_week: 1,
  ...overrides,
});

const proposal = (overrides: Partial<SyllabusChanges> = {}): SyllabusChanges => ({
  roadmap_id: "r1",
  changes: [
    change({}),
    change({ key: "new:topic:5:DP", action: "add", title: "DP", week: 5, node_id: null,
             before_title: null, before_week: null }),
  ],
  schedule: { moved: ["Midterm exam"], added: ["DP"], dropped: [] },
  can_undo: false,
  ...overrides,
});

const roadmap = { id: "r1", nodes: [] } as unknown as Roadmap;

function show(handlers: Partial<Parameters<typeof SyllabusUpdate>[0]> = {}) {
  const props = { roadmapId: "r1", onRoadmap: vi.fn(), onBack: vi.fn(), onDone: vi.fn(), ...handlers };
  render(<SyllabusUpdate {...props} />);
  return props;
}

describe("SyllabusUpdate (#230)", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("describes each change in words", () => {
    expect(describeChange(change({}))).toBe("Rename “Recursion” to “Recursion and backtracking”");
    expect(describeChange(change({ title: "Midterm", before_title: "Midterm", week: 4, before_week: 3 })))
      .toBe("Move “Midterm” from week 3 to week 4");
    expect(describeChange(change({ action: "drop", title: "Graphs", week: 3 })))
      .toMatch(/^Remove “Graphs” \(week 3\); its reviews and notes are archived/);
    expect(describeChange(change({ action: "add", title: "Graphs", week: 4 })))
      .toBe("Bring back “Graphs” in week 4, with its earlier progress");
  });

  it("loads, then applies the chosen changes from the keyboard and offers an undo", async () => {
    vi.spyOn(updateApi, "fetchSyllabusChanges").mockResolvedValue(proposal());
    const apply = vi.spyOn(updateApi, "applySyllabusChanges").mockResolvedValue(roadmap);
    const undo = vi.spyOn(updateApi, "undoSyllabusUpdate").mockResolvedValue(roadmap);
    const props = show();
    expect(screen.getByRole("status").textContent).toMatch(/Comparing your syllabus/);

    const add = await screen.findByRole("checkbox", { name: "Add “DP” in week 5" });
    expect(screen.getByText("Sessions move for: Midterm exam")).toBeTruthy();
    const user = userEvent.setup();
    add.focus();
    await user.keyboard(" "); // untick the addition
    expect(screen.getByRole("button", { name: "Apply 1 of 2" })).toBeTruthy();
    screen.getByRole("checkbox", { name: /Rename/ }).focus();
    await user.keyboard("{Enter}"); // Enter in the form submits it

    expect(apply).toHaveBeenCalledWith("r1", ["n1"]);
    expect(props.onRoadmap).toHaveBeenCalledWith(roadmap);
    expect((await screen.findByRole("status")).textContent).toMatch(/Applied 1 change\./);

    await user.click(screen.getByRole("button", { name: "Undo this update" }));
    expect(undo).toHaveBeenCalledWith("r1");
    expect(await screen.findByRole("checkbox", { name: "All changes" })).toBeTruthy();
  });

  it("says so when the roadmap already matches, and can still undo", async () => {
    vi.spyOn(updateApi, "fetchSyllabusChanges").mockResolvedValue(
      proposal({ changes: [], can_undo: true }),
    );
    show();
    expect(await screen.findByText("Your roadmap already matches this syllabus.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo last update" })).toBeTruthy();
  });

  it("shows a load error with a retry", async () => {
    const load = vi.spyOn(updateApi, "fetchSyllabusChanges")
      .mockRejectedValueOnce(new Error("Cannot reach the server."))
      .mockResolvedValueOnce(proposal());
    show();
    expect((await screen.findByRole("alert")).textContent).toMatch(/Cannot reach the server/);
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("checkbox", { name: "All changes" })).toBeTruthy();
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("reloads the list when the proposal went out of date", async () => {
    vi.spyOn(updateApi, "fetchSyllabusChanges").mockResolvedValue(proposal());
    vi.spyOn(updateApi, "applySyllabusChanges").mockRejectedValue(
      new BackendError(409, "proposal_stale"),
    );
    show();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Apply 2 of 2" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/changed in the meantime/);
    expect(updateApi.fetchSyllabusChanges).toHaveBeenCalledTimes(2);
  });
});
