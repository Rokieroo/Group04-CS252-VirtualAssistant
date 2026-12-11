// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it } from "vitest";
import { renderNight } from "../../test/renderNight";
import { useMina } from "../../shell/mina";
import Library from "./Library";
import Recap from "./Recap";
import Schedule, { MINA_PROMPT } from "./Schedule";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

const ME = { id: "u1", name: "Minh Anh", email: "a@b.c", timezone: "UTC", account_level: "university", companion_mode: "buddy" };
const COURSES = [{ id: "c1", title: "Data Structures", code: "CS163" }];
const RESOURCES = [
  { id: "tb1", course_id: "c1", kind: "textbook", title: "Introduction to Algorithms", proficiency_level: "intermediate", source_page: 4 },
  { id: "ex1", course_id: "c1", kind: "external", title: "Hash Tables Visualized", proficiency_level: "basic", url: "https://visualgo.net/en/hashtable" },
  { id: "up1", course_id: "c1", kind: "user_material", title: "Week06_Slides.pdf", pages: 28 },
];
const SAVED = [{ node_id: "n1", node_title: "Hashing", course_id: "c1", course_title: "Data Structures", roadmap_id: "r1", source_key: "s1", title: "Open addressing notes", url: "https://example.org/oa", state: "pinned", note: "" }];
const REPORT = { start_date: "2026-12-07", end_date: "2026-12-13", total_tasks: 0, completed_tasks: 0, planned_minutes: 0, completed_minutes: 0, missed_sessions: 0, completion_percent: 0, review_count: 0, completed_nodes: 0, reminder_enabled: true };

type Call = { method: string; path: string; body: unknown };
function api(calls: Call[], extra: (m: string, p: string, b: unknown) => unknown = () => undefined) {
  return (method: string, path: string, body: unknown) => {
    calls.push({ method, path, body });
    const out = extra(method, path, body);
    if (out !== undefined) return out;
    if (path === "/me") return ME;
    if (path === "/courses") return COURSES;
    if (path.endsWith("/roadmaps")) return [];
    if (path === "/library") return { items: RESOURCES };
    if (path === "/me/library") return SAVED;
    return undefined;
  };
}

it("lists uploads first, then filters by type and search", async () => {
  const calls: Call[] = [];
  // The server ranks the textbook first; the learner's upload must still lead (#413).
  renderNight(<Library />, { route: "library", api: api(calls, (m, p) => (m === "GET" && p === "/library" ? { items: RESOURCES } : undefined)) });
  const list = await screen.findByLabelText("Saved sources");
  await within(list).findByText("Week06_Slides.pdf");
  const titles = [...list.querySelectorAll(".lib-row b")].map((b) => b.textContent);
  expect(titles[0]).toBe("Week06_Slides.pdf");
  expect(titles).toContain("Open addressing notes");
  expect(titles.indexOf("Open addressing notes")).toBeLessThan(titles.indexOf("Introduction to Algorithms"));

  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "textbook" } });
  await waitFor(() => expect(screen.queryByText("Week06_Slides.pdf")).toBeNull());
  expect(screen.getByText("Introduction to Algorithms")).toBeTruthy();
  expect(screen.queryByText("Open addressing notes")).toBeNull();

  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "" } });
  await userEvent.type(screen.getByLabelText("Search resources"), "hash");
  await waitFor(() => expect(screen.queryByText("Introduction to Algorithms")).toBeNull());
  expect(screen.getByText("Hash Tables Visualized")).toBeTruthy();
});

it("hides a saved source from its row menu", async () => {
  const calls: Call[] = [];
  renderNight(<Library />, { route: "library", api: api(calls, (m, p) => (m === "PATCH" && p === "/concepts/n1/library" ? new Response(null, { status: 204 }) : undefined)) });
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "More actions for Open addressing notes" }));
  await user.click(screen.getByRole("menuitem", { name: "Hide from stage" }));
  await waitFor(() => expect(screen.queryByText("Open addressing notes")).toBeNull());
  expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ source_key: "s1", state: "hidden" });
  expect(await screen.findByText(/won’t be suggested/)).toBeTruthy();
  expect(screen.getByRole("button", { name: /Show hidden sources \(1\)/ })).toBeTruthy();
});

