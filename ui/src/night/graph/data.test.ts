// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { programGraph } from "../screens/program/useProgramGraph";
import type { ProgramMap } from "../screens/program/programApi";
import { buildSteps, courseGraph, courseHubId, genesisOrder, weekNodeId } from "./data";
import { GraphEngine } from "./engine";

const COURSE = { id: "c1", title: "CS163 · Data Structures", code: "CS163" };
const topic = (id: string, week: number, status = "not_started", extra: Record<string, unknown> = {}) => ({
  id,
  title: `Topic ${id}`,
  type: "topic",
  week,
  resolved_week: week,
  status,
  ...extra,
});

describe("course graph → living graph", () => {
  it("draws the hub, every concept with its status colour and the prerequisites", () => {
    const { nodes, links } = courseGraph(
      COURSE,
      [topic("a", 1, "mastered"), topic("b", 2, "in_progress"), topic("c", 3, "locked"), { ...topic("m", 3), type: "milestone" }],
      [
        { parent_id: "a", child_id: "b", kind: "strict" },
        { parent_id: "b", child_id: "c", kind: "soft" },
        { parent_id: "c", child_id: "m", kind: "covers" },
      ],
    );
    expect(nodes.map((n) => [n.id, n.kind ?? "concept", n.status])).toEqual([
      ["hub:c1", "hub", undefined],
      ["a", "concept", "done"],
      ["b", "concept", "progress"],
      ["c", "concept", "locked"],
    ]);
    expect(nodes[0]).toMatchObject({ label: "CS163", sub: "Data Structures" });
    // Only the root hangs off the hub; covers edges and milestones stay out of the background.
    expect(links).toEqual([
      { source: "hub:c1", target: "a", cls: "spoke" },
      { source: "a", target: "b" },
      { source: "b", target: "c" },
    ]);
  });

  it("marks an already-known concept as known and a fresh build as new", () => {
    const known = courseGraph(COURSE, [topic("a", 1, "available", { known: { source: "placement" } })], []);
    expect(known.nodes[1].status).toBe("known");
    const fresh = courseGraph(COURSE, [topic("a", 1, "mastered")], [], { fresh: true });
    expect(fresh.nodes[1].status).toBe("new");
  });

  it("groups a week with several concepts under a week node (hub → week → concept)", () => {
    const { nodes, links } = courseGraph(COURSE, [topic("a", 1), topic("b", 2), topic("c", 2), topic("d", 3)], [{ parent_id: "a", child_id: "c" }], {
      vi: true,
    });
    const w2 = weekNodeId("c1", 2);
    expect(nodes.map((n) => n.id)).toEqual(["hub:c1", "a", w2, "b", "c", "d"]);
    expect(nodes.find((n) => n.id === w2)).toMatchObject({ kind: "week", label: "Tuần 2" });
    expect(links).toEqual([
      { source: "hub:c1", target: "a", cls: "spoke" },
      { source: "hub:c1", target: w2, cls: "spoke" },
      { source: w2, target: "b", cls: "week" },
      { source: "a", target: "c" },
      { source: w2, target: "c", cls: "week" },
      { source: "hub:c1", target: "d", cls: "spoke" },
    ]);
  });

  it("orders concepts by week, prerequisites first, and survives a loop", () => {
    const list = [{ id: "w1" }, { id: "w2" }, { id: "w3" }, { id: "w4" }];
    expect(genesisOrder(list, [{ parent_id: "w4", child_id: "w2" }]).order.map((t) => t.id)).toEqual(["w1", "w3", "w4", "w2"]);
    expect(genesisOrder(list.slice(0, 2), [{ parent_id: "w1", child_id: "w2" }, { parent_id: "w2", child_id: "w1" }]).order).toHaveLength(2);
  });

  it("genesis steps build exactly the graph the background syncs afterwards", () => {
    const g = courseGraph(COURSE, [topic("a", 1), topic("b", 2), topic("c", 2), topic("d", 3)], [
      { parent_id: "a", child_id: "b" },
      { parent_id: "b", child_id: "d" },
    ]);
    const built = new GraphEngine();
    built.node(g.nodes[0]);
    buildSteps(built, g.nodes.slice(1), g.links).forEach((step) => step());
    const synced = new GraphEngine();
    synced.sync(g.nodes, g.links, "subject");
    const shape = (e: GraphEngine) => ({
      nodes: e.nodes.map((n) => n.id).sort(),
      links: (e as unknown as { links: { a: { id: string }; b: { id: string } }[] }).links.map((l) => `${l.a.id}>${l.b.id}`).sort(),
    });
    // The engine itself must render the expected edges (endpoints and classes), not just the
    // same ones on both paths: week 2 has two concepts, so it gets a week node.
    const w2 = weekNodeId("c1", 2);
    const edges = (e: GraphEngine) =>
      (e as unknown as { links: { a: { id: string }; b: { id: string }; el: SVGElement }[] }).links
        .map((l) => [l.a.id, l.b.id, l.el.getAttribute("class")?.trim()])
        .sort((x, y) => `${x[0]}>${x[1]}`.localeCompare(`${y[0]}>${y[1]}`));
    expect(edges(synced)).toEqual(
      [
        ["a", "b", "gl"],
        ["b", "d", "gl"],
        ["hub:c1", "a", "gl spoke"],
        ["hub:c1", w2, "gl spoke"],
        [w2, "b", "gl week"],
        [w2, "c", "gl week"],
      ].sort((x, y) => `${x[0]}>${x[1]}`.localeCompare(`${y[0]}>${y[1]}`)),
    );
    expect(shape(built)).toEqual(shape(synced));
    expect(built.get("b")).toBeTruthy();
    expect(built.has(courseHubId("c1"))).toBe(true);
  });
});

