// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderNight } from "../../test/renderNight";
import {
  expandWeeklyPattern,
  FreeTimeModal,
  prefillWeeklyPattern,
  validateDayRanges,
  type WeeklyPattern,
} from "./FreeTime";
import Schedule from "./Schedule";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  location.hash = "";
});

const emptyPattern = (): WeeklyPattern => [[], [], [], [], [], [], []];

it("expands a weekly pattern into whole-minute UTC windows in Asia/Ho_Chi_Minh, skipping past and trimming in-progress slots", () => {
  // Monday 2026-12-21 19:15:23+07:00 = 2026-12-21T12:15:23.000Z
  const nowMs = Date.parse("2026-12-21T12:15:23.000Z");
  const pattern = emptyPattern();
  // Monday: one already over (08:00-09:00), one in progress (19:00-21:00), one upcoming (22:00-23:00)
  pattern[0] = [
    { start: "08:00", end: "09:00" },
    { start: "19:00", end: "21:00" },
    { start: "22:00", end: "23:00" },
  ];
  const out = expandWeeklyPattern(pattern, nowMs, "Asia/Ho_Chi_Minh", 8, 200);
  // Week 1 Monday has 2 windows (trimmed 19:16-21:00 and 22:00-23:00); weeks 2..8 have 3 each -> 2 + 21 = 23.
  expect(out).toHaveLength(23);
  expect(out[0]).toEqual({
    starts_at: "2026-12-21T12:16:00.000Z", // 19:16+07 (next whole minute)
    ends_at: "2026-12-21T14:00:00.000Z",   // 21:00+07
  });
  expect(out[1]).toEqual({
    starts_at: "2026-12-21T15:00:00.000Z", // 22:00+07
    ends_at: "2026-12-21T16:00:00.000Z",   // 23:00+07
  });
  // Next Monday (2026-12-28) includes the 08:00-09:00 slot (01:00Z-02:00Z)
  expect(out[2]).toEqual({
    starts_at: "2026-12-28T01:00:00.000Z",
    ends_at: "2026-12-28T02:00:00.000Z",
  });
  for (const w of out) {
    expect(Date.parse(w.starts_at) % 60_000).toBe(0);
    expect(Date.parse(w.ends_at) % 60_000).toBe(0);
    expect(Date.parse(w.ends_at)).toBeGreaterThan(Date.parse(w.starts_at));
  }
});

it("handles DST spring-forward and fall-back transitions accurately in America/New_York", () => {
  // Saturday 2026-03-07 12:00 EST (UTC-5) = 2026-03-07T17:00:00Z
  // Spring forward happens Sunday 2026-03-08 02:00 -> 03:00 EDT (UTC-4)
  const springNow = Date.parse("2026-03-07T17:00:00.000Z");
  const pattern = emptyPattern();
  pattern[5] = [{ start: "19:00", end: "20:00" }]; // Saturday
  pattern[6] = [{ start: "19:00", end: "20:00" }]; // Sunday
  const spring = expandWeeklyPattern(pattern, springNow, "America/New_York", 1, 200);
  expect(spring).toEqual([
    // Sat 2026-03-07 19:00 EST = 2026-03-08T00:00Z
    { starts_at: "2026-03-08T00:00:00.000Z", ends_at: "2026-03-08T01:00:00.000Z" },
    // Sun 2026-03-08 19:00 EDT = 2026-03-08T23:00Z
    { starts_at: "2026-03-08T23:00:00.000Z", ends_at: "2026-03-09T00:00:00.000Z" },
  ]);

  // Fall back: Saturday 2026-10-31 12:00 EDT (UTC-4) = 2026-10-31T16:00:00Z
  // Fall back happens Sunday 2026-11-01 02:00 -> 01:00 EST (UTC-5)
  const fallNow = Date.parse("2026-10-31T16:00:00.000Z");
  const fall = expandWeeklyPattern(pattern, fallNow, "America/New_York", 1, 200);
  expect(fall).toEqual([
    // Sat 2026-10-31 19:00 EDT = 2026-10-31T23:00Z
    { starts_at: "2026-10-31T23:00:00.000Z", ends_at: "2026-11-01T00:00:00.000Z" },
    // Sun 2026-11-01 19:00 EST = 2026-11-02T00:00Z
    { starts_at: "2026-11-02T00:00:00.000Z", ends_at: "2026-11-02T01:00:00.000Z" },
  ]);
});

