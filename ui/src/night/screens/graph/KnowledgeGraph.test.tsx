// @vitest-environment jsdom
import { cleanup, fireEvent, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, onTestFinished } from "vitest";
import { useApp } from "../../data/AppData";
import { renderNight } from "../../test/renderNight";
import KnowledgeGraph from "./KnowledgeGraph";
import { buildModel, toneOf } from "./model";
import { useCamera } from "./useCamera";

afterEach(cleanup);

const COURSE = { id: "c1", title: "Data Structures", code: "CS163" };
const node = (id: string, title: string, week: number, status: string, type = "topic") => ({
  id,
  title,
  type,
  week,
  resolved_week: week,
  status,
  source_pages: [3],
  sources_status: "sufficient",
});
const GRAPH = {
  nodes: [
    node("a", "Alpha", 1, "mastered"),
    node("b", "Beta", 2, "in_progress"),
    node("c", "Gamma", 3, "available"),
    node("d", "Delta", 4, "locked"),
    node("m", "Midterm", 4, "not_started", "milestone"),
  ],
  edges: [
    { parent_id: "a", child_id: "b", kind: "strict", origin: "llm", confidence: 1 },
    { parent_id: "b", child_id: "c", kind: "strict", origin: "llm", confidence: 1 },
    { parent_id: "c", child_id: "d", kind: "strict", origin: "llm", confidence: 1 },
    { parent_id: "c", child_id: "m", kind: "covers", origin: "milestone_covers", confidence: 1 },
  ],
};

function setup(arg?: string) {
  const calls: string[] = [];
  const view = renderNight(<KnowledgeGraph arg={arg} />, {
    route: "graph",
    api: (method, path) => {
      calls.push(`${method} ${path}`);
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [COURSE];
      if (path === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "CS163", created_at: "2026-01-01", nodes: [] }];
      if (path === "/roadmaps/r1/graph") return GRAPH;
      if (method === "POST" && path === "/roadmaps/r1/graph/edges") return { parent_id: "x", child_id: "y", kind: "strict" };
      if (path.endsWith("/resources")) return { resources: [] };
      if (path.endsWith("/sources")) return { sources: [] };
      return undefined;
    },
  });
  return { ...view, calls };
}

const nodeEl = (c: HTMLElement, id: string) => c.querySelector<SVGGElement>(`.g-node[data-id="${id}"]`)!;
const panel = (c: HTMLElement) => c.querySelector<HTMLElement>(".kg-panel")!;

it("picks a nearby node on a touch tap without selecting on a pan", async () => {
  const { container } = setup();
  await screen.findByRole("button", { name: /^Alpha,/ });
  const svg = container.querySelector(".kg-svg")!;
  const vp = container.querySelector(".kg-vp")!;
  const halo = nodeEl(container, "a").querySelector(".halo")!;
  const clientX = Number(halo.getAttribute("cx")) + 18;
  const clientY = Number(halo.getAttribute("cy"));
  Object.defineProperty(vp, "getScreenCTM", { value: () => ({ a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 }) });
  const touch = { clientX, clientY, pointerId: 2, isPrimary: true, pointerType: "touch", button: 0 };
  fireEvent.pointerDown(svg, touch);
  fireEvent.pointerMove(svg, { ...touch, clientX: clientX + 30 });
  fireEvent.pointerUp(svg, touch);
  expect(container.querySelector(".kg.has-sel")).toBeNull();
  fireEvent.pointerDown(svg, touch);
  fireEvent.pointerUp(svg, touch);
  await waitFor(() => expect(nodeEl(container, "a").classList.contains("sel")).toBe(true));
});
it("selecting a node opens the panel without remounting the svg", async () => {
  const { container } = setup();
  const alpha = await screen.findByRole("button", { name: /^Alpha,/ });
  const svg = container.querySelector(".kg svg");
  fireEvent.click(alpha);
  await waitFor(() => expect(container.querySelector(".kg.has-sel")).toBeTruthy());
  expect(within(panel(container)).getByRole("heading", { name: "Alpha" })).toBeTruthy();
  expect(container.querySelector(".kg svg")).toBe(svg);
  expect(nodeEl(container, "a").classList.contains("sel")).toBe(true);
  expect(nodeEl(container, "b").classList.contains("nb")).toBe(true);
  expect(nodeEl(container, "d").classList.contains("quiet")).toBe(true);
  // Switching nodes keeps the same svg too.
  fireEvent.click(nodeEl(container, "c"));
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy());
  expect(container.querySelector(".kg svg")).toBe(svg);
  expect(nodeEl(container, "a").classList.contains("sel")).toBe(false);
});

