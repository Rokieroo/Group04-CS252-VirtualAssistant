// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { installSampleTransport } from "../../../api/backend";
import { AppDataProvider, useApp } from "../../data/AppData";
import { LivingGraphProvider } from "../../graph/LivingGraph";
import type { RouteId } from "../../router";
import { MinaProvider } from "../../shell/mina";
import { Shell } from "../../shell/Shell";
import { renderNight } from "../../test/renderNight";
import { ToastProvider } from "../../ui/kit";
import Library from "./Library";
import Recap from "./Recap";
import Schedule from "./Schedule";
import { formatTodayReason } from "./todayReason";
import { isoOf, localAfter, overlapMinutes, overlapMs } from "./when";

/** Like renderNight, but passes pathname + search so tests can inspect query parameters. */
function renderWithUrl(
  ui: ReactElement,
  {
    api,
    route = "library",
  }: { api: (method: string, pathAndSearch: string, body: unknown) => unknown; route?: RouteId },
) {
  installSampleTransport(async (url, init = {}) => {
    const parsed = new URL(url, "http://x");
    const pathAndSearch = (parsed.pathname.split("/api/v1")[1] ?? "") + parsed.search;
    const method = (init.method || "GET").toUpperCase();
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body ?? null;
    const out = await api(method, pathAndSearch, body);
    if (out instanceof Response) return out;
    return out === undefined ? Response.json({ detail: "not_found" }, { status: 404 }) : Response.json(out);
  }, true);
  if (typeof window.matchMedia !== "function")
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  return render(
    <AppDataProvider>
      <LivingGraphProvider>
        <MinaProvider>
          <ToastProvider>
            <Shell route={route} roadmapHref="#roadmap" exploreAllowed={false}>
              {ui}
            </Shell>
          </ToastProvider>
        </MinaProvider>
      </LivingGraphProvider>
    </AppDataProvider>,
  );
}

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
/** GET /courses/{id}/materials with these files, each one page long and on no stage yet. */
const materials = (names: string[], reserved: string[] = []) => ({
  course_id: "c1",
  files: names.map((file_name, i) => ({ source_id: `p${i + 1}`, file_name, pages: 1, exercise_count: 0, stages: [] })),
  reserved_names: reserved,
});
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
        return { file_name: "notes.pdf", pages: 5, warning: "unreadable_pages", unreadable_pages: [2, 3] };
      }
      if (p === "/courses/c1/materials") return materials(uploaded ? ["notes.pdf"] : []);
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
  expect(await screen.findByText(/no readable text.*notes\.pdf \(p\.2–3\)/)).toBeTruthy(); // #634
});

it("asks once for a course's files, whatever the number of stages, and once more after an upload (#635)", async () => {
  const calls: Call[] = [];
  const stages = Array.from({ length: 40 }, (_, i) => ({ node_id: `n${i}`, title: `Topic ${i}`, week: i, status: i === 1 ? "suggested" : "attached", pages: [1] }));
  renderNight(<Library arg="mine" />, {
    route: "library",
    api: api(calls, (m, p) => {
      if (p === "/courses/c1/sources" && m === "POST") return { file_name: "notes.pdf", mapping_job_id: "j1" };
      if (p === "/courses/c1/materials")
        return { ...materials([]), files: [{ source_id: "p1", file_name: "notes.pdf", pages: 3, exercise_count: 2, stages }] };
      if (p === "/jobs/j1") return { status: "done" };
      return undefined;
    }),
  });
  const row = (await screen.findByText("notes.pdf")).closest(".lib-row") as HTMLElement;
  // A suggested stage is not a link until the learner confirms it.
  expect(row.textContent).toContain("3 pages · 2 exercises · linked to Topic 0, Topic 2, Topic 3 +36");
  const gets = () => calls.filter((c) => c.method === "GET").map((c) => c.path);
  expect(gets().filter((p) => /\/(materials|sources|exercises:review)$/.test(p))).toEqual(["/courses/c1/materials"]);
  const before = gets().length;
  await userEvent.upload(screen.getByLabelText("Upload materials", { selector: "input" }), new File(["x"], "notes.pdf", { type: "application/pdf" }));
  expect(await screen.findByText("Indexed")).toBeTruthy();
  expect(gets().slice(before)).toEqual(["/courses/c1/materials", "/jobs/j1"]);
});