it("shortens the horizon to stay within 200 availability windows", () => {
  const nowMs = Date.parse("2026-12-21T00:00:00.000Z");
  const fiveSlots = [
    { start: "08:00", end: "09:00" },
    { start: "10:00", end: "11:00" },
    { start: "13:00", end: "14:00" },
    { start: "16:00", end: "17:00" },
    { start: "19:00", end: "20:00" },
  ];
  const pattern: WeeklyPattern = [fiveSlots, fiveSlots, fiveSlots, fiveSlots, fiveSlots, fiveSlots, fiveSlots];
  // 5 slots/day * 56 days = 280 -> capped at 40 days = 200 windows.
  const out = expandWeeklyPattern(pattern, nowMs, "UTC", 8, 200);
  expect(out.length).toBeLessThanOrEqual(200);
  expect(out.length).toBe(200);
});

it("prefills the weekday pattern from the next 7 days in the learner's timezone", () => {
  // Monday 2026-12-21 10:00+07:00 = 2026-12-21T03:00:00Z
  const nowMs = Date.parse("2026-12-21T03:00:00.000Z");
  const windows = [
    // Mon 19:00-21:00+07
    { starts_at: "2026-12-21T12:00:00.000Z", ends_at: "2026-12-21T14:00:00.000Z" },
    // Wed 08:30-10:00+07
    { starts_at: "2026-12-23T01:30:00.000Z", ends_at: "2026-12-23T03:00:00.000Z" },
  ];
  const pattern = prefillWeeklyPattern(windows, nowMs, "Asia/Ho_Chi_Minh");
  expect(pattern[0]).toEqual([{ start: "19:00", end: "21:00" }]);
  expect(pattern[2]).toEqual([{ start: "08:30", end: "10:00" }]);
  expect(pattern[1]).toEqual([]);
});

it("keeps today's weekly times when saved while today's range is already running", () => {
  const nowMs = Date.parse("2026-12-20T15:10:00Z"); // Sunday 22:10 in Ho Chi Minh City
  const weekly = emptyPattern();
  weekly[6] = [{ start: "21:00", end: "23:00" }];
  const saved = expandWeeklyPattern(weekly, nowMs, "Asia/Ho_Chi_Minh");
  expect(saved[0].starts_at).toBe("2026-12-20T15:10:00.000Z"); // trimmed to now
  expect(prefillWeeklyPattern(saved, nowMs, "Asia/Ho_Chi_Minh")).toEqual(weekly);
});

it("validates day ranges for ordering and overlaps", () => {
  expect(validateDayRanges([{ start: "19:00", end: "19:00" }])).toBe("order");
  expect(validateDayRanges([{ start: "20:00", end: "19:00" }])).toBe("order");
  expect(validateDayRanges([{ start: "18:00", end: "20:00" }, { start: "19:30", end: "21:00" }])).toBe("overlap");
  expect(validateDayRanges([{ start: "18:00", end: "19:00" }, { start: "19:00", end: "20:00" }])).toBeNull();
  expect(validateDayRanges([{ start: "", end: "20:00" }])).toBe("incomplete");
});

const REPORT = {
  start_date: "2026-12-21",
  end_date: "2026-12-27",
  total_tasks: 0,
  completed_tasks: 0,
  planned_minutes: 0,
  completed_minutes: 0,
  missed_sessions: 0,
  completion_percent: 0,
  review_count: 0,
  completed_nodes: 0,
  reminder_enabled: false,
};