it("Learn first / Learn next move the selection in place, keep focus in the panel, and Esc closes it", async () => {
  const { container } = setup("b");
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Beta" })).toBeTruthy());
  const svg = container.querySelector(".kg svg");
  const p = within(panel(container));
  fireEvent.click(p.getByRole("link", { name: "Gamma" })); // under Learn next
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy());
  expect(nodeEl(container, "c").classList.contains("sel")).toBe(true);
  expect(container.querySelector(".kg svg")).toBe(svg);
  // The clicked link left with Beta's panel: focus stays in the panel, so Esc still reaches it.
  expect(document.activeElement).toBe(panel(container));
  fireEvent.click(within(panel(container)).getByRole("link", { name: "Beta" })); // under Learn first
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Beta" })).toBeTruthy());
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  await waitFor(() => expect(container.querySelector(".kg.has-sel")).toBeNull());
  expect(container.querySelector(".kg svg")).toBe(svg);
});

it("search and the status filter dim what does not match", async () => {
  const { container } = setup();
  await screen.findByRole("button", { name: /^Alpha,/ });
  fireEvent.change(screen.getByRole("searchbox", { name: "Search concepts" }), { target: { value: "gam" } });
  expect(nodeEl(container, "c").classList.contains("dim")).toBe(false);
  expect(nodeEl(container, "a").classList.contains("dim")).toBe(true);
  fireEvent.change(screen.getByRole("searchbox", { name: "Search concepts" }), { target: { value: "" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Filter by status" }), { target: { value: "done" } });
  expect(nodeEl(container, "a").classList.contains("dim")).toBe(false);
  expect(nodeEl(container, "b").classList.contains("dim")).toBe(true);
  expect(container.querySelector('.g-edge[data-e="b>c"]')!.classList.contains("dim")).toBe(true);
});

it("local graph limits the view to the chosen number of steps", async () => {
  const { container } = setup("a");
  await screen.findByRole("button", { name: /^Alpha,/ });
  fireEvent.click(screen.getByRole("radio", { name: "Local graph" }));
  await waitFor(() => expect(nodeEl(container, "c").classList.contains("dim")).toBe(true));
  expect(nodeEl(container, "b").classList.contains("dim")).toBe(false);
  fireEvent.click(screen.getByRole("radio", { name: "2 steps" }));
  expect(nodeEl(container, "c").classList.contains("dim")).toBe(false);
  expect(nodeEl(container, "d").classList.contains("dim")).toBe(true);
});

it("refuses a prerequisite that would create a loop and draws it in red", async () => {
  const { container, calls } = setup("a");
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Alpha" })).toBeTruthy());
  const p = within(panel(container));
  fireEvent.change(p.getByRole("combobox", { name: "Add a prerequisite…" }), { target: { value: "c" } });
  fireEvent.click(p.getByRole("button", { name: "Add" }));
  expect(await p.findByText(/Blocked: that would create a loop/)).toBeTruthy();
  expect(container.querySelectorAll(".g-edge.cycle").length).toBe(3);
  expect(calls.some((c) => c.startsWith("POST"))).toBe(false);
});

it("adds a valid prerequisite through the graph edges endpoint", async () => {
  const { container, calls } = setup("d");
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Delta" })).toBeTruthy());
  const p = within(panel(container));
  fireEvent.change(p.getByRole("combobox", { name: "Add a prerequisite…" }), { target: { value: "a" } });
  fireEvent.click(p.getByRole("button", { name: "Add" }));
  expect(await p.findByText(/Alpha is now a prerequisite/)).toBeTruthy();
  expect(calls).toContain("POST /roadmaps/r1/graph/edges");
});

it("list view opens a node in the panel", async () => {
  const { container } = setup();
  await screen.findByRole("button", { name: /^Alpha,/ });
  fireEvent.click(screen.getByRole("button", { name: "List view" }));
  expect(container.querySelector(".kg svg")).toBeNull();
  fireEvent.click(within(container.querySelector(".kg-list")!).getByRole("button", { name: "Gamma" }));
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy());
  expect(container.querySelector(".kg svg")).toBeTruthy();
  expect(nodeEl(container, "c").classList.contains("sel")).toBe(true);
});

it("never draws the previous course's graph after a course switch, and pans the new svg", async () => {
  const C2 = { id: "c2", title: "Networks", code: "CS200" };
  let releaseR2: () => void = () => {};
  const r2Ready = new Promise<void>((r) => (releaseR2 = r));
  function Switch() {
    const { setCourseId } = useApp();
    return (
      <button type="button" onClick={() => setCourseId("c2")}>
        switch
      </button>
    );
  }
  // Reduced motion: camera moves snap, so a transform change below can only come from the wheel.
  const mm = window.matchMedia;
  window.matchMedia = ((q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  onTestFinished(() => {
    window.matchMedia = mm;
  });
  let r2Asked = 0;
  const { container } = renderNight(
    <>
      <Switch />
      <KnowledgeGraph />
    </>,
    {
      route: "graph",
      api: async (_m, path) => {
        if (path === "/me") return { name: "Minh Anh", account_level: "university" };
        if (path === "/courses") return [COURSE, C2];
        if (path === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "CS163", created_at: "2026-01-01", nodes: [] }];
        if (path === "/courses/c2/roadmaps") return [{ id: "r2", course_id: "c2", title: "CS200", created_at: "2026-01-01", nodes: [] }];
        if (path === "/roadmaps/r1/graph") return GRAPH;
        if (path === "/roadmaps/r2/graph") {
          r2Asked++;
          await r2Ready;
          return { nodes: [node("x", "Routing", 1, "available")], edges: [] };
        }
        return undefined;
      },
    },
  );
  await screen.findByRole("button", { name: /^Alpha,/ });
  fireEvent.click(screen.getByRole("button", { name: "switch" }));
  // While r2's graph loads, course c1's concepts must not be shown under c2.
  // Both the app (background graph) and the screen are waiting for r2's graph now.
  await waitFor(() => expect(r2Asked).toBe(2));
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByRole("button", { name: /^Alpha,/ })).toBeNull();
  expect(container.querySelector(".kg-state[aria-busy]")).toBeTruthy();
  releaseR2();
  await screen.findByRole("button", { name: /^Routing,/ });
  // The svg was replaced: wheel zoom must still reach the camera.
  const vp = container.querySelector(".kg-vp")!;
  await waitFor(() => expect(vp.getAttribute("transform")).toBeTruthy());
  await new Promise((r) => setTimeout(r, 50));
  const before = vp.getAttribute("transform");
  fireEvent.wheel(container.querySelector(".kg svg")!, { deltaY: 400, clientX: 100, clientY: 100 });
  await waitFor(() => expect(vp.getAttribute("transform")).not.toBe(before));
});

it("puts a milestone without a resolved week in an unscheduled column, never week 1", () => {
  const model = buildModel(
    [
      {
        courseId: "c1",
        label: "CS163",
        roadmapId: "r1",
        graph: {
          nodes: [node("a", "Alpha", 1, "available"), node("b", "Beta", 2, "available"), { ...node("f", "Final", 1, "not_started", "milestone"), resolved_week: null }],
          edges: [],
        },
      },
    ] as never,
    "Unscheduled",
  );
  expect(model.byId.get("f")!.week).toBeNull();
  expect(model.pos.f.x).toBeGreaterThan(model.pos.b.x + 100);
  expect(model.weekLabels.map((l) => l.text)).toEqual(["W1", "W2", "Unscheduled"]);
  // An older server without resolved_week: the milestone goes after the last topic week.
  const old = buildModel([
    { courseId: "c1", label: "CS163", roadmapId: "r1", graph: { nodes: [{ id: "a", title: "A", type: "topic", week: 3 }, { id: "m", title: "Final", type: "milestone" }], edges: [] } },
  ] as never);
  expect(old.byId.get("m")!.week).toBe(4);
});

it("returns one stable camera object across renders", () => {
  const refs = { svg: { current: null }, vp: { current: null }, canvas: { current: null } };
  const { result, rerender } = renderHook(() => useCamera({ ...refs, panelWidth: () => 0, reduce: true, ready: false }));
  const first = result.current;
  rerender();
  expect(result.current).toBe(first);
});

it("draws the saved stage status: self-marked shows as known, gate locks win over the Task status", () => {
  // A marked-as-studied stage keeps its Task pending (status not_started) but stage_status self_marked.
  const tone = (extra: Record<string, unknown>) => toneOf({ ...node("x", "X", 1, "not_started"), ...extra } as never);
  expect(tone({ stage_status: "self_marked" })).toBe("known");
  expect(tone({ stage_status: "verified_passed" })).toBe("done");
  expect(tone({ stage_status: "locked", gate_locked: true })).toBe("locked");
  expect(tone({ stage_status: "in_progress", gate_locked: true })).toBe("locked");
  expect(tone({ stage_status: "available", known: { source: "placement" } })).toBe("known");
  // Older servers without stage_status: the Task status is the fallback.
  expect(tone({})).toBe("available");
  expect(toneOf(node("y", "Y", 1, "mastered") as never)).toBe("done");
  expect(toneOf({ ...node("y", "Y", 1, "mastered"), stage_status: "available" } as never)).toBe("done");
});

function twoCourses(extra: (method: string, path: string) => unknown = () => undefined, arg?: string) {
  localStorage.clear(); // an earlier test leaves another course selected
  const C2 = { id: "c2", title: "Networks", code: "CS200" };
  function Probe() {
    return <output data-testid="course">{useApp().course?.id ?? ""}</output>;
  }
  const view = renderNight(
    <>
      <Probe />
      <KnowledgeGraph arg={arg} />
    </>,
    {
      route: "graph",
      api: async (method, path) => {
        const out = await extra(method, path);
        if (out !== undefined) return out;
        if (path === "/me") return { name: "Minh Anh", account_level: "university" };
        if (path === "/courses") return [COURSE, C2];
        if (path === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "CS163", created_at: "2026-01-01", nodes: [] }];
        if (path === "/courses/c2/roadmaps") return [{ id: "r2", course_id: "c2", title: "CS200", created_at: "2026-01-01", nodes: [] }];
        if (path === "/roadmaps/r1/graph") return GRAPH;
        if (path === "/roadmaps/r2/graph")
          return {
            nodes: [node("x", "Routing", 1, "available"), node("y", "Switching", 2, "available"), node("z", "Queues", 3, "available")],
            edges: [
              { parent_id: "x", child_id: "y", kind: "strict", origin: "llm", confidence: 1 },
              { parent_id: "y", child_id: "z", kind: "strict", origin: "llm", confidence: 1 },
            ],
          };
        if (path.endsWith("/resources")) return { resources: [] };
        if (path.endsWith("/sources")) return { sources: [] };
        return undefined;
      },
    },
  );
  return view;
}

it("opens a node of another course named in the address in that course's graph (#681)", async () => {
  const c2 = { id: "r2", course_id: "c2", title: "CS200", created_at: "2026-01-01", nodes: [{ id: "x" }] };
  const { container } = twoCourses((_m, path) => (path === "/courses/c2/roadmaps" ? [c2] : undefined), "x");
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Routing" })).toBeTruthy());
  expect(screen.getByTestId("course").textContent).toBe("c2");
});

it("selects the other course before opening a stage picked in All courses", async () => {
  const { container } = twoCourses();
  await screen.findByRole("button", { name: /^Alpha,/ });
  expect(screen.getByTestId("course").textContent).toBe("c1");
  fireEvent.click(screen.getByRole("radio", { name: "All courses" }));
  fireEvent.click(await screen.findByRole("button", { name: /^Routing,/ }));
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Routing" })).toBeTruthy());
  fireEvent.click(within(panel(container)).getByRole("link", { name: "Open stage" }));
  await waitFor(() => expect(screen.getByTestId("course").textContent).toBe("c2"));
});

it("keeps the current course when opening one of its own stages from All courses", async () => {
  const { container } = twoCourses();
  await screen.findByRole("button", { name: /^Alpha,/ });
  fireEvent.click(screen.getByRole("radio", { name: "All courses" }));
  await screen.findByRole("button", { name: /^Routing,/ });
  fireEvent.click(screen.getByRole("button", { name: /^Gamma,/ }));
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy());
  fireEvent.click(within(panel(container)).getByRole("link", { name: "Open stage" }));
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.getByTestId("course").textContent).toBe("c1");
});

