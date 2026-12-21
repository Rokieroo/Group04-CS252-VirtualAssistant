// @vitest-environment jsdom
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderNight } from "../../test/renderNight";
import Library from "./Library";
import Recap from "./Recap";
import Schedule from "./Schedule";
import { formatTodayReason } from "./todayReason";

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

it("opens My materials as an all-courses overview and shows a course's files only once it is opened", async () => {
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  renderNight(<Library arg="mine" />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/courses") return two;
      if (p === "/courses/c1/sources") return [{ id: "p1", file_name: "notes.pdf", page: 1, kind: "material" }];
      if (p === "/courses/c2/sources") return [];
      return undefined;
    }),
  });
  const list = await screen.findByLabelText("My materials", { selector: ".lib-grid" });
  await waitFor(() => expect(within(list).getByText("1 file")).toBeTruthy());
  expect(within(list).getByText("0 files")).toBeTruthy();
  expect(screen.queryByText("notes.pdf")).toBeNull();
  expect(screen.queryByRole("button", { name: "Upload materials" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Open CS163 · Data Structures" }));
  expect(await screen.findByText("notes.pdf")).toBeTruthy();
  expect((screen.getByLabelText("Course") as HTMLSelectElement).value).toBe("c1");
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

it("adds an own task", async () => {
  const calls: Call[] = [];
  const tasks: unknown[] = [];
  renderNight(
    <Schedule />,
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
  // Without availability windows, the header offers "Set free time" instead of showing the study budget.
  expect(screen.getByRole("button", { name: "Set free time" })).toBeTruthy();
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

it("compares upload names as the backend stores them before reserving or replacing", async () => {
  const calls: Call[] = [];
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  try {
    renderNight(<Library arg="mine" />, {
      route: "library",
      api: api(calls, (m, p) =>
        p === "/courses/c1/sources" && m === "GET"
          ? [
              { id: "s1", file_name: "syllabus.pdf", page: 1, kind: "syllabus" },
              { id: "p1", file_name: "notes.pdf", page: 1, kind: "material" },
            ]
          : undefined,
      ),
    });
    await screen.findByText("notes.pdf");
    const input = screen.getByLabelText("Upload materials", { selector: "input" });
    // The backend strips the space and would delete the syllabus's pages.
    await userEvent.upload(input, new File(["x"], " syllabus.pdf", { type: "application/pdf" }));
    expect(await screen.findByText("A syllabus uses this filename. Choose a different name.")).toBeTruthy();
    // A Windows path keeps only its base name, which is an existing upload: ask first.
    await userEvent.upload(input, new File(["x"], "C:\\Users\\me\\ notes.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledWith("Replace notes.pdf and its extracted exercises?"));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  } finally {
    confirm.mockRestore();
  }
});

it("shows only the picked course's textbooks and opens that course's syllabus", async () => {
  let slow = false;
  let answer: (r: Response) => void = () => {};
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  renderNight(<Library arg="books" />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/courses") return two;
      if (p === "/library") return slow ? new Promise<Response>((r) => (answer = r)) : { items: [{ id: "tb1", title: "Introduction to Algorithms", source_page: 4 }] };
      return undefined;
    }),
  });
  // Several courses open as an overview: every course's textbooks, grouped by course.
  expect(await screen.findByRole("region", { name: "CS333 · Operating Systems" })).toBeTruthy();
  expect(screen.getAllByText("Introduction to Algorithms")).toHaveLength(2);
  fireEvent.change(screen.getByLabelText("Course"), { target: { value: "c1" } });
  await waitFor(() => expect(screen.getAllByText("Introduction to Algorithms")).toHaveLength(1));
  slow = true;
  fireEvent.change(screen.getByLabelText("Course"), { target: { value: "c2" } });
  expect(await screen.findByRole("status", { name: "Loading textbooks…" })).toBeTruthy();
  expect(screen.queryByText("Introduction to Algorithms")).toBeNull();
  answer(Response.json({ items: [] }));
  const review = await screen.findByRole("link", { name: "Review syllabus" });
  expect(review.getAttribute("href")).toBe("#syllabus/c2");
});

const missedEntry = () => ({ id: "e1", task_id: "t1", starts_at: hours(-26), ends_at: hours(-25), status: "missed", actual_minutes: 0 });

it("drops a proposed plan once a task changes", async () => {
  const calls: Call[] = [];
  renderNight(<Schedule />, { route: "schedule", api: scheduleApi({ "/schedule": [missedEntry()], "/tasks/t1": { status: "cancelled" } }, calls) });
  fireEvent.click(await screen.findByRole("button", { name: "Propose a new plan" }));
  expect(await screen.findByRole("status", { name: "Proposed plan" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Cancel task" }));
  await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === "/tasks/t1")).toBe(true));
  await waitFor(() => expect(screen.queryByRole("status", { name: "Proposed plan" })).toBeNull());
  expect(screen.queryByRole("button", { name: "Accept new plan" })).toBeNull();
  expect(calls.some((c) => (c.body as { commit?: boolean } | null)?.commit)).toBe(false);
});

it("asks for a review when a refreshed plan changes a session's end", async () => {
  const calls: Call[] = [];
  const start = hours(30);
  let replans = 0;
  const over = {
    "/schedule": [missedEntry()],
    get "/schedule/replan"() {
      replans += 1;
      // Same task and start, but the refreshed session is shorter.
      return { committed: false, expired_sessions: 0, entries: [{ task_id: "t1", starts_at: start, ends_at: replans === 1 ? hours(31) : hours(30.5) }], unscheduled: [] };
    },
  };
  renderNight(<Schedule />, { route: "schedule", api: scheduleApi(over, calls) });
  fireEvent.click(await screen.findByRole("button", { name: "Propose a new plan" }));
  const accept = await screen.findByRole("button", { name: "Accept new plan" });
  const later = Date.now() + 120_000;
  const now = vi.spyOn(Date, "now").mockReturnValue(later);
  try {
    fireEvent.click(accept);
    expect(await screen.findByText("Time has advanced. Review the refreshed plan before saving.")).toBeTruthy();
  } finally {
    now.mockRestore();
  }
  expect(calls.some((c) => (c.body as { commit?: boolean } | null)?.commit)).toBe(false);
});

it("links Open your roadmap in an empty Library to the courses overview instead of a single unbuilt course (#441)", async () => {
  renderNight(<Library />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/library") return { items: [] };
      if (p === "/me/library") return [];
      return undefined;
    }),
  });
  const link = await screen.findByRole("link", { name: "Open your roadmap" });
  expect(link.getAttribute("href")).toBe("#courses");
});

it("keeps the unfiltered Saved tab count across filters and drops stale library errors when switching to Saved from stages", async () => {
  renderNight(<Library />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p.startsWith("/library")) {
        const k = new URL("http://localhost" + p).searchParams.get("kind");
        return { items: k ? RESOURCES.filter((r) => r.kind === k) : RESOURCES };
      }
      return undefined;
    }),
  });
  const tabs = await screen.findByRole("tablist", { name: "Library sections" });
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4"));

  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "textbook" } });
  await waitFor(() => expect(screen.queryByText("Week06_Slides.pdf")).toBeNull());
  expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4");

  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "saved" } });
  expect(await screen.findByText("Open addressing notes")).toBeTruthy();
  expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4");
});