it("opens My materials as an all-courses overview and shows a course's files only once it is opened", async () => {
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  renderNight(<Library arg="mine" />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/courses") return two;
      if (p === "/courses/c1/sources") return [{ id: "p1", file_name: "notes.pdf", page: 1, kind: "material" }];
      if (p === "/courses/c2/sources") return [];
      if (p === "/courses/c1/materials") return materials(["notes.pdf"]);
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
    api: api(calls, (m, p) => (p === "/courses/c1/materials" ? new Response("{}", { status: 500 }) : undefined)),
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
  const calls: Call[] = [];
  renderWithUrl(<Library />, {
    route: "library",
    api: api(calls, (_m, p) => {
      if (p === "/library")
        return {
          items: [
            { id: "m1", course_id: "c1", kind: "user_material", title: "Week06_Slides.pdf", pages: 2 },
            { id: "m2", course_id: "c1", kind: "user_material", title: "Notes.docx", pages: 1 },
            { id: "tb1", course_id: "c1", kind: "textbook", title: "Introduction to Algorithms", source_page: 4 },
          ],
        };
      return undefined;
    }),
  });
  const tabs = await screen.findByRole("tablist", { name: "Library sections" });
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /My materials/ }).textContent).toContain("2"));
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /Textbooks/ }).textContent).toContain("1"));
  expect(calls.filter((c) => c.path.startsWith("/library"))).toHaveLength(1);
});

