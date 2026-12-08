// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { authenticate } from "../api/account";
import { session } from "../api/backend";
import { json, stubFetch } from "../test/fetchStub";
import { CourseProgress } from "./CourseProgress";
import { DailyPlan, openScheduledStage } from "./DailyPlan";
import { ResourceLibrary } from "./ResourceLibrary";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const courses = [
  { id: "a", title: "Algorithms" },
  { id: "b", title: "Networks" },
];
const library = {
  go: vi.fn(),
  showUpload: vi.fn(),
  preview: false,
  sample: false,
  revision: 0,
};

it("shows a partial outage without reporting incomplete overall progress", async () => {
  let down = true;
  stubFetch((path) => {
    if (path === "/api/v1/courses") return json(courses);
    if (path.includes("/b/") && down) return json({}, 503);
    const first = path.includes("/a/");
    return json({
      course_id: first ? "a" : "b",
      total_stages: first ? 12 : 4,
      verified_passed_count: first ? 3 : 3,
      self_marked_count: 2,
      last_test_score_pct: 0,
      message_vi: "Ôn bài",
      tone: "nudge",
    });
  });
  render(<CourseProgress />);
  expect(await screen.findByText("25% verified · 3/12 stages")).toBeTruthy();
  expect(screen.queryByLabelText("Overall progress")).toBeNull();
  down = false;
  fireEvent.click(screen.getByText("Retry progress"));
  expect(await screen.findByText("38% verified · 6/16 stages")).toBeTruthy();
});

it("keeps the daily plan failure distinct from an empty day", async () => {
  let down = true;
  stubFetch(() =>
    down
      ? json({ detail: "Plan failed" }, 503)
      : json({
          day: "2026-12-06",
          items: [],
          deferred: [],
          free_minutes: 0,
          total_minutes: 0,
        }),
  );
  render(<DailyPlan revision={0} />);
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.queryByText("No sessions planned for today.")).toBeNull();
  down = false;
  fireEvent.click(screen.getByText("Retry daily plan"));
  expect(
    await screen.findByText("No sessions planned for today."),
  ).toBeTruthy();
});

it("reads course files and syllabus on older servers, preserving each uploaded file only once", async () => {
  stubFetch((path) => {
    if (path === "/api/v1/courses") return json(courses);
    if (path === "/api/v1/me/library") return json([]);
    if (path.endsWith("/a/sources"))
      return json(
        [1, 2].map((id) => ({ id, file_name: "slides.pdf", kind: "material" })),
      );
    if (path.endsWith("/a/syllabus"))
      return json({
        id: "s",
        course_id: "a",
        learning_outcomes: [],
        assessments: [],
        raw_text: JSON.stringify({ textbooks: [{ title: "A Book" }] }),
      });
  });
  render(<ResourceLibrary {...library} initialCourse="a" />);
  expect(await screen.findByText("A Book")).toBeTruthy();
  expect(screen.getAllByText("slides.pdf")).toHaveLength(1);
  expect(screen.getByText(/2 pages/)).toBeTruthy();
});

it("does not use fallback records on access denial", async () => {
  const requests = stubFetch((path) => {
    if (path === "/api/v1/courses") return json(courses);
    if (path === "/api/v1/me/library") return json([]);
    return json({ detail: "Access denied" }, 403);
  });
  render(<ResourceLibrary {...library} initialCourse="a" />);
  expect(await screen.findByText(/Access denied/)).toBeTruthy();
  expect(requests.mock.calls.some(([url]) => url.includes("/a/sources"))).toBe(
    false,
  );
});

it("shows K-12 Vietnamese labels in ResourceLibrary and CourseProgress and clamps progress", async () => {
  stubFetch((path) => {
    if (path === "/api/v1/me/library") return json([]);
    if (path === "/api/v1/courses")
      return json([
        { id: "k1", title: "Toán 11" },
        { id: "k2", title: "Tin học" },
      ]);
    if (path.startsWith("/api/v1/library"))
      return json({
        items: [
          {
            id: "sgk1",
            title: "Toán 11 Tập 1",
            course_id: "k1",
            kind: "textbook",
            proficiency_level: "basic",
          },
        ],
      });
    if (path.includes("/k1/"))
      return json({
        course_id: "k1",
        total_stages: 4,
        verified_passed_count: 6,
        self_marked_count: 1,
        last_test_score_pct: 90,
        message_vi: "Tiến độ rất tốt!",
        tone: "celebrate",
      });
    return json({
      course_id: "k2",
      total_stages: 0,
      verified_passed_count: 0,
      self_marked_count: 0,
      last_test_score_pct: null,
      message_vi: "",
      tone: "encourage",
    });
  });

  render(
    <>
      <ResourceLibrary {...library} k12 />
      <CourseProgress k12 />
    </>,
  );

  expect(await screen.findByText("Toán 11 Tập 1")).toBeTruthy();
  expect(screen.getByLabelText("Môn học")).toBeTruthy();
  expect(screen.getByRole("option", { name: "Tất cả môn học" })).toBeTruthy();
  expect(screen.getByRole("option", { name: "Cơ bản" })).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Sách giáo khoa" })).toBeTruthy();

  expect(
    await screen.findByRole("heading", { name: "Tiến độ học tập" }),
  ).toBeTruthy();
  expect(screen.getAllByText("100% đã xác thực · 4/4 bước học")).toHaveLength(
    2,
  );
  expect(screen.getByText(/1 tự đánh dấu · Bài kiểm tra gần nhất 90%/)).toBeTruthy();
  expect(screen.getByText("Chưa có bước học nào.")).toBeTruthy();
});