it("clears a prior /library error alert when filtering strictly to Saved from stages", async () => {
  renderNight(<Library />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p.startsWith("/library")) return new Response("{}", { status: 500 });
      return undefined;
    }),
  });
  expect(await screen.findByRole("button", { name: "Retry Library" })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "saved" } });
  await waitFor(() => expect(screen.queryByRole("button", { name: "Retry Library" })).toBeNull());
  expect(screen.getByText("Open addressing notes")).toBeTruthy();
});

it("does not overwrite the unfiltered Saved count with stale Textbooks data when switching back to All types", async () => {
  let stage: "initial" | "textbook" | "reset" = "initial";
  let resetRequested = false;
  let releaseReset!: () => void;
  renderNight(<Library />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/library") {
        if (stage === "textbook") return { items: RESOURCES.filter((r) => r.kind === "textbook") };
        if (stage === "reset") {
          resetRequested = true;
          return new Promise((resolve) => {
            releaseReset = () => resolve({ items: RESOURCES });
          });
        }
        return { items: RESOURCES };
      }
      return undefined;
    }),
  });
  const tabs = await screen.findByRole("tablist", { name: "Library sections" });
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4"));

  stage = "textbook";
  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "textbook" } });
  await waitFor(() => expect(screen.queryByText("Week06_Slides.pdf")).toBeNull());
  expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4");

  stage = "reset";
  fireEvent.change(screen.getByLabelText("Resource type"), { target: { value: "" } });
  await waitFor(() => expect(resetRequested).toBe(true));
  // While the unfiltered refetch is still pending, stale Textbooks data (1 item) must not drop the count to 2.
  expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4");

  releaseReset();
  expect(await screen.findByText("Week06_Slides.pdf")).toBeTruthy();
  expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4");
});

