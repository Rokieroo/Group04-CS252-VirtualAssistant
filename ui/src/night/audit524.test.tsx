// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { installSampleTransport } from "../api/backend";
import { rememberJob } from "../api/courseFiles";
import { VerifiedSourceCard } from "../components/VerifiedSourceCard";
import { AdminExercisePointers } from "../pages/AdminExercisePointers";
import { CatalogHealthPanel } from "../pages/CatalogHealthPanel";
import { ExercisePointers } from "../pages/course-setup/ExercisePointers";
import { renderNight } from "./test/renderNight";
import Catalog from "./screens/account/Catalog";
import Costs, { safeHost, StaffOnly } from "./screens/account/Costs";
import Settings from "./screens/account/Settings";
import Courses from "./screens/entry/Courses";
import SignIn from "./screens/entry/SignIn";
import { NodePanel } from "./screens/graph/NodePanel";
import { copyFor } from "./screens/graph/copy";
import { buildModel } from "./screens/graph/model";
import Insights from "./screens/insights/Insights";
import Library from "./screens/plan/Library";
import { useLabels as useRoadmapLabels } from "./screens/roadmap/labels";
import { buildModel as buildRoadmapModel } from "./screens/roadmap/model";
import { RoadmapViews } from "./screens/roadmap/RoadmapViews";

afterEach(() => {
  vi.useRealTimers();
  cleanup();
});
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

const ADMIN = { id: "a1", name: "Admin", email: "a@example.com", role: "admin", timezone: "UTC", account_level: "university" };
const LEARNER = { id: "u1", name: "Minh", email: "m@example.com", role: "user", timezone: "UTC", account_level: "university" };
const COURSES = [
  { id: "c1", title: "Data Structures", code: "CS163" },
  { id: "c2", title: "Calculus", code: "MATH101" },
];

it("blocks javascript: URLs in safeHost and across Night Catalog, Costs, and NodePanel", async () => {
  expect(safeHost("javascript:alert(1)")).toBe("");
  expect(safeHost("https://www.openstax.org/books/calc")).toBe("openstax.org");

  renderNight(<Catalog />, {
    route: "catalog",
    api: (_m, p) => {
      if (p === "/me") return ADMIN;
      if (p === "/courses") return COURSES;
      if (p === "/admin/catalog/review-queue")
        return {
          resources: [
            {
              id: "r1",
              title: "Bad link",
              url: "javascript:alert(1)",
              provider: "evil",
              license: "",
              status: "pending",
              checks: [],
            },
            {
              id: "r2",
              title: "Good link",
              url: "https://example.edu/notes",
              provider: "mit",
              license: "CC-BY-4.0",
              status: "pending",
              checks: [],
            },
          ],
        };
      if (p === "/admin/catalog/health")
        return { days: 7, resources: {}, insufficient_nodes: 0, dead_links: 0, gaps: [], connectors: [], gap_runs: [], dead: [] };
      if (p === "/admin/catalog/exercise-pointers")
        return [
          {
            id: "ep1",
            provider: "evil",
            title: "Bad pointer",
            url: "javascript:alert(2)",
            section: "ch1",
            exercises: "1-2",
            license: "CC-BY-4.0",
            no_ai_ingest: true,
            subjects: [],
            alive: true,
          },
        ];
      return undefined;
    },
  });
  expect(await screen.findByText("Bad link")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Bad link" })).toBeNull();
  expect(screen.getByRole("link", { name: "Good link" }).getAttribute("href")).toBe("https://example.edu/notes");
  expect(await screen.findByText("Bad pointer")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Bad pointer" })).toBeNull();
  cleanup();

  renderNight(<Costs />, {
    route: "costs",
    api: (_m, p) => {
      if (p === "/me") return ADMIN;
      if (p === "/courses") return COURSES;
      if (p === "/admin/costs")
        return {
          days: 7,
          totals: {
            calls: 0,
            searches: 0,
            cache_hits: 0,
            cost_usd: 0,
            llm_cost_usd: 0,
            search_cost_usd: 0,
            cost_per_search_usd: 0,
            llm_calls_today: 0,
            tokens_in: 0,
            tokens_out: 0,
            errors: 0,
          },
          daily: [],
          nodes: [],
          providers: [],
          alerts: [],
        };
      if (p === "/admin/catalog/health")
        return {
          days: 7,
          resources: {},
          insufficient_nodes: 0,
          dead_links: 1,
          gaps: [],
          connectors: [],
          gap_runs: [],
          dead: [{ id: "d1", title: "Unsafe dead", url: "javascript:alert(3)", http_status: 404, last_checked_at: null }],
        };
      return undefined;
    },
  });
  expect(await screen.findByText("Unsafe dead")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Unsafe dead" })).toBeNull();
  cleanup();

  const model = buildModel(
    [{ courseId: "c1", label: "CS163", roadmapId: "rm1", graph: { nodes: [{ id: "n1", title: "Arrays", type: "topic", week: 1, status: "available" }], edges: [] } }],
    "Unscheduled",
  );
  const node = model.byId.get("n1")!;
  renderNight(
    <NodePanel node={node} model={model} vi={false} t={copyFor(false)} msg={null} busy={false} onOpen={() => {}} onClose={() => {}} onAdd={async () => true} onRemove={() => {}} />,
    {
      route: "graph",
      api: (_m, p) => {
        if (p === "/me") return LEARNER;
        if (p === "/courses") return COURSES;
        if (p === "/roadmap-nodes/n1/resources")
          return {
            status: "ready",
            resources: [{ id: "res1", title: "Evil node src", url: "javascript:alert(4)", domain: "evil.test", format: "article" }],
          };
        if (p === "/roadmap-nodes/n1/sources") return { node_id: "n1", sources: [] };
        return undefined;
      },
    },
  );
  expect(await screen.findByText("Evil node src")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Evil node src" })).toBeNull();
});

it("blocks javascript: URLs in Classic VerifiedSourceCard, AdminExercisePointers, CatalogHealthPanel, and ExercisePointers", async () => {
  render(<VerifiedSourceCard source={{ id: "s1", title: "Bad Card", url: "javascript:alert(1)" }} />);
  expect(screen.getByText("Bad Card")).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Bad Card/ })).toBeNull();
  cleanup();

  installSampleTransport(async (url) => {
    const path = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    if (path === "/admin/catalog/exercise-pointers")
      return Response.json([
        { id: "p1", provider: "evil", title: "EvilPtr", url: "javascript:alert(2)", section: "s1", exercises: "1", license: "CC-BY-4.0", no_ai_ingest: true, subjects: [], alive: true },
      ]);
    if (path === "/roadmap-nodes/n1/exercise-pointers")
      return Response.json({
        pointers: [
          { id: "p2", provider: "OpenStax", title: "Book", url: "javascript:alert(3)", section: "s1", exercises: "1", license_name: "CC", license_url: "javascript:alert(4)", review: null },
        ],
      });
    return Response.json({}, { status: 404 });
  }, true);

  render(<AdminExercisePointers />);
  expect(await screen.findByText(/EvilPtr/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: /EvilPtr/ })).toBeNull();
  cleanup();

  render(<ExercisePointers nodeId="n1" />);
  expect(await screen.findByText("OpenStax")).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Open in OpenStax/ })).toBeNull();
  expect(screen.queryByRole("link", { name: "CC" })).toBeNull();
  cleanup();

  render(
    <CatalogHealthPanel
      load={async () => ({
        days: 7,
        resources: {},
        insufficient_nodes: 0,
        dead_links: 1,
        gaps: [],
        connectors: [],
        gap_runs: [],
        dead: [{ id: "d1", title: "Bad dead link", url: "javascript:alert(5)", http_status: 500, last_checked_at: null }],
      })}
    />,
  );
  expect(await screen.findByText("Bad dead link")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Bad dead link" })).toBeNull();
});