it("Local graph around another course's node keeps that course's graph", async () => {
  const { container } = twoCourses();
  await screen.findByRole("button", { name: /^Alpha,/ });
  fireEvent.click(screen.getByRole("radio", { name: "All courses" }));
  fireEvent.click(await screen.findByRole("button", { name: /^Routing,/ }));
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Routing" })).toBeTruthy());
  fireEvent.click(screen.getByRole("radio", { name: "Local graph" }));
  await new Promise((r) => setTimeout(r, 20));
  // Still Routing's course, neighbourhood-filtered around it; the selected course's graph is not swapped in.
  expect(within(panel(container)).getByRole("heading", { name: "Routing" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /^Alpha,/ })).toBeNull();
  await waitFor(() => expect(nodeEl(container, "x").classList.contains("sel")).toBe(true));
  expect(nodeEl(container, "y").classList.contains("dim")).toBe(false);
  expect(nodeEl(container, "z").classList.contains("dim")).toBe(true);
});

it("drops edit feedback that finishes after another node was opened", async () => {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  let posted = 0;
  const { container } = renderNight(<KnowledgeGraph arg="d" />, {
    route: "graph",
    api: async (method, path) => {
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [COURSE];
      if (path === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "CS163", created_at: "2026-01-01", nodes: [] }];
      if (path === "/roadmaps/r1/graph") return GRAPH;
      if (method === "POST" && path === "/roadmaps/r1/graph/edges") {
        posted++;
        await gate;
        return { parent_id: "a", child_id: "d", kind: "strict" };
      }
      if (path.endsWith("/resources")) return { resources: [] };
      if (path.endsWith("/sources")) return { sources: [] };
      return undefined;
    },
  });
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Delta" })).toBeTruthy());
  const p = within(panel(container));
  fireEvent.change(p.getByRole("combobox", { name: "Add a prerequisite…" }), { target: { value: "a" } });
  fireEvent.click(p.getByRole("button", { name: "Add" }));
  await waitFor(() => expect(posted).toBe(1));
  fireEvent.click(p.getByRole("link", { name: "Gamma" })); // under Learn first
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy());
  release();
  await new Promise((r) => setTimeout(r, 50));
  expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy();
  expect(within(panel(container)).queryByText(/is now a prerequisite/)).toBeNull();
});

