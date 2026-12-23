import { islandDefs, setIsland, type Island } from "./islands";

/**
 * The living graph: the learner's knowledge graph drawn behind every page.
 *
 * A small force simulation (repulsion, springs, gravity, bounds) in a 1440×900 SVG that is
 * scaled to cover the window. It starts empty, grows node by node as documents are mapped,
 * and has three moods, driven by classes on <body> (see night.css):
 *   - background (default): dim, drifting slowly, ignores the cursor;
 *   - `building`: bright, hover lights up neighbours (nodes never move toward the cursor);
 *   - `exploring`: like building, and the learner can drag and click nodes (explore mode).
 * DOM classes (.gx, .gl, s-*) match the prototype so the theme styles them.
 */
/** `week` groups the concepts of one week when it has several (see data.ts). */
export type GKind = "hub" | "course" | "concept" | "week";
/** Visual status; `toGStatus` maps API statuses onto these. */
export type GStatus =
  | "new"
  | "done"
  | "progress"
  | "available"
  | "locked"
  | "review"
  | "known"
  | "ready"
  | "needs"
  | "built";

export interface GNodeInput {
  island?: Island;
  id: string;
  label: string;
  sub?: string;
  kind?: GKind;
  status?: GStatus;
  r?: number;
}
export interface GLinkInput {
  source: string;
  target: string;
  /** "spoke" (hub→child), "pre" (course prerequisite) or "" (concept prerequisite). */
  cls?: string;
}
export interface GNode extends GNodeInput {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  ph: number;
  g: SVGGElement;
  pin?: { x: number; y: number };
  drag?: { x: number; y: number };
  /** Last transform written to the DOM (skips writes when the node has not moved). */
  tf?: string;
}
interface GLink {
  a: GNode;
  b: GNode;
  len: number;
  cls: string;
  /**
   * A <line>: its x1/y1/x2/y2 are plain geometry attributes, so moving it needs no style recalc
   * (a <path> `d` is a CSS property in Chromium and measured ~3× slower per frame).
   */
  el: SVGLineElement;
  /** Last x1/y1/x2/y2 written to the DOM. */
  at?: string;
}

const NS = "http://www.w3.org/2000/svg";
const W = 1440;
const H = 900;

/** Maps backend node/course statuses to graph colours. */
export function toGStatus(status?: string | null, known?: unknown): GStatus {
  if (known) return "known";
  switch (status) {
    case "mastered":
    case "verified_passed":
    case "done":
      return "done";
    case "in_progress":
      return "progress";
    case "self_marked":
      return "known";
    case "review_due":
    case "needs_review":
      return "review";
    case "locked":
      return "locked";
    case "available":
    case "not_started":
      return "available";
    default:
      return "new";
  }
}

/**
 * Frame budget. While something moves (alpha above SETTLED, a drag, recent cursor in a live
 * mood) the graph runs every frame. Once settled it only drifts: one update every IDLE_EVERY
 * frames (~15 fps, ~10 fps past LARGE nodes; as many steps as frames skipped, so the drift keeps
 * its speed). After IDLE_PAUSE ms
 * without input it stops completely until the pointer moves or the graph is heated again.
 */
const SETTLED = 0.05;
const IDLE_EVERY = 4;
/** Large graphs (each frame writes ~1000 attributes) drift at ~10 fps. */
const IDLE_EVERY_LARGE = 6;
const LARGE = 80;
const IDLE_PAUSE = 15000;
const RECENT_MOVE = 1200;
/** Milliseconds `settle` may block the main thread before handing over to the animation. */
const SETTLE_BUDGET = 24;

export type FitMode = "off" | "build" | "explore";

const SPAWN = {
  goldenAngle: 2.399963,
  centerThreshold: 20,
  fanSlots: 7,
  fanCenter: 3,
  fanStep: 0.42,
  hubDist: 72,
  childDist: 58,
  orphanDist: 16,
} as const;

const CAMERA = {
  padX: 110,
  padTop: 96,
  padBottom: 96,
  padBottomBuild: 184,
  snapDeadband: 8,
  easeRate: 0.12,
  easeEpsilon: 1.5,
} as const;

const PHYSICS = {
  smooth: { damp: 0.85, repulsion: 9000, maxRepulsion: 4.5, maxSpeed: 7 },
  fast: { damp: 0.82, repulsion: 9000, maxRepulsion: 8, maxSpeed: Infinity },
  largeCount: 24,
  cutoffSmall: 260_000,
  cutoffLarge: 520_000,
  labelPadX: 112,
  labelPadY: 34,
  labelPush: 0.45,
  springK: 0.035,
  gravityX: 0.0011,
  gravityY: 0.0028,
  hubPull: 0.02,
  pinPull: 0.05,
  driftAmp: 0.02,
} as const;

