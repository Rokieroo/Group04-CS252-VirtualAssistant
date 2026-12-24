// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it, onTestFinished, vi } from "vitest";
import { installSampleTransport } from "../../../api/backend";
import { useApp } from "../../data/AppData";
import NightApp from "../../NightApp";
import { useMina } from "../../shell/mina";
import { renderNight } from "../../test/renderNight";
import { labelsFor, syLabelsFor } from "./labels";
import { buildModel, COL, examLayout, nextStage, short, viewBox, weekX, workspaceFromParts, type RoadmapModel } from "./model";
import Roadmap from "./Roadmap";
import { RoadmapGraph } from "./RoadmapViews";
import { activeBuilds, cleanDraft, commitSyllabusRoadmap, formatWeekPaths, pruneWarningsAt, sortDraftWeeks } from "./syllabusDraft";
import { keepDraft } from "../entry/drafts";
import Syllabus from "./Syllabus";

const me = { id: "u1", name: "Minh Anh", email: "m@example.com", account_level: "university" };
const courses = [{ id: "c1", title: "Algorithms", code: "CS163" }];
const roadmap = { id: "r1", roadmap_id: "r1", course_id: "c1", title: "Algorithms", created_at: "2024-01-01T00:00:00Z", nodes: [] };
const stage = (id: string, title: string, week: number, status = "available") => ({
  node_id: id,
  title,
  week,
  resolved_week: week,
  status,
  gate_locked: false,
  origin: "syllabus",
  known: null,
});
const workspace = {
  roadmap_id: "r1",
  course_info: { id: "c1", title: "Algorithms", code: "CS163" },
  outcomes: [{ code: "CLO1", text: "Analyse running time" }],
  textbooks: [],
  assessments: [
    // An older server without resolved_week: the Final goes after the last topic week, never week 1.
    { id: "a2", title: "Final exam", weight: 50 },
    { id: "a1", title: "Midterm", resolved_week: 2, weight: 30 },
  ],
  edges: [{ parent_node_id: "n1", child_node_id: "n2", kind: "strict" }],
  stages: [stage("n1", "Recursion", 1, "verified_passed"), stage("n2", "Merge sort", 2), stage("n3", "Hash tables", 3)],
};
const base = (extra: (m: string, p: string, b: unknown) => unknown = () => undefined) => (m: string, p: string, b: unknown) => {
  const out = extra(m, p, b);
  if (out !== undefined) return out;
  if (p === "/me") return me;
  if (p === "/courses") return courses;
  if (p === "/courses/c1/roadmaps") return [roadmap];
  if (p === "/roadmaps/r1/graph") return { nodes: [], edges: [] };
  if (p === "/courses/c1/workspace") return workspace;
  return undefined;
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(cleanup);

it("places the Final last, renders both panes and switches views with tab semantics", async () => {
  const { container } = renderNight(<Roadmap />, { route: "roadmap", api: base() });
  expect(await screen.findByRole("heading", { name: "Algorithms" })).toBeTruthy();
  expect(screen.getByText(/1 of 3 concepts lit/)).toBeTruthy();
  expect(screen.getByRole("link", { name: /Continue: Merge sort/ }).getAttribute("href")).toBe("#stage/n2");

  const weeks = [...container.querySelectorAll(".journey .week")];
  expect(weeks.at(-1)?.textContent).toMatch(/Final exam/);
  expect(weeks.at(-1)?.textContent).toMatch(/WEEK 4/);
  expect(weeks.findIndex((w) => /Midterm/.test(w.textContent ?? ""))).toBe(2);

  const tabs = screen.getByRole("tablist", { name: "Roadmap view" });
  const weeksTab = within(tabs).getByRole("tab", { name: "Weeks" });
  const graphTab = within(tabs).getByRole("tab", { name: "Graph" });
  expect(graphTab.getAttribute("aria-selected")).toBe("true");
  // Both panes are in the DOM; only the current one is shown.
  const wPane = container.querySelector('[data-pane="weeks"]') as HTMLElement;
  const gPane = container.querySelector('[data-pane="graph"]') as HTMLElement;
  expect(gPane.hidden).toBe(false);
  expect(wPane.hidden).toBe(true);
  expect(gPane.querySelectorAll(".g-node")).toHaveLength(3);

  fireEvent.click(weeksTab);
  expect(weeksTab.getAttribute("aria-selected")).toBe("true");
  expect(graphTab.getAttribute("aria-selected")).toBe("false");
  expect(wPane.hidden).toBe(false);
  expect(gPane.hidden).toBe(true);

  fireEvent.click(graphTab);
  expect(graphTab.getAttribute("aria-selected")).toBe("true");
  // Graph nodes are keyboard buttons that open the stage preview drawer.
  const node = within(gPane).getByRole("button", { name: /Merge sort/ });
  fireEvent.keyDown(node, { key: "Enter" });
  const peek = await screen.findByRole("dialog", { name: /Merge sort/ });
  expect(within(peek).getByRole("link", { name: /Open stage/ }).getAttribute("href")).toBe("#stage/n2");
});

it("says on the roadmap that an AI-drafted course is unverified (#588)", async () => {
  const drafted = [{ ...courses[0], origin: "ai_draft" }];
  renderNight(<Roadmap />, { route: "roadmap", api: base((_m, p) => (p === "/courses" ? drafted : undefined)) });
  expect(await screen.findByText(/1 of 3 concepts lit · AI draft, unverified/)).toBeTruthy();
});

it("accepts a proposal and retries a lost Apply with the same idempotency key", async () => {
  const accepts: { proposal_id: string; accepted_change_indices: number[]; idempotency_key: string }[] = [];
  const api = base((m, p, b) => {
    if (m === "POST" && p === "/courses/c1/roadmap:propose")
      return {
        proposal_id: "p1",
        summary: "Two small changes.",
        changes: [
          { node_id: "n2", action: "adjust_minutes", reason: "Fits 5 h a week.", to_value: 45 },
          { node_id: "n3", action: "skip_known", reason: "Already covered.", to_value: null },
        ],
      };
    if (m === "POST" && p === "/courses/c1/roadmap:accept") {
      accepts.push(b as (typeof accepts)[number]);
      return accepts.length === 1 ? Response.json({ detail: "boom" }, { status: 503 }) : { applied: 1 };
    }
    return undefined;
  });
  renderNight(<Roadmap />, { route: "roadmap", api });
  await screen.findByRole("heading", { name: "Algorithms" });
  fireEvent.change(screen.getByLabelText("Learning goal"), { target: { value: "Ready for the midterm" } });
  fireEvent.click(screen.getByRole("button", { name: "Get suggestions" }));
  const change = await screen.findByRole("group", { name: "Merge sort" });
  expect(within(change).getByText(/New study time · 45 min/)).toBeTruthy();
  fireEvent.click(within(change).getByRole("button", { name: "Accept" }));
  fireEvent.click(within(screen.getByRole("group", { name: "Hash tables" })).getByRole("button", { name: "Skip" }));
  fireEvent.click(screen.getByRole("button", { name: "Apply 1 selected" }));

  expect(await screen.findByText(/Could not confirm whether the changes were saved/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry apply" }));
  await waitFor(() => expect(accepts).toHaveLength(2));
  expect(accepts[0].accepted_change_indices).toEqual([0]);
  expect(accepts[1].idempotency_key).toBe(accepts[0].idempotency_key);
  expect((await screen.findAllByText("Selected changes applied.")).length).toBeGreaterThan(0);
});

it("edits syllabus topics without splitting on commas and confirms", async () => {
  const parsed = {
    weeks: [{ week: 1, topics: ["Orientation, Problem Framing, Solution Ladder"], source_page: 1 }],
    outcomes: [{ code: "CLO1", description: "Frame problems", source_page: 2 }],
    assessments: [],
    textbooks: [{ title: "Intro to Algorithms", author: "Cormen", source_page: 7 }],
  };
  const saved = {
    id: "s1",
    syllabus_id: "s1",
    course_id: "c1",
    created_at: "2024-01-01T00:00:00Z",
    raw_text: JSON.stringify(parsed),
    learning_outcomes: [{ code: "CLO1", description: "Frame problems", source_page: 2 }],
    assessments: [{ name: "Final", weight: 100, due_week: 1 }],
  };
  let put: { parsed: { weeks: { topics: string[]; topic_details?: { origin?: string }[] }[] } } | null = null;
  const api = base((m, p, b) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return saved;
    if (m === "PUT" && p === "/courses/c1/syllabus/s1") {
      put = b as typeof put;
      return { ...saved, id: "s1" };
    }
    return undefined;
  });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  const original = (await screen.findByLabelText("Week 1, topic 1")) as HTMLInputElement;
  expect(original.value).toBe("Orientation, Problem Framing, Solution Ladder");
  expect(original.readOnly).toBe(true);
  expect(screen.getByLabelText(/Hide Orientation/)).toBeTruthy();
  expect(screen.getByText("p.1")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: /Add topic/ }));
  fireEvent.change(screen.getByLabelText("Week 1, topic 2"), { target: { value: "Heaps, priority queues" } });
  expect(screen.getByText("Added by you")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));

  await waitFor(() => expect(put).not.toBeNull());
  const week = put!.parsed.weeks[0];
  expect(week.topics).toEqual(["Orientation, Problem Framing, Solution Ladder", "Heaps, priority queues"]);
  expect(week.topic_details?.[1]?.origin).toBe("user_custom");
  expect((await screen.findAllByText("Syllabus saved.")).length).toBeGreaterThan(0);
  // Saved and unchanged: Confirm stays off until the next edit (#505).
  const confirmBtn = screen.getByRole("button", { name: "Confirm syllabus" }) as HTMLButtonElement;
  expect(confirmBtn.disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: /Add topic/ }));
  expect(confirmBtn.disabled).toBe(false);

  fireEvent.click(screen.getByRole("tab", { name: /Textbooks/ }));
  expect(screen.getByText("p.7")).toBeTruthy();
});

it("opens the unconfirmed draft an upload left for review when the server has none", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [{ week: 1, topics: ["Graph search"], source_page: 3 }],
      outcomes: [],
      assessments: [],
      textbooks: [],
    }),
  );
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const topic = (await screen.findByLabelText("Week 1, topic 1")) as HTMLInputElement;
  expect(topic.value).toBe("Graph search");
});

it("never shows the previous course's workspace after a course switch", async () => {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  function Switch() {
    const { setCourseId } = useApp();
    return (
      <button type="button" onClick={() => setCourseId("c2")}>
        switch
      </button>
    );
  }
  const api = base((_m, p) => {
    if (p === "/courses") return [...courses, { id: "c2", title: "Networks", code: "CS200" }];
    if (p === "/courses/c2/roadmaps") return [{ ...roadmap, id: "r2", roadmap_id: "r2", course_id: "c2", title: "Networks" }];
    if (p === "/roadmaps/r2/graph") return { nodes: [], edges: [] };
    if (p === "/courses/c2/workspace")
      return gate.then(() => ({ ...workspace, roadmap_id: "r2", course_info: { id: "c2", title: "Networks", code: "CS200" }, stages: [stage("x1", "Routing", 1)] }));
    return undefined;
  });
  renderNight(
    <>
      <Switch />
      <Roadmap />
    </>,
    { route: "roadmap", api },
  );
  await screen.findByRole("heading", { name: "Algorithms" });
  fireEvent.change(screen.getByLabelText("Learning goal"), { target: { value: "Ready for the midterm" } });
  fireEvent.click(screen.getByRole("button", { name: "switch" }));
  await new Promise((r) => setTimeout(r, 30));
  expect(screen.queryByRole("heading", { name: "Algorithms" })).toBeNull();
  expect(screen.queryByText("Merge sort")).toBeNull();
  release();
  expect(await screen.findByRole("heading", { name: "Networks" })).toBeTruthy();
  // The proposal form starts empty for the new course.
  expect((screen.getByLabelText("Learning goal") as HTMLInputElement).value).toBe("");
});