type Call = { method: string; path: string; body: unknown };
function makeScheduleApi(calls: Call[], state: { windows: { id: string; starts_at: string; ends_at: string }[] }) {
  return (method: string, path: string, body: unknown) => {
    calls.push({ method, path, body });
    if (path === "/me") return { id: "u1", name: "Minh", email: "m@b.c", timezone: "Asia/Ho_Chi_Minh", account_level: "university", companion_mode: "buddy" };
    if (path === "/courses") return [{ id: "c1", title: "Data Structures", code: "CS163" }];
    if (path.endsWith("/roadmaps")) return [];
    if (path === "/availability" && method === "GET") return state.windows;
    if (path === "/availability" && method === "PUT") {
      const payload = body as { windows: { starts_at: string; ends_at: string }[] };
      state.windows = payload.windows.map((w, i) => ({ id: `w${i}`, ...w }));
      return state.windows;
    }
    if (path === "/tasks") return [{ id: "t1", owner_id: "u1", assignee_id: "u1", goal_id: null, team_id: null, title: "Lab 1", description: "", duration_minutes: 60, completed_minutes: 0, priority: 2, due_at: "2026-12-25T12:00:00Z", status: "pending" }];
    if (["/goals", "/busy-blocks", "/schedule", "/notifications"].includes(path)) return [];
    if (path === "/today") return { day: "2026-12-21", total_minutes: 0, free_minutes: 0, items: [], deferred: [] };
    if (path === "/reports/weekly") return REPORT;
    if (method === "POST" && path === "/schedule/replan") return { committed: false, expired_sessions: 0, entries: [], unscheduled: [] };
    return undefined;
  };
}