function spawnPosition(
  parent: GNode | undefined,
  kind: GKind | undefined,
  index: number,
  lim: { minX: number; maxX: number; minY: number; maxY: number },
): { x: number; y: number } {
  const golden = index * SPAWN.goldenAngle;
  if (parent) {
    const dx = parent.x - W / 2;
    const dy = parent.y - H / 2;
    const base = Math.hypot(dx, dy) < SPAWN.centerThreshold ? golden : Math.atan2(dy, dx);
    const spread = parent.kind === "hub" ? golden : base + ((index % SPAWN.fanSlots) - SPAWN.fanCenter) * SPAWN.fanStep;
    const dist = parent.kind === "hub" ? SPAWN.hubDist : SPAWN.childDist;
    return {
      x: Math.max(lim.minX, Math.min(lim.maxX, parent.x + Math.cos(spread) * dist)),
      y: Math.max(lim.minY, Math.min(lim.maxY, parent.y + Math.sin(spread) * dist)),
    };
  }
  if (kind === "hub") return { x: W / 2, y: H / 2 };
  return { x: W / 2 + Math.cos(golden) * SPAWN.orphanDist, y: H / 2 + Math.sin(golden) * SPAWN.orphanDist };
}

const linkKey = (a: string, b: string) => a + "\u0000" + b;
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());

export class GraphEngine {
  nodes: GNode[] = [];
  private links: GLink[] = [];
  private by = new Map<string, GNode>();
  private alpha = 0;
  private raf = 0;
  private t = 0;
  private mouse: { x: number; y: number } | null = null;
  private hover: GNode | null = null;
  private svg?: SVGSVGElement;
  private linksEl?: SVGGElement;
  private nodesEl?: SVGGElement;
  private cursorEl?: SVGCircleElement;
  private listeners = new Set<() => void>();
  private frameListeners = new Set<() => void>();
  private linkSet = new Set<string>();
  private rect: { R: { left: number; top: number; width: number; height: number }; s: number; ox: number; oy: number } | null = null;
  private box: { left: number; top: number; width: number; height: number } | null = null;
  private vb = { x: 0, y: 0, w: W, h: H };
  private vbKey = `0 0 ${W} ${H}`;
  private mq: MediaQueryList | null = null;
  private reduced = false;
  /** Build / explore modes show the whole graph (meet) instead of filling the screen (slice). */
  private fitMode: FitMode = "off";
  private focusDirty = false;
  private vbEasing = false;
  private settleJob = 0;
  private settleTimer = 0;
  private frameN = 0;
  private lastMove = -Infinity;
  private lastActive = 0;
  private lastTick = 0;
  private cursorAt = "";
  private entering: Element[] = [];
  private enterRaf = 0;
  /** Frames actually simulated + rendered (for tests and profiling). */
  frames = 0;
  /** Highlights a node and its neighbours (e.g. while a course card is hovered). */
  focusId: string | null = null;
  mode: "empty" | "subject" | "curriculum" = "empty";