describe("programme map → living graph", () => {
  const map = {
    courses: [
      { id: "p1", code: "CS101", title: "Intro", roadmap_id: "r1" },
      { id: "p2", code: "CS202", title: "Algorithms", roadmap_id: null },
    ],
    edges: [
      { parent_course_id: "p1", child_course_id: "p2" },
      { parent_course_id: "p1", child_course_id: "gone" },
    ],
  } as unknown as ProgramMap;

  it("draws the programme hub, one node per course and the course prerequisites", () => {
    const { nodes, links } = programGraph(map, { p1: "built", p2: "needs" }, {}, "Your programme");
    expect(nodes.map((n) => [n.id, n.kind, n.status])).toEqual([
      ["prog", "hub", undefined],
      ["c:p1", "course", "built"],
      ["c:p2", "course", "needs"],
    ]);
    expect(links).toEqual([
      { source: "prog", target: "c:p1", cls: "spoke" },
      { source: "prog", target: "c:p2", cls: "spoke" },
      { source: "c:p1", target: "c:p2", cls: "pre" },
    ]);
  });

  it("sprouts the topics of mapped courses only", () => {
    const sprout = { topics: [{ id: "t1", title: "Loops" }, { id: "t2", title: "Recursion" }], links: [{ parent: "t1", child: "t2" }] };
    const { nodes, links } = programGraph(map, { p1: "built", p2: "needs" }, { p1: sprout, p2: sprout }, "P");
    expect(nodes.filter((n) => n.id.startsWith("t:")).map((n) => n.id)).toEqual(["t:p1:t1", "t:p1:t2"]);
    expect(links).toContainEqual({ source: "c:p1", target: "t:p1:t1" });
    expect(links).toContainEqual({ source: "t:p1:t1", target: "t:p1:t2" });
  });

  it("fits the SVG viewBox to dense 35-week graphs in explore mode without clipping nodes (#441)", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const engine = new GraphEngine();
    engine.mount(host);
    const svg = host.querySelector("svg")!;
    svg.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1440, height: 900, right: 1440, bottom: 900, x: 0, y: 0, toJSON() {} });
    const topics = Array.from({ length: 70 }, (_, i) => topic(`t${i + 1}`, Math.floor(i / 2) + 1));
    const { nodes, links } = courseGraph({ id: "math11", title: "Toán 11", code: "TOAN11" }, topics, [], { vi: true });
    engine.sync(nodes, links, "subject");
    engine.setFit(true);
    engine.settle(400);
    const [vx, vy, vw, vh] = (svg.getAttribute("viewBox") ?? "0 0 0 0").split(" ").map(Number);
    expect(vw).toBeGreaterThan(1440);
    expect(vh).toBeGreaterThan(900);
    for (const n of engine.nodes) {
      expect(n.x).toBeGreaterThan(vx);
      expect(n.x).toBeLessThan(vx + vw);
      expect(n.y).toBeGreaterThan(vy);
      expect(n.y).toBeLessThan(vy + vh);
      const client = engine.toClient(n);
      expect(client.x).toBeGreaterThan(20);
      expect(client.x).toBeLessThan(1420);
      expect(client.y).toBeGreaterThan(20);
      expect(client.y).toBeLessThan(880);
    }
    engine.unmount();
    host.remove();
  });

  it("writes initial SVG coordinates on node() and link() immediately and invalidates focus", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const engine = new GraphEngine();
    engine.mount(host);
    engine.focusId = "hub";
    const hub = engine.node({ id: "hub", kind: "hub", label: "CS163", r: 7 });
    expect(hub.g.getAttribute("transform")).toBe(`translate(${hub.x.toFixed(1)} ${hub.y.toFixed(1)})`);
    const child = engine.node({ id: "t1", label: "Arrays" }, "hub");
    expect(child.g.getAttribute("transform")).toBe(`translate(${child.x.toFixed(1)} ${child.y.toFixed(1)})`);
    expect(Math.hypot(child.x - hub.x, child.y - hub.y)).toBeGreaterThan(50);
    engine.link("hub", "t1", "spoke");
    const line = host.querySelector("#gLinks line")!;
    expect(line.getAttribute("x1")).toBe(hub.x.toFixed(1));
    expect(line.getAttribute("y1")).toBe(hub.y.toFixed(1));
    expect(line.getAttribute("x2")).toBe(child.x.toFixed(1));
    expect(line.getAttribute("y2")).toBe(child.y.toFixed(1));
    // Focus invalidation ensures newly sprouted nodes highlight on the next rendered frame.
    expect((engine as unknown as { hover: unknown }).hover).toBeUndefined();
    engine.unmount();
    host.remove();
  });
});
