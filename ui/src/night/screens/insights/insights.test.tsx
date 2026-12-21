// @vitest-environment jsdom
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { renderNight } from "../../test/renderNight";
import Insights from "./Insights";
import { insightNote } from "./ProgressCards";
import { uiLanguage } from "../../../api";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

const ME = { id: "u1", name: "A", timezone: "UTC", account_level: "university" };
const REPORT = { start_date: "2026-12-07", end_date: "2026-12-13", total_tasks: 2, completed_tasks: 1, planned_minutes: 120, completed_minutes: 60, missed_sessions: 0, completion_percent: 50, review_count: 1, completed_nodes: 1, reminder_enabled: false, review_nodes: [], upcoming_milestones: [] };
const stage = (id: string, title: string, week: number, extra: object = {}) => ({ node_id: id, title, week, resolved_week: week, status: "available", gate_locked: false, origin: "syllabus", ...extra });
const WS = {
  roadmap_id: "r1",
  course_info: { id: "c1", title: "Data Structures", code: "CS163" },
  outcomes: [],
  textbooks: [],
  assessments: [
    { id: "mid", title: "Midterm", resolved_week: 1, weight: 40 },
    { id: "fin", title: "Final", resolved_week: 3, weight: 60 },
  ],
  stages: [
    stage("n1", "Arrays", 1, { best_test_score: 90, status: "verified_passed", mastery: 0.9 }),
    stage("n2", "Hashing", 2, { best_test_score: 50, mastery: 0.5 }),
    stage("n3", "Graphs", 3),
  ],
};

function api(extra: (p: string) => unknown = () => undefined) {
  return (_m: string, p: string) => {
    const o = extra(p);
    if (o !== undefined) return o;
    if (p === "/me") return ME;
    if (p === "/courses") return [{ id: "c1", title: "Data Structures", code: "CS163" }];
    if (p === "/reports/weekly") return REPORT;
    if (p === "/goals") return [];
    if (p === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "Data Structures", created_at: "2026-12-01T00:00:00Z", nodes: [] }];
    if (p === "/roadmaps/r1/graph") return { nodes: [], edges: [] };
    if (p === "/courses/c1/workspace") return WS;
    return undefined;
  };
}

it("labels the celebrate insight tone from the contract", async () => {
  renderNight(<Insights />, {
    route: "insights",
    api: api((p) =>
      p === "/courses/c1/insights"
        ? { course_id: "c1", current_week: 3, total_stages: 4, verified_passed_count: 4, self_marked_count: 0, remaining_to_pass_stage: 0, avg_study_to_test_hours: null, last_test_score_pct: 90, tone: "celebrate", message_vi: "Tuyệt vời!" }
        : undefined,
    ),
  });
  const note = await screen.findByRole("note", { name: "Mina's insight" });
  expect(within(note).getByText("Celebrate").className).toContain("teal");
});

it("writes Mina's note in the language the app is set to", async () => {
  const insight = { course_id: "c1", current_week: 3, total_stages: 4, verified_passed_count: 1, self_marked_count: 0, remaining_to_pass_stage: 3, avg_study_to_test_hours: null, last_test_score_pct: 70, tone: "nudge", message_vi: "Cố lên nhé!", message_en: "Keep going!" };
  renderNight(<Insights />, { route: "insights", api: api((p) => (p === "/courses/c1/insights" ? insight : undefined)) });
  const note = await screen.findByRole("note", { name: "Mina's insight" });
  expect(within(note).getByText("Keep going!")).toBeTruthy();
  expect(within(note).queryByText("Cố lên nhé!")).toBeNull();
  expect(within(note).queryByText(/writes this note in Vietnamese/)).toBeNull();
});

it("falls back to Mina's Vietnamese note when the server sends no English one", () => {
  expect(insightNote({ message_vi: "Tuyệt vời!" }, false)).toEqual({ text: "Tuyệt vời!", lang: "vi" });
  expect(insightNote({ message_vi: "Tuyệt vời!", message_en: "Great!" }, true)).toEqual({ text: "Tuyệt vời!", lang: "vi" });
});