it("builds Midterm/Final weeks like the server when the workspace endpoint is missing", () => {
  const ws = workspaceFromParts({
    courseId: "c1",
    roadmap: {
      ...roadmap,
      nodes: [
        { id: "t1", type: "topic", title: "A", week: 1 },
        { id: "t2", type: "topic", title: "B", week: 5 },
      ],
    } as never,
    syllabus: {
      course_info: { term_start: null },
      assessments: [
        { name: "Midterm", weight: 30, due_week: 3 },
        // term_start=null: a dated Final cannot be placed, so it is unscheduled (#412), not week 1.
        { name: "Final", weight: 50, due_week: null, due_date: "2026-12-18" },
        { name: "Project", weight: 20, due_week: null },
      ],
    } as never,
  });
  const weeks = Object.fromEntries(ws.assessments.map((a) => [a.title, a.resolved_week]));
  expect(weeks).toEqual({ Midterm: 3, Final: null, Project: 6 });
  const model = buildModel(ws);
  expect(model.groups.at(-1)).toMatchObject({ kind: "exam", exam: { title: "Final", week: null } });
  // With a term start the date gives the week: floor(days / 7) + 1.
  const dated = workspaceFromParts({
    courseId: "c1",
    roadmap: null,
    syllabus: { course_info: { term_start: "2026-09-01" }, assessments: [{ name: "Final", weight: 50, due_week: null, due_date: "2026-12-18" }] } as never,
  });
  expect(dated.assessments[0].resolved_week).toBe(16);
});

it("morphs without leaving the old pane on screen and cleans up on rapid toggles and unmount", async () => {
  const anims: { cancel: ReturnType<typeof vi.fn> }[] = [];
  const proto = Element.prototype as unknown as { animate?: unknown };
  const had = proto.animate;
  proto.animate = function () {
    const a = { cancel: vi.fn() };
    anims.push(a);
    return a;
  };
  onTestFinished(() => {
    proto.animate = had;
  });
  const { container, unmount } = renderNight(<Roadmap />, { route: "roadmap", api: base() });
  await screen.findByRole("heading", { name: "Algorithms" });
  const wPane = container.querySelector('[data-pane="weeks"]') as HTMLElement;
  const gPane = container.querySelector('[data-pane="graph"]') as HTMLElement;
  const tabs = screen.getByRole("tablist", { name: "Roadmap view" });
  fireEvent.click(within(tabs).getByRole("tab", { name: "Weeks" }));
  // The graph pane fades out in place first...
  expect(gPane.hidden).toBe(false);
  expect(gPane.classList.contains("rm-leaving")).toBe(true);
  expect(anims.length).toBeGreaterThan(3);
  // ...and is gone once the fade ends, well before the node flights finish.
  await waitFor(() => expect(gPane.hidden).toBe(true), { timeout: 600 });
  expect(wPane.hidden).toBe(false);

  // Rapid toggling: every switch cancels the previous flights and ends on the last view.
  fireEvent.click(within(tabs).getByRole("tab", { name: "Graph" }));
  fireEvent.click(within(tabs).getByRole("tab", { name: "Weeks" }));
  fireEvent.click(within(tabs).getByRole("tab", { name: "Graph" }));
  await waitFor(() => expect(wPane.hidden).toBe(true), { timeout: 600 });
  expect(gPane.hidden).toBe(false);
  expect(gPane.classList.contains("rm-leaving")).toBe(false);

  fireEvent.click(within(tabs).getByRole("tab", { name: "Weeks" }));
  const live = anims.slice(-5);
  unmount();
  live.forEach((a) => expect(a.cancel).toHaveBeenCalled());
});

it("explains the proposal quota instead of a bare retry", async () => {
  const api = base((m, p) => (m === "POST" && p === "/courses/c1/roadmap:propose" ? Response.json({ detail: "rate_limited" }, { status: 429 }) : undefined));
  renderNight(<Roadmap />, { route: "roadmap", api });
  await screen.findByRole("heading", { name: "Algorithms" });
  fireEvent.change(screen.getByLabelText("Learning goal"), { target: { value: "Ready for the midterm" } });
  fireEvent.click(screen.getByRole("button", { name: "Get suggestions" }));
  expect(await screen.findByText(/asked for suggestions too often/)).toBeTruthy();
});

it("lets the learner fix estimated weeks, then builds the first roadmap from the confirmed syllabus", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [
        { week: 1, topics: ["Graph search"], estimated: true },
        { week: 2, topics: ["Shortest paths"], estimated: true },
      ],
      outcomes: [],
      assessments: [],
      textbooks: [],
    }),
  );
  let built = false;
  let posted: { parsed: { course: Record<string, { value: string }>; weeks: { estimated?: boolean }[] } } | null = null;
  let generatedFrom: unknown = null;
  let coursesReloaded = false;
  const api = base((m, p, b) => {
    if (m === "GET" && p === "/courses") coursesReloaded = posted !== null;
    if (p === "/courses/c1/roadmaps") return built ? [roadmap] : [];
    if (m === "POST" && p === "/courses/c1/syllabus") {
      posted = b as typeof posted;
      return { id: "s9", course_id: "c1" };
    }
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      generatedFrom = b;
      built = true;
      return roadmap;
    }
    if (p === "/roadmaps/r1/edges") return [];
    return undefined;
  });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  const confirmBtn = (await screen.findByRole("button", { name: "Confirm syllabus" })) as HTMLButtonElement;
  // Estimates are a notice to check, not a blocker (#328).
  expect(confirmBtn.disabled).toBe(false);
  expect(screen.getByText(/Weeks 1–2:/)).toBeTruthy();
  // Untick one estimate, give term dates for the other.
  fireEvent.click(screen.getByLabelText("Week 1 is an estimated week"));
  fireEvent.change(screen.getByLabelText("Course start date"), { target: { value: "2025-01-06" } });
  fireEvent.change(screen.getByLabelText("Course end date"), { target: { value: "2025-03-28" } });
  await waitFor(() => expect(screen.queryByText(/Weeks? 1–2|Week 2:/)).toBeNull());
  fireEvent.click(confirmBtn);

  await waitFor(() => expect(posted).not.toBeNull());
  expect(posted!.parsed.weeks.map((w) => w.estimated)).toEqual([false, true]);
  expect(posted!.parsed.course.term_start.value).toBe("2025-01-06");
  // The server may have renamed the course after its subject, so the list is read again.
  await waitFor(() => expect(coursesReloaded).toBe(true));
  // No roadmap yet: a build action instead of a dead-end "Go to roadmap".
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  await waitFor(() => expect(location.hash).toBe("#roadmap/c1"));
  expect(generatedFrom).toEqual({ syllabus_id: "s9" });
});

it("locks syllabus edits while Confirm is saving", async () => {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  const saved = {
    id: "s1",
    course_id: "c1",
    created_at: "2024-01-01T00:00:00Z",
    raw_text: JSON.stringify({ weeks: [{ week: 1, topics: ["Heaps"] }], outcomes: [], assessments: [], textbooks: [] }),
    learning_outcomes: [],
    assessments: [],
  };
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return saved;
    if (m === "PUT" && p === "/courses/c1/syllabus/s1") return gate.then(() => saved);
    return undefined;
  });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  const add = await screen.findByRole("button", { name: /Add topic/ });
  expect(add.matches(":disabled")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));
  await waitFor(() => expect(add.matches(":disabled")).toBe(true));
  expect(screen.getByLabelText(/Hide Heaps/).matches(":disabled")).toBe(true);
  release();
  await waitFor(() => expect(add.matches(":disabled")).toBe(false));
});

it("gives the loading syllabus-update dialog a focus target and returns focus to More on close", async () => {
  const api = base((_m, p) => (p === "/roadmaps/r1/syllabus-changes" ? new Promise(() => {}) : undefined));
  renderNight(<Roadmap />, { route: "roadmap", api });
  await screen.findByRole("heading", { name: "Algorithms" });
  const more = screen.getByRole("button", { name: /More/ });
  fireEvent.click(more);
  fireEvent.click(screen.getByRole("menuitem", { name: "Apply syllabus changes" }));
  const dialog = await screen.findByRole("dialog");
  const cancel = within(dialog).getByRole("button", { name: "Cancel" });
  expect(document.activeElement).toBe(cancel);
  fireEvent.click(cancel);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(document.activeElement).toBe(more);
});

it("does not refresh the old course when a syllabus update finishes after a course switch", async () => {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  let c1Loads = 0;
  function Switch() {
    const { setCourseId } = useApp();
    return (
      <button type="button" onClick={() => setCourseId("c2")}>
        switch
      </button>
    );
  }
  const change = { key: "k1", action: "add", kind: "topic", title: "Tries", week: 3, node_id: null, before_title: null, before_week: null };
  const api = base((m, p) => {
    if (p === "/courses") return [...courses, { id: "c2", title: "Networks", code: "CS200" }];
    if (p === "/courses/c1/roadmaps") c1Loads++;
    if (p === "/courses/c2/roadmaps") return [{ ...roadmap, id: "r2", roadmap_id: "r2", course_id: "c2", title: "Networks" }];
    if (p === "/roadmaps/r2/graph") return { nodes: [], edges: [] };
    if (p === "/courses/c2/workspace") return { ...workspace, roadmap_id: "r2", course_info: { id: "c2", title: "Networks", code: "CS200" }, stages: [stage("x1", "Routing", 1)] };
    if (m === "GET" && p === "/roadmaps/r1/syllabus-changes")
      return { roadmap_id: "r1", changes: [change], schedule: { moved: [], added: [], dropped: [] }, can_undo: false };
    if (m === "POST" && p === "/roadmaps/r1/syllabus-changes:apply") return gate.then(() => ({ ok: true }));
    return undefined;
  });
  renderNight(
    <>
      <Switch />
      <Roadmap />
    </>,
    { route: "roadmap", api },
  );
  await screen.findByRole("heading", { name: "Algorithms" });
  fireEvent.click(screen.getByRole("button", { name: /More/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Apply syllabus changes" }));
  fireEvent.click(await screen.findByRole("button", { name: /Apply/ }));
  fireEvent.click(screen.getByRole("button", { name: "switch" }));
  expect(await screen.findByRole("heading", { name: "Networks" })).toBeTruthy();
  const before = c1Loads;
  release();
  await new Promise((r) => setTimeout(r, 30));
  expect(c1Loads).toBe(before);
  expect(screen.getByRole("heading", { name: "Networks" })).toBeTruthy();
});

it("uses Vietnamese labels for K-12 learners, including the graph legend and node names", async () => {
  const api = base((_m, p) => (p === "/me" ? { ...me, account_level: "k12" } : undefined));
  const { container } = renderNight(<Roadmap />, { route: "roadmap", api });
  expect(await screen.findByRole("link", { name: /Học tiếp: Merge sort/ })).toBeTruthy();
  const tabs = screen.getByRole("tablist", { name: "Kiểu xem lộ trình" });
  expect(within(tabs).getByRole("tab", { name: "Tuần" })).toBeTruthy();
  expect(container.querySelector(".journey .week .wk")?.textContent).toBe("TUẦN 1");
  const gPane = container.querySelector('[data-pane="graph"]') as HTMLElement;
  expect(within(gPane).getByRole("group", { name: "Đồ thị lộ trình", hidden: true })).toBeTruthy();
  expect(within(gPane).getByRole("button", { name: "Merge sort, Có thể học", hidden: true })).toBeTruthy();
  const legend = gPane.querySelector(".rm-legend")?.textContent ?? "";
  expect(legend).toMatch(/Đã xong/);
  expect(legend).not.toMatch(/Available/);
  expect(screen.getByText(/Mục tiêu bài học \(1\)/)).toBeTruthy();
});

const termDraft = (course: Record<string, { value: string }>) =>
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({ course_id: "c1", status: "draft", course, weeks: [{ week: 1, topics: ["Heaps"] }], outcomes: [], assessments: [], textbooks: [] }),
  );

it("hides credits, a university idea, for K-12 learners (#506)", async () => {
  termDraft({ code: { value: "TOAN11" } });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base((_m, p) => (p === "/me" ? { ...me, account_level: "k12" } : undefined)) });
  expect(await screen.findByLabelText("Mã môn")).toBeTruthy();
  expect(screen.queryByLabelText("Số tín chỉ")).toBeNull();
});