it("drops stale ResourceLibrary responses when switching courses quickly", async () => {
  let resolveSlow!: (value: Response) => void;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const u = new URL(url, "http://localhost");
      if (u.pathname === "/api/v1/me/library") return json([]);
      if (u.pathname === "/api/v1/courses") return json(courses);
      if (u.pathname === "/api/v1/library") {
        const cid = u.searchParams.get("course_id");
        if (cid === "a") {
          return new Promise<Response>((resolve) => {
            resolveSlow = resolve;
          });
        }
        if (cid === "b") {
          return json({
            items: [
              {
                id: "net1",
                title: "Fresh Networks Resource",
                course_id: "b",
                kind: "external",
                proficiency_level: "basic",
              },
            ],
          });
        }
        return json({ items: [] });
      }
      return json({ detail: "Not found" }, 404);
    }),
  );

  render(<ResourceLibrary {...library} />);
  await screen.findByRole("option", { name: "Algorithms" });
  const select = screen.getByRole("combobox", { name: "Course" });
  fireEvent.change(select, { target: { value: "a" } });
  expect(resolveSlow).toBeTypeOf("function");
  fireEvent.change(select, { target: { value: "b" } });
  expect(await screen.findByText("Fresh Networks Resource")).toBeTruthy();

  await act(async () => {
    resolveSlow(
      json({
        items: [
          {
            id: "alg1",
            title: "Stale Algorithms Resource",
            course_id: "a",
            kind: "external",
            proficiency_level: "basic",
          },
        ],
      }),
    );
    await new Promise((settle) => setTimeout(settle, 0));
  });
  expect(screen.queryByText("Stale Algorithms Resource")).toBeNull();
  expect(screen.getByText("Fresh Networks Resource")).toBeTruthy();
});

it("toggles uploader visibility and shows empty legacy notice when a course has no materials", async () => {
  const showUpload = vi.fn();
  stubFetch((path) => {
    if (path === "/api/v1/courses") return json(courses);
    if (path.endsWith("/a/sources")) return json([]);
    if (path.endsWith("/a/syllabus")) return json({ detail: "Not found" }, 404);
    if (path.startsWith("/api/v1/library")) return json({ detail: "Not found" }, 404);
    if (path === "/api/v1/me/library") return json([]);
    return json([]);
  });

  render(
    <ResourceLibrary
      {...library}
      initialCourse="a"
      uploadOpen
      showUpload={showUpload}
    />,
  );
  expect(
    await screen.findByText(
      "No uploaded files or textbooks found for this course yet.",
    ),
  ).toBeTruthy();
  const hideBtn = screen.getByRole("button", { name: "Hide uploader" });
  fireEvent.click(hideBtn);
  expect(showUpload).toHaveBeenCalledWith(null);
});

it("clamps each course passes before summing overall progress", async () => {
  stubFetch((path) => {
    if (path === "/api/v1/courses") return json(courses);
    if (path.includes("/a/"))
      return json({
        course_id: "a",
        total_stages: 4,
        verified_passed_count: 6,
        self_marked_count: 0,
        last_test_score_pct: 100,
        message_vi: "",
        tone: "celebrate",
      });
    return json({
      course_id: "b",
      total_stages: 4,
      verified_passed_count: 0,
      self_marked_count: 0,
      last_test_score_pct: null,
      message_vi: "",
      tone: "encourage",
    });
  });

  render(<CourseProgress />);
  expect(await screen.findByText("50% verified · 4/8 stages")).toBeTruthy();
  expect(screen.getByText("100% verified · 4/4 stages")).toBeTruthy();
  expect(screen.getByText("0% verified · 0/4 stages")).toBeTruthy();
});