it("shows a retryable alert instead of infinite skeleton when GET /me returns 502", async () => {
  let ok = false;
  renderNight(
    <>
      <StaffOnly>
        <div>SECRET STAFF</div>
      </StaffOnly>
      <Settings />
    </>,
    {
      route: "settings",
      api: (_m, p) => {
        if (p === "/me") return ok ? ADMIN : Response.json({ detail: "bad_gateway" }, { status: 502 });
        if (p === "/courses") return COURSES;
        if (p === "/me/preferences") return { weekly_hours: 6, daily_hours: 2, weekly_reminder: false };
        return undefined;
      },
    },
  );
  expect(await screen.findByText(/Couldn't verify your account/)).toBeTruthy();
  expect(screen.getByText(/Couldn't load your profile/)).toBeTruthy();
  expect(screen.queryByText("SECRET STAFF")).toBeNull();

  ok = true;
  fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]);
  expect(await screen.findByText("SECRET STAFF")).toBeTruthy();
  expect(screen.getByText("a@example.com")).toBeTruthy();
});

it("polls only /jobs/{id} in Library and stops after 40 attempts", async () => {
  vi.useFakeTimers();
  let inventoryCalls = 0;
  let jobCalls = 0;
  rememberJob("/courses/c1", "slides.pdf", "job-1");
  renderNight(<Library />, {
    route: "library",
    api: (_m, p) => {
      if (p === "/me") return LEARNER;
      if (p === "/courses") return [COURSES[0]];
      if (p === "/courses/c1/sources") {
        inventoryCalls += 1;
        return [{ id: "s1", page: 1, file_name: "slides.pdf", kind: "material" }];
      }
      if (p === "/courses/c1/roadmaps") return [{ id: "rm1", course_id: "c1", created_at: "2026-12-01", nodes: [] }];
      if (p === "/jobs/job-1") {
        jobCalls += 1;
        return { id: "job-1", status: "running" };
      }
      if (p === "/me/library") return [];
      return undefined;
    },
  });

  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
  fireEvent.click(screen.getByRole("tab", { name: /My materials/i }));
  await act(async () => {
    for (let i = 0; i < 6; i++) await Promise.resolve();
  });
  const baseInventory = inventoryCalls;
  const baseJobs = jobCalls;

  for (let i = 0; i < 45; i++) {
    await act(async () => {
      vi.advanceTimersByTime(3000);
      await Promise.resolve();
      await Promise.resolve();
    });
  }
  expect(inventoryCalls).toBe(baseInventory);
  expect(jobCalls - baseJobs).toBe(40);
  expect(screen.getByText(/Stopped auto-checking/)).toBeTruthy();
});

it("reads /workspace first in Insights without duplicating /roadmaps or /graph", async () => {
  const seen: string[] = [];
  renderNight(<Insights arg="c1" />, {
    route: "insights",
    api: (_m, p) => {
      seen.push(p);
      if (p === "/me") return LEARNER;
      if (p === "/courses") return [COURSES[0]];
      if (p === "/courses/c1/workspace")
        return {
          roadmap_id: "r1",
          course_info: { id: "c1", title: "Data Structures", code: "CS163" },
          outcomes: [],
          textbooks: [],
          assessments: [],
          stages: [{ node_id: "n1", title: "Arrays", week: 1, resolved_week: 1, status: "verified_passed", gate_locked: false, origin: "syllabus", best_test_score: 90, mastery: 0.9 }],
        };
      return undefined;
    },
  });
  expect(await screen.findByRole("region", { name: "Performance" })).toBeTruthy();
  expect(seen).toContain("/courses/c1/workspace");
  expect(seen.filter((p) => p === "/courses/c1/roadmaps")).toHaveLength(1); // AppData only, not Insights!
  expect(seen.some((p) => /\/graph$/.test(p))).toBe(false);
});

it("shares roadmaps between TodayCard and CourseCard on #courses", async () => {
  const counts: Record<string, number> = {};
  renderNight(<Courses />, {
    route: "courses",
    api: (_m, p) => {
      counts[p] = (counts[p] ?? 0) + 1;
      if (p === "/me") return LEARNER;
      if (p === "/courses") return COURSES;
      if (p === "/today")
        return { day: "2026-12-18", total_minutes: 30, free_minutes: 60, items: [{ title: "Limits", minutes: 30, reason: "due", kind: "study", node_id: "n-calc" }], deferred: [] };
      if (p === "/reviews/due") return [];
      if (p === "/availability") return [];
      if (p === "/program-map") return { courses: [] };
      if (p === "/courses/c1/roadmaps") return [{ id: "rm1", course_id: "c1", created_at: "2026-12-01", nodes: [{ id: "n1", title: "Arrays", type: "topic", status: "available" }] }];
      if (p === "/courses/c2/roadmaps") return [{ id: "rm2", course_id: "c2", created_at: "2026-12-01", nodes: [{ id: "n-calc", title: "Limits", type: "topic", status: "available" }] }];
      return undefined;
    },
  });
  expect(await screen.findByRole("heading", { name: "Calculus" })).toBeTruthy();
  expect(await screen.findByRole("link", { name: /Limits/ })).toBeTruthy();
  expect(counts["/courses/c2/roadmaps"]).toBe(1);
});

it("keeps Pathly branding inside auth-card for narrow #signin screens and zooms RoadmapViews", async () => {
  renderNight(<SignIn />, { route: "signin", api: (_m, p) => (p === "/me" ? LEARNER : undefined) });
  const card = document.querySelector(".auth-card")!;
  expect(within(card as HTMLElement).getByText("Pathly")).toBeTruthy();
  expect(card.querySelector(".auth-brand-compact")).toBeTruthy();
  cleanup();

  function Harness() {
    const L = useRoadmapLabels();
    const model = buildRoadmapModel({
      roadmap_id: "r1",
      course_info: { id: "c1", title: "CS", code: "CS163" },
      outcomes: [],
      textbooks: [],
      assessments: [],
      stages: [{ node_id: "n1", title: "Intro", week: 1, resolved_week: 1, status: "available", gate_locked: false, origin: "syllabus" }],
      edges: [],
    });
    return <RoadmapViews model={model} L={L} />;
  }
  renderNight(<Harness />, { route: "roadmap", api: (_m, p) => (p === "/me" ? LEARNER : p === "/courses" ? [COURSES[0]] : undefined) });
  const svg = await screen.findByRole("group", { name: /roadmap/i });
  const initialVb = svg.getAttribute("viewBox");
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  expect(svg.getAttribute("viewBox")).not.toBe(initialVb);
  expect(screen.getByRole("button", { name: "Reset view" }).textContent).toBe("125%");
  fireEvent.click(screen.getByRole("button", { name: "Reset view" }));
  expect(svg.getAttribute("viewBox")).toBe(initialVb);
});