it("survives blocked sessionStorage on the roadmap (#506)", async () => {
  const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new DOMException("blocked", "SecurityError");
  });
  onTestFinished(() => get.mockRestore());
  renderNight(<Roadmap />, { route: "roadmap", api: base() });
  expect((await screen.findAllByText("Recursion")).length).toBeGreaterThan(0);
  await waitFor(() => expect(get.mock.calls.some(([k]) => String(k).startsWith("rm.mapped"))).toBe(true));
  await act(async () => void (await new Promise((r) => setTimeout(r, 20))));
  expect(screen.getAllByText("Recursion").length).toBeGreaterThan(0);
});

it("sizes the graph for an unscheduled exam after the last topic week", () => {
  const stages = Array.from({ length: 16 }, (_, i) => ({ id: `n${i + 1}`, title: `Topic ${i + 1}`, week: i + 1, tone: "available" as const, minutes: 60, origin: "syllabus", known: null }));
  const model: RoadmapModel = { stages, exams: [{ id: "f", title: "Final", week: null }], groups: [], edges: [], cycle: null, next: null, current: null, weekCount: 16, lit: 0 };
  const { container } = render(<RoadmapGraph model={model} L={labelsFor(false)} />);
  const [x, , w] = (container.querySelector("svg")!.getAttribute("viewBox") ?? "").split(" ").map(Number);
  const examX = weekX(17) + COL / 2;
  expect(Number(container.querySelector(".g-milestone line")!.getAttribute("x1"))).toBe(examX);
  // The diamond (half-diagonal ~11px) stays inside the viewport.
  expect(x + w).toBeGreaterThan(examX + 12);
  expect(w).toBe(viewBox(17).w);
});

const savedSyllabus = {
  id: "s1",
  course_id: "c1",
  created_at: "2024-01-01T00:00:00Z",
  raw_text: JSON.stringify({ weeks: [{ week: 1, topics: ["Heaps"] }], outcomes: [], assessments: [], textbooks: [] }),
  learning_outcomes: [],
  assessments: [],
};

it("opens a committed roadmap whose edges could not be read, without re-saving its edges", async () => {
  let built = false;
  const calls: string[] = [];
  const api = base((m, p) => {
    calls.push(`${m} ${p}`);
    if (m === "GET" && p === "/courses/c1/syllabus") return savedSyllabus;
    if (p === "/courses/c1/roadmaps") return built ? [roadmap] : [];
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      built = true;
      return roadmap;
    }
    if (p === "/roadmaps/r1/edges") return Response.json({ detail: "boom" }, { status: 503 });
    return undefined;
  });
  location.hash = "#syllabus/c1";
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  await waitFor(() => expect(location.hash).toBe("#roadmap/c1"));
  expect(calls.filter((c) => c === "POST /courses/c1/roadmap:generate")).toHaveLength(1);
  expect(calls.some((c) => c.startsWith("DELETE") || c === "POST /roadmaps/r1/edges")).toBe(false);
  expect(screen.queryByText(/Could not build the roadmap/)).toBeNull();
});

it("reconciles a build whose reply was lost: a committed roadmap opens instead of Build again", async () => {
  let built = false;
  let posts = 0;
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return savedSyllabus;
    if (p === "/courses/c1/roadmaps") return built ? [roadmap] : [];
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      posts++;
      built = true; // committed, but the reply is lost
      return Response.json({ detail: "gateway" }, { status: 502 });
    }
    return undefined;
  });
  location.hash = "#syllabus/c1";
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  await waitFor(() => expect(location.hash).toBe("#roadmap/c1"));
  expect(posts).toBe(1);
  expect(screen.queryByRole("button", { name: "Build roadmap" })).toBeNull();
});

it("offers Build again only after the server confirms a failed build left no roadmap", async () => {
  let posts = 0;
  let listLoads = 0;
  let releaseList: () => void = () => {};
  let listGate: Promise<void> = Promise.resolve();
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return savedSyllabus;
    if (p === "/courses/c1/roadmaps") {
      listLoads++;
      return listGate.then(() => []);
    }
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      posts++;
      listGate = new Promise<void>((r) => (releaseList = r));
      return Response.json({ detail: "boom" }, { status: 500 });
    }
    return undefined;
  });
  location.hash = "#syllabus/c1";
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  const before = listLoads;
  await waitFor(() => expect(listLoads).toBe(before + 1));
  // While the roadmap list is re-read, Build stays busy: no second generate can start.
  expect((screen.getByRole("button", { name: "Building…" }) as HTMLButtonElement).disabled).toBe(true);
  releaseList();
  expect(await screen.findByText(/Could not build the roadmap/)).toBeTruthy();
  expect((screen.getByRole("button", { name: "Build roadmap" }) as HTMLButtonElement).disabled).toBe(false);
  expect(posts).toBe(1);
  expect(location.hash).toBe("#syllabus/c1");
});

it("shows a failed roadmap-list check with a retry, then Build after an empty list", async () => {
  let fail = true;
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return savedSyllabus;
    if (p === "/courses/c1/roadmaps") return fail ? Response.json({ detail: "boom" }, { status: 503 }) : [];
    return undefined;
  });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  expect(await screen.findByText("Could not check whether this course has a roadmap.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Build roadmap" })).toBeNull();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("button", { name: "Build roadmap" })).toBeTruthy();
  expect(screen.queryByText("Could not check whether this course has a roadmap.")).toBeNull();
});

it("does not navigate when the build finishes after the learner left the syllabus screen", async () => {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  let built = false;
  let c1Loads = 0;
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return savedSyllabus;
    if (p === "/courses/c1/roadmaps") {
      c1Loads++;
      return built ? [roadmap] : [];
    }
    if (m === "POST" && p === "/courses/c1/roadmap:generate")
      return gate.then(() => {
        built = true;
        return roadmap;
      });
    if (p === "/roadmaps/r1/edges") return [];
    return undefined;
  });
  function Leave() {
    const [on, setOn] = useState(true);
    return (
      <>
        <button type="button" onClick={() => setOn(false)}>
          leave
        </button>
        {on && <Syllabus arg="c1" />}
      </>
    );
  }
  location.hash = "#syllabus/c1";
  renderNight(<Leave />, { route: "syllabus", api });
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  fireEvent.click(screen.getByRole("button", { name: "leave" }));
  location.hash = "#library";
  const before = c1Loads;
  release();
  // The selected course's shared roadmap still refreshes, but the learner stays where they went.
  await waitFor(() => expect(c1Loads).toBeGreaterThan(before));
  await new Promise((r) => setTimeout(r, 30));
  expect(location.hash).toBe("#library");
});

it("still refreshes the shared roadmap when a syllabus update finishes after leaving Roadmap", async () => {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  let c1Loads = 0;
  const change = { key: "k1", action: "add", kind: "topic", title: "Tries", week: 3, node_id: null, before_title: null, before_week: null };
  const api = base((m, p) => {
    if (p === "/courses/c1/roadmaps") c1Loads++;
    if (m === "GET" && p === "/roadmaps/r1/syllabus-changes")
      return { roadmap_id: "r1", changes: [change], schedule: { moved: [], added: [], dropped: [] }, can_undo: false };
    if (m === "POST" && p === "/roadmaps/r1/syllabus-changes:apply") return gate.then(() => ({ ok: true }));
    return undefined;
  });
  function Leave() {
    const [on, setOn] = useState(true);
    return (
      <>
        <button type="button" onClick={() => setOn(false)}>
          leave
        </button>
        {on && <Roadmap />}
      </>
    );
  }
  renderNight(<Leave />, { route: "roadmap", api });
  await screen.findByRole("heading", { name: "Algorithms" });
  fireEvent.click(screen.getByRole("button", { name: /More/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Apply syllabus changes" }));
  fireEvent.click(await screen.findByRole("button", { name: /Apply/ }));
  fireEvent.click(screen.getByRole("button", { name: "leave" }));
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Algorithms" })).toBeNull());
  const before = c1Loads;
  release();
  await waitFor(() => expect(c1Loads).toBe(before + 1));
});

it("hides raw backend grounding logs, groups repeated week warnings, jumps to sections, and unlocks Confirm", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [
        { week: 1, topics: ["Intro"], estimated: true },
        { week: 2, topics: ["Arrays"], estimated: true },
        { week: 3, topics: ["Trees"], estimated: true },
        { week: 4, topics: ["Graphs"], estimated: true },
      ],
      outcomes: [],
      assessments: [{ name: "Final", weight: 100, due_week: 4 }],
      textbooks: [],
      warnings: [
        { code: "missing_source", message: "Dropped 6 value(s) not found on the cited source page", blocking: true, path: "" },
        { code: "ungrounded_field", message: "Field was not found on the source page.", blocking: true, path: "assessments.0.weight" },
      ],
    }),
  );
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const confirmBtn = (await screen.findByRole("button", { name: "Confirm syllabus" })) as HTMLButtonElement;
  expect(confirmBtn.disabled).toBe(true);
  // Raw backend log lines must not leak into the blocker panel.
  expect(screen.queryByText(/Dropped 6 value\(s\)/)).toBeNull();
  expect(screen.queryByText(/Field was not found on the source page\./)).toBeNull();
  // Repeated estimated-week warnings group into one Weeks 1–4 entry.
  expect(screen.getAllByText(/Weeks 1–4:/)).toHaveLength(1);

  fireEvent.click(screen.getByRole("button", { name: "Go to Assessments" }));
  expect(await screen.findByDisplayValue("Final")).toBeTruthy();

  fireEvent.change(screen.getByLabelText("Course start date"), { target: { value: "2026-09-01" } });
  fireEvent.change(screen.getByLabelText("Course end date"), { target: { value: "2026-12-20" } });
  const acks = screen.getAllByLabelText("I checked the source page and verified these values.");
  expect(acks).toHaveLength(2);
  acks.forEach((box) => fireEvent.click(box));

  await waitFor(() => expect(confirmBtn.disabled).toBe(false));
});