it("uploads a material from My materials", async () => {
  const calls: Call[] = [];
  let uploaded = false;
  renderNight(<Library arg="mine" />, {
    route: "library",
    api: api(calls, (m, p) => {
      if (p === "/courses/c1/sources" && m === "POST") {
        uploaded = true;
        return { file_name: "notes.pdf" };
      }
      if (p === "/courses/c1/sources") return uploaded ? [{ id: "p1", file_name: "notes.pdf", page: 1, kind: "material" }] : [];
      return undefined;
    }),
  });
  await screen.findByText("No materials yet");
  const input = screen.getByLabelText("Upload materials", { selector: "input" });
  await userEvent.upload(input, new File(["x"], "notes.pdf", { type: "application/pdf" }));
  expect(await screen.findByText("notes.pdf")).toBeTruthy();
  const post = calls.find((c) => c.method === "POST");
  expect(post?.body).toBeInstanceOf(FormData);
  expect((post?.body as FormData).get("kind")).toBe("material");
});

it("keeps material uploads off until the file inventory has loaded", async () => {
  const calls: Call[] = [];
  renderNight(<Library arg="mine" />, {
    route: "library",
    api: api(calls, (m, p) => (p === "/courses/c1/sources" && m === "GET" ? new Response("{}", { status: 500 }) : undefined)),
  });
  expect(await screen.findByText(/Could not load|500|error/i)).toBeTruthy();
  expect((screen.getByRole("button", { name: "Upload materials" }) as HTMLButtonElement).disabled).toBe(true);
  await userEvent.upload(screen.getByLabelText("Upload materials", { selector: "input" }), new File(["x"], "syllabus.pdf", { type: "application/pdf" }));
  expect(calls.some((c) => c.method === "POST")).toBe(false);
});

function MinaProbe() {
  const { context, isOpen } = useMina();
  return <output aria-label="mina">{isOpen ? `${context.topic}|${context.prompt}` : "closed"}</output>;
}

it("adds an own task and asks Mina to rearrange the day", async () => {
  const calls: Call[] = [];
  const tasks: unknown[] = [];
  renderNight(
    <>
      <Schedule />
      <MinaProbe />
    </>,
    {
      route: "schedule",
      api: api(calls, (m, p, b) => {
        if (p === "/tasks" && m === "POST") {
          const t = { id: "t1", status: "pending", completed_minutes: 0, team_id: null, ...(b as object) };
          tasks.push(t);
          return t;
        }
        if (p === "/tasks") return tasks;
        if (["/goals", "/availability", "/busy-blocks", "/schedule", "/notifications"].includes(p)) return [];
        if (p === "/today") return { day: "2026-12-10", total_minutes: 0, free_minutes: 120, items: [], deferred: [] };
        if (p === "/reports/weekly") return REPORT;
        return undefined;
      }),
    },
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Add task" }));
  const dialog = screen.getByRole("dialog");
  await user.type(within(dialog).getByLabelText("Task title"), "Lab 3 report");
  await user.clear(within(dialog).getByLabelText("Minutes"));
  await user.type(within(dialog).getByLabelText("Minutes"), "90");
  await user.click(within(dialog).getByRole("button", { name: "Add task" }));
  expect(await screen.findByText("Lab 3 report")).toBeTruthy();
  const post = calls.find((c) => c.method === "POST" && c.path === "/tasks");
  expect(post?.body).toMatchObject({ title: "Lab 3 report", duration_minutes: 90, priority: 2, goal_id: null });

  await user.click(screen.getByRole("button", { name: "Ask Mina to rearrange" }));
  expect(screen.getByLabelText("mina").textContent).toBe(`Schedule|${MINA_PROMPT}`);
  expect(MINA_PROMPT).toBe("Nhờ Mina sắp xếp lại lịch học hôm nay.");
});

it("shows the first-week empty state on the recap", async () => {
  renderNight(<Recap />, {
    route: "recap",
    api: api([], (_m, p) => (p === "/reports/weekly" ? REPORT : p === "/goals" ? [] : p === "/me/weekly-reminder" ? { reminder_due: false, seconds_to_change: 10 } : undefined)),
  });
  expect(await screen.findByText("Your first week")).toBeTruthy();
  expect(screen.getByText("Your recap starts next Sunday")).toBeTruthy();
  expect((screen.getByRole("switch", { name: "Weekly recap reminder" }) as HTMLInputElement).checked).toBe(true);
});

it("shows a count on every Library tab before it is opened", async () => {
  renderNight(<Library />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/courses/c1/sources")
        return [
          { id: "p1", file_name: "Week06_Slides.pdf", page: 1, kind: "material" },
          { id: "p2", file_name: "Week06_Slides.pdf", page: 2, kind: "material" },
          { id: "p3", file_name: "Notes.docx", page: 1, kind: "material" },
          { id: "p4", file_name: "syllabus.pdf", page: 1, kind: "syllabus" },
        ];
      if (p === "/library") return { items: RESOURCES };
      return undefined;
    }),
  });
  const tabs = await screen.findByRole("tablist", { name: "Library sections" });
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /My materials/ }).textContent).toContain("2"));
  // GET /library?kind=textbook answers the whole list here; every textbook-kind item counts.
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /Textbooks/ }).textContent).toMatch(/\d/));
});