it("shows an error instead of loading forever when /library returns no item list", async () => {
  renderWithUrl(<Library />, {
    route: "library",
    api: api([], (_m, p) => (p === "/library" ? { detail: "unexpected" } : undefined)),
  });
  expect((await screen.findAllByText("Resource catalog unavailable.")).length).toBeGreaterThan(0);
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

it.each(["is slow", "fails"])("shows a saved task at once while another schedule request %s (#680)", async (how) => {
  let task: Record<string, unknown> | undefined;
  let first = true;
  renderNight(<Schedule />, {
    route: "schedule",
    api: api([], (m, p, b) => {
      if (m === "POST" && p === "/tasks") return (task = { id: "t1", status: "pending", completed_minutes: 0, team_id: null, ...(b as object) });
      if (m === "PATCH" && p === "/tasks/t1") return (task = { ...task, ...(b as object) });
      if (p === "/tasks") return task ? [task] : [];
      if (p === "/notifications" && !first) return how === "fails" ? new Response("{}", { status: 503 }) : new Promise(() => {});
      if (p === "/notifications") first = false;
      if (["/goals", "/availability", "/busy-blocks", "/schedule", "/notifications"].includes(p)) return [];
      return undefined;
    }),
  });
  const list = within(await screen.findByRole("region", { name: "Your tasks" }));
  const plan = () => (list.getByRole("button", { name: "Plan my week" }) as HTMLButtonElement).disabled;
  expect(plan()).toBe(true);
  fireEvent.click(list.getByRole("button", { name: "Add task" }));
  const save = (title: string, button: string) => {
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.change(dialog.getByLabelText("Task title"), { target: { value: title } });
    fireEvent.click(dialog.getByRole("button", { name: button }));
  };
  save("Lab 3", "Add task");
  fireEvent.click(await list.findByRole("button", { name: "Edit Lab 3" }));
  expect(plan()).toBe(false);
  save("Lab 4", "Save task");
  expect(await list.findByText("Lab 4")).toBeTruthy();
  expect(list.queryByText("Lab 3")).toBeNull();
  fireEvent.click(list.getByRole("button", { name: "Cancel task" }));
  const restore = await list.findByRole("button", { name: "Restore" });
  expect(plan()).toBe(true);
  await waitFor(() => expect((restore as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(restore);
  expect(await list.findByRole("button", { name: "Cancel task" })).toBeTruthy();
  await waitFor(() => expect(plan()).toBe(false));
});

it("keeps a saved task when an older reload answers after it (#680)", async () => {
  const saved = { id: "t1", title: "Quicksort", status: "cancelled", duration_minutes: 90, completed_minutes: 0, priority: 2, due_at: hours(96), team_id: null };
  let answerOld: (tasks: unknown) => void = () => {};
  let reads = 0;
  renderNight(<Schedule />, {
    route: "schedule",
    api: scheduleApi({
      "/tasks/t1": saved,
      get "/tasks"() {
        reads += 1;
        const list = [{ ...saved, status: "pending" }];
        if (reads === 1) return list;
        // The second read started before the save; the one after the save never answers.
        return new Promise((r) => reads === 2 && (answerOld = () => r(list)));
      },
    }),
  });
  await screen.findByRole("button", { name: "Cancel task" });
  act(() => void window.dispatchEvent(new Event("pathly:study-changed")));
  await waitFor(() => expect(reads).toBe(2));
  fireEvent.click(screen.getByRole("button", { name: "Cancel task" }));
  await screen.findByRole("button", { name: "Restore" });
  await act(async () => {
    answerOld([]);
    await new Promise((r) => setTimeout(r, 20));
  });
  expect(screen.getByRole("button", { name: "Restore" })).toBeTruthy();
});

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
  const posts = () => calls.filter((c) => c.method === "POST");
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  try {
    renderNight(<Library arg="mine" />, {
      route: "library",
      api: api(calls, (m, p) =>
        p === "/courses/c1/materials"
          ? materials(["notes.pdf"], ["syllabus.pdf"])
          : p === "/courses/c1/sources" && m === "POST"
            ? { file_name: "notes.pdf" }
            : undefined,
      ),
    });
    await screen.findByText("notes.pdf");
    const input = screen.getByLabelText("Upload materials", { selector: "input" });
    // The backend strips the space and would delete the syllabus's pages.
    await userEvent.upload(input, new File(["x"], " syllabus.pdf", { type: "application/pdf" }));
    expect(await screen.findByText("A syllabus uses this filename. Choose a different name.")).toBeTruthy();
    expect(posts()).toHaveLength(0);
    // A Windows path keeps only its base name, which is an existing upload: the server keeps the work on it (#626).
    await userEvent.upload(input, new File(["x"], "C:\\Users\\me\\ notes.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(confirm).not.toHaveBeenCalled();
  } finally {
    confirm.mockRestore();
  }
});

it("says when an upload changed nothing (#626)", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  try {
    renderNight(<Library arg="mine" />, {
      route: "library",
      api: api([], (m, p) =>
        p === "/courses/c1/materials"
          ? materials(["deck.pptx"])
          : p === "/courses/c1/sources" && m === "POST"
            ? Response.json({ file_name: "deck.pptx", pages: 1, status: "processed", unchanged: true }, { status: 201 })
            : undefined,
      ),
    });
    await screen.findByText("deck.pptx");
    await userEvent.upload(screen.getByLabelText("Upload materials", { selector: "input" }), new File(["x"], "deck.pptx"));
    expect(await screen.findByText("Nothing new in deck.pptx, so everything stays as it was.")).toBeTruthy();
    expect(confirm).not.toHaveBeenCalled();
  } finally {
    confirm.mockRestore();
  }
});

it("asks once before a re-upload that would lose work (#626)", async () => {
  const calls: Call[] = [];
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  try {
    renderNight(<Library arg="mine" />, {
      route: "library",
      api: api(calls, (m, p, b) =>
        p === "/courses/c1/materials"
          ? materials(["exam.pdf"])
          : p !== "/courses/c1/sources" || m !== "POST"
            ? undefined
            : (b as FormData).has("confirm_loss")
              ? { file_name: "exam.pdf" }
              : Response.json({ detail: { code: "upload_loses_work", answers: 1 } }, { status: 409 }),
      ),
    });
    await screen.findByText("exam.pdf");
    await userEvent.upload(screen.getByLabelText("Upload materials", { selector: "input" }), new File(["x"], "exam.pdf"));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(2));
    expect(confirm).toHaveBeenCalledOnce();
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Replacing it loses: 1 saved answer."));
  } finally {
    confirm.mockRestore();
  }
});

it("shows only the picked course's textbooks and opens that course's syllabus", async () => {
  let slow = false;
  let answer: (r: Response) => void = () => {};
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  renderWithUrl(<Library arg="books" />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/courses") return two;
      if (p === "/library")
        return {
          items: [
            { id: "tb1", course_id: "c1", kind: "textbook", title: "Introduction to Algorithms", source_page: 4 },
            { id: "tb2", course_id: "c2", kind: "textbook", title: "Introduction to Algorithms", source_page: 4 },
          ],
        };
      if (p === "/library?course_id=c1&kind=textbook")
        return { items: [{ id: "tb1", course_id: "c1", kind: "textbook", title: "Introduction to Algorithms", source_page: 4 }] };
      if (p === "/library?course_id=c2&kind=textbook")
        return slow ? new Promise<Response>((r) => (answer = r)) : { items: [{ id: "tb2", course_id: "c2", kind: "textbook", title: "Introduction to Algorithms", source_page: 4 }] };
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
  renderNight(<Library />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/library") {
        if (stage === "textbook") return { items: RESOURCES.filter((r) => r.kind === "textbook") };
        if (stage === "reset") resetRequested = true;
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
  // Returning to All types reuses the unfiltered Library response without dropping the count or refetching.
  expect(await screen.findByText("Week06_Slides.pdf")).toBeTruthy();
  expect(within(tabs).getByRole("tab", { name: /Saved/ }).textContent).toContain("4");
  expect(resetRequested).toBe(false);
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
      if (p === "/courses/c1/materials") return materials([]);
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
        p === "/courses/c1/materials" ? materials(["notes.pdf"]) : p === "/jobs/j1" ? { status: "running" } : undefined,
      ),
    });
    expect(await screen.findByText("Processing")).toBeTruthy();
    const gets = (p: string) => calls.filter((c) => c.method === "GET" && c.path === p).length;
    const lists = gets("/courses/c1/materials");
    for (let i = 0; i < 45; i++) await act(() => vi.advanceTimersByTimeAsync(3000));
    // After the first read, 40 cheap job polls; never the whole list again while it runs.
    expect(gets("/courses/c1/materials")).toBe(lists);
    expect(gets("/jobs/j1")).toBe(41);
    expect(screen.getByText(/Some files are still processing/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Refresh files" }));
    await waitFor(() => expect(gets("/courses/c1/materials")).toBe(lists + 1));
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
        if (p === "/courses/c1/materials") return materials(["notes.pdf"]);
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
    const lists = gets("/courses/c1/materials");
    await act(() => vi.advanceTimersByTimeAsync(3000));
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(gets("/jobs/j1")).toBeGreaterThanOrEqual(3);
    expect(gets("/courses/c1/materials")).toBe(lists);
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
      if (p === "/courses/c1/materials") return materials([]);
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

it("keeps multi-course tab badges at the all-courses total across opening a course, uploading, and tab switches", async () => {
  const calls: Call[] = [];
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  let uploaded = false;
  renderWithUrl(<Library arg="mine" />, {
    route: "library",
    api: api(calls, (m, p) => {
      if (p === "/courses") return two;
      if (p === "/library")
        return {
          items: [
            { id: "m1", course_id: "c1", kind: "user_material", title: "a.pdf", pages: 1 },
            { id: "m2", course_id: "c2", kind: "user_material", title: "b.pdf", pages: 1 },
            { id: "m3", course_id: "c2", kind: "user_material", title: "c.pdf", pages: 1 },
            { id: "tb1", course_id: "c1", kind: "textbook", title: "CLRS", required: true },
            { id: "tb2", course_id: "c2", kind: "textbook", title: "OSTEP", required: false },
          ],
        };
      if (p === "/courses/c1/sources" && m === "POST") {
        uploaded = true;
        return { file_name: "new.pdf" };
      }
      if (p === "/courses/c1/materials") return materials(uploaded ? ["a.pdf", "new.pdf"] : ["a.pdf"]);
      return undefined;
    }),
  });
  const tabs = await screen.findByRole("tablist", { name: "Library sections" });
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /My materials/ }).textContent).toContain("3"));
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /Textbooks/ }).textContent).toContain("2"));

  // Open CS163 (1 file): badge must stay at 3 (not clobbered to 1).
  fireEvent.click(screen.getByRole("button", { name: "Open CS163 · Data Structures" }));
  expect(await screen.findByText("a.pdf")).toBeTruthy();
  expect(within(tabs).getByRole("tab", { name: /My materials/ }).textContent).toContain("3");

  // Upload a file to CS163: badge increments to 4 (2 + 2).
  await userEvent.upload(screen.getByLabelText("Upload materials", { selector: "input" }), new File(["x"], "new.pdf", { type: "application/pdf" }));
  expect(await screen.findByText("new.pdf")).toBeTruthy();
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /My materials/ }).textContent).toContain("4"));

  // Switching tabs keeps the updated all-courses total.
  fireEvent.click(within(tabs).getByRole("tab", { name: /Textbooks/ }));
  expect(await screen.findByRole("region", { name: "CS163 · Data Structures" })).toBeTruthy();
  expect(within(tabs).getByRole("tab", { name: /My materials/ }).textContent).toContain("4");
  expect(within(tabs).getByRole("tab", { name: /Textbooks/ }).textContent).toContain("2");

  // Returning to My materials keeps 4 and reflects c1=2, c2=2 in the overview.
  fireEvent.click(within(tabs).getByRole("tab", { name: /My materials/ }));
  const grid = await screen.findByLabelText("My materials", { selector: ".lib-grid" });
  expect(within(grid).getAllByText("2 files")).toHaveLength(2);
});

