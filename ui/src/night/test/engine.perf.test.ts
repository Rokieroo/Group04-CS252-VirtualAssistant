// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GraphEngine } from "../graph/engine";

/** Deterministic frames: rAF callbacks queue up and run when `frame()` is called. */
let queue: Map<number, FrameRequestCallback>;
let nextId = 1;
let clock = 0;
let hidden = false;
let reduced = false;

function frame(n = 1) {
  for (let i = 0; i < n; i++) {
    clock += 16;
    const run = [...queue.values()];
    queue.clear();
    run.forEach((cb) => cb(clock));
  }
}

function setup(nodes = 12) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const engine = new GraphEngine();
  engine.mount(host);
  const svg = host.querySelector("svg")!;
  svg.getBoundingClientRect = vi.fn(() => ({ left: 0, top: 0, width: 1440, height: 900, right: 1440, bottom: 900, x: 0, y: 0, toJSON() {} }));
  const list = Array.from({ length: nodes }, (_, i) => ({ id: "n" + i, label: "Node " + i }));
  engine.sync(
    [{ id: "hub", kind: "hub" as const, label: "Hub" }, ...list],
    list.map((n) => ({ source: "hub", target: n.id, cls: "spoke" })),
    "subject",
  );
  return { engine, svg, host };
}

beforeEach(() => {
  queue = new Map();
  clock = 0;
  hidden = false;
  reduced = false;
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
    const id = nextId++;
    queue.set(id, cb);
    return id;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => queue.delete(id));
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  window.matchMedia = ((q: string) => ({ matches: reduced, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
  document.body.className = "";
});

it("drops to a reduced frame rate once the simulation has settled", () => {
  const { engine } = setup();
  frame(600); // well past the ~400 frames alpha needs to cool down
  const before = engine.frames;
  frame(40);
  const settled = engine.frames - before;
  expect(settled).toBeGreaterThan(5);
  expect(settled).toBeLessThanOrEqual(11); // ~1 in 4 frames instead of 40
  // Heating it again (new data, a drag…) brings back every frame.
  engine.heat(0.6);
  const hot = engine.frames;
  frame(20);
  expect(engine.frames - hot).toBe(20);
});

it("stops completely after a while without input and resumes on pointer movement", () => {
  const { engine } = setup();
  frame(600);
  clock += 16000;
  frame(2);
  expect(engine.running).toBe(false);
  window.dispatchEvent(new MouseEvent("pointermove", { clientX: 10, clientY: 10 }));
  expect(engine.running).toBe(true);
});

it("stops while the tab is hidden and restarts when it is shown again", () => {
  const { engine } = setup();
  frame(5);
  expect(engine.running).toBe(true);
  hidden = true;
  document.dispatchEvent(new Event("visibilitychange"));
  expect(engine.running).toBe(false);
  hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  expect(engine.running).toBe(true);
});

it("runs no continuous loop with prefers-reduced-motion, but still renders a change", () => {
  reduced = true;
  const { engine } = setup();
  frame(3);
  expect(engine.running).toBe(false);
  const n = engine.frames;
  engine.heat(0.3);
  frame(3);
  expect(engine.frames - n).toBe(1);
  expect(engine.running).toBe(false);
});

it("measures the SVG once, not every frame (no forced layout after the frame's writes)", () => {
  const { engine, svg } = setup();
  document.body.classList.add("building");
  for (let i = 0; i < 30; i++) {
    window.dispatchEvent(new MouseEvent("pointermove", { clientX: 700 + i, clientY: 450 }));
    frame();
  }
  expect(engine.frames).toBeGreaterThanOrEqual(30);
  expect((svg.getBoundingClientRect as ReturnType<typeof vi.fn>).mock.calls.length).toBe(1);
  window.dispatchEvent(new Event("resize"));
  frame();
  expect((svg.getBoundingClientRect as ReturnType<typeof vi.fn>).mock.calls.length).toBe(2);
});

it("re-syncing the same data leaves a paused graph alone", () => {
  const { engine } = setup(5);
  frame(600);
  clock += 16000;
  frame(2);
  expect(engine.running).toBe(false);
  const list = Array.from({ length: 5 }, (_, i) => ({ id: "n" + i, label: "Node " + i }));
  engine.sync(
    [{ id: "hub", kind: "hub", label: "Hub" }, ...list],
    list.map((n) => ({ source: "hub", target: n.id, cls: "spoke" })),
    "subject",
  );
  expect(engine.running).toBe(false);
  // A real change wakes it.
  engine.sync([{ id: "hub", kind: "hub", label: "Hub" }, ...list.slice(1)], list.slice(1).map((n) => ({ source: "hub", target: n.id, cls: "spoke" })), "subject");
  expect(engine.running).toBe(true);
});

it("does not rewrite positions that did not change", () => {
  const { engine, host } = setup(3);
  frame(2);
  const g = host.querySelector("#gNodes .gx")!;
  const spy = vi.spyOn(g, "setAttribute");
  // Freeze every node: positions stay put, so render() writes nothing for them.
  engine.nodes.forEach((n) => (n.drag = { x: n.x, y: n.y }));
  frame(2);
  frame(3);
  expect(spy.mock.calls.filter((c) => c[0] === "transform").length).toBeLessThanOrEqual(1);
});
