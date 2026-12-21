import { useApp } from "../data/AppData";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { GraphEngine, type GNode } from "./engine";
import "./living.css";

/**
 * Genesis: the graph builds itself node by node in front of the learner after an upload.
 * `steps` add nodes and links, `after` sets statuses once everything is placed. Skipping still
 * leaves the full graph behind.
 */
export interface GenesisOptions {
  kicker: string;
  title: string;
  lines: string[];
  /** Runs when this job takes ownership of the overlay, so queued jobs never wipe an active one. */
  setup?: () => void;
  steps: (() => void)[];
  after?: (() => void)[];
  doneTitle: string;
  doneLine: string;
  /** Milliseconds between steps (default adapts to step count via GENESIS_PACING). */
  gap?: number;
  /** Node to highlight during this genesis job (avoids mutating engine.focusId while another job runs). */
  focus?: string | null;
  onDone?: () => void;
}

const GENESIS_PACING = {
  leadInMs: 240,
  stepsBudgetMs: 2400,
  stepMinMs: 55,
  stepMaxMs: 160,
  firstStepExtraMs: 120,
  firstStepMaxMs: 280,
  afterBudgetMs: 650,
  afterMinMs: 20,
  afterMaxMs: 55,
  afterLeadMs: 180,
  wrapLineMs: 480,
  finalLineMs: 420,
  doneTitleMs: 1120,
  finishMs: 1140,
  fadeOutMs: 500,
} as const;

const adaptiveGap = (count: number, budget: number, min: number, max: number) =>
  Math.max(min, Math.min(max, Math.round(budget / Math.max(1, count))));

/** What explore mode shows for a node it can't describe by itself. */
export interface NodeCard {
  kicker: string;
  title: string;
  status?: { label: string; tone: string };
  actions: { label: string; run: () => void }[];
}
export type Describe = (node: GNode) => NodeCard | null;

interface LivingGraphApi {
  engine: GraphEngine;
  /** Number of nodes; re-renders consumers when the graph grows or empties. */
  size: number;
  /** The engine's mode, published so consumers re-render when a sync changes it. */
  mode: GraphEngine["mode"];
  genesis: (o: GenesisOptions) => { cancel: () => void };
  /** Stop every build without finishing it (the session ended). */
  abortGenesis: () => void;
  building: boolean;
  exploring: boolean;
  setExploring: (on: boolean) => void;
  /** Screens/app register how explore mode describes and opens a node. */
  setDescribe: (fn: Describe | null) => void;
  focus: (id: string | null) => void;
}

const Ctx = createContext<LivingGraphApi | null>(null);
export function useLivingGraph() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useLivingGraph outside <LivingGraphProvider>");
  return v;
}

const reduce = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

