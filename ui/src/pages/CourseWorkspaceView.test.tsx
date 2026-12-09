// @vitest-environment jsdom
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CourseWorkspaceView, WorkspaceBooks } from "./CourseWorkspaceView";
import fixture from "../demo-data/pathly-v1-mock.json";
import * as graph from "../api/graph";
import * as placement from "../api/placement";
import * as api from "../api/courseWorkspace";
import * as backend from "../api/backend";
import { BackendError } from "../api/backend";

beforeEach(() => {
  vi.spyOn(graph, "fetchRoadmapGraph").mockResolvedValue({ nodes: [], edges: [] });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
const props = {
  courseId: "crs_cs163",
  preview: true,
  k12: false,
  back: vi.fn(),
  library: vi.fn(),
};

it("shows the five DSA blocks, W8 midterm and W13 final, then switches to K12", async () => {
  const view = render(<CourseWorkspaceView {...props} />);
  await screen.findByRole("heading", {
    name: "Data Structures and Algorithms",
  });
  for (const label of [
    "Course info",
    "Outcomes (CLO)",
    "Content",
    "Assessment",
    "Textbook",
  ]) {
    expect(screen.getByText(label, { selector: "summary" })).toBeTruthy();
  }
  for (const [week, exam] of [
    [8, "Midterm Exam"],
    [13, "Final Exam"],
  ] as const) {
    const group = screen.getByText("Week " + week).closest("details")!;
    expect(within(group).getByText(exam)).toBeTruthy();
  }
  view.rerender(
    <CourseWorkspaceView {...props} k12 courseId="crs_toan11_k12" />,
  );
  await screen.findByText("Mục tiêu bài học");
  expect(screen.queryByText("Final Exam")).toBeNull();
});

it("ignores a late course response and can retry a failed live request", async () => {
  let resolveA!: (value: api.CourseWorkspace) => void;
  vi.spyOn(api, "fetchCourseWorkspace")
    .mockImplementationOnce(
      () =>
        new Promise((r) => {
          resolveA = r;
        }),
    )
    .mockRejectedValueOnce(new Error("Unavailable"))
    .mockResolvedValueOnce(fixture.course_workspaces.crs_toan11_k12);
  const view = render(<CourseWorkspaceView {...props} preview={false} />);
  view.rerender(
    <CourseWorkspaceView {...props} courseId="B" preview={false} />,
  );
  await screen.findByRole("alert");
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("heading", {
    name: fixture.course_workspaces.crs_toan11_k12.course_info.title,
  });
  resolveA(fixture.course_workspaces.crs_cs163);
  await Promise.resolve();
  expect(
    screen.queryByRole("heading", { name: "Data Structures and Algorithms" }),
  ).toBeNull();
});

it("accepts only chosen changes, refreshes the workspace and opens Mina with course context", async () => {
  const load = vi
    .spyOn(api, "fetchCourseWorkspace")
    .mockResolvedValue(fixture.course_workspaces.crs_cs163);
  const suggestion = fixture.roadmap_proposal_sample;
  vi.spyOn(api, "proposeChanges").mockResolvedValue({
    ...suggestion,
    changes: [...suggestion.changes, ...suggestion.changes],
  });
  const accept = vi.spyOn(api, "acceptChanges").mockResolvedValue({});
  const mina = vi.fn();
  render(<CourseWorkspaceView {...props} preview={false} mina={mina} />);
  await userEvent.click(await screen.findByText("Personalize roadmap"));
  await userEvent.type(screen.getByLabelText("Learning goal"), "Review trees");
  await userEvent.click(screen.getByText("Ask Mina to revise"));
  expect(mina.mock.calls[0][0]).toContain("crs_cs163");
  await userEvent.click(
    screen.getByRole("button", { name: "Request suggestions" }),
  );
  const choices = await screen.findAllByRole("checkbox");
  await userEvent.click(choices[1]);
  await userEvent.click(screen.getByText("Apply selected changes"));
  expect(accept).toHaveBeenCalledWith("crs_cs163", suggestion.proposal_id, [1], expect.any(String));
  expect(load).toHaveBeenCalledTimes(2);
  expect(await screen.findByText("Selected changes applied.")).toBeTruthy();
});

it.each([
  { failure: new BackendError(409, "Proposal expired."), reloads: 2, message: /Proposal conflict/ },
  { failure: new BackendError(404, "Proposal not found"), reloads: 2, message: /Proposal unavailable or expired/ },
  { failure: new BackendError(0, "network"), reloads: 1, message: /Could not confirm whether the changes were saved/ },
])("tells a rejected Apply from one whose outcome is unknown ($reloads loads)", async ({ failure, reloads, message }) => {
  const load = vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue(fixture.course_workspaces.crs_cs163);
  vi.spyOn(api, "proposeChanges").mockResolvedValue(fixture.roadmap_proposal_sample);
  vi.spyOn(api, "acceptChanges").mockRejectedValue(failure);
  render(<CourseWorkspaceView {...props} preview={false} />);
  await userEvent.click(await screen.findByText("Personalize roadmap"));
  await userEvent.type(screen.getByLabelText("Learning goal"), "Review trees");
  await userEvent.click(screen.getByRole("button", { name: "Request suggestions" }));
  await userEvent.click((await screen.findAllByRole("checkbox"))[0]);
  await userEvent.click(screen.getByText("Apply selected changes"));
  expect(await screen.findByText(message)).toBeTruthy();
  expect(load).toHaveBeenCalledTimes(reloads);
});

it("hands an unconfirmed Apply warning to the fallback when the reload finds no workspace", async () => {
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValueOnce(fixture.course_workspaces.crs_cs163)
    .mockRejectedValueOnce(new BackendError(404, "Not Found"));
  vi.spyOn(api, "proposeChanges").mockResolvedValue(fixture.roadmap_proposal_sample);
  vi.spyOn(api, "acceptChanges").mockRejectedValue(new BackendError(0, "network"));
  vi.spyOn(backend, "call").mockResolvedValue([{ id: "rm_saved" }]);
  const onMissing = vi.fn();
  render(<CourseWorkspaceView {...props} preview={false} onMissing={onMissing} />);
  await userEvent.click(await screen.findByText("Personalize roadmap"));
  await userEvent.type(screen.getByLabelText("Learning goal"), "Review trees");
  await userEvent.click(screen.getByRole("button", { name: "Request suggestions" }));
  await userEvent.click((await screen.findAllByRole("checkbox"))[0]);
  await userEvent.click(screen.getByText("Apply selected changes"));
  await userEvent.click(await screen.findByText("Reload course"));
  await vi.waitFor(() => expect(onMissing).toHaveBeenCalled());
  expect(onMissing).toHaveBeenCalledWith("rm_saved", expect.stringMatching(/Could not confirm whether the changes were saved/));
});

it("says the course Library is not on this server when its route is missing", async () => {
  vi.spyOn(backend, "call").mockRejectedValue(new BackendError(404, "Not Found"));
  render(<WorkspaceBooks id="crs_cs163" preview={false} back={vi.fn()} />);
  expect(await screen.findByText(/does not offer the course Library yet/)).toBeTruthy();
});

it("uses the selected workspace reading list when the Library route is missing", async () => {
  const request = vi.spyOn(backend, "call").mockRejectedValueOnce(new BackendError(404, "Not Found"))
    .mockResolvedValueOnce(fixture.course_workspaces.crs_cs163);
  render(<WorkspaceBooks id="crs_cs163" preview={false} back={vi.fn()} />);
  expect(await screen.findByText("Introduction to Algorithms (CLRS)")).toBeTruthy();
  expect(request.mock.calls.map(([path]) => path)).toEqual([
    "/library?course_id=crs_cs163&kind=textbook", "/courses/crs_cs163/workspace",
  ]);
});

it("can restore books from a saved syllabus on older servers", async () => {
  const missing = new BackendError(404, "Not Found");
  const request = vi.spyOn(backend, "call").mockRejectedValueOnce(missing)
    .mockRejectedValueOnce(missing).mockResolvedValueOnce({
      id: "s", course_id: "abc", learning_outcomes: [], assessments: [],
      raw_text: JSON.stringify({ textbooks: [{ title: "Algorithms" }] }),
    });
  render(<WorkspaceBooks id="abc" preview={false} back={vi.fn()} />);
  expect(await screen.findByText("Algorithms")).toBeTruthy();
  expect(request).toHaveBeenLastCalledWith("/courses/abc/syllabus");
});

it("keeps access errors visible without requesting fallback sources", async () => {
  const request = vi.spyOn(backend, "call").mockRejectedValue(new BackendError(403, "Access denied"));
  render(<WorkspaceBooks id="abc" preview={false} back={vi.fn()} />);
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(request).toHaveBeenCalledTimes(1);
});

it("uses resolved weeks, preserves unscheduled stages and displays zero scores", async () => {
  const sample = fixture.course_workspaces.crs_cs163;
  const stage = sample.stages[0];
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue({
    ...sample,
    stages: [
      { ...stage, title: "Final review", week: 1, resolved_week: 13, mastery: 0.72, best_test_score: 0 },
      { ...stage, node_id: "pending", title: "Pending topic", week: 1, resolved_week: null },
      { ...stage, node_id: "legacy", title: "Older topic", week: 2 },
    ],
  });
  render(<CourseWorkspaceView {...props} preview={false} />);
  await screen.findByText("Week 13");
  const group = (name: string) => within(screen.getByText(name).closest("details")!);
  expect(group("Week 13").getByText(/Final review/)).toBeTruthy();
  expect(group("Week 13").getByText(/Mastery 72%/)).toBeTruthy();
  expect(group("Week 13").getByText(/Best score 0%/)).toBeTruthy();
  expect(group("Unscheduled").getByText(/Pending topic/)).toBeTruthy();
  expect(group("Week 2").getByText(/Older topic/)).toBeTruthy();
  expect(group("Week 1").queryByText(/Final review/)).toBeNull();
});

it("keeps course information accessible without a saved roadmap", async () => {
  const sample = fixture.course_workspaces.crs_cs163;
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue({
    ...sample, roadmap_id: null, stages: [], assessments: [],
    course_info: { ...sample.course_info, id: null, term_start: null, term_end: null },
  });
  render(<CourseWorkspaceView {...props} preview={false} />);
  expect(await screen.findByText(sample.course_info.title)).toBeTruthy();
  expect(screen.getByText(/once a roadmap exists/)).toBeTruthy();
  expect(screen.queryByText("Request suggestions")).toBeNull();
});

it("validates proposal limits and uses the route ID with incomplete metadata", async () => {
  const sample = fixture.course_workspaces.crs_cs163;
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue({
    ...sample, course_info: { ...sample.course_info, id: null },
  });
  const propose = vi.spyOn(api, "proposeChanges").mockResolvedValue(fixture.roadmap_proposal_sample);
  render(<CourseWorkspaceView {...props} preview={false} />);
  await userEvent.click(await screen.findByText("Personalize roadmap"));
  const goal = screen.getByLabelText("Learning goal") as HTMLInputElement;
  expect(goal.maxLength).toBe(500);
  await userEvent.type(goal, "Graph algorithms");
  const hours = screen.getByLabelText("Weekly hours");
  await userEvent.clear(hours);
  await userEvent.type(hours, "81");
  await userEvent.click(screen.getByText("Request suggestions"));
  expect(propose).not.toHaveBeenCalled();
  await userEvent.clear(hours);
  await userEvent.type(hours, "4.5");
  await userEvent.click(screen.getByText("Request suggestions"));
  expect(propose).toHaveBeenCalledWith(props.courseId, 4.5, "Graph algorithms", "basic");
});

it("skips a previously accepted change and returns to an editable request", async () => {
  render(<CourseWorkspaceView {...props} />);
  await userEvent.click(await screen.findByText("Personalize roadmap"));
  const goal = screen.getByLabelText("Learning goal") as HTMLInputElement;
  await userEvent.type(goal, "Review algorithms");
  await userEvent.click(screen.getByText("Request suggestions"));
  expect(await screen.findByText("New study time · 90 min")).toBeTruthy();
  const choice = screen.getByRole("checkbox") as HTMLInputElement;
  await userEvent.click(choice);
  await userEvent.click(screen.getByText("Skip"));
  expect(choice.checked).toBe(false);
  await userEvent.click(screen.getByText("Edit request"));
  expect(document.activeElement).toBe(goal);
  expect(goal.value).toContain("90 min");
  expect(goal.value).not.toContain("nd_cs163");
  expect(screen.queryByText("Apply selected changes")).toBeNull();
});

it("localizes school controls and passes the selected checkpoint to Mina", async () => {
  const mina = vi.fn();
  render(<CourseWorkspaceView {...props} k12 mina={mina} />);
  await screen.findByText("Cá nhân hóa lộ trình");
  expect(screen.getByText("Mở thư viện môn học")).toBeTruthy();
  const stage = fixture.course_workspaces.crs_cs163.stages[0];
  await userEvent.click(screen.getByText("Tuần " + stage.week));
  await userEvent.click(screen.getAllByText("Hỏi Mina")[0]);
  expect(mina).toHaveBeenCalledWith(expect.stringContaining(stage.title), stage.node_id, stage.title);
});

it("loads known state from the graph and refreshes after unmarking", async () => {
  const sample = fixture.course_workspaces.crs_cs163;
  const stage = sample.stages[0];
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue({ ...sample, stages: [stage] });
  const node = { id: stage.node_id, title: stage.title, type: "topic" as const };
  vi.mocked(graph.fetchRoadmapGraph)
    .mockResolvedValueOnce({ nodes: [{ ...node, known: "learner" }], edges: [] })
    .mockResolvedValueOnce({ nodes: [{ ...node, known: null }], edges: [] });
  const save = vi.spyOn(placement, "setNodeKnown").mockResolvedValue({
    node_id: stage.node_id, known: null, changed: [stage.node_id],
  });
  render(<CourseWorkspaceView {...props} preview={false} />);
  await userEvent.click(await screen.findByText("Week " + stage.week));
  expect(graph.fetchRoadmapGraph).not.toHaveBeenCalled();
  await userEvent.click(screen.getByText("Manage known topics"));
  await userEvent.click(await screen.findByText("Unmark known"));
  expect(save).toHaveBeenCalledWith(stage.node_id, false);
  // Opted in once: the write's result shows without asking for the controls again.
  expect(await screen.findByText("Mark as known")).toBeTruthy();
  expect(graph.fetchRoadmapGraph).toHaveBeenCalledTimes(2);
});

it("keeps the weekly plan readable when placement state cannot load", async () => {
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue(fixture.course_workspaces.crs_cs163);
  vi.mocked(graph.fetchRoadmapGraph).mockRejectedValueOnce(new BackendError(404, "No graph"));
  const onMissing = vi.fn();
  render(<CourseWorkspaceView {...props} preview={false} onMissing={onMissing} />);
  expect(await screen.findByText("Week 13")).toBeTruthy();
  await userEvent.click(screen.getByText("Manage known topics"));
  expect(await screen.findByText("Retry loading known topics")).toBeTruthy();
  expect(screen.queryByText("Mark as known")).toBeNull();
  expect(onMissing).not.toHaveBeenCalled();
});

it("renders partial split_week and object reorder_within_week proposals without undefined", async () => {
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue(fixture.course_workspaces.crs_cs163);
  vi.spyOn(api, "proposeChanges").mockResolvedValue({
    ...fixture.roadmap_proposal_sample,
    changes: [
      { action: "split_week", node_id: "nd_1", to_value: { part_minutes: 45 }, reason: "Break up long topic" },
      { action: "split_week", node_id: "nd_2", to_value: {}, reason: "Split into smaller chunks" },
      { action: "reorder_within_week", node_id: "nd_3", to_value: { slot: "later" }, reason: "Adjust order" },
    ],
  });
  render(<CourseWorkspaceView {...props} preview={false} />);
  await userEvent.click(await screen.findByText("Personalize roadmap"));
  await userEvent.type(screen.getByLabelText("Learning goal"), "Balance weekly load");
  await userEvent.click(screen.getByRole("button", { name: "Request suggestions" }));
  expect(await screen.findByText("Split lesson · 45 min")).toBeTruthy();
  expect(screen.getByText("Split lesson")).toBeTruthy();
  expect(screen.getByText("New position within week")).toBeTruthy();
  expect(screen.queryByText(/undefined/)).toBeNull();
  expect(screen.queryByText(/\[object Object\]/)).toBeNull();
});

it("uses explicit known and null flags without fetching the graph", async () => {
  const sample = fixture.course_workspaces.crs_cs163;
  const stage = sample.stages[0];
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue({
    ...sample, stages: [{ ...stage, known: "learner" }, { ...stage, node_id: "other", known: null }],
  });
  render(<CourseWorkspaceView {...props} preview={false} />);
  expect(await screen.findByText("Unmark known")).toBeTruthy();
  expect(screen.getByText("Mark as known")).toBeTruthy();
  expect(screen.queryByText("Manage known topics")).toBeNull();
  expect(graph.fetchRoadmapGraph).not.toHaveBeenCalled();
});

async function openSuggestions(workspace: api.CourseWorkspace = fixture.course_workspaces.crs_cs163) {
  vi.spyOn(api, "fetchCourseWorkspace").mockResolvedValue(workspace);
  const sample = fixture.roadmap_proposal_sample;
  const propose = vi.spyOn(api, "proposeChanges").mockResolvedValue({
    ...sample, changes: [sample.changes[0], sample.changes[0]],
  });
  const view = render(<CourseWorkspaceView {...props} preview={false} />);
  await userEvent.click(await screen.findByText("Personalize roadmap"));
  await userEvent.type(screen.getByLabelText("Learning goal"), "Trees");
  await userEvent.click(screen.getByText("Request suggestions"));
  await userEvent.click((await screen.findAllByRole("checkbox"))[1]);
  return { propose, view };
}

it("retries the same ordered selection and key after a lost response", async () => {
  const accept = vi.spyOn(api, "acceptChanges")
    .mockRejectedValueOnce(new BackendError(0, "network"))
    .mockRejectedValueOnce(new BackendError(503, "busy"))
    .mockResolvedValue({});
  await openSuggestions();
  await userEvent.click(screen.getByText("Apply selected changes"));
  await userEvent.click((await screen.findAllByRole("checkbox"))[0]);
  await userEvent.click(screen.getByText("Apply selected changes"));
  expect(accept).toHaveBeenCalledTimes(1);
  await userEvent.click(screen.getByText("Retry apply"));
  await userEvent.click(await screen.findByText("Retry apply"));
  expect(await screen.findByText("Selected changes applied.")).toBeTruthy();
  const first = accept.mock.calls[0];
  expect(first[2]).toEqual([1]);
  expect(first[3]).toBeTruthy();
  expect(accept.mock.calls).toEqual([first, first, first]);
});

it("drops a pending retry on course switch", async () => {
  vi.spyOn(api, "acceptChanges").mockRejectedValue(new BackendError(0, "network"));
  const { view } = await openSuggestions();
  await userEvent.click(screen.getByText("Apply selected changes"));
  await screen.findByText("Retry apply");
  view.rerender(<CourseWorkspaceView {...props} courseId="crs_toan11_k12" />);
  await screen.findByText("Personalize roadmap");
  expect(screen.queryByText("Retry apply")).toBeNull();
});

it("restores the previous request, accepted and skipped changes after failed revision", async () => {
  const { propose } = await openSuggestions();
  await userEvent.click(screen.getAllByText("Skip")[0]);
  await userEvent.click(screen.getAllByText("Edit request")[0]);
  propose.mockRejectedValueOnce(new Error("Offline"));
  await userEvent.click(screen.getByText("Request suggestions"));
  await screen.findByText("Offline");
  await userEvent.click(screen.getByText("Cancel revision"));
  expect(screen.getByDisplayValue("Trees")).toBeTruthy();
  expect(screen.getByText("Undo skip")).toBeTruthy();
  expect((screen.getAllByRole("checkbox")[1] as HTMLInputElement).checked).toBe(true);
});

it("sends the recovery key with the original ordered indices in the accept body", async () => {
  const call = vi.spyOn(backend, "call").mockResolvedValue({});
  await api.acceptChanges("a", "proposal-1", [2, 0], "retry-1");
  expect(call).toHaveBeenCalledWith("/courses/a/roadmap:accept", {
    method: "POST",
    body: JSON.stringify({
      proposal_id: "proposal-1", accepted_change_indices: [2, 0], idempotency_key: "retry-1",
    }),
  });
});

it("preserves an uncertain Apply when a known-topic write reloads the course", async () => {
  const sample = fixture.course_workspaces.crs_cs163;
  const stage = sample.stages[0];
  const accept = vi.spyOn(api, "acceptChanges")
    .mockRejectedValueOnce(new BackendError(0, "network")).mockResolvedValue({});
  vi.spyOn(placement, "setNodeKnown").mockResolvedValue({ node_id: stage.node_id, known: "learner", changed: [stage.node_id] });
  await openSuggestions({ ...sample, stages: [{ ...stage, known: null }] });
  await userEvent.click(screen.getByText("Apply selected changes"));
  await screen.findByText("Retry apply");
  await userEvent.click(screen.getByText("Week " + stage.week));
  await userEvent.click(screen.getByText("Mark as known"));
  await vi.waitFor(() => expect(api.fetchCourseWorkspace).toHaveBeenCalledTimes(2));
  await userEvent.click(await screen.findByRole("button", { name: "Retry apply" }));
  expect(await screen.findByText("Selected changes applied.")).toBeTruthy();
  expect(accept.mock.calls[1]).toEqual(accept.mock.calls[0]);
});

it("ignores a late retry after explicitly reloading the course", async () => {
  let rejectRetry!: (error: Error) => void;
  vi.spyOn(api, "acceptChanges").mockRejectedValueOnce(new BackendError(0, "network"))
    .mockImplementationOnce(() => new Promise((_, reject) => { rejectRetry = reject; }));
  await openSuggestions();
  await userEvent.click(screen.getByText("Apply selected changes"));
  await userEvent.click(await screen.findByText("Retry apply"));
  await userEvent.click(screen.getByText("Reload course"));
  await screen.findByText("Personalize roadmap");
  await act(async () => rejectRetry(new BackendError(0, "late")));
  expect(screen.queryByText("Retry apply")).toBeNull();
});