it("renders Week and Month calendars with valid ARIA grid rows and a focusable scroll region (#505)", async () => {
  const calls: Call[] = [];
  renderNight(<Schedule />, {
    route: "schedule",
    api: api(calls, (_m, p) => {
      if (["/tasks", "/goals", "/availability", "/busy-blocks", "/schedule", "/notifications"].includes(p)) return [];
      if (p === "/today") return { day: "2026-12-10", total_minutes: 0, free_minutes: 120, items: [], deferred: [] };
      if (p === "/reports/weekly") return REPORT;
      return undefined;
    }),
  });
  const weekGrid = await screen.findByRole("grid", { name: "Week calendar" });
  expect(weekGrid.closest(".cal-wrap")?.getAttribute("tabindex")).toBe("0");
  const weekRows = within(weekGrid).getAllByRole("row");
  expect(weekRows).toHaveLength(2);
  expect(within(weekRows[0]).getAllByRole("columnheader")).toHaveLength(7);
  expect(within(weekRows[1]).getAllByRole("gridcell")).toHaveLength(7);

  await userEvent.click(screen.getByRole("tab", { name: "Month" }));
  const monthGrid = await screen.findByRole("grid", { name: "Month calendar" });
  const monthRows = within(monthGrid).getAllByRole("row");
  expect(monthRows.length).toBeGreaterThanOrEqual(6);
  expect(within(monthRows[0]).getAllByRole("columnheader")).toHaveLength(7);
  expect(within(monthRows[1]).getAllByRole("gridcell")).toHaveLength(7);
});

it("sends auto-detected or explicit material_kind when uploading in My materials (#531)", async () => {
  const calls: Call[] = [];
  renderNight(<Library arg="mine" />, {
    route: "library",
    api: api(calls, (m, p) => {
      if (p === "/courses/c1/sources" && m === "POST") return { file_name: "uploaded.pdf" };
      if (p === "/courses/c1/sources") return [];
      return undefined;
    }),
  });
  await screen.findByText("No materials yet");
  const input = screen.getByLabelText("Upload materials", { selector: "input" });

  await userEvent.upload(input, new File(["x"], "Chapter 2.pdf", { type: "application/pdf" }));
  await userEvent.upload(input, new File(["x"], "[1] Giáo trình vtp1.pdf", { type: "application/pdf" }));

  fireEvent.change(screen.getByLabelText("Material type"), { target: { value: "past_exam" } });
  await userEvent.upload(input, new File(["x"], "mystery.pdf", { type: "application/pdf" }));

  const posts = calls.filter((c) => c.method === "POST" && c.path === "/courses/c1/sources");
  expect(posts).toHaveLength(3);
  expect((posts[0].body as FormData).get("material_kind")).toBe("slides");
  expect((posts[1].body as FormData).get("material_kind")).toBe("textbook");
  expect((posts[2].body as FormData).get("material_kind")).toBe("past_exam");
});

it("polls only a processing file's job, then stops at its limit and offers a refresh (#524)", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    sessionStorage.setItem("materials.jobs:/courses/c1", JSON.stringify({ "notes.pdf": "j1" }));
    const calls: Call[] = [];
    renderNight(<Library arg="mine" />, {
      route: "library",
      api: api(calls, (_m, p) =>
        p === "/courses/c1/sources" ? [{ id: "p1", file_name: "notes.pdf", page: 1, kind: "material" }] : p === "/jobs/j1" ? { status: "running" } : undefined,
      ),
    });
    expect(await screen.findByText("Processing")).toBeTruthy();
    const gets = (p: string) => calls.filter((c) => c.method === "GET" && c.path === p).length;
    const lists = gets("/courses/c1/sources");
    for (let i = 0; i < 45; i++) await act(() => vi.advanceTimersByTimeAsync(3000));
    // After the first read, 40 cheap job polls; never the whole list again while it runs.
    expect(gets("/courses/c1/sources")).toBe(lists);
    expect(gets("/jobs/j1")).toBe(41);
    expect(screen.getByText(/Some files are still processing/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Refresh files" }));
    await waitFor(() => expect(gets("/courses/c1/sources")).toBe(lists + 1));
  } finally {
    vi.useRealTimers();
  }
});