it("lets learners return to All courses via CoursePicker in both My materials and Textbooks", async () => {
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  renderWithUrl(<Library arg="mine" />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/courses") return two;
      if (p === "/library")
        return {
          items: [
            { id: "m1", course_id: "c1", kind: "user_material", title: "a.pdf", pages: 1 },
            { id: "tb1", course_id: "c1", kind: "textbook", title: "CLRS", required: true },
            { id: "tb2", course_id: "c2", kind: "textbook", title: "OSTEP", required: false },
          ],
        };
      if (p === "/library?course_id=c1&kind=textbook")
        return { items: [{ id: "tb1", course_id: "c1", kind: "textbook", title: "CLRS", required: true }] };
      if (p === "/courses/c1/materials") return materials(["a.pdf"]);
      return undefined;
    }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Open CS163 · Data Structures" }));
  expect(await screen.findByText("a.pdf")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Course"), { target: { value: "" } });
  expect(await screen.findByLabelText("My materials", { selector: ".lib-grid" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Upload materials" })).toBeNull();

  fireEvent.click(screen.getByRole("tab", { name: /Textbooks/ }));
  expect(await screen.findByRole("region", { name: "CS333 · Operating Systems" })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Course"), { target: { value: "c1" } });
  await waitFor(() => expect(screen.queryByRole("region", { name: "CS333 · Operating Systems" })).toBeNull());
  fireEvent.change(screen.getByLabelText("Course"), { target: { value: "" } });
  expect(await screen.findByRole("region", { name: "CS333 · Operating Systems" })).toBeTruthy();
  expect(screen.getByText("OSTEP")).toBeTruthy();
});

it("batches Library overview fetches into a single /library call without hitting any course's own files", async () => {
  const calls: Call[] = [];
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  renderWithUrl(<Library arg="mine" />, {
    route: "library",
    api: api(calls, (_m, p) => {
      if (p === "/courses") return two;
      if (p === "/library")
        return {
          items: [
            { id: "m1", course_id: "c1", kind: "user_material", title: "notes.pdf", pages: 1 },
            { id: "tb1", course_id: "c1", kind: "textbook", title: "CLRS", required: true },
          ],
        };
      return undefined;
    }),
  });
  await screen.findByLabelText("My materials", { selector: ".lib-grid" });
  fireEvent.click(screen.getByRole("tab", { name: /Textbooks/ }));
  expect(await screen.findByRole("region", { name: "CS163 · Data Structures" })).toBeTruthy();

  expect(calls.filter((c) => c.path.startsWith("/library"))).toHaveLength(1);
  expect(calls.some((c) => /\/courses\/.+\/(sources|materials)/.test(c.path))).toBe(false);
  expect(calls.some((c) => c.path.includes("course_id="))).toBe(false);
});

it("handles partial failures, 404 syllabi, and Retry in MaterialsOverview and BooksOverview without hiding healthy courses", async () => {
  const three = [
    ...COURSES,
    { id: "c2", title: "Operating Systems", code: "CS333" },
    { id: "c3", title: "Databases", code: "CS204" },
  ];
  let matRecovered = false;
  let bookRecovered = false;
  renderWithUrl(<Library arg="mine" />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/courses") return three;
      // Return 404 on batch /library endpoints to exercise the per-course fallback.
      if (p.startsWith("/library")) return new Response(JSON.stringify({ detail: "not_found" }), { status: 404 });
      if (p === "/courses/c1/sources") return [{ id: "p1", file_name: "slides.pdf", page: 1, kind: "material" }];
      if (p === "/courses/c2/sources")
        return matRecovered
          ? [
              { id: "p2", file_name: "os1.pdf", page: 1, kind: "material" },
              { id: "p3", file_name: "os2.pdf", page: 1, kind: "material" },
            ]
          : new Response("{}", { status: 500 });
      if (p === "/courses/c3/sources") return [];
      // c1 has no workspace and no saved syllabus (404 -> empty textbook list, no error alert).
      if (p === "/courses/c2/syllabus")
        return bookRecovered
          ? {
              id: "syl-c2",
              course_id: "c2",
              raw_text: JSON.stringify({
                textbooks: [{ title: "Operating Systems: Three Easy Pieces", authors: "Arpaci-Dusseau", source_page: 2, required: true }],
              }),
              learning_outcomes: [],
              assessments: [],
            }
          : new Response("{}", { status: 500 });
      if (p === "/courses/c3/workspace")
        return { textbooks: [{ id: "db1", title: "Database System Concepts", authors: "Silberschatz", required: true, source_page: 1 }] };
      return undefined;
    }),
  });

  // MaterialsOverview: c1 and c3 render normally; c2 shows degraded error + Retry.
  const grid = await screen.findByLabelText("My materials", { selector: ".lib-grid" });
  expect(await within(grid).findByText("1 file")).toBeTruthy();
  expect(within(grid).getByText("0 files")).toBeTruthy();
  expect(within(grid).getByText("Could not load file count.")).toBeTruthy();

  matRecovered = true;
  fireEvent.click(within(grid).getByRole("button", { name: "Retry" }));
  expect(await within(grid).findByText("2 files")).toBeTruthy();
  expect(within(grid).queryByText("Could not load file count.")).toBeNull();

  // BooksOverview: c1 (404 syllabus) shows empty copy, c3 renders required book, c2 shows error + Retry.
  fireEvent.click(screen.getByRole("tab", { name: /Textbooks/ }));
  const c1Region = await screen.findByRole("region", { name: "CS163 · Data Structures" });
  const c2Region = screen.getByRole("region", { name: "CS333 · Operating Systems" });
  const c3Region = screen.getByRole("region", { name: "CS204 · Databases" });

  expect(within(c1Region).getByText("No textbooks in this syllabus.")).toBeTruthy();
  expect(within(c1Region).queryByRole("alert")).toBeNull();
  expect(within(c3Region).getByText("Database System Concepts")).toBeTruthy();
  expect(within(c3Region).getByText(/Required/)).toBeTruthy();
  expect(within(c2Region).getByRole("alert")).toBeTruthy();

  bookRecovered = true;
  fireEvent.click(within(c2Region).getByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(within(screen.getByRole("region", { name: "CS333 · Operating Systems" })).getByText("Operating Systems: Three Easy Pieces")).toBeTruthy(),
  );
  const c2Recovered = screen.getByRole("region", { name: "CS333 · Operating Systems" });
  expect(within(c2Recovered).getByText(/Arpaci-Dusseau · Required/)).toBeTruthy();
});

it("handles dynamic courses growth while BooksOverview is mounted without crashing or misaligning rows", async () => {
  let courseList = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  function TriggerReload() {
    const { reloadCourses } = useApp();
    return (
      <button type="button" onClick={() => void reloadCourses()}>
        Reload courses
      </button>
    );
  }
  renderWithUrl(
    <>
      <TriggerReload />
      <Library arg="books" />
    </>,
    {
      route: "library",
      api: api([], (_m, p) => {
        if (p === "/courses") return courseList;
        if (p === "/library")
          return {
            items: [
              { id: "tb1", course_id: "c1", kind: "textbook", title: "CLRS", required: true },
              { id: "tb2", course_id: "c2", kind: "textbook", title: "OSTEP", required: false },
              ...(courseList.length > 2 ? [{ id: "tb3", course_id: "c3", kind: "textbook", title: "Designing Data-Intensive Applications", required: true }] : []),
            ],
          };
        return undefined;
      }),
    },
  );
  expect(await screen.findByRole("region", { name: "CS163 · Data Structures" })).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "CS333 · Operating Systems" })).getByText("OSTEP")).toBeTruthy();

  // Reorder and grow courses dynamically while BooksOverview remains mounted.
  courseList = [
    { id: "c3", title: "Databases", code: "CS204" },
    { id: "c2", title: "Operating Systems", code: "CS333" },
    { id: "c1", title: "Data Structures", code: "CS163" },
  ];
  fireEvent.click(screen.getByRole("button", { name: "Reload courses" }));

  const c3Region = await screen.findByRole("region", { name: "CS204 · Databases" });
  expect(within(c3Region).getByText("Designing Data-Intensive Applications")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "CS333 · Operating Systems" })).getByText("OSTEP")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "CS163 · Data Structures" })).getByText("CLRS")).toBeTruthy();
});