it("validates, copies to weekdays, saves via PUT /availability, reloads schedule, and updates header hours", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  // Monday 2026-12-21 10:00+07:00
  vi.setSystemTime(new Date("2026-12-21T03:00:00.000Z"));
  const calls: Call[] = [];
  const state = { windows: [] as { id: string; starts_at: string; ends_at: string }[] };
  renderNight(<Schedule />, { route: "schedule", api: makeScheduleApi(calls, state) });

  // Bug 2: No availability -> header says "Set free time", never "6 h/week".
  const btn = await screen.findByRole("button", { name: "Set free time" });
  expect(screen.queryByText(/6 h\/week/i)).toBeNull();
  fireEvent.click(btn);

  const dialog = screen.getByRole("dialog", { name: "Free time" });
  expect(within(dialog).getByText(/clears future sessions that have not started/i)).toBeTruthy();

  // Add a range on Monday and trigger ordering error
  fireEvent.click(within(dialog).getByRole("button", { name: "Add range for Monday" }));
  const monStart = within(dialog).getByLabelText("Monday range 1 start") as HTMLInputElement;
  const monEnd = within(dialog).getByLabelText("Monday range 1 end") as HTMLInputElement;
  fireEvent.change(monStart, { target: { value: "20:00" } });
  fireEvent.change(monEnd, { target: { value: "19:00" } });
  expect(within(dialog).getByText("End time must be after start time.")).toBeTruthy();
  expect((within(dialog).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);

  // Fix end time -> error clears; test overlap error
  fireEvent.change(monEnd, { target: { value: "22:00" } });
  expect(within(dialog).queryByText("End time must be after start time.")).toBeNull();
  fireEvent.click(within(dialog).getByRole("button", { name: "Add range for Monday" }));
  fireEvent.change(within(dialog).getByLabelText("Monday range 2 start"), { target: { value: "21:00" } });
  fireEvent.change(within(dialog).getByLabelText("Monday range 2 end"), { target: { value: "23:00" } });
  expect(within(dialog).getByText("Time ranges on the same day cannot overlap.")).toBeTruthy();
  expect((within(dialog).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);

  // Remove the overlapping second range and copy Monday (20:00-22:00 = 2h) to weekdays (Mon-Fri = 10h/week)
  fireEvent.click(within(dialog).getByRole("button", { name: "Remove Monday range 2" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Copy to weekdays" }));
  expect((within(dialog).getByLabelText("Friday range 1 start") as HTMLInputElement).value).toBe("20:00");

  const schedLoadsBefore = calls.filter((c) => c.method === "GET" && c.path === "/schedule").length;
  fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const put = calls.find((c) => c.method === "PUT" && c.path === "/availability");
  expect(put).toBeTruthy();
  const sent = (put?.body as { windows: { starts_at: string; ends_at: string }[] }).windows;
  // 5 weekdays * 8 weeks = 40 windows
  expect(sent).toHaveLength(40);
  expect(sent[0]).toEqual({
    starts_at: "2026-12-21T13:00:00.000Z", // 20:00+07
    ends_at: "2026-12-21T15:00:00.000Z",   // 22:00+07
  });
  await waitFor(() => expect(calls.filter((c) => c.method === "GET" && c.path === "/schedule").length).toBeGreaterThan(schedLoadsBefore));
  expect(await screen.findByText(/Free time saved/i)).toBeTruthy();
  expect(await screen.findByRole("button", { name: "Free time: 10 h/week" })).toBeTruthy();
});

it("opens the free-time modal via #schedule/free-time and from the empty proposal banner, and can clear free time", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-21T03:00:00.000Z"));
  const calls: Call[] = [];
  const state = {
    windows: [{ id: "w1", starts_at: "2026-12-21T12:00:00.000Z", ends_at: "2026-12-21T14:00:00.000Z" }],
  };
  renderNight(<Schedule arg="free-time" />, { route: "schedule", api: makeScheduleApi(calls, state) });

  const dialog = await screen.findByRole("dialog", { name: "Free time" });
  // Prefilled Monday 19:00-21:00+07
  expect((within(dialog).getByLabelText("Monday range 1 start") as HTMLInputElement).value).toBe("19:00");
  expect((within(dialog).getByLabelText("Monday range 1 end") as HTMLInputElement).value).toBe("21:00");

  // Remove the only range and save -> clears availability with { windows: [] }
  fireEvent.click(within(dialog).getByRole("button", { name: "Remove Monday range 1" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const put = calls.find((c) => c.method === "PUT" && c.path === "/availability");
  expect(put?.body).toEqual({ windows: [] });
  expect(await screen.findByText("Free time cleared.")).toBeTruthy();

  // Trigger empty proposal -> "Set your free time" copy + button opening FreeTime modal
  fireEvent.click(screen.getByRole("button", { name: "Plan my week" }));
  const alert = await screen.findByRole("alert", { name: "Proposed plan" });
  expect(within(alert).getByText(/Set your free time/)).toBeTruthy();
  expect(within(alert).queryByText(/Settings/i)).toBeNull();
  fireEvent.click(within(alert).getByRole("button", { name: "Set free time" }));
  expect(await screen.findByRole("dialog", { name: "Free time" })).toBeTruthy();
});

it("offers to extend free time that is ending or over, with the same weekly times and keeping sessions", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-21T03:00:00.000Z")); // Monday 10:00+07:00
  const slot = (day: string) => ({ id: day, starts_at: `${day}T12:00:00.000Z`, ends_at: `${day}T14:00:00.000Z` });
  const calls: Call[] = [];
  // Mondays and Wednesdays 19:00-21:00, the last one already past.
  const state = { windows: ["2026-12-07", "2026-12-09", "2026-12-14", "2026-12-16"].map(slot) };
  renderNight(<Schedule />, { route: "schedule", api: makeScheduleApi(calls, state) });
  expect(await screen.findByText(/Your free time has run out/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Extend 8 weeks" }));
  await waitFor(() => expect(screen.queryByText(/Your free time has run out/)).toBeNull());
  const put = calls.find((c) => c.method === "PUT")!.body as { keep_sessions: boolean; windows: { starts_at: string }[] };
  expect(put.keep_sessions).toBe(true);
  expect(put.windows).toHaveLength(16);
  expect(put.windows.slice(0, 2).map((w) => w.starts_at)).toEqual(["2026-12-21T12:00:00.000Z", "2026-12-23T12:00:00.000Z"]);
});

it("warns before the weekly plan would exceed the API window limit", () => {
  const ranges = [1, 3, 5, 7].map((h) => ({ start: `0${h}:00`, end: `0${h + 1}:00` }));
  const windows = expandWeeklyPattern(Array(7).fill(ranges), Date.now(), "UTC", 2)
    .map((w, i) => ({ ...w, id: String(i) }));
  renderNight(<FreeTimeModal windows={windows} tz="UTC" onClose={vi.fn()} onSaved={vi.fn()} />,
    { route: "schedule", api: makeScheduleApi([], { windows }) });
  expect(screen.getByText(/Later weeks may be skipped/)).toBeTruthy();
});

it("says when the chosen hours are above the study limits in Settings (#679)", () => {
  const windows = [{ id: "w", starts_at: "2026-12-21T17:00:00Z", ends_at: "2026-12-21T19:00:00Z" }];
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-21T03:00:00.000Z"));
  const limits = { guide_enabled: true, weekly_reminder: true, weekly_hours: 6, max_daily_minutes: 120 };
  const show = (prefs?: typeof limits) =>
    renderNight(<FreeTimeModal windows={windows} tz="UTC" prefs={prefs} onClose={vi.fn()} onSaved={vi.fn()} />,
      { route: "schedule", api: makeScheduleApi([], { windows }) });
  const view = show(limits);
  const end = () => screen.getByLabelText("Monday range 1 end");
  const save = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
  expect(screen.queryByText(/study limit/)).toBeNull(); // 2 h on Monday fits both

  fireEvent.change(end(), { target: { value: "20:00" } });
  expect(screen.getByText(/study limit/).textContent).toBe("This is more than your study limit in Settings (2 h a day). You can still save it: Pathly plans only up to the limit.");
  expect(save().disabled).toBe(false);

  fireEvent.click(screen.getByRole("button", { name: "Copy to weekdays" }));
  expect(screen.getByText(/study limit/).textContent).toContain("(2 h a day, 6 h a week)");
  view.unmount();

  show();
  fireEvent.change(end(), { target: { value: "23:00" } });
  expect(screen.queryByText(/study limit/)).toBeNull();
});

it("opens the free time form with the learner's limits, in Vietnamese (#679)", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-21T03:00:00.000Z"));
  const state = { windows: [{ id: "w1", starts_at: "2026-12-21T12:00:00.000Z", ends_at: "2026-12-21T15:00:00.000Z" }] };
  const api = makeScheduleApi([], state);
  renderNight(<Schedule arg="free-time" />, {
    route: "schedule",
    api: (method, path, body) => {
      if (path === "/me") return { ...(api(method, path, body) as object), language: "vi" };
      if (path === "/me/learning-preferences") return { guide_enabled: true, weekly_reminder: true, weekly_hours: 2, max_daily_minutes: 90 };
      return api(method, path, body);
    },
  });
  expect(await screen.findByText("Giờ rảnh này nhiều hơn giới hạn học trong Cài đặt (1.5 giờ mỗi ngày, 2 giờ mỗi tuần). Bạn vẫn lưu được: Pathly chỉ xếp lịch trong giới hạn đó.")).toBeTruthy();
});

it("keeps the availability editor open while saving", async () => {
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  const api = makeScheduleApi([], { windows: [] });
  const close = vi.fn();
  const saved = vi.fn();
  renderNight(<FreeTimeModal windows={[]} onClose={close} onSaved={saved} />, {
    route: "schedule",
    api: async (method, path, body) => {
      if (method === "PUT" && path === "/availability") await pending;
      return api(method, path, body);
    },
  });
  const dialog = within(screen.getByRole("dialog", { name: "Free time" }));
  fireEvent.click(dialog.getByRole("button", { name: "Save" }));
  fireEvent.keyDown(document, { key: "Escape" });
  fireEvent.click(dialog.getByRole("button", { name: "Close" }));
  expect(close).not.toHaveBeenCalled();
  finish();
  await waitFor(() => expect(saved).toHaveBeenCalledWith(true));
});