it("moves focus into the panel when opened from List view, closes on Escape from anywhere, and returns focus (Bug 12)", async () => {
  const { container } = setup();
  await screen.findByRole("button", { name: /^Alpha,/ });
  fireEvent.click(screen.getByRole("button", { name: "List view" }));
  fireEvent.click(within(container.querySelector(".kg-list")!).getByRole("button", { name: "Gamma" }));
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy());
  expect(document.activeElement).toBe(panel(container));

  // Even if focus moves elsewhere, Escape from anywhere closes the panel and returns focus sensibly.
  (document.activeElement as HTMLElement)?.blur();
  fireEvent.keyDown(document.body, { key: "Escape" });
  await waitFor(() => expect(container.querySelector(".kg.has-sel")).toBeNull());
  expect(document.activeElement).toBe(nodeEl(container, "c"));
});

it("selects the first match when pressing Enter in Search concepts (Bug 12)", async () => {
  const { container } = setup();
  await screen.findByRole("button", { name: /^Alpha,/ });
  const search = screen.getByRole("searchbox", { name: "Search concepts" });
  search.focus();
  fireEvent.change(search, { target: { value: "gam" } });
  fireEvent.keyDown(search, { key: "Enter" });
  await waitFor(() => expect(within(panel(container)).getByRole("heading", { name: "Gamma" })).toBeTruthy());
  expect(nodeEl(container, "c").classList.contains("sel")).toBe(true);
});