it("uses Vietnamese K-12 labels, distinct accessible Open button names, and h2 course headings in BooksOverview", async () => {
  const two = [...COURSES, { id: "c2", title: "Operating Systems", code: "CS333" }];
  renderWithUrl(<Library arg="books" />, {
    route: "library",
    api: api([], (_m, p) => {
      if (p === "/me") return { ...ME, account_level: "k12" };
      if (p === "/courses") return two;
      if (p === "/library")
        return {
          items: [
            { id: "tb1", course_id: "c1", kind: "textbook", title: "CLRS", authors: "Cormen", required: true, source_page: 3 },
            { id: "tb2", course_id: "c1", kind: "textbook", title: "Sedgewick", required: false },
            { id: "m1", course_id: "c1", kind: "user_material", title: "bai-tap.pdf", pages: 1 },
          ],
        };
      return undefined;
    }),
  });

  const select = await screen.findByLabelText("Môn học");
  expect(within(select).getByRole("option", { name: "Tất cả môn học" })).toBeTruthy();

  const h1 = await screen.findByRole("heading", { level: 2, name: "CS163 · Data Structures" });
  const h2 = screen.getByRole("heading", { level: 2, name: "CS333 · Operating Systems" });
  expect(h1.tagName).toBe("H2");
  expect(h2.tagName).toBe("H2");

  const c1Region = screen.getByRole("region", { name: "CS163 · Data Structures" });
  const c2Region = screen.getByRole("region", { name: "CS333 · Operating Systems" });
  expect(within(c1Region).getByRole("button", { name: "Mở CS163 · Data Structures" })).toBeTruthy();
  expect(within(c2Region).getByRole("button", { name: "Mở CS333 · Operating Systems" })).toBeTruthy();
  expect(within(c1Region).getByText(/Cormen · Bắt buộc/)).toBeTruthy();
  expect(within(c1Region).getByText("Tham khảo")).toBeTruthy();
  expect(within(c2Region).getByText("Đề cương chưa có sách giáo khoa.")).toBeTruthy();

  fireEvent.click(screen.getByRole("tab", { name: /Tài liệu của tôi/ }));
  const matGrid = await screen.findByLabelText("Tài liệu của tôi", { selector: ".lib-grid" });
  expect(within(matGrid).getByText("1 tệp")).toBeTruthy();
  expect(within(matGrid).getByText("0 tệp")).toBeTruthy();
});

