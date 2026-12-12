// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderNight } from "../../test/renderNight";
import { STUDY_TIME_KEY } from "../account/studyTime";
import Library from "./Library";
import Recap from "./Recap";
import Schedule, { weekRequest } from "./Schedule";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  location.hash = "";
});

const COURSES = [
  { id: "c1", title: "Data Structures", code: "CS163" },
  { id: "c2", title: "Operating Systems", code: "CS202" },
];
const REPORT = { start_date: "2026-12-07", end_date: "2026-12-13", total_tasks: 2, completed_tasks: 1, planned_minutes: 120, completed_minutes: 60, missed_sessions: 0, completion_percent: 50, review_count: 1, completed_nodes: 1, reminder_enabled: false, review_nodes: [{ id: "n9", title: "Paging", roadmap_id: "r2" }], upcoming_milestones: [] };

function scheduleApi(me: object, extra: (m: string, p: string) => unknown = () => undefined) {
  return (m: string, p: string) => {
    const o = extra(m, p);
    if (o !== undefined) return o;
    if (p === "/me") return me;
    if (p === "/courses") return COURSES.slice(0, 1);
    if (["/tasks", "/goals", "/availability", "/busy-blocks", "/schedule", "/notifications"].includes(p)) return [];
    if (p === "/today") return { day: "2026-12-14", total_minutes: 0, free_minutes: 0, items: [], deferred: [] };
    if (p === "/reports/weekly") return { ...REPORT, review_nodes: [] };
    return undefined;
  };
}

it("starts the week in the learner's timezone once /me arrives", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  // Sunday 13 Dec in UTC, already Monday 14 Dec in Kiritimati (UTC+14).
  vi.setSystemTime(new Date("2026-12-13T12:00:00Z"));
  renderNight(<Schedule />, { route: "schedule", api: scheduleApi({ id: "u1", name: "A", timezone: "Pacific/Kiritimati", account_level: "university" }) });
  expect(await screen.findByText("Dec 14 – 20, 2026")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "This week" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Previous week" }));
  expect(screen.getByText("Dec 7 – 13, 2026")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "This week" }));
  expect(screen.getByText("Dec 14 – 20, 2026")).toBeTruthy();
});

it("plans the week within the study-time budget from Settings", () => {
  localStorage.setItem(STUDY_TIME_KEY, JSON.stringify({ weeklyHours: 10, dailyHours: 1.5 }));
  expect(weekRequest()).toMatchObject({ daily_limit_minutes: 90, weekly_limit_minutes: 600, max_session_minutes: 60 });
});

it("keeps notes and pin controls for saved upload pages under My materials (#412)", async () => {
  const saved = [
    { node_id: "n1", node_title: "Hashing", course_id: "c1", course_title: "Data Structures", roadmap_id: "r1", source_key: "pg7", title: "Week06_Slides.pdf", url: null, page: 7, state: "pinned", note: "check p.7" },
    { node_id: "n1", node_title: "Hashing", course_id: "c1", course_title: "Data Structures", roadmap_id: "r1", source_key: "s1", title: "Open addressing notes", url: "https://example.org/oa", state: "none", note: "x" },
  ];
  renderNight(<Library />, {
    route: "library",
    api: (method, path, body) => {
      if (path === "/me") return { id: "u1", name: "A", account_level: "university" };
      if (path === "/courses") return COURSES.slice(0, 1);
      if (path.endsWith("/roadmaps")) return [];
      if (path === "/library") return { items: [] };
      if (path === "/me/library") return saved;
      if (method === "PATCH" && path === "/concepts/n1/library") {
        const change = body as { source_key: string };
        if (change.source_key !== "pg7") return undefined;
        Object.assign(saved[0], change);
        return {};
      }
    },
  });
  await screen.findByText("Open addressing notes");
  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "user_material" } });
  await waitFor(() => expect(screen.queryByText("Open addressing notes")).toBeNull());
  expect(screen.getByDisplayValue("check p.7")).toBeTruthy();
  const note = screen.getByDisplayValue("check p.7");
  fireEvent.change(note, { target: { value: "Review hashing" } });
  fireEvent.blur(note);
  await waitFor(() => expect(saved[0].note).toBe("Review hashing"));
  async function choose(label: string, state: string) {
    fireEvent.click(screen.getByRole("button", { name: "More actions for Week06_Slides.pdf" }));
    fireEvent.click(await screen.findByText(label));
    await waitFor(() => expect(saved[0].state).toBe(state));
  }
  await choose("Unpin", "none");
  await choose("Pin source", "pinned");
  await choose("Hide from stage", "hidden");
  fireEvent.click(await screen.findByText(/Show hidden sources/));
  await choose("Show again", "none");
  expect(saved[0].note).toBe("Review hashing");
  expect(saved[1].note).toBe("x");
  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "external" } });
  expect(await screen.findByText("Open addressing notes")).toBeTruthy();
  expect(screen.queryByDisplayValue("Review hashing")).toBeNull();
});

it("opens a recap stage from another course in that course", async () => {
  renderNight(<Recap />, {
    route: "recap",
    api: (_m, p) => {
      if (p === "/me") return { id: "u1", name: "A", timezone: "UTC", account_level: "university" };
      if (p === "/courses") return COURSES;
      if (p === "/reports/weekly") return REPORT;
      if (p === "/goals" || p === "/schedule") return [];
      if (p === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", created_at: "2026-11-01T00:00:00Z", nodes: [{ id: "n1" }] }];
      if (p === "/courses/c2/roadmaps") return [{ id: "r2", course_id: "c2", created_at: "2026-11-01T00:00:00Z", nodes: [{ id: "n9" }] }];
      return undefined;
    },
  });
  fireEvent.click(await screen.findByRole("link", { name: "Paging" }));
  await waitFor(() => expect(location.hash).toBe("#stage/n9"));
  expect(Object.values(localStorage).includes("c2") || Object.keys(localStorage).some((k) => localStorage.getItem(k) === "c2")).toBe(true);
});
