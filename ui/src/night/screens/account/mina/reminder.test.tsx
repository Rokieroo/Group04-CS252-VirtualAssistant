// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Entry } from "../../../../api";
import { installSampleTransport } from "../../../../api/backend";
import { notifyStudyChange } from "../../../../features/mina/events";
import { claimAccountStorage } from "../../../data/endSession";
import NightApp from "../../../NightApp";
import { navigate } from "../../../router";
import type { TaskWithNode } from "../../plan/api";
import { pickReminder, readDismissed, reminderText, saveDismissed } from "./reminder";

const HCM = "Asia/Ho_Chi_Minh"; // UTC+7
const NOW = Date.parse("2026-12-24T12:00:00Z"); // 19:00 in Ho Chi Minh City
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();
const task = (id: string, over: Partial<TaskWithNode> = {}): TaskWithNode => ({
  id, owner_id: "u1", assignee_id: "u1", goal_id: null, team_id: null, title: `Task ${id}`, description: "",
  duration_minutes: 60, completed_minutes: 0, priority: 2, due_at: at(60 * 24 * 7), status: "pending", ...over,
});
const entry = (id: string, from: number, to: number, over: Partial<Entry> = {}): Entry => ({
  id, task_id: "t1", starts_at: at(from), ends_at: at(to), status: "planned", actual_minutes: 0, ...over,
});
const pick = (entries: Entry[], tasks = [task("t1")], dismissed: string[] = [], now = NOW) => pickReminder({ entries, tasks }, "u1", now, dismissed);
const say = (r: ReturnType<typeof pick>, vietnamese = false, now = NOW, tz = HCM) => r && reminderText(r, now, tz, vietnamese);

it("reminds from 15 minutes before a session until it ends", () => {
  const session = [entry("e1", 15, 75)];
  expect(pick(session, undefined, [], NOW - 1)).toBeNull();
  expect(say(pick(session))).toBe("“Task t1” starts in 15 min, at 19:15.");
  expect(say(pick(session), true)).toBe("“Task t1” bắt đầu sau 15 phút nữa, lúc 19:15.");
  const during = NOW + 20 * 60_000;
  expect(say(pick(session, undefined, [], during), false, during)).toBe("It's time for “Task t1”, planned for 19:15.");
  expect(say(pick(session, undefined, [], during), true, during)).toBe("Đến giờ học “Task t1” rồi, từ 19:15.");
  expect(pick(session, undefined, [], NOW + 75 * 60_000)?.kind).toBe("missed");
});

it("asks about a session with no check-in for 24 hours, several in one reminder", () => {
  expect(say(pick([entry("e1", -90, -30)]))).toBe("Did you study “Task t1” today at 17:30?");
  expect(say(pick([entry("e1", -90, -30)]), true)).toBe("Bạn đã học “Task t1” hôm nay lúc 17:30 chưa?");
  const two = pick([entry("e1", -300, -240), entry("e2", -90, -30, { task_id: "t2" })], [task("t1"), task("t2")]);
  expect(say(two)).toBe("“Task t2” and 1 more are waiting for a check-in.");
  expect(two?.keys).toHaveLength(2);
  expect(pick([entry("e1", -60 * 25, -60 * 24)])).toBeNull();
});

it("reminds about the learner's own task due within a day, not stages, team-mates' tasks or past dates", () => {
  const due = (over: Partial<TaskWithNode>) => pick([], [task("t1", over)]);
  expect(say(due({ due_at: at(120) }))).toBe("“Task t1” is due today at 21:00.");
  expect(say(due({ due_at: at(14 * 60) }), true)).toBe("“Task t1” đến hạn ngày mai lúc 9:00.");
  expect(due({ due_at: at(24 * 60 + 1) })).toBeNull();
  expect(due({ due_at: at(0) })).toBeNull();
  expect(due({ due_at: at(120), roadmap_node_id: "n1" })).toBeNull();
  expect(due({ due_at: at(120), assignee_id: "u2" })).toBeNull();
});