it("keeps an in-memory session when sessionStorage throws and sends timezone on registration", async () => {
  vi.stubGlobal("sessionStorage", {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
    removeItem: () => {
      throw new Error("blocked");
    },
  });
  session.set("mem-tok");
  expect(session.get()).toBe("mem-tok");
  session.clear();
  expect(session.get()).toBe("");

  const fetchMock = stubFetch(() => json({ access_token: "reg-tok" }));
  await authenticate(
    {
      email: "learner@example.com",
      password: "Password1",
      birthYear: "2004",
      level: "university",
      parentalConsent: false,
    },
    "register",
  );
  const body = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
  expect(typeof body.timezone).toBe("string");
  expect(body.timezone.length).toBeGreaterThan(0);
  expect(session.get()).toBe("reg-tok");
  session.clear();
});

function mapStorage(failWrites: boolean) {
  const items = new Map<string, string>([["pathly.session", "old-tok"]]);
  vi.stubGlobal("sessionStorage", {
    getItem: (k: string) => items.get(k) ?? null,
    setItem: (k: string, v: string) => {
      if (failWrites) throw new Error("quota");
      items.set(k, v);
    },
    removeItem: (k: string) => { items.delete(k); },
  });
}

it("prefers the token just set when the storage write fails but reads still work", () => {
  mapStorage(true);
  session.set("new-tok");
  expect(session.get()).toBe("new-tok");
  session.clear(); // the removal succeeds, so storage is the source again
  expect(session.get()).toBe("");
});

it("registers on the server default zone when the browser's zone is unknown to the server", async () => {
  mapStorage(false);
  const fetchMock = stubFetch((_path, init) => {
    const body = JSON.parse(String(init.body));
    return "timezone" in body
      ? json({ detail: [{ msg: "Value error, Use an IANA timezone, e.g. Asia/Ho_Chi_Minh" }] }, 422)
      : json({ access_token: "reg-tok" });
  });
  await authenticate(
    { email: "learner@example.com", password: "Password1", birthYear: "2004", level: "university", parentalConsent: false },
    "register",
  );
  expect(fetchMock).toHaveBeenCalledTimes(2);
  expect(session.get()).toBe("reg-tok");
  session.clear();
});

it("ends only the session whose token was rejected", async () => {
  const { call, SESSION_ENDED } = await import("../api/backend");
  mapStorage(false);
  const ended = vi.fn();
  window.addEventListener(SESSION_ENDED, ended);
  let reply401: () => void = () => {};
  stubFetch(() => new Promise<Response>((resolve) => { reply401 = () => resolve(json({ detail: "expired" }, 401)); }));
  session.set("first-tok");
  const stale = call("/today").catch(() => undefined);
  session.set("second-tok"); // signed in again before the old request answered
  await Promise.resolve();
  reply401();
  await stale;
  expect(session.get()).toBe("second-tok");
  expect(ended).not.toHaveBeenCalled();

  stubFetch(() => json({ detail: "expired" }, 401));
  await call("/today").catch(() => undefined);
  expect(session.get()).toBe("");
  expect(ended).toHaveBeenCalledTimes(1);
  window.removeEventListener(SESSION_ENDED, ended);
});


it("drops a stage lookup that answers after the learner signed out", async () => {
  mapStorage(false);
  let answer: () => void = () => {};
  stubFetch((path) => path === "/api/v1/courses"
    ? new Promise<Response>((resolve) => { answer = () => resolve(json([])); })
    : undefined);
  session.set("learner-tok");
  const found = openScheduledStage("node-1");
  await Promise.resolve();
  answer();
  await expect(found).rejects.toThrow("Could not locate"); // still signed in: the miss is reported

  const late = openScheduledStage("node-1");
  await Promise.resolve();
  session.clear();
  answer();
  await expect(late).resolves.toBeUndefined();
});

it("tracks real Library link opens only and tolerates a missing tracking endpoint", async () => {
  const opens: string[] = [];
  stubFetch((path, init) => {
    if (path === "/api/v1/courses") return json(courses);
    if (path === "/api/v1/me/library") return json([]);
    if (path === "/api/v1/library") return json({ items: [
      { id: "book 1", course_id: "a", title: "Graphs", kind: "textbook", url: "https://example.org/book" },
      { id: "bad", course_id: "b", title: "Unsafe", kind: "external", url: "javascript:void(0)" },
    ] });
    if (init.method === "POST") opens.push(path);
    return json({}, 404);
  });
  render(<ResourceLibrary {...library} />);
  const link = await screen.findByRole("link", { name: "Graphs" });
  expect(screen.queryByRole("link", { name: "Unsafe" })).toBeNull();
  expect(opens).toEqual([]);
  fireEvent.click(link);
  expect(opens).toEqual(["/api/v1/library/book%201:open"]);
  expect(link.getAttribute("href")).toBe("https://example.org/book");
});