it("keeps polling instead of reloading the full file list when one job poll fails (#524)", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    sessionStorage.setItem("materials.jobs:/courses/c1", JSON.stringify({ "notes.pdf": "j1" }));
    const calls: Call[] = [];
    let jobCalls = 0;
    renderNight(<Library arg="mine" />, {
      route: "library",
      api: api(calls, (_m, p) => {
        if (p === "/courses/c1/sources") return [{ id: "p1", file_name: "notes.pdf", page: 1, kind: "material" }];
        if (p === "/jobs/j1") {
          jobCalls++;
          // First poll fails with 502; next poll reports still running.
          return jobCalls === 2 ? new Response("{}", { status: 502 }) : { status: "running" };
        }
        return undefined;
      }),
    });
    expect(await screen.findByText("Processing")).toBeTruthy();
    const gets = (p: string) => calls.filter((c) => c.method === "GET" && c.path === p).length;
    const lists = gets("/courses/c1/sources");
    await act(() => vi.advanceTimersByTimeAsync(3000));
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(gets("/jobs/j1")).toBeGreaterThanOrEqual(3);
    expect(gets("/courses/c1/sources")).toBe(lists);
    expect(screen.getByText("Processing")).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

it("scrolls and focuses the proposal answer after clicking Plan my week, respecting prefers-reduced-motion", async () => {
  const scrollSpy = vi.fn();
  const origScroll = HTMLElement.prototype.scrollIntoView;
  HTMLElement.prototype.scrollIntoView = scrollSpy;
  const origMatch = window.matchMedia;
  window.matchMedia = ((q: string) => ({
    matches: q.includes("prefers-reduced-motion"),
    media: q,
    addEventListener() {},
    removeEventListener() {},
  })) as unknown as typeof window.matchMedia;
  try {
    renderNight(<Schedule />, { route: "schedule", api: scheduleApi({}) });
    const planBtn = await screen.findByRole("button", { name: "Plan my week" });
    fireEvent.click(planBtn);
    const status = await screen.findByRole("status", { name: "Proposed plan" });
    await waitFor(() => expect(scrollSpy).toHaveBeenCalledWith({ behavior: "auto", block: "nearest" }));
    expect(document.activeElement).toBe(status);
  } finally {
    HTMLElement.prototype.scrollIntoView = origScroll;
    window.matchMedia = origMatch;
  }
});

it("counts and lists today's planned and completed own-task sessions in the Today strip", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    vi.setSystemTime(new Date("2026-12-10T12:00:00.000Z"));
    const studyTask = { id: "t-study", owner_id: "u1", assignee_id: "u1", goal_id: null, team_id: null, title: "Heaps", description: "", duration_minutes: 60, completed_minutes: 0, priority: 2, due_at: hours(96), status: "pending", roadmap_node_id: "n-other" };
    const ownTask = { id: "t1", owner_id: "u1", assignee_id: "u1", goal_id: null, team_id: null, title: "Quicksort", description: "", duration_minutes: 90, completed_minutes: 0, priority: 2, due_at: hours(96), status: "pending" };
    const entries = [
      { id: "e1", task_id: "t1", starts_at: "2026-12-10T09:00:00.000Z", ends_at: "2026-12-10T10:00:00.000Z", status: "completed", actual_minutes: 60 },
      { id: "e2", task_id: "t1", starts_at: "2026-12-10T15:00:00.000Z", ends_at: "2026-12-10T15:45:00.000Z", status: "planned", actual_minutes: 0 },
      { id: "e3", task_id: "t-study", starts_at: "2026-12-10T16:00:00.000Z", ends_at: "2026-12-10T16:30:00.000Z", status: "planned", actual_minutes: 0 },
    ];
    renderNight(<Schedule />, {
      route: "schedule",
      api: scheduleApi({
        "/tasks": [ownTask, studyTask],
        "/schedule": entries,
        // Backend subtracted only planned non-study e2 (45 min) from 120 free min -> 75.
        "/today": { day: "2026-12-10", total_minutes: 0, free_minutes: 75, items: [], deferred: [] },
      }),
    });
    const strip = await screen.findByLabelText("Daily plan");
    await waitFor(() => expect(within(strip).queryByText("No sessions planned for today.")).toBeNull());
    // total = 60 (completed) + 45 (planned non-study) + 30 (planned study) = 135
    // free = 75 + 45 (only planned non-study added back) = 120
    expect(within(strip).getByText("135 of 120 free minutes planned")).toBeTruthy();
    expect(within(strip).getAllByRole("button", { name: /Quicksort/ })).toHaveLength(2);
    expect(within(strip).getAllByRole("button", { name: /Heaps/ })).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
});

