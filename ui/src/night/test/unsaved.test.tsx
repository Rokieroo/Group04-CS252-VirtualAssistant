// @vitest-environment jsdom
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { SESSION_ENDED } from "../../api/backend";
import { useApp } from "../data/AppData";
import { claimUnsaved, forgetUnsaved, readUnsaved, syllabusKey } from "../data/unsaved";
import Stage from "../screens/stage/Stage";
import Syllabus from "../screens/roadmap/Syllabus";
import { renderNight } from "./renderNight";

const COURSE = { id: "c1", title: "Algorithms", code: "CS163" };
const SYLLABUS = {
  id: "s1",
  course_id: "c1",
  created_at: "2026-01-01T00:00:00Z",
  raw_text: JSON.stringify({
    course: { code: { value: "CS163" }, title: { value: "Algorithms" } },
    outcomes: [],
    weeks: [{ week: 1, topics: ["Big-O"] }],
    assessments: [{ name: "Exam", weight: 100, due_week: 1 }],
    textbooks: [],
  }),
  learning_outcomes: [],
  assessments: [{ name: "Exam", weight: 100, due_week: 1 }],
};
const STAGE = { id: "n1", roadmap_id: "r1", type: "topic", title: "Merge sort", week: 1, status: "available", gate_locked: false };
const QUESTION = { id: "q1", prompt: "Cost of merging?", choices: ["O(1)", "O(n)"], origin: "user_material", source_ref: "w4.pdf", source_page: 2, quote: "Merging takes linear time." };

const patches: unknown[] = [];
/** The second course's syllabus; a test can leave it loading. */
let otherCourse: unknown;
const api = (m: string, p: string, b: unknown) => {
  if (p === "/me") return { id: "user-a", name: "A", account_level: "university" };
  if (p === "/courses") return [COURSE];
  if (p === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "R", created_at: "2026-01-01", nodes: [STAGE] }];
  if (p === "/roadmaps/r1/graph") return { nodes: [], edges: [] };
  if (p.startsWith("/courses/c1/syllabus")) return SYLLABUS;
  if (p.startsWith("/courses/c2/syllabus")) return otherCourse;
  if (m === "PATCH" && p === "/courses/c1") {
    patches.push(b);
    return COURSE;
  }
  if (p === "/roadmap-nodes/n1/assessment") return { node_id: "n1", title: "Merge sort", threshold_pct: 70, questions: [QUESTION] };
  return undefined;
};

function SignOut() {
  const { signOut, user } = useApp();
  return <button onClick={signOut}>{user ? "leave" : "loading"}</button>;
}
const syllabus = () => renderNight(<><Syllabus arg="c1" /><SignOut /></>, { route: "syllabus", api });
const stage = () => renderNight(<><Stage arg="n1" /><SignOut /></>, { route: "stage", api });
const titleField = async () => (await screen.findByLabelText("Course title")) as HTMLInputElement;

/** The server refuses the token mid-edit, then the sign-in page replaces the screen. */
async function expire() {
  await screen.findByText("leave"); // the account is loaded, so its id is known
  act(() => void window.dispatchEvent(new Event(SESSION_ENDED)));
  cleanup();
}
async function editTitle() {
  syllabus();
  fireEvent.change(await titleField(), { target: { value: "Sorting and searching" } });
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  patches.length = 0;
  forgetUnsaved();
});
afterEach(cleanup);

it("gives syllabus edits back to the same learner after an expired session, and still saves them", async () => {
  await editTitle();
  await expire();
  claimUnsaved("user-a");
  syllabus();
  await waitFor(async () => expect((await titleField()).value).toBe("Sorting and searching"));
  expect(await screen.findByText(/Your unsaved changes are back/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));
  await waitFor(() => expect(patches).toEqual([{ title: "Sorting and searching" }]));
  // Saved now: opening the page again shows the server's copy, not the old edit.
  cleanup();
  syllabus();
  expect((await titleField()).value).toBe("Algorithms");
});

it("never shows one learner's unsaved edits to another, nor keeps them in storage", async () => {
  await editTitle();
  await expire();
  expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("Sorting and searching");
  claimUnsaved("user-b");
  syllabus();
  expect((await titleField()).value).toBe("Algorithms");
  cleanup();
  // Dropped for good: the first learner signing in later does not bring them back either.
  claimUnsaved("user-a");
  syllabus();
  expect((await titleField()).value).toBe("Algorithms");
});

it("never files one course's edits under another while that one is still loading", async () => {
  otherCourse = new Promise(() => {});
  function Switch() {
    const [id, setId] = useState("c1");
    return (
      <>
        <button onClick={() => setId("c2")}>other course</button>
        <Syllabus arg={id} />
        <SignOut />
      </>
    );
  }
  renderNight(<Switch />, { route: "syllabus", api });
  fireEvent.change(await titleField(), { target: { value: "Sorting and searching" } });
  fireEvent.click(screen.getByText("other course"));
  await expire();
  claimUnsaved("user-a");
  expect(readUnsaved(syllabusKey("c2"))).toBeNull();
});

it("drops unsaved edits on a normal sign-out", async () => {
  await editTitle();
  fireEvent.click(await screen.findByText("leave"));
  cleanup();
  claimUnsaved("user-a");
  syllabus();
  expect((await titleField()).value).toBe("Algorithms");
});

it("reopens an interrupted stage check with the answers already given", async () => {
  stage();
  fireEvent.click(await screen.findByRole("button", { name: "Test me" }));
  fireEvent.click(await screen.findByRole("radio", { name: /O\(n\)$/ }));
  await expire();
  claimUnsaved("user-a");
  stage();
  expect(((await screen.findByRole("radio", { name: /O\(n\)$/ })) as HTMLInputElement).checked).toBe(true);
  expect(screen.getByRole("tab", { name: /Practice/ }).getAttribute("aria-selected")).toBe("true");
  expect((screen.getByRole("button", { name: "Submit answers" }) as HTMLButtonElement).disabled).toBe(false);
});