it("keeps the material picker locked until the last file settles (#640)", async () => {
  let finish!: () => void;
  const last = new Promise<void>((resolve) => { finish = resolve; });
  let posts = 0;
  renderNight(<Library arg="mine" />, {
    route: "library",
    api: api([], (m, p) => {
      if (p === "/courses/c1/materials") return materials([]);
      if (p !== "/courses/c1/sources" || m !== "POST") return undefined;
      if (++posts === 2) return last.then(() => ({ file_name: "b.pdf" }));
      return { file_name: "a.pdf" };
    }),
  });
  await screen.findByText("No materials yet");
  const input = screen.getByLabelText("Upload materials", { selector: "input" }) as HTMLInputElement;
  await userEvent.upload(input, ["a.pdf", "b.pdf"].map((name) => new File(["x"], name, { type: "application/pdf" })));
  await waitFor(() => expect(posts).toBe(2));
  expect(input.disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Uploading…" }) as HTMLButtonElement).disabled).toBe(true);
  finish();
  await waitFor(() => expect(input.disabled).toBe(false));
});

it("formats and parses task deadlines in user.timezone (#708)", () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    // 2026-12-27 07:00Z = 14:00 in Asia/Ho_Chi_Minh (UTC+7).
    vi.setSystemTime(new Date("2026-12-27T07:00:00Z"));
    expect(localAfter(1440, "Asia/Ho_Chi_Minh")).toBe("2026-12-28T14:00");
    expect(isoOf("2026-12-28T14:00", "Asia/Ho_Chi_Minh")).toBe("2026-12-28T07:00:00.000Z");
  } finally {
    vi.useRealTimers();
  }
});

