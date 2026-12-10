// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { renderNight } from "../../test/renderNight";
import KnowledgeGraph from "./KnowledgeGraph";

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