it("says nothing when nothing is scheduled or it is already done", () => {
  expect(pick([], [])).toBeNull();
  for (const status of ["completed", "missed"]) {
    expect(pick([entry("e1", 10, 70, { status })])).toBeNull();
    expect(pick([entry("e1", -90, -30, { status })])).toBeNull();
  }
  for (const status of ["completed", "cancelled"]) expect(pick([entry("e1", 10, 70)], [task("t1", { status, due_at: at(60) })])).toBeNull();
});

it("puts the next session first and moves on once a reminder is dismissed", () => {
  const entries = [entry("late", -90, -30), entry("running", -30, 10), entry("next", 10, 70)];
  const tasks = [task("t1"), task("t2", { due_at: at(60) })];
  const seen: string[] = [];
  const order: string[] = [];
  for (let r = pick(entries, tasks, seen); r; r = pick(entries, tasks, seen)) {
    order.push(`${r.kind} ${r.id}`);
    seen.push(...r.keys);
  }
  expect(order).toEqual(["start next", "start running", "missed late", "due t2"]);
});

it("names the day and time in the learner's time zone around midnight", () => {
  // 23:55 on 24 Dec in Ho Chi Minh City, 11:55 the same day in New York.
  const night = Date.parse("2026-12-24T16:55:00Z");
  const soon = [entry("e1", 0, 0, { starts_at: "2026-12-24T17:05:00Z", ends_at: "2026-12-24T18:05:00Z" })];
  const start = pick(soon, undefined, [], night);
  expect(say(start, false, night)).toBe("“Task t1” starts in 10 min, at 0:05.");
  expect(say(start, false, night, "America/New_York")).toBe("“Task t1” starts in 10 min, at 12:05.");
  // Past midnight in Ho Chi Minh City the evening session was yesterday, but still today in New York.
  const after = Date.parse("2026-12-24T17:30:00Z");
  const missed = pick([entry("e1", 0, 0, { starts_at: "2026-12-24T15:00:00Z", ends_at: "2026-12-24T16:00:00Z" })], undefined, [], after);
  expect(say(missed, false, after)).toBe("Did you study “Task t1” yesterday at 22:00?");
  expect(say(missed, true, after)).toBe("Bạn đã học “Task t1” hôm qua lúc 22:00 chưa?");
  expect(say(missed, false, after, "America/New_York")).toBe("Did you study “Task t1” today at 10:00?");
});

// ------------------------------------------------------------------ In the app

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  installSampleTransport();
  localStorage.clear();
  sessionStorage.clear();
  window.location.hash = "";
});

const ME = { id: "u1", name: "An", account_level: "university", timezone: HCM, companion_mode: "buddy" };
/** The app on the Library page, with this schedule on the server. */
function app(server: { entries?: Entry[]; tasks?: TaskWithNode[]; me?: object; hash?: string }) {
  const asked: string[] = [];
  installSampleTransport(async (url) => {
    const { pathname, search } = new URL(url, "http://x");
    const path = pathname.split("/api/v1")[1] ?? "";
    asked.push(path + search);
    const out: Record<string, unknown> = {
      "/me": { ...ME, ...server.me },
      "/courses": [{ id: "c1", title: "Data Structures", code: "CS163" }],
      "/courses/c1/roadmaps": [{ id: "r1", course_id: "c1", created_at: at(-9999), nodes: [{ id: "n1", title: "Heaps", type: "topic", week: 1 }], edges: [] }],
      "/schedule": server.entries ?? [],
      "/tasks": server.tasks ?? [task("t1")],
      "/today": { day: "2026-12-24", total_minutes: 0, free_minutes: 0, items: [], deferred: [] },
      ...Object.fromEntries(["/goals", "/availability", "/busy-blocks", "/notifications"].map((p) => [p, []])),
    };
    return path in out ? Response.json(out[path]) : Response.json({ detail: "not_found" }, { status: 404 });
  }, true);
  if (typeof window.matchMedia !== "function")
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  window.location.hash = server.hash ?? "#library";
  render(<NightApp />);
  return asked;
}
/** The reminder's own request, a day either way of now. */
const UPCOMING = `/schedule?${new URLSearchParams({ starts_at: at(-60 * 24), ends_at: at(60 * 24) })}`;
const reminder = () => document.querySelector(".acc-reminder");
const loaded = (asked: string[]) => waitFor(() => expect(asked.some((p) => p.startsWith("/schedule?")) && asked.includes("/me")).toBe(true));
/** The Schedule screen is loaded on demand: slow when the whole suite runs. */
const LAZY = { timeout: 4_000 };
const settle = () => act(() => new Promise((r) => setTimeout(r, 50)));