it("shows each value kept for review with its closest page text until the learner keeps it (#556)", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [{ week: 1, topics: ["Intro"] }],
      outcomes: [
        { code: "CLO1", description: "Analyse sorting algorithms" },
        { code: "CLO2", description: "Design hash tables" },
      ],
      assessments: [{ name: "Final", weight: 100, due_week: 1 }],
      textbooks: [],
      warnings: [
        { code: "unverified_field", message: 'Not written word for word on page 2; the closest text there is "analyse sorting and searching algorithms". Keep it or remove it.', blocking: true, path: "outcomes.0" },
        { code: "unverified_field", message: 'Not written word for word on page 2; the closest text there is "design and use hash tables". Keep it or remove it.', blocking: true, path: "outcomes.1" },
      ],
    }),
  );
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const confirmBtn = (await screen.findByRole("button", { name: "Confirm syllabus" })) as HTMLButtonElement;
  expect(confirmBtn.disabled).toBe(true);
  expect(screen.getByText(/“analyse sorting and searching algorithms”/)).toBeTruthy();
  expect(screen.getByText(/“design and use hash tables”/)).toBeTruthy();
  const acks = screen.getAllByLabelText("I checked the source page and verified these values.");
  expect(acks).toHaveLength(2);
  acks.forEach((box) => fireEvent.click(box));
  await waitFor(() => expect(confirmBtn.disabled).toBe(false));
});

it("supports adding, editing, and removing rows across all 5 syllabus blocks", async () => {
  let posted: {
    parsed: {
      course: Record<string, { value: string }>;
      outcomes: { code: string; text: string }[];
      weeks: { week: number; topics: unknown[] }[];
      assessments: { title: string; weight: number; due_week: number | null }[];
      textbooks: { title: string; authors: string; required: boolean }[];
    };
  } | null = null;
  const saved = {
    id: "s1",
    course_id: "c1",
    created_at: "2026-01-01T00:00:00Z",
    raw_text: JSON.stringify({
      course: { code: { value: "CS163" }, title: { value: "Algorithms" } },
      outcomes: [{ code: "CLO1", description: "Analyse" }],
      weeks: [{ week: 1, topics: ["Big-O"] }],
      assessments: [{ name: "Exam", weight: 100, due_week: 1 }],
      textbooks: [{ title: "CLRS", author: "Cormen", required: true }],
    }),
    learning_outcomes: [{ code: "CLO1", description: "Analyse" }],
    assessments: [{ name: "Exam", weight: 100, due_week: 1 }],
  };
  const api = base((m, p, b) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return saved;
    if (m === "PUT" && p === "/courses/c1/syllabus/s1") {
      posted = b as typeof posted;
      return saved;
    }
    return undefined;
  });

  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  await screen.findByDisplayValue("Big-O");

  fireEvent.change(screen.getByLabelText("Credits"), { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "+ Add week" }));
  fireEvent.change(screen.getByLabelText("Week 2, topic 1"), { target: { value: "Hashing" } });

  const tabs = screen.getByRole("tablist", { name: "Syllabus sections" });
  fireEvent.click(within(tabs).getByRole("tab", { name: /Outcomes/ }));
  fireEvent.click(screen.getByRole("button", { name: "+ Add outcome" }));
  fireEvent.change(screen.getByLabelText("Outcome CLO2"), { target: { value: "Design hash tables" } });

  fireEvent.click(within(tabs).getByRole("tab", { name: /Assessments/ }));
  fireEvent.change(screen.getByLabelText("Weight · Exam"), { target: { value: "40" } });
  fireEvent.click(screen.getByRole("button", { name: "+ Add assessment" }));
  fireEvent.change(screen.getByLabelText("Assessment 2"), { target: { value: "Final" } });
  fireEvent.change(screen.getByLabelText("Weight · Final"), { target: { value: "60" } });

  fireEvent.click(within(tabs).getByRole("tab", { name: /Textbooks/ }));
  fireEvent.click(screen.getByRole("button", { name: "+ Add textbook" }));
  fireEvent.change(screen.getByLabelText("Textbook 2"), { target: { value: "Algorithms" } });
  fireEvent.change(screen.getByLabelText("Author 2"), { target: { value: "Sedgewick" } });
  fireEvent.change(screen.getByLabelText("Role 2"), { target: { value: "recommended" } });
  fireEvent.click(screen.getByRole("button", { name: "Remove CLRS" }));

  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));
  await waitFor(() => expect(posted).not.toBeNull());
  expect(posted!.parsed.course.credits.value).toBe("4");
  expect(posted!.parsed.outcomes).toHaveLength(2);
  expect(posted!.parsed.weeks).toHaveLength(2);
  expect(posted!.parsed.assessments).toHaveLength(2);
  expect(posted!.parsed.textbooks).toMatchObject([{ title: "Algorithms", authors: "Sedgewick", required: false }]);
});

it("keeps Building… locked across unmount/remount and avoids duplicate generate requests (#443)", async () => {
  let releases: Array<() => void> = [];
  let generateCount = 0;
  const confirmed = {
    id: "s1",
    course_id: "c1",
    status: "confirmed",
    created_at: "2026-01-01T00:00:00Z",
    raw_text: JSON.stringify({
      course: { code: { value: "CS163" }, title: { value: "Algorithms" } },
      outcomes: [],
      weeks: [{ week: 1, topics: ["Big-O"] }],
      assessments: [],
      textbooks: [],
    }),
    learning_outcomes: [],
    assessments: [],
  };
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return confirmed;
    if (m === "GET" && p === "/courses/c1/roadmaps") return [];
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      generateCount++;
      return new Promise((resolve) => {
        releases.push(() => resolve({ id: "rm1", course_id: "c1", created_at: "2026-01-01", nodes: [], edges: [] }));
      });
    }
    return undefined;
  });

  const first = renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  const buildBtn = await screen.findByRole("button", { name: "Build roadmap" });
  fireEvent.click(buildBtn);
  expect((screen.getByRole("button", { name: "Building…" }) as HTMLButtonElement).disabled).toBe(true);
  first.unmount();

  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  await screen.findByDisplayValue("Big-O");
  expect((screen.getByRole("button", { name: "Building…" }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Confirm syllabus" }) as HTMLButtonElement).disabled).toBe(true);
  expect(generateCount).toBe(1);

  await act(async () => {
    releases.forEach((r) => r());
    await new Promise((r) => setTimeout(r, 20));
  });
});

it("supports Select all toggles for Estimated week & Hide and 1..n Outcome # fallback (#443)", async () => {
  const saved = {
    id: "s1",
    course_id: "c1",
    created_at: "2026-01-01T00:00:00Z",
    raw_text: JSON.stringify({
      course: { code: { value: "CS163" }, title: { value: "Algorithms" } },
      outcomes: [{ code: "", description: "Reason about complexity" }, { code: "CLO2", description: "Sort arrays" }],
      weeks: [
        { week: 1, estimated: true, topics: ["Big-O", "Recurrences"] },
        { week: 2, estimated: false, topics: ["Heaps"] },
      ],
      assessments: [],
      textbooks: [],
    }),
    learning_outcomes: [{ code: "", description: "Reason about complexity" }, { code: "CLO2", description: "Sort arrays" }],
    assessments: [],
  };
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return saved;
    return undefined;
  });

  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  await screen.findByDisplayValue("Big-O");

  const hideAll = screen.getByLabelText("Hide all syllabus topics") as HTMLInputElement;
  expect(hideAll.checked).toBe(false);
  fireEvent.click(hideAll);
  expect((screen.getByLabelText("Hide Big-O") as HTMLInputElement).checked).toBe(true);
  expect((screen.getByLabelText("Hide Heaps") as HTMLInputElement).checked).toBe(true);

  const estAll = screen.getByLabelText("Select all estimated weeks") as HTMLInputElement;
  expect(estAll.checked).toBe(true);
  fireEvent.click(estAll);
  expect((screen.getByLabelText("Week 1 is an estimated week") as HTMLInputElement).checked).toBe(false);

  const tabs = screen.getByRole("tablist", { name: "Syllabus sections" });
  fireEvent.click(within(tabs).getByRole("tab", { name: /Outcomes/ }));
  expect((screen.getByLabelText("# 1") as HTMLInputElement).placeholder).toBe("1");
  expect((screen.getByLabelText("# 2") as HTMLInputElement).value).toBe("CLO2");
});

it("shows non-blocking syllabus notices without disabling Confirm", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [{ week: 1, topics: ["Intro"], source_page: 1 }],
      outcomes: [],
      assessments: [{ name: "Final", weight: 100, due_week: 1, source_page: 1 }],
      textbooks: [],
      warnings: [
        { code: "garbled_text", message: "Some letters in this file could not be read.", blocking: false, path: "" },
        { code: "unknown_section", message: "Curriculum metadata was skipped.", blocking: false, path: "program_courses" },
        { code: "course_code_mismatch", message: "The file mentions CS999 instead of CS163.", blocking: false, path: "course" },
        { code: "assessment_order", message: "Midterm appears after Final.", blocking: false, path: "assessments.0" },
      ],
    }),
  );
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const confirmBtn = (await screen.findByRole("button", { name: "Confirm syllabus" })) as HTMLButtonElement;
  expect(confirmBtn.disabled).toBe(false);

  const notices = document.getElementById("sy-notices") as HTMLElement;
  expect(notices).toBeTruthy();
  expect(within(notices).getByText("Notes to check (optional):")).toBeTruthy();
  expect(within(notices).getByText("Some letters in this file could not be read.")).toBeTruthy();
  expect(within(notices).getByText("Curriculum metadata was skipped.")).toBeTruthy();
  expect(within(notices).getByText("The file mentions CS999 instead of CS163.")).toBeTruthy();
  expect(within(notices).getByText("Midterm appears after Final.")).toBeTruthy();
  expect(within(notices).getAllByRole("button", { name: /^Go to / })).toHaveLength(2);
  expect(within(notices).queryByRole("button", { name: /Weeks/ })).toBeNull();

  fireEvent.click(within(notices).getByRole("button", { name: "Go to Assessments" }));
  expect(await screen.findByDisplayValue("Final")).toBeTruthy();
});