it("follows the chosen language before the account level", () => {
  expect(uiLanguage({ account_level: "k12" })).toBe("vi");
  expect(uiLanguage({ account_level: "university" })).toBe("en");
  expect(uiLanguage({ account_level: "k12", language: "en" })).toBe("en");
  expect(uiLanguage({ account_level: "university", language: "vi" })).toBe("vi");
  expect(uiLanguage(null)).toBe("en");
});

it("shows one course's performance, estimated grade per assessment and what to work on next on its own page", async () => {
  renderNight(<Insights arg="c1" />, { route: "insights", api: api() });
  expect(await screen.findByRole("heading", { name: "CS163 · Data Structures", level: 1 })).toBeTruthy();
  const card = await screen.findByRole("region", { name: "Performance" });
  // Midterm (W1): Arrays 90%. Final (W1–3): Arrays 90% + Hashing 50% → 70%. Grade 0.4·90 + 0.6·70 = 78%.
  expect(await within(card).findByText("7.8/10")).toBeTruthy();
  expect(within(card).getByText(/78% · based on 100% of the grade weight/)).toBeTruthy();
  expect(within(card).getByText("90%", { selector: ".in-row-val" })).toBeTruthy();
  expect(within(card).getByText("70%", { selector: ".in-row-val" })).toBeTruthy();
  expect(within(card).getByText("1/3")).toBeTruthy();
  expect(within(card).getByRole("link", { name: "Hashing · 50%" }).getAttribute("href")).toBe("#stage/n2");
  expect(within(card).getByText(/A guide, not your official grade/)).toBeTruthy();
});

it("says there is nothing to measure for a course without a roadmap", async () => {
  renderNight(<Insights arg="c1" />, { route: "insights", api: api((p) => (p === "/courses/c1/workspace" ? { ...WS, stages: [] } : undefined)) });
  expect(await screen.findByText("No roadmap yet")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Review syllabus" }).getAttribute("href")).toBe("#syllabus/c1");
});

it("reads one /workspace per course and only falls back to roadmaps and graph without it (404)", async () => {
  const seen: string[] = [];
  const { unmount } = renderNight(<Insights />, { route: "insights", api: api((p) => void seen.push(p)) });
  await screen.findByRole("region", { name: "Where each course stands" });
  expect(seen).toContain("/courses/c1/workspace");
  // The app reads the focused course's roadmap and graph once; Insights adds no second read.
  expect(seen.filter((p) => p === "/courses/c1/roadmaps")).toHaveLength(1);
  expect(seen.filter((p) => p === "/roadmaps/r1/graph")).toHaveLength(1);
  unmount();
  renderNight(<Insights arg="c1" />, {
    route: "insights",
    api: api((p) =>
      p === "/courses/c1/workspace" ? new Response(JSON.stringify({ detail: "not_found" }), { status: 404 }) : p === "/courses/c1/roadmaps" ? [] : undefined,
    ),
  });
  expect(await screen.findByText("No roadmap yet")).toBeTruthy();
});

const TWO = [
  { id: "c1", title: "Data Structures", code: "CS163" },
  { id: "c2", title: "Operating Systems", code: "CS202" },
];
const WS2 = { ...WS, roadmap_id: "r2", course_info: { id: "c2", title: "Operating Systems", code: "CS202" }, assessments: [{ id: "f2", title: "Final", resolved_week: null, weight: 100 }], stages: [stage("p1", "Paging", 1, { best_test_score: 60, mastery: 0.6 })] };
const twoApi = () =>
  api((p) =>
    p === "/courses"
      ? TWO
      : p === "/courses/c2/roadmaps"
        ? [{ id: "r2", course_id: "c2", title: "Operating Systems", created_at: "2026-12-01T00:00:00Z", nodes: [] }]
        : p === "/roadmaps/r2/graph"
          ? { nodes: [], edges: [] }
          : p === "/courses/c2/workspace"
            ? WS2
            : undefined,
  );

it("compares courses in charts and offers a course bar instead of per-course analytics", async () => {
  renderNight(<Insights />, { route: "insights", api: twoApi() });
  // Charts compare both courses, each mark with its value for keyboard and screen readers.
  const mix = await screen.findByRole("region", { name: "Where each course stands" });
  expect(within(mix).getByLabelText("CS163 · Done: 1 of 3 stages")).toBeTruthy();
  expect(within(mix).getByLabelText("CS202 · Available: 1 of 1 stages")).toBeTruthy();
  const grades = screen.getByRole("region", { name: "Mastery and estimated grade" });
  expect(within(grades).getByLabelText("CS202 · Estimated grade: 60%")).toBeTruthy();
  // Focus shows the tooltip, value first.
  fireEvent.focus(within(grades).getByLabelText("CS163 · Estimated grade: 78%"));
  expect(grades.querySelector(".in-tip b")?.textContent).toBe("78%");
  // The course bar links each course to its own page; no per-course analytics here.
  const bar = screen.getByRole("navigation", { name: "Choose a course" });
  expect(within(bar).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["#insights/c1", "#insights/c2"]);
  expect(screen.queryByText("By assessment")).toBeNull();
  expect(screen.queryByRole("region", { name: "Mastery by week" })).toBeNull();
});

it("switches course analytics from the course bar on a course page", async () => {
  renderNight(<Insights arg="c2" />, { route: "insights", api: twoApi() });
  const card = await screen.findByRole("region", { name: "Performance" });
  expect(await within(card).findByText("6.0/10")).toBeTruthy();
  expect(screen.getByRole("region", { name: "Mastery by week" })).toBeTruthy();
  const bar = screen.getByRole("navigation", { name: "Choose a course" });
  expect(within(bar).getByRole("link", { name: /CS202/ }).getAttribute("aria-current")).toBe("page");
  expect(within(bar).getByRole("link", { name: /CS163/ }).getAttribute("href")).toBe("#insights/c1");
  expect(document.getElementById("crumb")?.textContent).toMatch(/Insights.*CS202/);
});

it("surfaces per-course fetch errors on Overview and lets Retry recover charts", async () => {
  let failC1 = true;
  renderNight(<Insights />, {
    route: "insights",
    api: api((p) => {
      if (p === "/courses/c1/workspace" && failC1) return new Response(JSON.stringify({ detail: "boom" }), { status: 500 });
      return undefined;
    }),
  });
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("CS163 · Data Structures");
  failC1 = false;
  fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("region", { name: "Where each course stands" })).toBeTruthy();
});

