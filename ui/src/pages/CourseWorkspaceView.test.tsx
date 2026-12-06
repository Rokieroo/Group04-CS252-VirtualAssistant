// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CourseWorkspaceView, WorkspaceBooks } from "./CourseWorkspaceView";
import fixture from "../demo-data/pathly-v1-mock.json";
import * as api from "../api/courseWorkspace";
import * as backend from "../api/backend";
import { BackendError } from "../api/backend";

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
  await userEvent.click(screen.getByText("Nhờ chatbot sửa"));
  expect(mina.mock.calls[0][0]).toContain("crs_cs163");
  await userEvent.click(
    screen.getByRole("button", { name: "Request suggestions" }),
  );
  const choices = await screen.findAllByRole("checkbox");
  await userEvent.click(choices[1]);
  await userEvent.click(screen.getByText("Apply selected changes"));
  expect(accept).toHaveBeenCalledWith("crs_cs163", suggestion.proposal_id, [1]);
  expect(load).toHaveBeenCalledTimes(2);
  expect(await screen.findByText("Selected changes applied.")).toBeTruthy();
});

it.each([
  { failure: new BackendError(409, "Proposal expired."), reloads: 1, message: "Proposal expired." },
  { failure: new BackendError(0, "network"), reloads: 2, message: /Could not confirm whether the changes were saved/ },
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