it("keeps cleared CourseInfo fields explicitly empty when confirming syllabus", async () => {
  let put: { parsed: { course: Record<string, { value: string; source_page?: number }> } } | null = null;
  const saved = {
    id: "s1",
    course_id: "c1",
    created_at: "2026-01-01T00:00:00Z",
    raw_text: JSON.stringify({
      course: {
        code: { value: "CS163", source_page: 1 },
        title: { value: "Algorithms", source_page: 1 },
        term_start: { value: "2026-09-01", source_page: 1 },
        term_end: { value: "2026-12-20", source_page: 1 },
      },
      outcomes: [],
      weeks: [{ week: 1, topics: ["Big-O"] }],
      assessments: [{ name: "Exam", weight: 100, due_week: 1 }],
      textbooks: [],
    }),
    learning_outcomes: [],
    assessments: [{ name: "Exam", weight: 100, due_week: 1 }],
  };
  const api = base((m, p, b) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return saved;
    if (m === "PUT" && p === "/courses/c1/syllabus/s1") {
      put = b as typeof put;
      return saved;
    }
    return undefined;
  });

  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  await screen.findByDisplayValue("Big-O");

  fireEvent.change(screen.getByLabelText("Course code"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Course start date"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));

  await waitFor(() => expect(put).not.toBeNull());
  expect(put!.parsed.course.code).toEqual({ value: "" });
  expect(put!.parsed.course.term_start).toEqual({ value: "" });
  expect(put!.parsed.course.term_end).toEqual({ value: "2026-12-20", source_page: 1 });
});

it("stacks the labels of exams that share a column instead of overprinting them (#505)", () => {
  const stages = [{ id: "n1", title: "Topic 1", week: 1, tone: "available" as const, minutes: 60, origin: "syllabus", known: null }];
  const exams = [
    { id: "q", title: "Quiz", week: null },
    { id: "m", title: "Midterm exam", week: null },
  ];
  const model: RoadmapModel = { stages, exams, groups: [], edges: [], cycle: null, next: null, current: null, weekCount: 9, lit: 0 };
  const { container } = render(<RoadmapGraph model={model} L={labelsFor(false)} />);
  const ys = [...container.querySelectorAll(".g-milestone text")].map((t) => t.getAttribute("y"));
  expect(new Set(ys).size).toBe(2);
  expect(container.querySelectorAll(".g-milestone rect")).toHaveLength(1);
});

it("keeps a 35-week graph at a readable scale and lets it scroll; a short course still fits (#505)", () => {
  const graph = (weekCount: number) => {
    const stages = Array.from({ length: weekCount }, (_, i) => ({ id: `n${i + 1}`, title: `Topic ${i + 1}`, week: i + 1, tone: "available" as const, minutes: 60, origin: "syllabus", known: null }));
    const model: RoadmapModel = { stages, exams: [], groups: [], edges: [], cycle: null, next: null, current: null, weekCount, lit: 0 };
    const { container, unmount } = render(<RoadmapGraph model={model} L={labelsFor(false)} />);
    const minWidth = container.querySelector("svg")!.style.minWidth;
    unmount();
    return minWidth;
  };
  expect(graph(9)).toBe("");
  expect(parseFloat(graph(35))).toBeGreaterThanOrEqual(viewBox(35).w * 0.75 - 1);
});

it("shows syllabus check warnings in Vietnamese for K-12 learners (#505)", async () => {
  const api = base((m, p) => {
    if (p === "/me") return { ...me, account_level: "k12" };
    if (m === "GET" && p === "/courses/c1/syllabus")
      return { ...savedSyllabus, assessments: [{ name: "Giữa kỳ", weight: 0, due_week: 1 }] };
    return undefined;
  });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  expect(await screen.findByText(/Tổng tỉ lệ đang là 0%, cần đúng 100%/)).toBeTruthy();
  expect(screen.queryByText(/Total weight is/)).toBeNull();
});

it("truncates SVG labels on word boundaries without dangling parentheses (#505)", () => {
  expect(short("Task Decomposition, Anatomy of a Task", 22)).toBe("Task Decomposition…");
  expect(short("Performance Optimization, Caching", 22)).toBe("Performance…");
  expect(short("Trees (Balanced Search Trees)", 20)).toBe("Trees…");
  expect(short("Short title", 22)).toBe("Short title");
  expect(examLayout([{ id: "a", title: "Quiz", week: 5 }, { id: "b", title: "Midterm", week: 5 }], 8).map((s) => s.row)).toEqual([0, 1]);
});

it("names the repeated topic and its weeks in Vietnamese (#524 R4)", () => {
  const vi = syLabelsFor(true);
  expect(vi.warning("topic_repeated", "Topic 'Hàm số' appears in multiple weeks: 22, 23", 100)).toBe('Chủ đề "Hàm số" xuất hiện ở nhiều tuần: 22, 23.');
  expect(vi.warning("topic_repeated", "A topic repeats.", 100)).toBe("Có chủ đề xuất hiện ở nhiều tuần.");
  expect(vi.warning("ungrounded_field", "Due date or week was not found on the source page.", 100)).toBe("Có thông tin không thấy trên trang gốc nên đã được bỏ.");
  expect(syLabelsFor(false).warning("topic_repeated", "Topic 'A' appears in multiple weeks: 1, 2", 100)).toBe("Topic 'A' appears in multiple weeks: 1, 2");
});

it("zooms the roadmap graph around its middle and pans it by dragging (#524 R2)", () => {
  const stages = Array.from({ length: 4 }, (_, i) => ({ id: `n${i + 1}`, title: `Topic ${i + 1}`, week: i + 1, tone: "available" as const, minutes: 60, origin: "syllabus", known: null }));
  const model: RoadmapModel = { stages, exams: [], groups: [], edges: [], cycle: null, next: null, current: null, weekCount: 4, lit: 0 };
  const { container } = render(<RoadmapGraph model={model} L={labelsFor(false)} />);
  const svg = container.querySelector("svg")!;
  const vb = () => (svg.getAttribute("viewBox") ?? "").split(" ").map(Number);
  const [x0, y0, w0, h0] = vb();
  expect((screen.getByRole("button", { name: "Zoom out" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  const [x1, y1, w1, h1] = vb();
  expect(w1).toBeCloseTo(w0 / 1.4);
  expect(x1 + w1 / 2).toBeCloseTo(x0 + w0 / 2);
  expect(y1 + h1 / 2).toBeCloseTo(y0 + h0 / 2);
  // Drag the background left: the view moves right (jsdom has no layout, so 1 px = 1 unit / zoom).
  fireEvent.pointerDown(svg, { button: 0, clientX: 100, clientY: 50, pointerId: 1 });
  fireEvent.pointerMove(svg, { clientX: 72, clientY: 50, pointerId: 1 });
  fireEvent.pointerUp(svg, { pointerId: 1 });
  expect(vb()[0]).toBeCloseTo(x1 + 28 / 1.4);
  // A drag that starts on a stage leaves the view alone (the click opens the stage).
  fireEvent.pointerDown(svg.querySelector(".g-node")!, { button: 0, clientX: 100, clientY: 50, pointerId: 2 });
  fireEvent.pointerMove(svg, { clientX: 0, clientY: 50, pointerId: 2 });
  expect(vb()[0]).toBeCloseTo(x1 + 28 / 1.4);
  fireEvent.click(screen.getByRole("button", { name: "Show the whole roadmap" }));
  expect(vb()).toEqual([x0, y0, w0, h0]);
});

it("clamps a zoomed camera when the roadmap shrinks (#524)", () => {
  const makeModel = (weekCount: number): RoadmapModel => ({
    stages: Array.from({ length: weekCount }, (_, i) => ({ id: `n${i + 1}`, title: `Topic ${i + 1}`, week: i + 1, tone: "available" as const, minutes: 60, origin: "syllabus", known: null })),
    exams: [],
    groups: [],
    edges: [],
    cycle: null,
    next: null,
    current: null,
    weekCount,
    lit: 0,
  });
  const { container, rerender } = render(<RoadmapGraph model={makeModel(8)} L={labelsFor(false)} />);
  const svg = container.querySelector("svg")!;
  const vb = () => (svg.getAttribute("viewBox") ?? "").split(" ").map(Number);
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  // Pan far to the right edge of the 8-week viewBox.
  fireEvent.pointerDown(svg, { button: 0, clientX: 5000, clientY: 50, pointerId: 1 });
  fireEvent.pointerMove(svg, { clientX: 0, clientY: 50, pointerId: 1 });
  fireEvent.pointerUp(svg, { pointerId: 1 });
  rerender(<RoadmapGraph model={makeModel(2)} L={labelsFor(false)} />);
  const small = viewBox(2);
  const [x, y, w, h] = vb();
  expect(x).toBeLessThanOrEqual(small.x + small.w - w + 1e-6);
  expect(y).toBeLessThanOrEqual(small.y + small.h - h + 1e-6);
  expect(x).toBeGreaterThanOrEqual(small.x);
  expect(y).toBeGreaterThanOrEqual(small.y);
});

it("formats nested week topic warning paths as the week label", () => {
  const weeks = [
    { week: 1, topics: ["Intro"] },
    { week: 2, topics: ["Arrays"] },
    { week: 3, topics: ["Trees", "Graphs"] },
  ];
  expect(formatWeekPaths(["weeks.2.topics.1"], weeks, syLabelsFor(false))).toBe("Week 3");
  expect(formatWeekPaths(["weeks.0.topics.0", "weeks.1"], weeks, syLabelsFor(false))).toBe("Weeks 1–2");
});

it("prunes and re-indexes unverified_field warnings and reviewed keys on week removal", () => {
  const draft = {
    id: "",
    course_id: "c1",
    file_name: "s.pdf",
    pages: 1,
    raw_text: "",
    status: "draft" as const,
    outcomes: [],
    weeks: [],
    assessments: [],
    textbooks: [],
    warnings: [
      { code: "unverified_field", message: "w0", blocking: true, path: "weeks.0.topics.0" },
      { code: "unverified_field", message: "w1", blocking: true, path: "weeks.1.topics.1" },
      { code: "unverified_field", message: "w2", blocking: true, path: "weeks.2" },
    ],
    reviewed_warnings: ["unverified_field:weeks.0.topics.0", "unverified_field:weeks.1.topics.1"],
  };
  const next = pruneWarningsAt(draft, "weeks", 0);
  expect(next.warnings.map((w) => w.path)).toEqual(["weeks.0.topics.1", "weeks.1"]);
  expect(next.reviewed_warnings).toEqual(["unverified_field:weeks.0.topics.1"]);
});

it("keeps unverified_field warnings and reviewed ticks on their own row when weeks are sorted and merged", () => {
  const flag = (path: string) => ({ code: "unverified_field", message: path, blocking: true, path });
  const next = sortDraftWeeks({
    id: "",
    course_id: "c1",
    file_name: "s.pdf",
    pages: 1,
    raw_text: "",
    status: "draft" as const,
    outcomes: [],
    weeks: [
      { week: 3, topics: ["Trees"] },
      { week: 1, topics: ["Intro", "Arrays"] },
      { week: 3, topics: ["trees", "Heaps"] },
    ],
    assessments: [],
    textbooks: [],
    warnings: [flag("weeks.0.topics.0"), flag("weeks.1.topics.1"), flag("weeks.2.topics.1"), flag("weeks.2"), flag("outcomes.0")],
    reviewed_warnings: ["unverified_field:weeks.1.topics.1", "unverified_field:outcomes.0"],
  });
  expect(next.weeks.map((w) => [w.week, w.topics])).toEqual([[1, ["Intro", "Arrays"]], [3, ["Trees", "Heaps"]]]);
  expect(next.warnings.map((w) => w.path)).toEqual(["weeks.1.topics.0", "weeks.0.topics.1", "weeks.1.topics.1", "weeks.1", "outcomes.0"]);
  expect(next.reviewed_warnings).toEqual(["unverified_field:weeks.0.topics.1", "unverified_field:outcomes.0"]);
});

it("clears and re-indexes unverified_field warnings when deleting rows in Syllabus", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [
        { week: 1, topics: ["Custom bad", "Custom ok"], topic_details: [{ origin: "user_custom" }, { origin: "user_custom" }] },
        { week: 2, topics: ["Custom week"], topic_details: [{ origin: "user_custom" }] },
      ],
      outcomes: [
        { code: "CLO1", description: "Bad outcome", source_page: 1 },
        { code: "CLO2", description: "Second outcome", source_page: 1 },
      ],
      assessments: [
        { name: "Quiz", weight: 50, due_week: 1, source_page: 1 },
        { name: "Final", weight: 50, due_week: 2, source_page: 1 },
      ],
      textbooks: [
        { title: "Book A", author: "Author A", required: true, source_page: 1 },
        { title: "Book B", author: "Author B", required: true, source_page: 1 },
      ],
      warnings: [
        { code: "unverified_field", message: 'Not written word for word; "close clo1"', blocking: true, path: "outcomes.0" },
        { code: "unverified_field", message: 'Not written word for word; "close clo2"', blocking: true, path: "outcomes.1" },
        { code: "unverified_field", message: 'Not written word for word; "close topic"', blocking: true, path: "weeks.0.topics.0" },
        { code: "unverified_field", message: 'Not written word for word; "close assess"', blocking: true, path: "assessments.0" },
        { code: "unverified_field", message: 'Not written word for word; "close book"', blocking: true, path: "textbooks.0" },
      ],
      reviewed_warnings: ["unverified_field:outcomes.1"],
    }),
  );
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const confirmBtn = (await screen.findByRole("button", { name: "Confirm syllabus" })) as HTMLButtonElement;
  expect(confirmBtn.disabled).toBe(true);

  // Deleting the unverified custom topic clears its warning.
  expect(screen.getByText(/close topic/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove topic Custom bad" }));
  await waitFor(() => expect(screen.queryByText(/close topic/)).toBeNull());

  // Deleting outcomes.0 clears its warning while keeping outcomes.1 (now outcomes.0) reviewed!
  const tabs = screen.getByRole("tablist", { name: "Syllabus sections" });
  fireEvent.click(within(tabs).getByRole("tab", { name: /Outcomes/ }));
  expect(screen.getByText(/close clo1/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove CLO1" }));
  await waitFor(() => expect(screen.queryByText(/close clo1/)).toBeNull());
  expect(screen.queryByText(/close clo2/)).toBeNull();

  // Deleting assessments.0 clears its warning.
  fireEvent.click(within(tabs).getByRole("tab", { name: /Assessments/ }));
  expect(screen.getByText(/close assess/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove Quiz" }));
  await waitFor(() => expect(screen.queryByText(/close assess/)).toBeNull());

  // Deleting textbooks.0 clears its warning.
  fireEvent.click(within(tabs).getByRole("tab", { name: /Textbooks/ }));
  expect(screen.getByText(/close book/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove Book A" }));
  await waitFor(() => expect(screen.queryByText(/close book/)).toBeNull());
});

it("validates manually typed term dates and keeps DateField controls accessible (#565)", async () => {
  termDraft({});
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const startInput = (await screen.findByLabelText("Course start date")) as HTMLInputElement;
  const endInput = screen.getByLabelText("Course end date") as HTMLInputElement;
  const confirmBtn = screen.getByRole("button", { name: "Confirm syllabus" }) as HTMLButtonElement;

  // Labels point via htmlFor to the text input; the calendar button is accessible and not nested in <label>.
  expect(startInput.closest("label")).toBeNull();
  const startPickerBtn = screen.getByRole("button", { name: "Pick date for Course start date" });
  expect(startPickerBtn.closest("label")).toBeNull();
  expect(startPickerBtn.getAttribute("aria-hidden")).toBeNull();

  // Impossible calendar date stays editable and blocks Confirm.
  fireEvent.change(startInput, { target: { value: "31/02/2026" } });
  fireEvent.blur(startInput);
  expect(startInput.value).toBe("31/02/2026");
  expect(confirmBtn.disabled).toBe(true);
  expect(screen.getByText(/Invalid start date/)).toBeTruthy();

  // Valid DD/MM/YYYY normalizes on blur and unlocks Confirm.
  fireEvent.change(startInput, { target: { value: "01/09/2026" } });
  fireEvent.blur(startInput);
  fireEvent.change(endInput, { target: { value: "31/12/2026" } });
  fireEvent.blur(endInput);
  expect(startInput.value).toBe("2026-09-01");
  expect(endInput.value).toBe("2026-12-31");
  await waitFor(() => expect(confirmBtn.disabled).toBe(false));
});

it("plays the genesis construction animation when building a roadmap with topics from #syllabus", async () => {
  const populatedRoadmap = {
    ...roadmap,
    nodes: [
      { id: "n1", type: "topic", title: "Arrays", week: 1, status: "available" },
      { id: "n2", type: "topic", title: "Trees", week: 2, status: "locked" },
    ],
  };
  let built = false;
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return savedSyllabus;
    if (p === "/courses/c1/roadmaps") return built ? [populatedRoadmap] : [];
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      built = true;
      return populatedRoadmap;
    }
    if (p === "/roadmaps/r1/edges") return [{ parent_id: "n1", child_id: "n2", kind: "strict" }];
    if (p === "/roadmaps/r1/graph") return { nodes: populatedRoadmap.nodes, edges: [{ parent_id: "n1", child_id: "n2", kind: "strict" }] };
    return undefined;
  });
  location.hash = "#syllabus/c1";
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
  expect(document.body.classList.contains("building")).toBe(true);
  act(() => fireEvent.click(skip));
  await waitFor(() => expect(location.hash).toBe("#roadmap/c1"), { timeout: 3000 });
  expect(document.body.classList.contains("building")).toBe(false);
  expect(document.getElementById("backdrop")?.textContent).toContain("Arrays");
});

it("cancels genesis cleanly without navigating when leaving #syllabus mid-animation", async () => {
  onTestFinished(() => {
    vi.useRealTimers();
  });
  const populatedRoadmap = {
    ...roadmap,
    nodes: [{ id: "n1", type: "topic", title: "Graphs", week: 1, status: "available" }],
  };
  let built = false;
  const api = base((m, p) => {
    if (m === "GET" && p === "/courses/c1/syllabus") return savedSyllabus;
    if (p === "/courses/c1/roadmaps") return built ? [populatedRoadmap] : [];
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      built = true;
      return populatedRoadmap;
    }
    if (p === "/roadmaps/r1/edges") return [];
    return undefined;
  });
  function Leave() {
    const [on, setOn] = useState(true);
    return (
      <>
        <button type="button" onClick={() => setOn(false)}>
          leave
        </button>
        {on && <Syllabus arg="c1" />}
      </>
    );
  }
  location.hash = "#syllabus/c1";
  renderNight(<Leave />, { route: "syllabus", api });
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
  vi.useFakeTimers();
  try {
    location.hash = "#library";
    fireEvent.click(screen.getByRole("button", { name: "leave" }));
    await act(async () => {
      vi.advanceTimersByTime(10000);
    });
    expect(document.body.classList.contains("building")).toBe(false);
    expect(activeBuilds.size).toBe(0);
    expect(location.hash).toBe("#library");
  } finally {
    vi.useRealTimers();
  }
});

it("keeps genesis nodes across #syllabus → #roadmap handoff and prevents cross-course node bleed in NightApp", async () => {
  onTestFinished(() => {
    document.body.className = "";
    location.hash = "";
  });
  const c1Topics = [{ id: "n1", type: "topic", title: "Arrays", week: 1, status: "available" }];
  const c1Roadmap = { ...roadmap, id: "r1", course_id: "c1", nodes: c1Topics };
  const c2Course = { id: "c2", title: "Networks", code: "CS200" };
  let built = false;
  installSampleTransport(async (url, init = {}) => {
    const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const m = (init.method || "GET").toUpperCase();
    if (p === "/me") return Response.json(me);
    if (p === "/courses") return Response.json([...courses, c2Course]);
    if (p === "/courses/c1/syllabus") return Response.json(savedSyllabus);
    if (p === "/courses/c1/roadmaps") return Response.json(built ? [c1Roadmap] : []);
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      built = true;
      return Response.json(c1Roadmap);
    }
    if (p === "/roadmaps/r1/edges") return Response.json([]);
    if (p === "/roadmaps/r1/graph") return Response.json({ nodes: c1Topics, edges: [] });
    if (p === "/courses/c1/workspace") return Response.json({ ...workspace, roadmap_id: "r1", stages: [stage("n1", "Arrays", 1)] });
    if (p === "/courses/c2/roadmaps") return Response.json([]);
    if (p === "/courses/c2/workspace") return Response.json({ ...workspace, roadmap_id: null, course_info: c2Course, stages: [] });
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);
  const origMatchMedia = window.matchMedia;
  if (typeof window.matchMedia !== "function") {
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
    onTestFinished(() => {
      window.matchMedia = origMatchMedia;
    });
  }
  localStorage.setItem("pathly.night.course", "c1");
  location.hash = "#syllabus/c1";
  render(<NightApp />);

  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
  expect(document.getElementById("backdrop")?.textContent).toContain("CS163");
  act(() => fireEvent.click(skip));
  // Completing/skipping places all topics before the roadmap refresh lands.
  expect(document.getElementById("backdrop")?.textContent).toContain("Arrays");
  await waitFor(() => expect(location.hash).toBe("#roadmap/c1"), { timeout: 3000 });
  expect(document.getElementById("backdrop")?.textContent).toContain("Arrays");

  // Switching to c2 (which has no roadmap yet) must never render c1's topics under c2's hub.
  const switcher = await screen.findByRole("combobox", { name: "Course" });
  fireEvent.change(switcher, { target: { value: "c2" } });
  await waitFor(() => expect(location.hash).toBe("#roadmap/c2"));
  await waitFor(() => expect(document.getElementById("backdrop")?.textContent).not.toContain("Arrays"));
});

it("lets learners edit week numbers and sort/merge duplicate out-of-order weeks (bug 5)", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [
        { week: 1, topics: ["Network models"], topic_details: [{ origin: "syllabus", source_page: 1 }], source_page: 1 },
        { week: 3, topics: ["Application layer"], topic_details: [{ origin: "syllabus", hidden: true, source_page: 2 }], source_page: 2 },
        { week: 3, topics: ["Transport layer"], topic_details: [{ origin: "user_custom", source_page: 3 }], source_page: 3 },
        { week: 2, topics: ["Physical media"], topic_details: [{ origin: "syllabus", source_page: 1 }], source_page: 1 },
        { week: 60, topics: ["Quantum networking"], topic_details: [{ origin: "syllabus", source_page: 2 }], source_page: 2 },
        { week: 5, topics: ["Routing algorithms"], topic_details: [{ origin: "syllabus", source_page: 2 }], source_page: 2 },
        { week: 5, topics: ["Routing algorithms"], topic_details: [{ origin: "syllabus", source_page: 2 }], source_page: 2 },
      ],
      outcomes: [],
      assessments: [{ name: "Final", weight: 100, due_week: 5 }],
      textbooks: [],
      warnings: [],
    }),
  );
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const confirmBtn = (await screen.findByRole("button", { name: "Confirm syllabus" })) as HTMLButtonElement;
  expect(confirmBtn.disabled).toBe(true);

  fireEvent.click(screen.getByRole("button", { name: "Sort weeks" }));
  // Duplicate W3 rows merged (both topics kept with hidden + origin), duplicate W5 deduped, sorted W1, W2, W3, W5, W60.
  expect((screen.getByLabelText("Week number, row 1") as HTMLInputElement).value).toBe("1");
  expect((screen.getByLabelText("Week number, row 2") as HTMLInputElement).value).toBe("2");
  expect((screen.getByLabelText("Week number, row 3") as HTMLInputElement).value).toBe("3");
  expect((screen.getByLabelText("Week number, row 4") as HTMLInputElement).value).toBe("5");
  expect((screen.getByLabelText("Week number, row 5") as HTMLInputElement).value).toBe("60");
  // Original syllabus topics stay read-only and hidden state is preserved.
  expect((screen.getByDisplayValue("Application layer") as HTMLInputElement).readOnly).toBe(true);
  expect((screen.getByLabelText("Hide Application layer") as HTMLInputElement).checked).toBe(true);
  expect((screen.getByDisplayValue("Transport layer") as HTMLInputElement).readOnly).toBe(false);
  expect(screen.getAllByDisplayValue("Routing algorithms")).toHaveLength(1);

  // Edit out-of-range week 60 to week 6 -> unlocks Confirm!
  fireEvent.change(screen.getByLabelText("Week number, row 5"), { target: { value: "6" } });
  await waitFor(() => expect(confirmBtn.disabled).toBe(false));
});

it("avoids contradicting green 100% banner on out-of-range weights and allows all-empty weights (bug 6)", async () => {
  sessionStorage.setItem(
    "pathly.syllabusDraft.c1",
    JSON.stringify({
      course_id: "c1",
      status: "draft",
      weeks: [{ week: 1, topics: ["Intro"] }],
      outcomes: [],
      assessments: [
        { name: "Homework", weight: -10, due_week: 1 },
        { name: "Final", weight: 110, due_week: 1 },
        { name: "Bonus", weight: 0, due_week: 1 },
      ],
      textbooks: [],
      warnings: [],
    }),
  );
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  const confirmBtn = (await screen.findByRole("button", { name: "Confirm syllabus" })) as HTMLButtonElement;
  expect(confirmBtn.disabled).toBe(true);
  expect(screen.queryByText(/Total weight is 100%/)).toBeNull();
  expect(screen.getAllByText(/between 0% and 100%/i).length).toBeGreaterThan(0);

  fireEvent.click(within(screen.getByRole("tablist", { name: "Syllabus sections" })).getByRole("tab", { name: /Assessments/ }));
  expect(screen.queryByText("Weights add up to 100%.")).toBeNull();
  expect(screen.getAllByText(/between 0% and 100%/i).length).toBeGreaterThan(0);

  // Clearing all weights unblocks Confirm and does not show green 100%.
  fireEvent.change(screen.getByLabelText("Weight · Homework"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Weight · Final"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Weight · Bonus"), { target: { value: "" } });
  await waitFor(() => expect(confirmBtn.disabled).toBe(false));
  expect(screen.queryByText("Weights add up to 100%.")).toBeNull();
  expect(screen.getByText(/No assessment weights are set/i)).toBeTruthy();
});

it("patches the course title and refreshes courses when Course title is edited and confirmed (bug 7)", async () => {
  const patches: unknown[] = [];
  let courseLoads = 0;
  const saved = {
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
  const api = base((m, p, b) => {
    if (m === "GET" && p === "/courses") {
      courseLoads++;
      return courses;
    }
    if (m === "GET" && p === "/courses/c1/syllabus") return saved;
    if (m === "PUT" && p === "/courses/c1/syllabus/s1") return saved;
    if (m === "PATCH" && p === "/courses/c1") {
      patches.push(b);
      return { ...courses[0], ...(b as Record<string, unknown>) };
    }
    return undefined;
  });

  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  await screen.findByDisplayValue("Big-O");
  const beforeLoads = courseLoads;
  fireEvent.change(screen.getByLabelText("Course title"), { target: { value: "Operating Systems" } });
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));
  await waitFor(() => expect(patches).toEqual([{ title: "Operating Systems" }]));
  await waitFor(() => expect(courseLoads).toBeGreaterThan(beforeLoads));
});