it("translates legend, list view and panel texts into Vietnamese (Bug 13)", async () => {
  const { container } = renderNight(<KnowledgeGraph arg="a" />, {
    route: "graph",
    api: (_m, path) => {
      if (path === "/me") return { name: "Lan", account_level: "k12" };
      if (path === "/courses") return [COURSE];
      if (path === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "CS163", created_at: "2026-01-01", nodes: [] }];
      if (path === "/roadmaps/r1/graph")
        return {
          ...GRAPH,
          nodes: GRAPH.nodes.map((n) => (n.id === "a" ? { ...n, sources_status: "insufficient" } : n)),
        };
      if (path.endsWith("/resources")) return { resources: [] };
      if (path.endsWith("/sources")) return { sources: [] };
      return undefined;
    },
  });

  // Panel Vietnamese texts
  await waitFor(() => expect(panel(container)).toBeTruthy());
  const p = within(panel(container));
  expect(await p.findByRole("heading", { name: "Alpha" })).toBeTruthy();
  expect(p.getByText("Đề cương tr.3")).toBeTruthy();
  expect(p.getByText(/Tuần 1 của CS163/)).toBeTruthy();
  // Shown once the stage's sources have loaded.
  expect(await p.findByText("Chưa có nguồn đã kiểm chứng.")).toBeTruthy();
  expect(p.getByText(/Chúng tôi vẫn đang kiểm tra các nguồn/)).toBeTruthy();

  // Legend Vietnamese texts
  const legend = container.querySelector(".kg-legend")!;
  for (const label of ["Đã xong", "Đang học", "Có thể học", "Đang khoá", "Cần ôn lại", "Đã biết"]) {
    expect(within(legend as HTMLElement).getByText(label)).toBeTruthy();
  }

  // List view Vietnamese headers, None, caption, and empty filter state
  fireEvent.click(screen.getByRole("button", { name: "Dạng danh sách" }));
  const listEl = container.querySelector(".kg-list") as HTMLElement;
  expect(within(listEl).getByRole("columnheader", { name: "Khái niệm" })).toBeTruthy();
  expect(within(listEl).getByRole("columnheader", { name: "Tuần" })).toBeTruthy();
  expect(within(listEl).getByRole("columnheader", { name: "Trạng thái" })).toBeTruthy();
  expect(within(listEl).getByRole("columnheader", { name: "Thành thạo" })).toBeTruthy();
  expect(within(listEl).getAllByText("Không có").length).toBeGreaterThan(0);
  expect(listEl.querySelector("caption")?.textContent).toContain("Các khái niệm theo thứ tự tiên quyết");

  fireEvent.change(screen.getByRole("searchbox", { name: "Tìm khái niệm" }), { target: { value: "zzzzz" } });
  expect(within(listEl).getByText("Không có khái niệm nào khớp với bộ lọc hiện tại.")).toBeTruthy();
});

it("uses Vietnamese Retry button in NodePanel when source loading fails (Bug 13)", async () => {
  const { container } = renderNight(<KnowledgeGraph arg="a" />, {
    route: "graph",
    api: (_m, path) => {
      if (path === "/me") return { name: "Lan", account_level: "k12" };
      if (path === "/courses") return [COURSE];
      if (path === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", title: "CS163", created_at: "2026-01-01", nodes: [] }];
      if (path === "/roadmaps/r1/graph") return GRAPH;
      if (path.endsWith("/resources") || path.endsWith("/sources")) return Response.json({ detail: "boom" }, { status: 500 });
      return undefined;
    },
  });
  await waitFor(() => expect(panel(container)).toBeTruthy());
  expect(await within(panel(container)).findByRole("button", { name: "Thử lại" })).toBeTruthy();
});