it("extends WeekCalendar hours for late-night and midnight-crossing sessions without overlapping them", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    vi.setSystemTime(new Date("2026-12-10T12:00:00.000Z"));
    const entries = [
      { id: "late1", task_id: "t1", starts_at: "2026-12-10T22:08:00.000Z", ends_at: "2026-12-10T23:08:00.000Z", status: "planned", actual_minutes: 0 },
      { id: "late2", task_id: "t1", starts_at: "2026-12-10T23:08:00.000Z", ends_at: "2026-12-10T23:38:00.000Z", status: "planned", actual_minutes: 0 },
      { id: "mid", task_id: "t1", starts_at: "2026-12-11T23:30:00.000Z", ends_at: "2026-12-12T00:30:00.000Z", status: "planned", actual_minutes: 0 },
    ];
    renderNight(<Schedule />, { route: "schedule", api: scheduleApi({ "/schedule": entries }) });
    const grid = await screen.findByRole("grid", { name: "Week calendar" });
    // Drawn hours expand to cover 0:00..23:00 (up to 24:00)
    expect(within(grid).getByText("0:00")).toBeTruthy();
    expect(within(grid).getByText("23:00")).toBeTruthy();

    const s1 = within(grid).getByRole("button", { name: /22:08–23:08/ });
    const s2 = within(grid).getByRole("button", { name: /23:08–23:38/ });
    const top1 = parseFloat(s1.style.top);
    const height1 = parseFloat(s1.style.height);
    const top2 = parseFloat(s2.style.top);
    expect(top2).toBeGreaterThanOrEqual(top1 + height1);

    // Midnight-crossing session appears on both Dec 11 (23:30–24:00) and Dec 12 (0:00–0:30)
    expect(within(grid).getByRole("button", { name: /23:30–24:00/ })).toBeTruthy();
    expect(within(grid).getByRole("button", { name: /0:00–0:30/ })).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

it("draws dashed proposed sessions in Month view", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    vi.setSystemTime(new Date("2026-12-10T10:00:00.000Z"));
    renderNight(<Schedule />, {
      route: "schedule",
      api: scheduleApi({
        "/schedule/replan": {
          committed: false,
          expired_sessions: 0,
          entries: [{ task_id: "t1", starts_at: "2026-12-11T14:00:00.000Z", ends_at: "2026-12-11T15:00:00.000Z" }],
          unscheduled: [],
        },
      }),
    });
    fireEvent.click(await screen.findByRole("tab", { name: "Month" }));
    fireEvent.click(screen.getByRole("button", { name: "Plan my week" }));
    await screen.findByRole("status", { name: "Proposed plan" });
    const monthGrid = screen.getByRole("grid", { name: "Month calendar" });
    const ghost = monthGrid.querySelector(".ev.ghost");
    expect(ghost).toBeTruthy();
    expect(ghost?.textContent).toContain("Quicksort");
  } finally {
    vi.useRealTimers();
  }
});