it("splits overnight free-time windows at week boundaries and includes overnight sessions in Today (#708)", async () => {
  // 2026-12-28 is Monday in UTC.
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    vi.setSystemTime(new Date("2026-12-28T09:00:00.000Z"));
    const ownTask = {
      id: "t1",
      owner_id: "u1",
      assignee_id: "u1",
      goal_id: null,
      team_id: null,
      title: "Overnight review",
      description: "",
      duration_minutes: 90,
      completed_minutes: 0,
      priority: 2,
      due_at: "2026-12-29T00:00:00.000Z",
      status: "pending",
    };
    renderNight(<Schedule />, {
      route: "schedule",
      api: scheduleApi({
        "/tasks": [ownTask],
        "/availability": [
          // Sunday 23:00 -> Monday 01:00: only 60 min belongs to the week starting Mon 2026-12-28.
          { id: "w1", starts_at: "2026-12-27T23:00:00.000Z", ends_at: "2026-12-28T01:00:00.000Z", recurring: false },
        ],
        "/schedule": [
          {
            id: "e1",
            task_id: "t1",
            starts_at: "2026-12-27T23:30:00.000Z",
            ends_at: "2026-12-28T01:00:00.000Z",
            status: "planned",
            actual_minutes: 0,
          },
        ],
        "/today": { day: "2026-12-28", total_minutes: 0, free_minutes: 0, items: [], deferred: [] },
      }),
    });
    expect(await screen.findByRole("button", { name: /Free time: 1 h\/week/ })).toBeTruthy();
    const strip = screen.getByLabelText("Daily plan");
    expect(within(strip).getByText("Overnight review")).toBeTruthy();
    expect(within(strip).getByText(/60 min/)).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

it("pro-rates completed overnight sessions across day boundaries in TodayStrip", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    vi.setSystemTime(new Date("2026-12-28T09:00:00.000Z"));
    renderNight(<Schedule />, {
      route: "schedule",
      api: scheduleApi({
        "/schedule": [
          {
            id: "e1",
            task_id: "t1",
            starts_at: "2026-12-28T23:00:00.000Z",
            ends_at: "2026-12-29T01:00:00.000Z",
            status: "completed",
            actual_minutes: 120,
          },
        ],
        "/today": { day: "2026-12-28", total_minutes: 0, free_minutes: 120, items: [], deferred: [] },
      }),
    });
    const strip = await screen.findByLabelText("Daily plan");
    await waitFor(() => expect(within(strip).queryByText("No sessions planned for today.")).toBeNull());
    expect(within(strip).getByText(/60 min · done/)).toBeTruthy();
    expect(within(strip).getByText("60 of 120 free minutes planned")).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

it("computes overlapMs and overlapMinutes across full, partial, disjoint, and malformed intervals", () => {
  const dayStart = Date.parse("2026-12-28T00:00:00.000Z");
  const dayEnd = Date.parse("2026-12-29T00:00:00.000Z");

  // Full overlap: contained inside window, and spanning entire window
  expect(overlapMinutes("2026-12-28T09:00:00.000Z", "2026-12-28T10:30:00.000Z", dayStart, dayEnd)).toBe(90);
  expect(overlapMs("2026-12-27T22:00:00.000Z", "2026-12-29T02:00:00.000Z", dayStart, dayEnd)).toBe(24 * 3_600_000);
  expect(overlapMinutes("2026-12-27T22:00:00.000Z", "2026-12-29T02:00:00.000Z", dayStart, dayEnd)).toBe(1440);

  // Partial overnight overlap across midnight / week boundary
  expect(overlapMinutes("2026-12-27T23:15:00.000Z", "2026-12-28T00:45:00.000Z", dayStart, dayEnd)).toBe(45);
  expect(overlapMinutes("2026-12-28T23:00:00.000Z", "2026-12-29T01:30:00.000Z", dayStart, dayEnd)).toBe(60);
  // Rounding to nearest minute
  expect(overlapMinutes("2026-12-28T00:00:00.000Z", "2026-12-28T00:01:30.000Z", dayStart, dayEnd)).toBe(2);
  expect(overlapMinutes("2026-12-28T00:00:00.000Z", "2026-12-28T00:01:29.000Z", dayStart, dayEnd)).toBe(1);

  // Disjoint and boundary-touching intervals
  expect(overlapMs("2026-12-27T20:00:00.000Z", "2026-12-28T00:00:00.000Z", dayStart, dayEnd)).toBe(0);
  expect(overlapMinutes("2026-12-29T00:00:00.000Z", "2026-12-29T02:00:00.000Z", dayStart, dayEnd)).toBe(0);
  expect(overlapMinutes("2026-12-28T10:00:00.000Z", "2026-12-28T09:00:00.000Z", dayStart, dayEnd)).toBe(0);

  // Malformed or non-finite timestamps
  expect(overlapMs("not-a-date", "2026-12-28T10:00:00.000Z", dayStart, dayEnd)).toBe(0);
  expect(overlapMinutes("2026-12-28T09:00:00.000Z", "", dayStart, dayEnd)).toBe(0);
  expect(overlapMs("2026-12-28T09:00:00.000Z", "2026-12-28T10:00:00.000Z", Number.NaN, dayEnd)).toBe(0);
  expect(overlapMinutes("2026-12-28T09:00:00.000Z", "2026-12-28T10:00:00.000Z", dayStart, Number.POSITIVE_INFINITY)).toBe(0);
});