const hours = (h: number) => new Date(Date.now() + h * 3_600_000).toISOString();
function scheduleApi(over: Record<string, unknown>, calls: Call[] = []) {
  const task = { id: "t1", owner_id: "u1", assignee_id: "u1", goal_id: null, team_id: null, title: "Quicksort", description: "", duration_minutes: 90, completed_minutes: 0, priority: 2, due_at: hours(96), status: "pending" };
  return api(calls, (m, p) => {
    if (p in over) return over[p];
    if (p === "/tasks") return [task];
    if (["/goals", "/availability", "/busy-blocks", "/schedule", "/notifications"].includes(p)) return [];
    if (p === "/today") return { day: "2026-12-10", total_minutes: 30, free_minutes: 120, items: [], deferred: [{ title: "Heaps", minutes: 45, reason: "no time", kind: "study", node_id: null }] };
    if (p === "/reports/weekly") return REPORT;
    if (m === "POST" && p === "/schedule/replan") return { committed: false, expired_sessions: 0, entries: [{ task_id: "t1", starts_at: hours(30), ends_at: hours(31) }], unscheduled: [] };
    return undefined;
  });
}

it("offers a new plan after missed sessions and shows today's deferred work", async () => {
  const calls: Call[] = [];
  const missed = { id: "e1", task_id: "t1", starts_at: hours(-26), ends_at: hours(-25), status: "missed", actual_minutes: 0 };
  renderNight(<Schedule />, { route: "schedule", api: scheduleApi({ "/schedule": [missed], "/me/learning-preferences": { guide_enabled: true, weekly_reminder: true, weekly_hours: 12, max_daily_minutes: 120 } }, calls) });
  const strip = await screen.findByLabelText("Daily plan");
  expect(within(strip).getByText(/Deferred/).textContent).toContain("1");
  expect(await screen.findByText("You missed 1 session.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Propose a new plan" }));
  expect(await screen.findByRole("status", { name: "Proposed plan" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Accept new plan" })).toBeTruthy();
  // The plan uses the account's study budget once the server keeps it (#428).
  const replan = calls.find((c) => c.path === "/schedule/replan");
  expect(replan?.body).toMatchObject({ daily_limit_minutes: 120, weekly_limit_minutes: 720 });
  expect(screen.getByRole("link", { name: /Free time: 12 h\/week/ }).getAttribute("href")).toBe("#settings");
});

it("warns when a planned session overlaps a busy block", async () => {
  const entry = { id: "e2", task_id: "t1", starts_at: hours(5), ends_at: hours(6), status: "planned", actual_minutes: 0 };
  const block = { id: "b1", title: "Lab 3 group call", starts_at: hours(5.5), ends_at: hours(7) };
  renderNight(<Schedule />, { route: "schedule", api: scheduleApi({ "/schedule": [entry], "/busy-blocks": [block] }) });
  expect(await screen.findByText(/overlaps “Lab 3 group call”/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Find a new time" })).toBeTruthy();
});

it("shows the week's summary cards on the recap", async () => {
  const week = { ...REPORT, total_tasks: 5, completed_tasks: 4, planned_minutes: 390, completed_minutes: 315, missed_sessions: 1, completion_percent: 80, review_count: 6, completed_nodes: 4, overdue_nodes: 1, review_nodes: [{ id: "n5", title: "Recursion", roadmap_id: "r1" }] };
  renderNight(<Recap />, {
    route: "recap",
    api: api([], (_m, p) => (p === "/reports/weekly" ? week : p === "/goals" ? [] : p === "/schedule" ? [] : p === "/me/weekly-reminder" ? { reminder_due: false, seconds_to_change: 10 } : undefined)),
  });
  expect(await screen.findByText("Week in review")).toBeTruthy();
  expect(screen.getByText("5.25 h")).toBeTruthy();
  expect(screen.getByText("4/5")).toBeTruthy();
  expect(screen.getByText("Recursion")).toBeTruthy();
});