export function LivingGraphProvider({ children }: { children: ReactNode }) {
  const { vi } = useApp();
  const viRef = useRef(vi);
  viRef.current = vi;
  const engine = useMemo(() => new GraphEngine(), []);
  const host = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState(0);
  const [mode, setMode] = useState<GraphEngine["mode"]>(engine.mode);
  const [building, setBuilding] = useState(false);
  const [exploring, setExploringState] = useState(false);
  const [gn, setGn] = useState<null | { kicker: string; title: string; line: string; pct: number; done: boolean; out: boolean }>(null);
  const describeRef = useRef<Describe | null>(null);
  const skipRef = useRef<() => void>(() => {});
  // Read by setExploring, so the API object does not change on every genesis line.
  const gnRef = useRef(gn);
  gnRef.current = gn;

  useEffect(() => {
    engine.mount(host.current!);
    const off = engine.subscribe(() => {
      setSize(engine.nodes.length);
      setMode(engine.mode);
    });
    return () => {
      off();
      document.body.classList.remove("building", "exploring");
      engine.setFit("off");
      engine.unmount();
    };
  }, [engine]);

  useLayoutEffect(() => {
    const mode = exploring ? "explore" : building ? "build" : "off";
    document.body.classList.toggle("building", mode !== "off");
    document.body.classList.toggle("exploring", exploring);
    engine.setFit(mode);
    engine.heat(mode !== "off" ? 0.35 : 0.25);
  }, [building, exploring, engine]);

  // One genesis owns the overlay, the timers and `building` at a time. A second call while one
  // runs (two course builds on the programme page) waits its turn instead of taking over: its
  // overlay, Skip action and completion callback all start once the first one has finished.
  const genesis = useMemo(() => {
    type Job = {
      o: GenesisOptions;
      focus: string | null;
      state: "queued" | "running" | "done";
      finish?: (cancel: boolean) => void;
      timers?: number[];
    };
    const queue: Job[] = [];
    let active: Job | null = null;
    let outTimer = 0;
    const clearOut = () => {
      if (outTimer) {
        clearTimeout(outTimer);
        outTimer = 0;
      }
    };
    const complete = (o: GenesisOptions) => {
      o.steps.forEach((f) => f());
      (o.after ?? []).forEach((f) => f());
    };
    const start = (job: Job) => {
      const { o } = job;
      clearOut();
      job.state = "running";
      active = job;
      o.setup?.();
      engine.focusId = job.focus;
      const T: number[] = [];
      job.timers = T;
      const sp = reduce() ? 0.25 : 1;
      let t = GENESIS_PACING.leadInMs * sp;
      const at = (dt: number, fn: () => void) => {
        t += dt * sp;
        T.push(window.setTimeout(fn, t));
      };
      let shownLine = 0;
      const setLine = (i: number, pct?: number) => {
        const next = Math.min(i, o.lines.length - 1);
        if (next > shownLine) {
          shownLine = next;
          setGn((g) => g && { ...g, line: o.lines[next] ?? g.line, pct: pct ?? g.pct });
        } else if (pct !== undefined) {
          setPct(pct);
        }
      };
      const setPct = (pct: number) =>
        setGn((g) => g && { ...g, pct: Math.min(100, Math.max(g.pct, pct)) });
      setExploringState(false);
      setGn({
        kicker: o.kicker,
        title: o.title,
        line: o.lines[0] ?? (viRef.current ? "Đang dựng bản đồ kiến thức…" : "Building your knowledge graph…"),
        pct: 8,
        done: false,
        out: false,
      });
      setBuilding(true);
      at(0, () => {
        setLine(0, 12);
        engine.heat(0.52);
      });
      const stepCount = o.steps.length;
      const gap = o.gap ?? adaptiveGap(stepCount, GENESIS_PACING.stepsBudgetMs, GENESIS_PACING.stepMinMs, GENESIS_PACING.stepMaxMs);
      const firstStep = stepCount > 0 ? Math.min(GENESIS_PACING.firstStepMaxMs, gap + GENESIS_PACING.firstStepExtraMs) : 0;
      o.steps.forEach((f, i) =>
        at(i ? gap : firstStep, () => {
          f();
          engine.heat(0.42);
          const pct = Math.round(12 + ((i + 1) / Math.max(1, stepCount)) * 70);
          if (i === Math.floor(stepCount * 0.15)) setLine(1, pct);
          else if (i === Math.floor(stepCount * 0.58)) setLine(2, pct);
          else setPct(pct);
        }),
      );
      at(GENESIS_PACING.wrapLineMs, () => setLine(o.lines.length - 2, 85));
      const afterList = o.after ?? [];
      const afterGap = adaptiveGap(afterList.length, GENESIS_PACING.afterBudgetMs, GENESIS_PACING.afterMinMs, GENESIS_PACING.afterMaxMs);
      afterList.forEach((f, i) =>
        at(i ? afterGap : GENESIS_PACING.afterLeadMs, () => {
          f();
          setPct(Math.round(85 + ((i + 1) / afterList.length) * 10));
        }),
      );
      at(GENESIS_PACING.finalLineMs, () => setLine(o.lines.length - 1, 96));
      at(GENESIS_PACING.doneTitleMs, () => setGn((g) => g && { ...g, title: o.doneTitle, line: o.doneLine, pct: 100, done: true }));
      const finish = (cancel: boolean) => {
        if (job.state !== "running") return;
        job.state = "done";
        T.forEach(clearTimeout);
        complete(o);
        engine.heat(0.32);
        engine.focusId = null;
        active = null;
        const next = queue.shift();
        if (next) start(next);
        else {
          setBuilding(false);
          setGn((g) => g && { ...g, out: true });
          clearOut();
          outTimer = window.setTimeout(() => {
            outTimer = 0;
            setGn((g) => (g?.out ? null : g));
          }, GENESIS_PACING.fadeOutMs);
        }
        if (!cancel) o.onDone?.();
      };
      job.finish = finish;
      skipRef.current = () => finish(false);
      at(GENESIS_PACING.finishMs, () => finish(false));
    };
    /**
     * Drop every build at once (sign-out or an expired session): clear the running job's timers,
     * empty the queue and hide the overlay without running any step or completion callback, so
     * nothing of the previous learner's graph comes back after the engine is cleared.
     */
    const abort = () => {
      clearOut();
      queue.splice(0).forEach((j) => (j.state = "done"));
      if (active) {
        active.state = "done";
        active.timers?.forEach(clearTimeout);
        active = null;
      }
      skipRef.current = () => {};
      engine.focusId = null;
      setBuilding(false);
      setGn(null);
    };
    const run = (o: GenesisOptions) => {
      const job: Job = { o, focus: o.focus !== undefined ? o.focus : engine.focusId, state: "queued" };
      if (active) queue.push(job);
      else start(job);
      return {
        cancel: () => {
          if (job.state === "running") return job.finish?.(true);
          if (job.state !== "queued") return;
          // Cancelled while waiting: drop it from the queue without running setup over the active job.
          job.state = "done";
          queue.splice(queue.indexOf(job), 1);
          if (!o.setup) complete(o);
        },
      };
    };
    return { run, abort };
  }, [engine]);

  useEffect(() => () => genesis.abort(), [genesis]);

  const focus = useCallback(
    (id: string | null) => {
      engine.focusId = id;
      engine.refocus();
    },
    [engine],
  );

  const setExploring = useCallback(
    (on: boolean) => {
      if (on && (!engine.nodes.length || gnRef.current)) return;
      setExploringState(on);
    },
    [engine],
  );

  const api = useMemo<LivingGraphApi>(
    () => ({
      engine,
      size,
      mode,
      genesis: genesis.run,
      abortGenesis: genesis.abort,
      building,
      exploring,
      setExploring,
      setDescribe: (fn) => {
        describeRef.current = fn;
      },
      focus,
    }),
    [engine, size, mode, genesis, building, exploring, setExploring, focus],
  );

  useEffect(() => {
    if (!gn || gn.done) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") skipRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [gn]);

  return (
    <Ctx.Provider value={api}>
      <div className="backdrop" id="backdrop" ref={host} aria-hidden="true" />
      {children}
      {gn && (
        <section className={`genesis on${gn.done ? " done" : ""}${gn.out ? " out" : ""}`} aria-live="polite">
          <div className="gn-status">
            <div className="kicker">{gn.kicker}</div>
            <div className="gn-name">{gn.title}</div>
            <div className="gn-line">{gn.line}</div>
            <div className="bar">
              <i style={{ width: `${gn.pct}%` }} />
            </div>
          </div>
          <button type="button" className="btn sm gn-skip" aria-keyshortcuts="Escape" onClick={() => skipRef.current()}>
            {vi ? "Bỏ qua hoạt cảnh" : "Skip animation"} <kbd aria-hidden="true">Esc</kbd>
          </button>
        </section>
      )}
      <ExploreLayer describe={describeRef} />
    </Ctx.Provider>
  );
}

/**
 * Explore mode (#420): the page fades back and the learner can drag nodes into place (pinned
 * for the session) and click one to open it. Esc, G or Done returns to the page as it was.
 */
function ExploreLayer({ describe }: { describe: React.RefObject<Describe | null> }) {
  const vi = useApp().vi;
  const api = useContext(Ctx)!;
  const { engine, exploring, setExploring } = api;
  const [card, setCard] = useState<{ node: GNode; info: NodeCard; keys: boolean } | null>(null);
  const cardEl = useRef<HTMLDivElement>(null);
  const doneEl = useRef<HTMLButtonElement>(null);
  const keysEl = useRef<HTMLDivElement>(null);
  /** The node whose keyboard stand-in has focus (its ring follows the node). */
  const keyed = useRef<{ n: GNode; el: HTMLElement } | null>(null);
  const cardRef = useRef(card);
  cardRef.current = card;

  const keyFor = (id: string) => keysEl.current?.querySelector<HTMLElement>(`[data-id="${CSS.escape(id)}"]`) ?? null;
  const open = useCallback(
    (n: GNode | null, keys = false) => {
      if (!n) {
        // A card opened from the keyboard hands focus back to its node.
        const was = cardRef.current;
        setCard(null);
        engine.focusId = keyed.current?.n.id ?? null;
        engine.refocus();
        if (was?.keys) keyFor(was.node.id)?.focus({ preventScroll: true });
        return;
      }
      const info = describe.current?.(n) ?? { kicker: n.kind ?? "concept", title: n.label, actions: [] };
      engine.focusId = n.id;
      engine.refocus();
      setCard({ node: n, info, keys });
    },
    [engine, describe],
  );

  const actionTimerRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (actionTimerRef.current !== null) {
        clearTimeout(actionTimerRef.current);
        actionTimerRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (!exploring) {
      setCard(null);
      return;
    }
    // The page behind is out of reach while exploring (keyboard included) and gets its focus back after.
    const back = document.activeElement as HTMLElement | null;
    const page = document.getElementById("app");
    page?.setAttribute("inert", "");
    // Done takes focus unless the learner already moved it to a node or a card in that time.
    const t = window.setTimeout(() => {
      const now = document.activeElement;
      if (now && (keysEl.current?.contains(now) || cardEl.current?.contains(now))) return;
      doneEl.current?.focus({ preventScroll: true });
    }, 50);
    // The focused node's ring follows the node on the engine's own frames.
    const offRing = engine.onFrame(() => keyed.current && ring(engine, keyed.current));
    const bd = document.getElementById("backdrop")!;
    let drag: { n: GNode; x0: number; y0: number; moved: boolean; id: number } | null = null;
    const down = (e: PointerEvent) => {
      // One pointer owns a drag: a second touch while one node is held is ignored.
      if (drag) return;
      const n = engine.nearest(engine.fromClient(e.clientX, e.clientY));
      if (!n) return open(null);
      drag = { n, x0: e.clientX, y0: e.clientY, moved: false, id: e.pointerId };
      n.drag = { x: n.x, y: n.y };
      bd.setPointerCapture(e.pointerId);
      bd.classList.add("dragging");
      engine.heat(0.3);
    };
    const move = (e: PointerEvent) => {
      if (!drag) {
        bd.classList.toggle("over-node", !!engine.nearest(engine.fromClient(e.clientX, e.clientY)));
        return;
      }
      if (e.pointerId !== drag.id) return;
      if (Math.hypot(e.clientX - drag.x0, e.clientY - drag.y0) > 4) drag.moved = true;
      const p = engine.fromClient(e.clientX, e.clientY);
      drag.n.drag = engine.clamp(p);
      engine.heat(0.25);
    };
    const up = (e: PointerEvent) => {
      if (!drag || e.pointerId !== drag.id) return;
      const d = drag;
      drag = null;
      bd.classList.remove("dragging");
      if (d.moved && d.n.drag) d.n.pin = { ...d.n.drag };
      d.n.drag = undefined;
      if (!d.moved) open(d.n);
    };
    // The browser took the pointer away (a scroll, a system gesture): drop the drag without
    // pinning the node or opening its card; an earlier pin stays as it was.
    const cancel = (e: PointerEvent) => {
      if (!drag || e.pointerId !== drag.id) return;
      const d = drag;
      drag = null;
      bd.classList.remove("dragging");
      d.n.drag = undefined;
      engine.heat(0.3);
    };
    bd.addEventListener("pointerdown", down);
    bd.addEventListener("pointermove", move);
    bd.addEventListener("pointerup", up);
    bd.addEventListener("pointercancel", cancel);
    return () => {
      clearTimeout(t);
      offRing();
      keyed.current = null;
      page?.removeAttribute("inert");
      if (back?.isConnected && back !== document.body) back.focus({ preventScroll: true });
      bd.removeEventListener("pointerdown", down);
      bd.removeEventListener("pointermove", move);
      bd.removeEventListener("pointerup", up);
      bd.removeEventListener("pointercancel", cancel);
      // Closed mid-drag (G, Esc): pointerup will never reach `up`, so end the drag here. The node
      // returns to the simulation unpinned (only a completed drag pins) and the engine can idle.
      if (drag) {
        const d = drag;
        drag = null;
        d.n.drag = undefined;
        try {
          if (bd.hasPointerCapture?.(d.id)) bd.releasePointerCapture(d.id);
        } catch {
          /* the pointer is already gone */
        }
        engine.heat(0.3);
      }
      bd.classList.remove("dragging", "over-node");
      engine.focusId = null;
      engine.refocus();
    };
  }, [exploring, engine, open]);

  // G toggles, Esc closes the card and then explore mode.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable;
      if (e.key === "Escape" && exploring) {
        e.stopImmediatePropagation();
        if (card) open(null);
        else setExploring(false);
        return;
      }
      if ((e.key === "g" || e.key === "G") && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) {
        if (document.querySelector(".modal:not([hidden]), [role=dialog][aria-modal=true]")) return;
        if (!exploring && document.body.dataset.exploreOff === "true") return;
        e.preventDefault();
        setExploring(!exploring);
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [exploring, card, open, setExploring]);

  useEffect(() => {
    const el = cardEl.current;
    if (card?.keys && el) (el.querySelector<HTMLElement>(".gx-actions button") ?? el.querySelector<HTMLElement>("button"))?.focus({ preventScroll: true });
  }, [card]);

  // Keep the card beside its node while the graph drifts. It moves on the engine's own frames
  // (no second rAF loop that runs while the graph is idle), and its size is measured once per
  // card and on resize instead of every frame, after the graph's writes (a forced layout).
  useLayoutEffect(() => {
    const el = cardEl.current;
    if (!card || !el) return;
    let w = el.offsetWidth;
    let h = el.offsetHeight;
    let last = "";
    const place = () => {
      const p = engine.toClient(card.node);
      let x = p.x + 18;
      if (x + w > innerWidth - 16) x = p.x - w - 18;
      // Neither side has room on a narrow screen: keep the card on screen.
      x = Math.max(16, Math.min(innerWidth - w - 16, x));
      const y = Math.max(16, Math.min(innerHeight - h - 80, p.y - h / 2));
      const tf = `translate(${x.toFixed(0)}px,${y.toFixed(0)}px)`;
      if (tf !== last) el.style.transform = last = tf;
    };
    const ro =
      typeof ResizeObserver === "function"
        ? new ResizeObserver(() => {
            w = el.offsetWidth;
            h = el.offsetHeight;
            place();
          })
        : null;
    ro?.observe(el);
    place();
    const off = engine.onFrame(place);
    return () => {
      off();
      ro?.disconnect();
    };
  }, [card, engine]);

  if (!exploring) return null;
  const nameOf = (n: GNode) => {
    const info = describe.current?.(n);
    return [info?.title ?? n.label, info?.status?.label, info?.kicker].filter(Boolean).join(", ");
  };
  return (
    <>
      <div className="gx-hint" role="status">
        <span>
          {vi ? "Kéo để sắp xếp · bấm vào một nút để mở · " : "Drag to arrange · click a node to open it · "}
          <kbd>Esc</kbd> {vi ? "để quay lại" : "to go back"}
        </span>
        <button ref={doneEl} type="button" className="btn sm primary" onClick={() => setExploring(false)}>
          {vi ? "Xong" : "Done"}
        </button>
      </div>
      {/* Keyboard: Tab walks the nodes (a ring follows the focused one), Enter opens its card. */}
      <div className="gx-keys" ref={keysEl} role="group" aria-label={vi ? "Các nút của đồ thị" : "Graph nodes"}>
        {engine.nodes.map((n) => (
          <button
            key={n.id}
            type="button"
            className="gx-key"
            data-id={n.id}
            aria-label={nameOf(n)}
            onFocus={(e) => {
              keyed.current = { n, el: e.currentTarget };
              ring(engine, keyed.current);
              engine.focusId = n.id;
              engine.refocus();
            }}
            onBlur={() => {
              if (keyed.current?.n !== n) return;
              keyed.current = null;
              engine.focusId = cardRef.current?.node.id ?? null;
              engine.refocus();
            }}
            onClick={() => open(n, true)}
          />
        ))}
      </div>
      {card && (
        <div className="card gx-card" ref={cardEl} role="dialog" aria-label={card.info.title}>
          <div className="row between">
            <span className="kicker">{card.info.kicker}</span>
            <button type="button" className="icon-btn" aria-label={vi ? "Đóng" : "Close"} onClick={() => open(null)}>
              ✕
            </button>
          </div>
          <div className="gx-title">{card.info.title}</div>
          {card.info.status && (
            <span className="legend">
              <span className={`st-${card.info.status.tone}`}>
                <i className="dot" />
                {card.info.status.label}
              </span>
            </span>
          )}
          <div className="row gx-actions" style={{ marginTop: 12, gap: 8 }}>
            {card.info.actions.map((a, k) => (
              <button
                key={a.label}
                type="button"
                className={`btn sm${k === 0 ? " primary" : ""}`}
                onClick={() => {
                  setExploring(false);
                  // After explore mode has let go of the page (inert, focus restore), so an action
                  // that moves focus (Add syllabus focuses a card's button) keeps it.
                  if (actionTimerRef.current !== null) clearTimeout(actionTimerRef.current);
                  actionTimerRef.current = window.setTimeout(() => {
                    actionTimerRef.current = null;
                    a.run();
                  }, 0);
                }}
              >
                {a.label}
              </button>
            ))}
            {card.node.pin && (
              <button
                type="button"
                className="btn ghost sm"
                onClick={() => {
                  card.node.pin = undefined;
                  engine.heat(0.3);
                  open(card.node);
                }}
              >
                {vi ? "Bỏ ghim" : "Unpin"}
              </button>
            )}
          </div>
        </div>
      )}
    </>
  );
}

/** Put a node's keyboard ring (its focusable stand-in) over the node. */
function ring(engine: GraphEngine, k: { n: GNode; el: HTMLElement }) {
  const p = engine.toClient(k.n);
  const tf = `translate(${(p.x - 15).toFixed(0)}px,${(p.y - 15).toFixed(0)}px)`;
  if (k.el.style.transform !== tf) k.el.style.transform = tf;
}