  mount(host: HTMLElement) {
    const par = this.fitMode !== "off" ? "xMidYMid meet" : "xMidYMid slice";
    host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="${par}">
      <defs>${islandDefs}<radialGradient id="hubG"><stop offset="0" stop-color="var(--hub-core)"/><stop offset=".4" stop-color="var(--lav)" stop-opacity=".55"/><stop offset="1" stop-color="var(--violet)" stop-opacity="0"/></radialGradient>
        <radialGradient id="courseLight">
          <stop stop-color="#dcfff0"/>
          <stop offset=".18" stop-color="#56ffaf" stop-opacity=".92"/>
          <stop offset=".42" stop-color="#1deb89" stop-opacity=".42"/>
          <stop offset=".72" stop-color="#0cce78" stop-opacity=".12"/>
          <stop offset="1" stop-color="#0cce78" stop-opacity="0"/>
        </radialGradient>
      </defs>
      <circle id="gCursor" r="170" fill="url(#hubG)" opacity="0"/><g id="gLinks"></g><g id="gNodes"></g></svg>`;
    this.svg = host.querySelector("svg")!;
    this.linksEl = host.querySelector("#gLinks") as SVGGElement;
    this.nodesEl = host.querySelector("#gNodes") as SVGGElement;
    this.cursorEl = host.querySelector("#gCursor") as SVGCircleElement;
    // Re-attach existing nodes after a remount.
    this.nodes.forEach((n) => this.nodesEl!.appendChild(n.g));
    this.links.forEach((l) => this.linksEl!.appendChild(l.el));
    this.rect = null;
    this.box = null;
    this.syncViewBox(true);
    window.addEventListener("pointermove", this.onMove, { passive: true });
    window.addEventListener("pointerdown", this.onActivity, { passive: true });
    window.addEventListener("wheel", this.onActivity, { passive: true });
    window.addEventListener("keydown", this.onActivity, { passive: true });
    window.addEventListener("resize", this.onResize);
    document.addEventListener("visibilitychange", this.onVisibility);
    document.documentElement.addEventListener("pointerleave", this.onLeave);
    if (typeof matchMedia === "function") {
      this.mq = matchMedia("(prefers-reduced-motion: reduce)");
      this.reduced = this.mq.matches;
      this.mq.addEventListener?.("change", this.onMotionPref);
    }
    this.heat(0.2);
  }
  unmount() {
    cancelAnimationFrame(this.raf);
    clearTimeout(this.settleTimer);
    this.settleJob++;
    cancelAnimationFrame(this.enterRaf);
    this.raf = 0;
    this.enterRaf = 0;
    this.entering.forEach((el) => el.classList.add("in"));
    this.entering = [];
    window.removeEventListener("pointermove", this.onMove);
    window.removeEventListener("pointerdown", this.onActivity);
    window.removeEventListener("wheel", this.onActivity);
    window.removeEventListener("keydown", this.onActivity);
    window.removeEventListener("resize", this.onResize);
    document.removeEventListener("visibilitychange", this.onVisibility);
    document.documentElement.removeEventListener("pointerleave", this.onLeave);
    this.mq?.removeEventListener?.("change", this.onMotionPref);
    this.mq = null;
  }
  private onMove = (e: PointerEvent) => {
    this.mouse = { x: e.clientX, y: e.clientY };
    this.lastMove = this.lastActive = now();
    // The cursor only matters in the live moods (and to resume a paused drift).
    if (this.live || !this.raf) this.wake();
  };
  private onActivity = () => {
    this.lastActive = now();
    if (!this.raf) this.wake();
  };
  private onLeave = () => {
    this.mouse = null;
    this.heat(0.05);
  };
  private onResize = () => {
    this.box = null;
    this.rect = null;
    this.frameListeners.forEach((fn) => fn());
  };
  private onVisibility = () => {
    if (document.hidden) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
    } else {
      this.lastActive = now();
      this.wake();
    }
  };
  private onMotionPref = (e: MediaQueryListEvent) => {
    this.reduced = e.matches;
    this.wake();
  };
  /** Called after every rendered frame (e.g. to keep a card beside its node). */
  onFrame(fn: () => void) {
    this.frameListeners.add(fn);
    return () => {
      this.frameListeners.delete(fn);
    };
  }
  /** True while the animation loop is scheduled. */
  get running() {
    return this.raf !== 0;
  }
  private idleEvery() {
    return this.nodes.length > LARGE ? IDLE_EVERY_LARGE : IDLE_EVERY;
  }
  private wake() {
    if (!this.raf && this.svg && !(typeof document !== "undefined" && document.hidden)) this.raf = requestAnimationFrame(this.tick);
  }
  /** Adds `.in` two frames after the element is attached, so its fade-in transition runs. */
  private enter(el: Element) {
    this.entering.push(el);
    if (this.enterRaf) return;
    this.enterRaf = requestAnimationFrame(() => {
      const batch = this.entering;
      this.entering = [];
      this.enterRaf = 0;
      requestAnimationFrame(() => batch.forEach((x) => x.classList.add("in")));
    });
  }
  /** Subscribe to structural changes (nodes added/removed). */
  subscribe(fn: () => void) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }
  private changed() {
    // Large graphs drop the per-node hover transitions and pulses (see night.css `svg.dense`).
    this.svg?.classList.toggle("dense", this.nodes.length > LARGE);
    this.listeners.forEach((fn) => fn());
  }

  get live() {
    return this.fitMode !== "off";
  }
  has(id: string) {
    return this.by.has(id);
  }
  get(id: string) {
    return this.by.get(id);
  }

  node(o: GNodeInput, near?: string): GNode {
    const existing = this.by.get(o.id);
    if (existing) return existing;
    const p = near ? this.by.get(near) : undefined;
    const { x: startX, y: startY } = spawnPosition(p, o.kind, this.nodes.length, this.bounds());
    const r = o.r ?? 4.5;
    const g = document.createElementNS(NS, "g") as SVGGElement;
    const tf = `translate(${startX.toFixed(1)} ${startY.toFixed(1)})`;
    // Every node gets the same properties in the same order (no spread of the input, no
    // `delete` later): one hidden class keeps the O(n²) force loop monomorphic, which measured
    // several times faster than nodes shaped by whichever optional fields their input had.
    const n: GNode = {
      id: o.id,
      label: o.label,
      sub: o.sub,
      kind: o.kind,
      status: o.status,
      x: startX,
      y: startY,
      vx: 0,
      vy: 0,
      r,
      ph: Math.random() * 6.28,
      g,
      pin: undefined,
      drag: undefined,
      tf,
    };
    g.setAttribute("class", `gx ${o.kind ?? "concept"}${o.status ? " s-" + o.status : ""}`);
    g.setAttribute("transform", tf);
    g.dataset.id = o.id;
    // Courses can become built in place. Let their status class switch on the light.
    const star = o.kind === "course"
      ? `<g class="course-star" aria-hidden="true" pointer-events="none" style="--phase:-${(this.nodes.length * 3.71) % 11}s">
          <circle r="42" fill="url(#courseLight)"/>
          <path d="M0 -19 Q1 -2 26 0 Q1 2 0 19 Q-1 2 -26 0 Q-1 -2 0 -19Z"/>
        </g>`
      : "";
    g.innerHTML =
      star +
      (o.kind === "hub" ? `<circle class="glow" r="70" fill="url(#hubG)"/>` : `<circle class="halo" r="${r * 3}"/>`) +
      `<circle class="dot" r="${r}"/><text class="lbl" y="${r + 14}" text-anchor="middle"></text>` +
      (o.sub ? `<text class="lbl2" y="${r + 28}" text-anchor="middle"></text>` : "");
    setIsland(g, o.island);
    g.querySelector(".lbl")!.textContent = o.label;
    if (o.sub) g.querySelector(".lbl2")!.textContent = o.sub;
    this.nodesEl?.appendChild(g);
    this.enter(g);
    this.nodes.push(n);
    this.by.set(n.id, n);
    if (this.focusId || this.hover) this.focusDirty = true;
    this.changed();
    if (this.svg) {
      this.lastActive = now();
      this.wake();
    }
    return n;
  }

  link(source: string, target: string, cls = "") {
    const a = this.by.get(source);
    const b = this.by.get(target);
    const key = linkKey(source, target);
    if (!a || !b || this.linkSet.has(key)) return;
    const el = document.createElementNS(NS, "line") as SVGLineElement;
    el.setAttribute("class", "gl " + cls);
    const x1 = a.x.toFixed(1);
    const y1 = a.y.toFixed(1);
    const x2 = b.x.toFixed(1);
    const y2 = b.y.toFixed(1);
    el.setAttribute("x1", x1);
    el.setAttribute("y1", y1);
    el.setAttribute("x2", x2);
    el.setAttribute("y2", y2);
    this.linksEl?.appendChild(el);
    this.enter(el);
    const len = b.kind === "course" ? 250 : cls.includes("spoke") ? 170 : cls.includes("pre") ? 230 : 100;
    this.links.push({ a, b, len, cls, el, at: x1 + " " + y1 + " " + x2 + " " + y2 });
    this.linkSet.add(key);
    if (this.focusId || this.hover) {
      this.focusDirty = true;
      if (this.svg) this.wake();
    }
  }

  status(id: string, s: GStatus) {
    const n = this.by.get(id);
    if (!n || n.status === s) return;
    n.status = s;
    n.g.setAttribute("class", n.g.getAttribute("class")!.replace(/ s-\S+/g, "") + " s-" + s);
  }

  remove(id: string) {
    const n = this.by.get(id);
    if (!n) return;
    n.g.remove();
    this.links = this.links.filter((l) => {
      const keep = l.a !== n && l.b !== n;
      if (!keep) {
        l.el.remove();
        this.linkSet.delete(linkKey(l.a.id, l.b.id));
      }
      return keep;
    });
    this.nodes = this.nodes.filter((x) => x !== n);
    if (this.hover === n) this.hover = null;
    this.by.delete(id);
    this.changed();
  }

  clear() {
    this.nodes.forEach((n) => n.g.remove());
    this.links.forEach((l) => l.el.remove());
    this.nodes = [];
    this.links = [];
    this.linkSet.clear();
    this.hover = null;
    this.by.clear();
    this.mode = "empty";
    this.changed();
  }

  /**
   * Make the graph match `nodes`/`links` without replaying any animation: missing nodes are
   * added near a neighbour, extra ones removed, statuses and labels updated.
   */
  sync(nodes: GNodeInput[], links: GLinkInput[], mode: GraphEngine["mode"]) {
    const want = new Set(nodes.map((n) => n.id));
    const before = this.nodes.length + this.links.length;
    const linksBefore = this.links.length;
    let removed = 0;
    [...this.by.keys()].forEach((id) => {
      if (!want.has(id)) {
        this.remove(id);
        removed++;
      }
    });
    const neighbour = new Map<string, string>();
    links.forEach((l) => {
      if (!neighbour.has(l.target)) neighbour.set(l.target, l.source);
    });
    const fresh = nodes.filter((n) => !this.by.has(n.id));
    let touched = false;
    nodes.forEach((n) => {
      const ex = this.by.get(n.id);
      if (ex) {
        setIsland(ex.g, n.island);
        if (n.status && n.status !== ex.status) {
          this.status(n.id, n.status);
          touched = true;
        }
        if (n.label !== ex.label) {
          ex.label = n.label;
          ex.g.querySelector(".lbl")!.textContent = n.label;
          touched = true;
        }
        // The second line (a hub's course count) can change, appear or go; position and pin stay.
        if ((n.sub ?? undefined) !== (ex.sub ?? undefined)) {
          ex.sub = n.sub;
          let el = ex.g.querySelector<SVGTextElement>(".lbl2");
          if (n.sub) {
            if (!el) {
              el = document.createElementNS(NS, "text") as SVGTextElement;
              el.setAttribute("class", "lbl2");
              el.setAttribute("y", String(ex.r + 28));
              el.setAttribute("text-anchor", "middle");
              ex.g.appendChild(el);
            }
            el.textContent = n.sub;
          } else el?.remove();
          touched = true;
        }
      } else this.node(n, neighbour.get(n.id));
    });
    links.forEach((l) => this.link(l.source, l.target, l.cls ?? ""));
    const wantLinks = new Set(links.map((l) => linkKey(l.source, l.target)));
    this.links = this.links.filter((l) => {
      const key = linkKey(l.a.id, l.b.id);
      const keep = wantLinks.has(key);
      if (!keep) {
        l.el.remove();
        this.linkSet.delete(key);
        removed++;
      }
      return keep;
    });
    const nextMode = nodes.length ? mode : "empty";
    if (nextMode !== this.mode) {
      this.mode = nextMode;
      // Consumers (the rail's Roadmap link) follow the mode even when the node count is unchanged.
      this.changed();
    }
    // New or removed links around the focused node must light up on the next frame.
    if (fresh.length || removed || this.links.length !== linksBefore) this.focusDirty = true;
    // With reduced motion there is no live animation to finish the layout, so settle it fully here.
    if (fresh.length) this.settle(this.reduced || fresh.length === nodes.length ? 400 : 120);
    // Nothing changed (a re-render with the same data): leave a settled graph alone.
    else if (removed || touched || this.nodes.length + this.links.length !== before) this.heat(0.1);
  }

  heat(a = 0.6) {
    this.alpha = Math.max(this.alpha, a);
    this.lastActive = now();
    this.wake();
  }

  /**
   * Run the layout ahead of time so a graph appears already spread out. Bounded by a time budget
   * (a 200-node graph took ~150 ms for 400 steps, one long frame): whatever is left settles in
   * the live animation. With reduced motion there is no live animation, so the rest runs in
   * budgeted chunks between frames and only the final layout is drawn.
   */
  settle(steps = 400) {
    const job = ++this.settleJob;
    this.alpha = 1;
    let left = this.settleFor(steps);
    if (!left || !this.reduced) {
      this.render(true);
      this.heat(0.1);
      return;
    }
    const more = () => {
      // A newer settle (or an unmount) took over.
      if (job !== this.settleJob || !this.svg) return;
      left = this.settleFor(left);
      if (left) this.settleTimer = window.setTimeout(more, 0);
      else {
        this.render(true);
        this.heat(0.1);
      }
    };
    this.settleTimer = window.setTimeout(more, 0);
  }
  /** Up to `steps` layout steps within SETTLE_BUDGET ms; returns how many are left. */
  private settleFor(steps: number) {
    const t0 = now();
    for (let i = 0; i < steps; i++) {
      this.step();
      this.alpha = Math.max(0.05, this.alpha * 0.992);
      if (i % 20 === 19 && now() - t0 > SETTLE_BUDGET) return steps - i - 1;
    }
    return 0;
  }

  /**
   * Window coordinates → graph coordinates, and back. The SVG is fixed to the viewport, so its
   * box is measured once and again only after a resize: reading it every frame, after the
   * frame's attribute writes, forced a synchronous style/layout pass.
   */
  /** Simulation space scales gently with node count so large (35+ week) courses do not crowd. */
  bounds() {
    const scale = this.nodes.length > 24 ? Math.min(2.6, Math.sqrt(this.nodes.length / 24)) : 1;
    const hw = (W / 2 - 96) * scale;
    const hh = (H / 2 - 88) * scale;
    return { minX: W / 2 - hw, maxX: W / 2 + hw, minY: H / 2 - hh, maxY: H / 2 + hh };
  }
  clamp(p: { x: number; y: number }) {
    const lim = this.bounds();
    return { x: Math.max(lim.minX, Math.min(lim.maxX, p.x)), y: Math.max(lim.minY, Math.min(lim.maxY, p.y)) };
  }
  private syncViewBox(force = false) {
    if (!this.svg) return;
    const defaultKey = `0 0 ${W} ${H}`;
    if (this.fitMode === "off" || this.nodes.length <= 1) {
      this.vbEasing = false;
      if (this.vbKey !== defaultKey) {
        this.vb = { x: 0, y: 0, w: W, h: H };
        this.vbKey = defaultKey;
        this.svg.setAttribute("viewBox", defaultKey);
        this.rect = null;
      }
      return;
    }
    if (!force && this.nodes.some((n) => n.drag)) return;
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const n of this.nodes) {
      if (n.x < minX) minX = n.x;
      if (n.x > maxX) maxX = n.x;
      if (n.y < minY) minY = n.y;
      if (n.y > maxY) maxY = n.y;
    }
    const padBottom = this.fitMode === "build" ? CAMERA.padBottomBuild : CAMERA.padBottom;
    minX -= CAMERA.padX;
    maxX += CAMERA.padX;
    minY -= CAMERA.padTop;
    maxY += padBottom;
    const nw = Math.max(W, Math.round(maxX - minX));
    const nh = Math.max(H, Math.round(maxY - minY));
    const nx = Math.round((minX + maxX) / 2 - nw / 2);
    const ny = Math.round((minY + maxY) / 2 - nh / 2);
    const cur = this.vb;
    const withinDeadband =
      Math.abs(nx - cur.x) <= CAMERA.snapDeadband &&
      Math.abs(ny - cur.y) <= CAMERA.snapDeadband &&
      Math.abs(nw - cur.w) <= CAMERA.snapDeadband &&
      Math.abs(nh - cur.h) <= CAMERA.snapDeadband;
    if (force) {
      this.vbEasing = false;
      this.vb = { x: nx, y: ny, w: nw, h: nh };
    } else if (this.reduced) {
      this.vbEasing = false;
      if (this.vbKey !== defaultKey && withinDeadband) return;
      this.vb = { x: nx, y: ny, w: nw, h: nh };
    } else {
      if (!this.vbEasing && withinDeadband) return;
      const ease = (a: number, b: number) =>
        Math.abs(b - a) <= CAMERA.easeEpsilon ? b : a + (b - a) * CAMERA.easeRate;
      const next = { x: ease(cur.x, nx), y: ease(cur.y, ny), w: ease(cur.w, nw), h: ease(cur.h, nh) };
      this.vb = next;
      this.vbEasing = next.x !== nx || next.y !== ny || next.w !== nw || next.h !== nh;
    }
    const nextKey = `${Math.round(this.vb.x)} ${Math.round(this.vb.y)} ${Math.round(this.vb.w)} ${Math.round(this.vb.h)}`;
    if (nextKey === this.vbKey) return;
    this.vbKey = nextKey;
    this.svg.setAttribute("viewBox", nextKey);
    this.rect = null;
  }

  private frame() {
    if (this.rect) return this.rect;
    if (!this.box) {
      const r = this.svg ? this.svg.getBoundingClientRect() : { left: 0, top: 0, width: 0, height: 0 };
      const clean = { left: r.left, top: r.top, width: r.width, height: r.height };
      if (r.width > 0) this.box = clean;
      else return { R: clean, s: 1, ox: 0, oy: 0 };
    }
    const R = this.box;
    const { w, h } = this.vb;
    const s = (this.fitMode !== "off" ? Math.min(R.width / w, R.height / h) : Math.max(R.width / w, R.height / h)) || 1;
    const f = { R, s, ox: (R.width - w * s) / 2, oy: (R.height - h * s) / 2 };
    this.rect = f;
    return f;
  }
  /**
   * Fit the whole graph in the viewport (build/explore modes) or fill the screen with it (off).
   * Drawing and hit testing switch together.
   */
  setFit(mode: FitMode) {
    if (this.fitMode === mode) return;
    this.fitMode = mode;
    this.svg?.setAttribute("preserveAspectRatio", mode !== "off" ? "xMidYMid meet" : "xMidYMid slice");
    this.syncViewBox(true);
    this.render(true);
    this.frameListeners.forEach((fn) => fn());
  }
  fromClient(x: number, y: number) {
    const { R, s, ox, oy } = this.frame();
    return { x: this.vb.x + (x - R.left - ox) / s, y: this.vb.y + (y - R.top - oy) / s };
  }
  toClient(n: { x: number; y: number }) {
    const { R, s, ox, oy } = this.frame();
    return { x: R.left + ox + (n.x - this.vb.x) * s, y: R.top + oy + (n.y - this.vb.y) * s };
  }
  nearest(p: { x: number; y: number }, radius = 26) {
    let best: GNode | null = null;
    let bd = radius * Math.max(1, this.vb.w / W);
    this.nodes.forEach((n) => {
      const d = Math.hypot(n.x - p.x, n.y - p.y);
      if (d < bd) {
        bd = d;
        best = n;
      }
    });
    return best as GNode | null;
  }

  private step(smooth = false) {
    const N = this.nodes;
    const cx = W / 2;
    const cy = H / 2;
    const drift = !this.reduced;
    const lim = this.bounds();
    const scale = N.length > PHYSICS.largeCount ? Math.min(2.4, Math.sqrt(N.length / PHYSICS.largeCount)) : 1;
    const gScale = 1 / scale;
    const cutoff = N.length > PHYSICS.largeCount ? PHYSICS.cutoffLarge : PHYSICS.cutoffSmall;
    const { damp, repulsion, maxRepulsion, maxSpeed } = smooth ? PHYSICS.smooth : PHYSICS.fast;
    const maxSpeed2 = maxSpeed * maxSpeed;
    this.t++;
    for (let i = 0; i < N.length; i++)
      for (let j = i + 1; j < N.length; j++) {
        const a = N[i];
        const b = N[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        const d2 = dx * dx + dy * dy || 0.01;
        if (d2 > cutoff) continue;
        if (Math.abs(dx) < PHYSICS.labelPadX && Math.abs(dy) < PHYSICS.labelPadY) {
          const lf = (1 - Math.abs(dy) / PHYSICS.labelPadY) * PHYSICS.labelPush * this.alpha;
          const sy = dy >= 0 ? 1 : -1;
          a.vy -= sy * lf;
          b.vy += sy * lf;
        }
        const f = Math.min(repulsion / d2, maxRepulsion) * this.alpha;
        const d = Math.sqrt(d2);
        dx /= d;
        dy /= d;
        a.vx -= dx * f;
        a.vy -= dy * f;
        b.vx += dx * f;
        b.vy += dy * f;
      }
    this.links.forEach((l) => {
      const dx = l.b.x - l.a.x;
      const dy = l.b.y - l.a.y;
      const d = Math.hypot(dx, dy) || 0.01;
      const f = (d - l.len * scale) * PHYSICS.springK * this.alpha;
      l.a.vx += (dx / d) * f;
      l.a.vy += (dy / d) * f;
      l.b.vx -= (dx / d) * f;
      l.b.vy -= (dy / d) * f;
    });
    N.forEach((n) => {
      if (n.drag) {
        n.x = n.drag.x;
        n.y = n.drag.y;
        n.vx = n.vy = 0;
        return;
      }
      n.vx += (cx - n.x) * PHYSICS.gravityX * gScale * this.alpha;
      n.vy += (cy - n.y) * PHYSICS.gravityY * gScale * this.alpha;
      if (n.kind === "hub" && this.mode !== "curriculum") {
        n.vx += (cx - n.x) * PHYSICS.hubPull;
        n.vy += (cy - n.y) * PHYSICS.hubPull;
      }
      if (n.pin) {
        n.vx += (n.pin.x - n.x) * PHYSICS.pinPull;
        n.vy += (n.pin.y - n.y) * PHYSICS.pinPull;
      }
      // Organic drift, always on (but tiny); off for reduced motion.
      if (drift) {
        n.vx += Math.sin(this.t * 0.006 + n.ph) * PHYSICS.driftAmp;
        n.vy += Math.cos(this.t * 0.0045 + n.ph * 1.7) * PHYSICS.driftAmp;
      }
      n.vx *= damp;
      n.vy *= damp;
      if (smooth) {
        const v2 = n.vx * n.vx + n.vy * n.vy;
        if (v2 > maxSpeed2) {
          const s = maxSpeed / Math.sqrt(v2);
          n.vx *= s;
          n.vy *= s;
        }
      }
      n.x = Math.max(lim.minX, Math.min(lim.maxX, n.x + n.vx));
      n.y = Math.max(lim.minY, Math.min(lim.maxY, n.y + n.vy));
    });
  }

  /** Writes positions; attributes whose rounded value did not change are left alone. */
  private render(snapViewBox = false) {
    this.syncViewBox(snapViewBox);
    for (const n of this.nodes) {
      const tf = `translate(${n.x.toFixed(1)} ${n.y.toFixed(1)})`;
      if (tf !== n.tf) {
        n.tf = tf;
        n.g.setAttribute("transform", tf);
      }
    }
    for (const l of this.links) {
      const x1 = l.a.x.toFixed(1);
      const y1 = l.a.y.toFixed(1);
      const x2 = l.b.x.toFixed(1);
      const y2 = l.b.y.toFixed(1);
      const at = x1 + " " + y1 + " " + x2 + " " + y2;
      if (at === l.at) continue;
      l.at = at;
      l.el.setAttribute("x1", x1);
      l.el.setAttribute("y1", y1);
      l.el.setAttribute("x2", x2);
      l.el.setAttribute("y2", y2);
    }
  }

  private tick = () => {
    this.raf = 0;
    if (!this.svg || document.hidden) return;
    const t = now();
    const live = this.live;
    const recent = live && !!this.mouse && t - this.lastMove < RECENT_MOVE;
    const dragging = this.nodes.some((n) => n.drag);
    const active = this.alpha > SETTLED || dragging || recent || this.focusDirty || this.vbEasing;
    if (!active) {
      // Settled: nothing to do while the tab idles, otherwise drift at a reduced frame rate.
      if (this.reduced || !this.nodes.length || t - this.lastActive > IDLE_PAUSE) return;
      if (++this.frameN % this.idleEvery()) {
        this.raf = requestAnimationFrame(this.tick);
        return;
      }
    }
    this.frames++;
    // Cool down by wall time, not frame count: on a slow machine (fewer frames per second) the
    // graph settles in the same ~6 s instead of running hot for longer.
    const dt = this.lastTick ? Math.min(t - this.lastTick, 100) : 16.7;
    this.lastTick = t;
    const m = live && this.mouse ? this.fromClient(this.mouse.x, this.mouse.y) : null;
    // The cursor glow is only visible in the live moods (night.css hides it otherwise).
    if (this.cursorEl) {
      const op = m ? (this.nodes.length ? ".05" : ".03") : "0";
      const at = m ? m.x.toFixed(0) + " " + m.y.toFixed(0) : this.cursorAt;
      if (m && at !== this.cursorAt) {
        this.cursorAt = at;
        this.cursorEl.setAttribute("cx", m.x.toFixed(0));
        this.cursorEl.setAttribute("cy", m.y.toFixed(0));
      }
      if (this.cursorEl.getAttribute("opacity") !== op) this.cursorEl.setAttribute("opacity", op);
    }
    // Obsidian-style hover: the nearest node and its neighbours light up, the rest dim.
    const best = m ? this.nearest(m, 30) : null;
    const focus = best ?? (this.focusId ? this.by.get(this.focusId) ?? null : null);
    if (this.focusDirty || focus !== this.hover) {
      this.focusDirty = false;
      this.hover = focus;
      const nb = new Set(focus ? [focus.id] : []);
      if (focus)
        this.links.forEach((l) => {
          if (l.a === focus) nb.add(l.b.id);
          if (l.b === focus) nb.add(l.a.id);
        });
      this.nodes.forEach((n) => {
        n.g.classList.toggle("hl", !!focus && nb.has(n.id));
        n.g.classList.toggle("dim", !!focus && !nb.has(n.id));
      });
      this.links.forEach((l) => l.el.classList.toggle("hl", !!focus && (l.a === focus || l.b === focus)));
      document.body.classList.toggle("g-hover", !!focus);
    }
    // The cursor only lights nodes up; it no longer pulls them, so a moving cursor leaves the layout still.
    const steps = active ? 1 : this.idleEvery();
    for (let i = 0; i < steps; i++) this.step(live);
    this.render(false);
    this.frameListeners.forEach((fn) => fn());
    this.alpha = Math.max(this.alpha * Math.pow(0.992, active ? dt / 16.7 : 1), 0.04);
    if (active) this.lastActive = t;
    // Reduced motion: one frame per change (a drag, a hover, new data), no continuous loop.
    if (this.nodes.length && !this.reduced) this.raf = requestAnimationFrame(this.tick);
  };

  /** Force a repaint of hover/focus state (after focusId changes). */
  refocus() {
    this.focusDirty = true;
    this.heat(0.15);
  }
}