it("names the specific Course information fields in grounding warnings in English and Vietnamese (bug 8)", async () => {
  const draft = {
    course_id: "c1",
    status: "draft",
    weeks: [{ week: 1, topics: ["Intro"] }],
    outcomes: [],
    assessments: [{ name: "Exam", weight: 100, due_week: 1 }],
    textbooks: [],
    warnings: [
      { code: "ungrounded_field", message: "Field was not found on the source page.", blocking: true, path: "course.code" },
      { code: "ungrounded_field", message: "Field was not found on the source page.", blocking: true, path: "course.title" },
      { code: "ungrounded_field", message: "Field was not found on the source page.", blocking: true, path: "course.credits" },
      { code: "ungrounded_field", message: "Field was not found on the source page.", blocking: true, path: "course.term_start" },
      { code: "ungrounded_field", message: "Field was not found on the source page.", blocking: true, path: "course.term_end" },
      { code: "ungrounded_field", message: "Field was not found on the source page.", blocking: true, path: "course.language" },
    ],
  };
  sessionStorage.setItem("pathly.syllabusDraft.c1", JSON.stringify(draft));
  const enView = renderNight(<Syllabus arg="c1" />, { route: "syllabus", api: base() });
  expect(
    await screen.findByText(/Course information \(Course code, Course title, Credits, Course start date, Course end date, Language\)/),
  ).toBeTruthy();
  enView.unmount();

  sessionStorage.setItem("pathly.syllabusDraft.c1", JSON.stringify(draft));
  renderNight(<Syllabus arg="c1" />, {
    route: "syllabus",
    api: base((_m, p) => (p === "/me" ? { ...me, account_level: "k12" } : undefined)),
  });
  expect(
    await screen.findByText(/Thông tin môn học \(Mã môn, Tên môn học, Số tín chỉ, Ngày bắt đầu môn học, Ngày kết thúc môn học, Ngôn ngữ\)/),
  ).toBeTruthy();
});