it("shows both healthy charts and a partial-failure alert when one course fails on Overview", async () => {
  renderNight(<Insights />, {
    route: "insights",
    api: api((p) => {
      if (p === "/courses") return TWO;
      if (p === "/courses/c2/workspace") return new Response(JSON.stringify({ detail: "unavailable" }), { status: 503 });
      return undefined;
    }),
  });
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("CS202 · Operating Systems");
  const mix = await screen.findByRole("region", { name: "Where each course stands" });
  expect(within(mix).getByLabelText("CS163 · Done: 1 of 3 stages")).toBeTruthy();
});

it("displays each course's distinct error when multiple courses fail on Overview", async () => {
  renderNight(<Insights />, {
    route: "insights",
    api: api((p) => {
      if (p === "/courses") return TWO;
      if (p === "/courses/c1/workspace") return new Response(JSON.stringify({ detail: "boom" }), { status: 500 });
      if (p === "/courses/c2/workspace") return new Response(JSON.stringify({ detail: "unavailable" }), { status: 503 });
      return undefined;
    }),
  });
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("CS163 · Data Structures (boom)");
  expect(alert.textContent).toContain("CS202 · Operating Systems (unavailable)");
});

it("counts only topic stages (ignoring milestones) in charts and performance totals (Bug 11)", async () => {
  const wsWithMilestones = {
    ...WS,
    stages: [
      ...WS.stages,
      stage("m1", "Midterm exam", 1, { type: "milestone", status: "available" }),
      stage("m2", "Final exam", 3, { type: "milestone", status: "locked" }),
    ],
  };
  renderNight(<Insights />, {
    route: "insights",
    api: api((p) => (p === "/courses/c1/workspace" ? wsWithMilestones : undefined)),
  });
  const mix = await screen.findByRole("region", { name: "Where each course stands" });
  expect(within(mix).getByLabelText("CS163 · Done: 1 of 3 stages")).toBeTruthy();
  expect(within(mix).getByLabelText("CS163 · Available: 2 of 3 stages")).toBeTruthy();
  expect(within(mix).queryByLabelText(/of 5 stages/)).toBeNull();
});