it("requires a whole integer of minutes in Check-in before enabling Complete", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    vi.setSystemTime(new Date("2026-12-10T15:00:00.000Z"));
    const calls: Call[] = [];
    const entry = { id: "e1", task_id: "t1", starts_at: "2026-12-10T13:00:00.000Z", ends_at: "2026-12-10T14:00:00.000Z", status: "planned", actual_minutes: 0 };
    renderNight(<Schedule />, {
      route: "schedule",
      api: scheduleApi({ "/schedule": [entry], "/schedule/e1/check-in": { ...entry, status: "completed", actual_minutes: 30 } }, calls),
    });
    const grid = await screen.findByRole("grid", { name: "Week calendar" });
    fireEvent.click(within(grid).getByRole("button", { name: /Quicksort/ }));
    const dialog = screen.getByRole("dialog", { name: "Quicksort" });
    const input = within(dialog).getByLabelText("Minutes studied") as HTMLInputElement;
    expect(input.step).toBe("1");

    const complete = within(dialog).getByRole("button", { name: "Complete" }) as HTMLButtonElement;
    fireEvent.change(input, { target: { value: "30.5" } });
    expect(complete.disabled).toBe(true);
    expect(within(dialog).getByRole("alert").textContent).toMatch(/whole number/i);
    expect(calls.some((c) => c.path === "/schedule/e1/check-in")).toBe(false);

    fireEvent.change(input, { target: { value: "30" } });
    expect(complete.disabled).toBe(false);
    fireEvent.click(complete);
    await waitFor(() => expect(calls.some((c) => c.path === "/schedule/e1/check-in")).toBe(true));
    expect(calls.find((c) => c.path === "/schedule/e1/check-in")?.body).toEqual({ status: "completed", actual_minutes: 30 });
  } finally {
    vi.useRealTimers();
  }
});

it("translates deferred reasons and strips FSRS jargon in English and Vietnamese", () => {
  expect(formatTodayReason("4 FSRS review cards due", false)).toBe("4 review cards due");
  expect(formatTodayReason("4 FSRS review cards due", true)).toBe("4 thẻ ôn tập đến hạn");
  expect(formatTodayReason("This stage's study week has started · due in 3 days", false)).toBe("This stage's study week has started · due in 3 days");
  expect(formatTodayReason("This stage's study week has started · due in 3 days", true)).toBe("Tuần học của bước này đã bắt đầu · hạn còn 3 ngày");
});

it("uses /prepared-courses API for Leave/Enrol, handles errors, shows true toast, and omits .md from upload accept", async () => {
  const calls: Call[] = [];
  let enrolled = true;
  let failNext = false;
  renderNight(<Library arg="prepared" />, {
    route: "library",
    api: api(calls, (m, p) => {
      if (p === "/prepared-courses" && m === "GET") {
        return [{ id: "builtin:getting-started:v1", title: "Getting Started", lessons: [], enrolled }];
      }
      if (p === "/prepared-courses/builtin%3Agetting-started%3Av1/enrollment") {
        if (failNext) return new Response(JSON.stringify({ detail: "Server error" }), { status: 500 });
        enrolled = m === "PUT";
        return { id: "builtin:getting-started:v1", title: "Getting Started", lessons: [], enrolled };
      }
      if (p === "/courses/c1/sources") return [];
      return undefined;
    }),
  });

  const leaveBtn = await screen.findByRole("button", { name: "Leave" });
  expect(screen.getByText("enrolled")).toBeTruthy();

  // Error path: keeps enrolled state and shows alert
  failNext = true;
  fireEvent.click(leaveBtn);
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.getByText("enrolled")).toBeTruthy();

  // Success path: DELETE calls backend, updates UI, shows accurate toast, does not leak into localStorage
  failNext = false;
  fireEvent.click(screen.getByRole("button", { name: "Leave" }));
  expect(await screen.findByText("You left Getting Started. You can enrol again here.")).toBeTruthy();
  expect(screen.queryByText("enrolled")).toBeNull();
  expect(calls.some((c) => c.method === "DELETE" && c.path === "/prepared-courses/builtin%3Agetting-started%3Av1/enrollment")).toBe(true);
  expect(localStorage.getItem("pathly.preview.tutorial-enrollment.v1")).toBeNull();

  // Re-enrol via PUT
  fireEvent.click(screen.getByRole("button", { name: "Enrol" }));
  expect(await screen.findByText("enrolled")).toBeTruthy();
  expect(calls.some((c) => c.method === "PUT" && c.path === "/prepared-courses/builtin%3Agetting-started%3Av1/enrollment")).toBe(true);

  // Bug 10: My materials upload input must not accept .md
  fireEvent.click(screen.getByRole("tab", { name: /My materials/ }));
  const input = (await screen.findByLabelText("Upload materials", { selector: "input" })) as HTMLInputElement;
  expect(input.accept).not.toContain(".md");
  expect(input.accept).toBe(".pdf,.docx,.pptx,.txt");
});