it("omits the raw course UUID from Proposals Ask Mina prompts while keeping courseId in context", async () => {
  const uuid = "4b746d13-1111-2222-3333-444444444444";
  const osCourses = [{ id: uuid, title: "Operating Systems", code: "CS301" }];
  const osRoadmap = { ...roadmap, course_id: uuid, title: "Operating Systems" };
  const osWorkspace = { ...workspace, course_info: { id: uuid, title: "Operating Systems", code: "CS301" } };
  const seen: { courseId?: string; prompt?: string }[] = [];

  function Probe() {
    const { context } = useMina();
    if (context.prompt && seen.at(-1)?.prompt !== context.prompt) {
      seen.push({ courseId: context.courseId, prompt: context.prompt });
    }
    return null;
  }

  const api = base((m, p) => {
    if (p === "/courses") return osCourses;
    if (p === `/courses/${uuid}/roadmaps`) return [osRoadmap];
    if (p === `/courses/${uuid}/workspace`) return osWorkspace;
    if (m === "POST" && p === `/courses/${uuid}/roadmap:propose`) {
      return {
        proposal_id: "p1",
        summary: "Adjust timing.",
        changes: [{ node_id: "n2", action: "adjust_minutes", reason: "Fits budget.", to_value: 45 }],
      };
    }
    return undefined;
  });

  renderNight(
    <>
      <Probe />
      <Roadmap />
    </>,
    { route: "roadmap", api },
  );
  await screen.findByRole("heading", { name: "Operating Systems" });
  fireEvent.change(screen.getByLabelText("Learning goal"), { target: { value: "Focus on scheduling" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask Mina to fix" }));
  await waitFor(() => expect(seen).toHaveLength(1));
  expect(seen[0].courseId).toBe(uuid);
  expect(seen[0].prompt).toBe("Help me revise the roadmap for Operating Systems. Focus on scheduling");
  expect(seen[0].prompt).not.toContain(uuid);

  fireEvent.click(screen.getByRole("button", { name: "Get suggestions" }));
  const change = await screen.findByRole("group", { name: "Merge sort" });
  fireEvent.click(within(change).getByRole("button", { name: "Ask Mina" }));
  await waitFor(() => expect(seen).toHaveLength(2));
  expect(seen[1].courseId).toBe(uuid);
  expect(seen[1].prompt).toContain("Help me revise the roadmap for Operating Systems.");
  expect(seen[1].prompt).not.toContain(uuid);
});

it("lets the learner reword and remove topics of an unsaved AI draft, and says who wrote it (#588)", async () => {
  let sent: { weeks?: { topics: unknown[] }[] } | null = null;
  keepDraft("c1", {
    id: "", course_id: "c1", course: { title: { value: "Chess" } }, raw_text: "", file_name: "", pages: 0, status: "draft",
    warnings: [], outcomes: [], weeks: [{ week: 1, topics: ["Openings", "Endgames"] }], assessments: [], textbooks: [],
  });
  const api = base((m, p, b) => {
    if (p === "/courses") return [{ ...courses[0], origin: "ai_draft" }];
    if (m === "POST" && p === "/courses/c1/syllabus") {
      sent = b as typeof sent;
      return { id: "s9" };
    }
    return undefined;
  });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  expect(await screen.findByText(/AI wrote this outline/)).toBeTruthy();
  expect(screen.queryByText("Original syllabus")).toBeNull();
  fireEvent.change(screen.getByDisplayValue("Openings"), { target: { value: "Italian Game" } });
  fireEvent.click(screen.getByRole("button", { name: /Remove.*Endgames/ }));
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));
  await waitFor(() => expect(sent).toBeTruthy());
  expect(JSON.stringify(sent)).toContain("Italian Game");
  expect(JSON.stringify(sent)).not.toContain("Endgames");
  // Saved: the roadmap follows these titles now, so they lock like any syllabus.
  await waitFor(() => expect((screen.getByDisplayValue("Italian Game") as HTMLInputElement).readOnly).toBe(true));
});

it("cleanDraft preserves blank original topics unless freeTopics is enabled (#588)", () => {
  const draft = {
    id: "",
    course_id: "c1",
    raw_text: "",
    file_name: "",
    pages: 0,
    status: "draft" as const,
    warnings: [],
    outcomes: [],
    assessments: [],
    textbooks: [],
    weeks: [
      {
        week: 1,
        topics: ["", "", "Keep"],
        topic_details: [{ origin: "syllabus" as const }, { origin: "user_custom" as const }, { origin: "syllabus" as const }],
      },
    ],
  };
  expect(cleanDraft(draft).weeks[0].topics).toEqual(["", "Keep"]);
  expect(cleanDraft(draft).weeks[0].topic_details).toEqual([{ origin: "syllabus" }, { origin: "syllabus" }]);
  expect(cleanDraft(draft, true).weeks[0].topics).toEqual(["Keep"]);
  expect(cleanDraft(draft, true).weeks[0].topic_details).toEqual([{ origin: "syllabus" }]);
});

it("confirms an unsaved AI draft at #syllabus/ai-draft via syllabus:draft/confirm (#588)", async () => {
  let confirmBody: Record<string, unknown> | null = null;
  let confirmed = false;
  keepDraft("ai-draft", {
    id: "",
    course_id: "",
    course: { title: { value: "Chess mastery" }, language: { value: "en" } },
    ai_draft: { level: "university", language: "en" },
    raw_text: "",
    file_name: "",
    pages: 0,
    status: "draft",
    warnings: [],
    outcomes: [],
    weeks: [{ week: 1, topics: ["Openings", ""] }],
    assessments: [],
    textbooks: [],
  });
  const api = base((m, p, b) => {
    if (p === "/courses") return confirmed ? [{ id: "crs_new", title: "Chess mastery", origin: "ai_draft", gating_mode: "soft" }] : courses;
    if (m === "POST" && p === "/syllabus:draft/confirm") {
      confirmBody = b as Record<string, unknown>;
      confirmed = true;
      return { course: { id: "crs_new", title: "Chess mastery", origin: "ai_draft", gating_mode: "soft" }, syllabus: { id: "s_new", course_id: "crs_new" } };
    }
    return undefined;
  });
  renderNight(<Syllabus arg="ai-draft" />, { route: "syllabus", api });
  expect(await screen.findByText(/AI wrote this outline/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));
  await waitFor(() => expect(confirmBody).not.toBeNull());
  expect(confirmBody).toMatchObject({ title: "Chess mastery", level: "university", language: "en" });
  expect((confirmBody as unknown as { syllabus: { parsed: { weeks: { topics: string[] }[] } } }).syllabus.parsed.weeks[0].topics).toEqual(["Openings"]);
  await waitFor(() => expect(location.hash).toBe("#syllabus/crs_new"));
});

it("keeps a zero-course learner on #syllabus/ai-draft inside NightApp instead of redirecting to #start", async () => {
  onTestFinished(() => {
    document.body.className = "";
    location.hash = "";
  });
  keepDraft("ai-draft", {
    id: "",
    course_id: "",
    course: { title: { value: "Chess mastery" }, language: { value: "en" } },
    ai_draft: { level: "university", language: "en" },
    raw_text: "",
    file_name: "",
    pages: 0,
    status: "draft",
    warnings: [],
    outcomes: [],
    weeks: [{ week: 1, topics: ["Openings"] }],
    assessments: [],
    textbooks: [],
  });
  installSampleTransport(async (url) => {
    const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    if (p === "/me") return Response.json(me);
    if (p === "/courses") return Response.json([]);
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);
  if (typeof window.matchMedia !== "function")
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  location.hash = "#syllabus/ai-draft";
  render(<NightApp />);

  expect(await screen.findByText(/AI wrote this outline/)).toBeTruthy();
  expect(screen.getByDisplayValue("Openings")).toBeTruthy();
  expect(location.hash).toBe("#syllabus/ai-draft");
});

it("treats an uploaded real syllabus on an ai_draft course as Original syllabus and reloads courses on confirm", async () => {
  let courseLoads = 0;
  keepDraft("c1", {
    id: "",
    course_id: "c1",
    course: { title: { value: "Algorithms" } },
    raw_text: "",
    file_name: "syllabus.pdf",
    pages: 2,
    source_pages: { 1: "Week 1: Recursion", 2: "Assessment" },
    status: "draft",
    warnings: [],
    outcomes: [],
    weeks: [{ week: 1, topics: ["Recursion"], source_page: 1 }],
    assessments: [],
    textbooks: [],
  });
  const api = base((m, p) => {
    if (p === "/courses") {
      courseLoads++;
      return [{ ...courses[0], origin: "ai_draft", gating_mode: "soft" }];
    }
    if (m === "POST" && p === "/courses/c1/syllabus") return { id: "s10", course_id: "c1" };
    return undefined;
  });
  renderNight(<Syllabus arg="c1" />, { route: "syllabus", api });
  const topic = (await screen.findByDisplayValue("Recursion")) as HTMLInputElement;
  expect(topic.readOnly).toBe(true);
  expect(screen.getByText("Original syllabus")).toBeTruthy();
  expect(screen.queryByText(/AI wrote this outline/)).toBeNull();
  const before = courseLoads;
  fireEvent.click(screen.getByRole("button", { name: "Confirm syllabus" }));
  await waitFor(() => expect(courseLoads).toBeGreaterThan(before));
});

it("resolves milestone weeks and edges in commitSyllabusRoadmap lost-reply recovery", async () => {
  const recovered = {
    ...roadmap,
    id: "r_rec",
    nodes: [
      { id: "t1", type: "topic", title: "Trees", week: 3 },
      { id: "m1", type: "milestone", title: "Final", week: null },
    ],
  };
  let committed = false;
  installSampleTransport(async (url, init = {}) => {
    const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const m = (init.method || "GET").toUpperCase();
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      committed = true;
      return Response.json({ detail: "gateway" }, { status: 502 });
    }
    if (m === "GET" && p === "/courses/c1/roadmaps") return Response.json(committed ? [recovered] : []);
    if (m === "GET" && p === "/roadmaps/r_rec/edges") return Response.json([{ parent_id: "t1", child_id: "m1", kind: "covers" }]);
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);

  const res = await commitSyllabusRoadmap("s1", "c1", "/courses/c1/roadmaps", () => true);
  expect(res?.ok).toBe(true);
  if (!res?.ok) return;
  expect(res.nodes.find((n) => n.id === "m1")?.week).toBe(4);
  expect(res.edges).toEqual([{ parent_id: "t1", child_id: "m1", kind: "covers" }]);
});

it("preserves genesis nodes in NightApp when post-build roadmap reload takes longer than 1500ms from null", async () => {
  onTestFinished(() => {
    document.body.className = "";
    location.hash = "";
  });
  const origMatchMedia = window.matchMedia;
  if (typeof window.matchMedia !== "function") {
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
    onTestFinished(() => {
      window.matchMedia = origMatchMedia;
    });
  }
  const c1Topics = [{ id: "n1", type: "topic", title: "Arrays", week: 1, status: "available" }];
  const c1Roadmap = { ...roadmap, id: "r1", course_id: "c1", nodes: c1Topics };
  let built = false;
  let initialLoads = 0;
  let graphLoaded = false;
  let releaseReload!: () => void;
  const reloadGate = new Promise<void>((r) => (releaseReload = r));
  installSampleTransport(async (url, init = {}) => {
    const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const m = (init.method || "GET").toUpperCase();
    if (p === "/me") return Response.json(me);
    if (p === "/courses") return Response.json(courses);
    if (p === "/courses/c1/syllabus") return Response.json(savedSyllabus);
    if (p === "/courses/c1/roadmaps") {
      if (built) {
        await reloadGate;
        return Response.json([c1Roadmap]);
      }
      initialLoads++;
      return Response.json([]);
    }
    if (m === "POST" && p === "/courses/c1/roadmap:generate") {
      built = true;
      return Response.json(c1Roadmap);
    }
    if (p === "/roadmaps/r1/edges") return Response.json([]);
    if (p === "/roadmaps/r1/graph") {
      graphLoaded = true;
      return Response.json({ nodes: c1Topics, edges: [] });
    }
    if (p === "/courses/c1/workspace") return Response.json({ ...workspace, roadmap_id: "r1", stages: [stage("n1", "Arrays", 1)] });
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);
  localStorage.setItem("pathly.night.course", "c1");
  location.hash = "#syllabus/c1";
  render(<NightApp />);

  await waitFor(() => expect(initialLoads).toBeGreaterThanOrEqual(2));
  fireEvent.click(await screen.findByRole("button", { name: "Build roadmap" }));
  const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
  act(() => fireEvent.click(skip));
  // Post-build reload is still pending past the 1500ms handoff timeout; navigation proceeds while roadmap is undefined.
  await waitFor(() => expect(location.hash).toBe("#roadmap/c1"), { timeout: 3500 });
  expect(document.getElementById("backdrop")?.textContent).toContain("Arrays");

  act(() => releaseReload());
  await waitFor(() => expect(graphLoaded).toBe(true));
  expect(document.getElementById("backdrop")?.textContent).toContain("Arrays");
});

it("offers retry then Build after switching away from a course with a roadmap (#640)", async () => {
  let fail = true;
  function SwitchCourse() {
    const [id, setId] = useState("c1");
    return <><button onClick={() => setId("c2")}>Switch course</button><Syllabus arg={id} /></>;
  }
  const api = base((_m, path) => {
    if (path === "/courses") return [...courses, { id: "c2", title: "Networks", code: "CS200" }];
    if (path === "/courses/c1/syllabus") return savedSyllabus;
    if (path === "/courses/c1/roadmaps") return [roadmap];
    if (path === "/courses/c2/syllabus") return { ...savedSyllabus, id: "s2", course_id: "c2" };
    if (path === "/courses/c2/roadmaps") return fail ? Response.json({ detail: "offline" }, { status: 500 }) : [];
    return undefined;
  });
  renderNight(<SwitchCourse />, { route: "syllabus", api });
  await screen.findByLabelText(/Hide Heaps/);
  fireEvent.click(screen.getByText("Switch course"));
  const error = await screen.findByText(/Could not check whether this course/);
  fail = false;
  fireEvent.click(error.closest('[role="alert"]')!.querySelector("button")!);
  expect(await screen.findByRole("button", { name: "Build roadmap" })).toBeTruthy();
});

// ---- the stage to study next (#692) ----
type PathNode = Parameters<typeof nextStage>[1][number];
type PathGraph = NonNullable<Parameters<typeof nextStage>[2]>;
const pathNode = (id: string, week: number | null, status = "available", over: Partial<PathNode> = {}) =>
  ({ id, title: id, type: "topic", week, resolved_week: week, status, gate_locked: status === "locked", ...over }) as PathNode;
const pathGraph = (edges: [string, string, string?][], known: string[] = []) =>
  ({ nodes: known.map((id) => ({ id, title: id, type: "topic", known: "learner" })), edges: edges.map(([parent_id, child_id, kind = "strict"]) => ({ parent_id, child_id, kind })) }) as unknown as PathGraph;
const nextIds = (r: ReturnType<typeof nextStage>) => [r.next?.id ?? null, r.after.map((n) => n.id)];

it("nextStage follows a prerequisite edge first, then the roadmap order", () => {
  const path = [pathNode("a", 1), pathNode("b", 2), pathNode("c", 3), pathNode("d", 4)];
  expect(nextIds(nextStage("a", path, pathGraph([["a", "c"]])))).toEqual(["c", ["c"]]);
  // Several children: the earliest on the roadmap that is open and unfinished, whatever the edge order.
  expect(nextStage("a", path, pathGraph([["a", "d"], ["a", "b"], ["a", "c"]])).next?.id).toBe("b");
  const mixed = [pathNode("a", 1), pathNode("b", 2, "verified_passed"), pathNode("c", 3, "locked"), pathNode("d", 4)];
  expect(nextStage("a", mixed, pathGraph([["a", "b"], ["a", "c"], ["a", "d"]])).next?.id).toBe("d");
  // No edge, or no graph: roadmap order, by week rather than by list position, undated last.
  expect(nextIds(nextStage("a", path, null))).toEqual(["b", ["b"]]);
  expect(nextStage("a", [pathNode("z", null), pathNode("c", 3), pathNode("a", 1), pathNode("b", 2)], null).next?.id).toBe("b");
  expect(nextStage("c", [pathNode("z", null), pathNode("c", 3), pathNode("a", 1), pathNode("b", 2)], null).next?.id).toBe("z");
});

it("nextStage never leads to a locked or finished stage", () => {
  const done = [pathNode("b", 2, "verified_passed"), pathNode("c", 3, "self_marked"), pathNode("d", 4, "done")];
  expect(nextStage("a", [pathNode("a", 1), ...done, pathNode("e", 5), pathNode("f", 6)], pathGraph([["a", "b"]], ["e"])).next?.id).toBe("f");
  // Locked child: an open stage further on, else an open one left behind, else nothing.
  expect(nextStage("b", [pathNode("a", 1), pathNode("b", 2), pathNode("c", 3, "locked"), pathNode("d", 4)], pathGraph([["b", "c"]])).next?.id).toBe("d");
  expect(nextStage("b", [pathNode("a", 1, "needs_review"), pathNode("b", 2), pathNode("c", 3, "locked")], pathGraph([["b", "c"]])).next?.id).toBe("a");
  expect(nextIds(nextStage("a", [pathNode("a", 1), pathNode("b", 2, "locked")], null))).toEqual([null, ["b"]]);
  expect(nextIds(nextStage("a", [pathNode("a", 1)], null))).toEqual([null, []]);
  // Just unlocked by the check: open although the roadmap on screen still says locked.
  expect(nextStage("a", [pathNode("a", 1), pathNode("b", 2, "locked"), pathNode("c", 3)], pathGraph([["a", "b"]]), ["b"]).next?.id).toBe("b");
});

it("nextStage skips exams, but can start from one", () => {
  const exam = pathNode("mid", 2, "available", { type: "milestone" });
  const path = [pathNode("a", 1), pathNode("b", 2, "done"), exam, pathNode("c", 3)];
  expect(nextIds(nextStage("a", path, pathGraph([["a", "mid", "covers"]])))).toEqual(["c", ["c"]]);
  expect(nextStage("mid", path, null).next?.id).toBe("c");
});