it("shows the reminder, and a dismissed one stays away after a reload", async () => {
  const server = { entries: [entry("e1", 10, 70)] };
  const asked = app(server);
  await waitFor(() => expect(reminder()?.textContent).toContain("Mina: “Task t1” starts in 10 min, at 19:10."));
  expect(asked).toContain(UPCOMING);
  fireEvent.click(screen.getByRole("button", { name: "Dismiss reminder" }));
  expect(reminder()).toBeNull();
  expect(document.activeElement?.id).toBe("view");
  cleanup();
  await loaded(app(server));
  await settle();
  expect(reminder()).toBeNull();
});

it("opens the stage of a session that is starting", async () => {
  app({ entries: [entry("e1", 5, 65)], tasks: [task("t1", { roadmap_node_id: "n1" })] });
  fireEvent.click(await screen.findByRole("button", { name: "Open stage" }));
  await waitFor(() => expect(location.hash).toBe("#stage/n1"));
  expect(reminder()).toBeNull();
});

it("opens the check-in of a past session, in Vietnamese for a Vietnamese learner", async () => {
  app({ entries: [entry("e1", -90, -30)], me: { language: "vi" } });
  await waitFor(() => expect(reminder()?.textContent).toContain("Bạn đã học “Task t1” hôm nay lúc 17:30 chưa?"));
  fireEvent.click(screen.getByRole("button", { name: "Điểm danh" }));
  const dialog = await screen.findByRole("dialog", {}, LAZY);
  expect(dialog.textContent).toContain("Task t1");
  expect(dialog.textContent).toContain("Số phút đã học");
  expect(location.hash).toBe("#schedule");
  expect(reminder()).toBeNull();
});

it("opens a due task", async () => {
  app({ tasks: [task("t1", { title: "Read chapter", due_at: at(120) })] });
  fireEvent.click(await screen.findByRole("button", { name: "Open Schedule" }));
  expect(((await screen.findByLabelText("Task title", {}, LAZY)) as HTMLInputElement).value).toBe("Read chapter");
});

it("stays quiet when Mina is off", async () => {
  const asked = app({ entries: [entry("e1", 10, 70)], me: { companion_mode: "off" } });
  await waitFor(() => expect(asked).toContain("/me"));
  await settle();
  expect(reminder()).toBeNull();
});

it("neither shows nor loads anything on Schedule, which has the same data, and is up to date after it", async () => {
  const server = { entries: [entry("e1", -90, -30)], hash: "#schedule" };
  const asked = app(server);
  await waitFor(() => expect(asked).toContain("/schedule"), LAZY);
  act(() => notifyStudyChange());
  await settle();
  expect(reminder()).toBeNull();
  expect(asked).not.toContain(UPCOMING);
  server.entries = [entry("e2", 10, 70)];
  act(() => navigate("library"));
  await waitFor(() => expect(reminder()?.textContent).toContain("starts in 10 min"));
  expect(asked.filter((p) => p === UPCOMING)).toHaveLength(1);
});

it("goes away once the session is checked in elsewhere in the app", async () => {
  const server = { entries: [entry("e1", -90, -30)] };
  app(server);
  await waitFor(() => expect(reminder()).not.toBeNull());
  server.entries = [entry("e1", -90, -30, { status: "completed" })];
  act(() => notifyStudyChange());
  await waitFor(() => expect(reminder()).toBeNull());
});

it("another account does not inherit dismissals, and broken storage is ignored", () => {
  claimAccountStorage("u1");
  saveDismissed(["start:e1"]);
  claimAccountStorage("u1");
  expect(readDismissed()).toEqual(["start:e1"]);
  claimAccountStorage("u2");
  expect(readDismissed()).toEqual([]);
  localStorage.setItem("pathly.mina.reminders", "{oops");
  expect(readDismissed()).toEqual([]);
});
