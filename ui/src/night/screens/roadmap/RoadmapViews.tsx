/**
 * The roadmap's two views: Weeks (collapsible week cards with [[wikilink]] stages) and Graph
 * (a horizontal, week-ordered SVG). Both panes stay rendered; switching morphs between them
 * like the prototype's rmSwitch: the outgoing pane fades in place, each concept's dot flies
 * between its week row and its graph node, edges draw in and the height eases.
 */
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode, type WheelEvent } from "react";
import { navigate } from "../../router";
import { Seg, type StatusTone } from "../../ui/kit";
import { StagePeek } from "./StagePeek";
import type { Labels } from "./labels";
import { VB_MIN_W, curve, examLayout, layoutH, short, viewBox, weekX, type Exam, type Group, type RoadmapModel, type Stage } from "./model";

export type View = "weeks" | "graph";
type Pt = { x: number; y: number };

const EASE = "cubic-bezier(.22,.8,.24,1)";
const center = (el: Element): Pt => {
  const r = el.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
};
const sel = (id: string) => (typeof CSS !== "undefined" && CSS.escape ? CSS.escape(id) : id.replace(/"/g, '\\"'));
const canAnimate = () =>
  typeof window !== "undefined" &&
  typeof Element !== "undefined" &&
  typeof Element.prototype.animate === "function" &&
  !(typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

function openStage(s: Stage) {
  if (s.tone === "locked") navigate("graph");
  else navigate("stage", s.id);
}

// ---------------------------------------------------------------- weeks
function WeekCard({
  group,
  open,
  onToggle,
  L,
  exams,
  selected,
  onPick,
}: {
  group: Group;
  open: boolean;
  onToggle: (o: boolean) => void;
  L: Labels;
  exams: Exam[];
  /** The stage whose preview is open. */
  selected?: string | null;
  /** Opens the stage's preview; a modified click still follows the link (new tab etc.). */
  onPick?: (id: string) => void;
}) {
  if (group.kind === "exam") {
    const e = group.exam;
    const prev = exams.filter((x) => x.week != null && e.week != null && x.week < e.week).map((x) => x.week as number);
    const from = prev.length ? Math.max(...prev) + 1 : 1;
    return (
      <details className="week card" data-state="exam" data-wk={e.week ?? ""} open={open} onToggle={(ev) => onToggle(ev.currentTarget.open)}>
        <summary>
          <i className="node" />
          <span className="wk">{e.week != null ? `${L.weekCap} ${e.week}` : "—"}</span>
          <span className="ttl">
            {e.title}
            {e.weight ? ` · ${e.weight}%` : ""}
          </span>
          <span className="chev" aria-hidden="true">
            ›
          </span>
        </summary>
        <div className="stage rm-exam-row">
          <span className="muted">{e.week != null ? L.coversWeeks(Math.min(from, e.week), e.week) : L.unscheduled}</span>
          <a className="btn sm" href="#review">
            {L.practise}
          </a>
        </div>
      </details>
    );
  }
  const hrs = group.stages.reduce((a, s) => a + s.minutes, 0) / 60;
  const title = short(group.stages.map((s) => s.title).join(" · "), 70);
  return (
    <details className="week card" data-wk={group.n ?? ""} data-state={group.state} open={open} onToggle={(ev) => onToggle(ev.currentTarget.open)}>
      <summary>
        <i className="node" />
        <span className="wk">{group.n != null ? `${L.weekCap} ${group.n}` : "—"}</span>
        <span className="ttl">{group.n != null ? title : L.unscheduled}</span>
        <span className="faint mono rm-wkmeta">
          {group.stages.length} · {hrs.toFixed(1)} h
        </span>
        <span className="chev" aria-hidden="true">
          ›
        </span>
      </summary>
      {group.stages.map((s) => {
        const inner = (
          <>
            <i className="dot" />
            <span className="wiki">{s.title}</span>
            <span className="meta">
              {s.tone === "review" && <span className="chip amber">{L.review}</span>}
              {s.tone === "known" && <span className="chip mint">{L.known}</span>}
              {s.origin === "user_custom" && <span className="chip lav">{L.custom}</span>}
              <span className="faint mono rm-min">{s.tone === "locked" ? L.locked : `${s.minutes} ${L.min}`}</span>
            </span>
          </>
        );
        const sel = s.id === selected ? " sel" : "";
        // A locked stage previews too: the panel says what to learn first.
        return s.tone === "locked" ? (
          <div
            key={s.id}
            className={`stage st-locked${sel}`}
            data-cid={s.id}
            aria-label={`${s.title}, ${L.status.locked}`}
            {...(onPick && {
              role: "button",
              tabIndex: 0,
              "aria-pressed": s.id === selected,
              onClick: () => onPick(s.id),
              onKeyDown: (e: KeyboardEvent) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onPick(s.id);
                }
              },
            })}
          >
            {inner}
          </div>
        ) : (
          <a
            key={s.id}
            className={`stage st-${s.tone}${sel}`}
            data-cid={s.id}
            href={`#stage/${encodeURIComponent(s.id)}`}
            aria-current={s.id === selected || undefined}
            onClick={(e) => {
              if (!onPick || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
              e.preventDefault();
              onPick(s.id);
            }}
          >
            {inner}
          </a>
        );
      })}
    </details>
  );
}

// ---------------------------------------------------------------- graph
/** Memoised: week toggles and the morph's own state changes must not re-render every node. */
export const RoadmapGraph = memo(function RoadmapGraph({
  model,
  L,
  svgRef,
  selected,
  onSelect,
  zoom = 1,
  pan = { x: 0, y: 0 },
}: {
  model: RoadmapModel;
  L: Labels;
  svgRef?: React.Ref<SVGSVGElement>;
  /** The node whose preview is open: it and its links stay lit, the rest dims. */
  selected?: string | null;
  /** Without it a node opens its stage directly. */
  onSelect?: (id: string) => void;
  zoom?: number;
  pan?: Pt;
}) {
  const { stages, edges, exams, cycle, weekCount } = model;
  const cols = Math.max(1, weekCount);
  const laid = useMemo(() => stages.map((s) => (s.week == null ? { ...s, week: cols + 1 } : s)), [stages, cols]);
  const pos = useMemo(() => layoutH(laid), [laid]);
  // Unscheduled stages and exams (e.g. a Final with no week) both sit in the extra column after the last week.
  const hasUndated = stages.some((s) => s.week == null) || exams.some((e) => e.week == null);
  const vb = viewBox(cols + (hasUndated ? 1 : 0));
  // A long course (35 weeks) shrunk to the card's width is unreadable: past the short-course
  // width it keeps a readable scale and the card scrolls sideways instead.
  const minWidth = vb.w > VB_MIN_W ? Math.round(vb.w * 0.75) : undefined;
  const examSlots = examLayout(exams, cols);
  const byId = new Map(stages.map((s) => [s.id, s]));
  const cyc = new Set((cycle ?? []).map(([a, b]) => `${a}>${b}`));
  const lit = (a: string, b: string) => {
    const A = byId.get(a)?.tone;
    return (A === "done" || A === "known") && byId.get(b)?.tone !== "locked";
  };
  const allEdges = [...edges, ...[...cyc].map((k) => k.split(">") as [string, string]).filter(([a, b]) => !edges.some((e) => e[0] === a && e[1] === b))];
  const weekNums = [...new Set(stages.flatMap((s) => (s.week != null ? [s.week] : [])))];
  const pick = (s: Stage) => (onSelect ? onSelect(s.id) : openStage(s));
  const onKey = (s: Stage) => (e: KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      pick(s);
    }
  };
  const near = new Set(selected ? [selected] : []);
  if (selected)
    allEdges.forEach(([a, b]) => {
      if (a === selected) near.add(b);
      if (b === selected) near.add(a);
    });
  const vbW = vb.w / zoom;
  const vbH = vb.h / zoom;
  const vbX = vb.x + (vb.w - vbW) / 2 - pan.x;
  const vbY = vb.y + (vb.h - vbH) / 2 - pan.y;
  return (
    <svg ref={svgRef} id="rmGraph" className={`rm-svg${selected ? " rm-focus" : ""}`} viewBox={`${vbX} ${vbY} ${vbW} ${vbH}`} style={minWidth ? { minWidth } : undefined} role="group" aria-label={L.graphLabel}>
      {weekNums.map((n) => (
        <text key={n} className="g-week" x={weekX(n) - 8} y={150}>
          W{n}
        </text>
      ))}
      {examSlots.map(({ exam: e, x, row }) => (
        <g key={e.id} className="g-milestone">
          {row === 0 && <line x1={x} x2={x} y1={190} y2={530} className="rm-exam-line" />}
          {row === 0 && <rect x={x - 8} y={170 - 8} width={16} height={16} transform={`rotate(45 ${x} ${170})`} />}
          <text x={x} y={200 + row * 14} textAnchor="middle">
            {short(e.title.toUpperCase(), 18)}
            {e.week != null ? ` · W${e.week}` : ""}
          </text>
        </g>
      ))}
      {allEdges.map(([a, b]) =>
        pos[a] && pos[b] ? (
          <path
            key={`${a}>${b}`}
            className={`g-edge${lit(a, b) ? " lit" : ""}${cyc.has(`${a}>${b}`) ? " cycle" : ""}${selected && (a === selected || b === selected) ? " hot" : ""}`}
            data-e={`${a}>${b}`}
            d={curve(pos[a], pos[b])}
          />
        ) : null,
      )}
      {laid.map((s) => {
        const p = pos[s.id];
        if (!p) return null;
        const r = s.tone === "progress" ? 9 : 7;
        return (
          <g
            key={s.id}
            className={`g-node st-${s.tone}${s.id === selected ? " sel" : selected && !near.has(s.id) ? " dim" : ""}`}
            data-id={s.id}
            data-w={s.week ?? 0}
            tabIndex={0}
            role="button"
            aria-label={`${s.title}, ${L.status[s.tone]}`}
            aria-pressed={onSelect ? s.id === selected : undefined}
            onClick={() => pick(s)}
            onKeyDown={onKey(s)}
          >
            <circle className="halo" cx={p.x} cy={p.y} r={r * 2.4} />
            <circle className="core" cx={p.x} cy={p.y} r={r} />
            <text x={p.x} y={p.y + r + 15} textAnchor="middle">
              {short(s.title, 22)}
            </text>
          </g>
        );
      })}
    </svg>
  );
});

// ---------------------------------------------------------------- views + morph
export function RoadmapViews({
  model,
  L,
  initial = "graph",
  aside,
}: {
  model: RoadmapModel;
  L: Labels;
  initial?: View;
  aside?: ReactNode;
}) {
  const [view, setView] = useState<View>(initial);
  const [leaving, setLeaving] = useState<View | null>(null);
  const [peek, setPeek] = useState<string | null>(null);
  const [peekClosing, setPeekClosing] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<Pt>({ x: 0, y: 0 });
  const drag = useRef<{ id: number; x: number; y: number; px: number; py: number; moved: boolean } | null>(null);
  const clampZoom = (z: number) => Math.min(2.5, Math.max(0.6, Math.round(z * 100) / 100));
  const resetView = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };
  const onPanDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || (e.target as Element).closest?.(".g-node")) return;
    drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, px: pan.x, py: pan.y, moved: false };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const onPanMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 4) return;
    d.moved = true;
    const boxW = svg.current?.getBoundingClientRect().width || 1;
    const vbW = svg.current?.viewBox?.baseVal?.width || 1700;
    const scale = vbW / boxW;
    setPan({ x: d.px + dx * scale, y: d.py + dy * scale });
  };
  const onPanUp = (e: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.id === e.pointerId) {
      drag.current = null;
      e.currentTarget.releasePointerCapture?.(e.pointerId);
    }
  };
  const onGraphWheel = (e: WheelEvent<HTMLDivElement>) => {
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    setZoom((z) => clampZoom(z * (e.deltaY < 0 ? 1.15 : 0.87)));
  };
  const peekTimer = useRef(0);
  const closePeek = useCallback(() => {
    const id = peek;
    if (!id) return;
    // Exit is quicker than entry; without motion it closes at once.
    setPeekClosing(true);
    peekTimer.current = window.setTimeout(() => {
      setPeek(null);
      setPeekClosing(false);
      // Focus goes back to whatever opened the preview: the graph node or the week row.
      const back = view === "graph" ? svg.current?.querySelector<SVGGElement>(`.g-node[data-id="${sel(id)}"]`) : wk.current?.querySelector<HTMLElement>(`.stage[data-cid="${sel(id)}"]`);
      back?.focus();
    }, canAnimate() ? 170 : 0);
  }, [peek, view]);
  const selectNode = useCallback(
    (id: string) => {
      if (id === peek && !peekClosing) return closePeek();
      window.clearTimeout(peekTimer.current);
      setPeekClosing(false);
      setPeek(id);
    },
    [peek, peekClosing, closePeek],
  );
  useEffect(() => () => window.clearTimeout(peekTimer.current), []);
  const peekStage = peek ? model.stages.find((s) => s.id === peek) : undefined;
  const [open, setOpen] = useState<Set<string>>(() => {
    const now = model.groups.find((g) => g.kind === "week" && g.state === "now");
    const first = model.groups.find((g) => g.kind === "week");
    const g = now ?? first;
    return new Set(g && g.kind === "week" ? [String(g.n)] : []);
  });
  const box = useRef<HTMLDivElement>(null);
  const wk = useRef<HTMLDivElement>(null);
  const gr = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const anims = useRef<Animation[]>([]);
  const timers = useRef<number[]>([]);
  const pending = useRef<{ to: View; from: Record<string, Pt>; h0: number } | null>(null);
  const run = useRef(0);

  const stopAll = useCallback(() => {
    anims.current.forEach((a) => a.cancel());
    anims.current = [];
    timers.current.forEach((t) => window.clearTimeout(t));
    timers.current = [];
    svg.current?.classList.remove("rm-morph");
  }, []);

  const keyOf = (g: Group) => (g.kind === "week" ? String(g.n) : `exam:${g.exam.id}`);

  function switchTo(to: View) {
    if (to === view) return;
    setPeek(null);
    stopAll();
    run.current++;
    if (!canAnimate() || !box.current || !wk.current || !svg.current) {
      pending.current = null;
      setLeaving(null);
      setView(to);
      return;
    }
    // Where each concept sits in the view we are leaving.
    const from: Record<string, Pt> = {};
    if (view === "weeks") {
      model.stages.forEach((s) => {
        const dot = wk.current!.querySelector<HTMLElement>(`.stage[data-cid="${sel(s.id)}"] .dot`);
        const el = dot && dot.offsetParent ? dot : wk.current!.querySelector(`.week[data-wk="${s.week ?? ""}"] .node`);
        if (el) from[s.id] = center(el);
      });
    } else {
      svg.current.querySelectorAll<SVGGElement>(".g-node").forEach((g) => {
        const c = g.querySelector("circle.core");
        if (c && g.dataset.id) from[g.dataset.id] = center(c);
      });
    }
    pending.current = { to, from, h0: box.current.offsetHeight };
    setLeaving(view);
    setView(to);
  }

  useLayoutEffect(() => {
    const p = pending.current;
    if (!p || p.to !== view || !box.current || !wk.current || !gr.current || !svg.current) return;
    pending.current = null;
    const id = run.current;
    const B = box.current, W = wk.current, G = gr.current, S = svg.current;
    const out = view === "graph" ? W : G;
    const A = (el: Element, k: Keyframe[], o: KeyframeAnimationOptions) => {
      const a = el.animate(k, o);
      anims.current.push(a);
      return a;
    };
    const later = (fn: () => void, ms: number) => timers.current.push(window.setTimeout(() => id === run.current && fn(), ms));
    const done = () => {
      stopAll();
      setLeaving(null);
    };
    // Every layout read happens before the first animation starts: reading a position after an
    // animate() call forces a style recalculation per node, which adds up on 100+ node courses.
    const h1 = B.offsetHeight;
    if (view === "graph") {
      const vbw = S.viewBox?.baseVal?.width || 1700;
      const k = S.getBoundingClientRect().width / vbw || 1;
      const nodes = [...S.querySelectorAll<SVGGElement>(".g-node")].map((g) => {
        const core = g.querySelector("circle.core");
        return { g, core, t: core ? center(core) : null };
      });
      const lens = [...S.querySelectorAll<SVGPathElement>(".g-edge")].map((e) => ({
        e,
        L: e.classList.contains("cycle") || typeof e.getTotalLength !== "function" ? null : e.getTotalLength(),
      }));
      A(out, [{ opacity: 1 }, { opacity: 0, transform: "scale(.985)" }], { duration: 260, easing: "ease-out", fill: "forwards" });
      A(B, [{ minHeight: `${p.h0}px` }, { minHeight: `${h1}px` }], { duration: 560, easing: EASE });
      S.classList.add("rm-morph");
      nodes.forEach(({ g, t }) => {
        const f = p.from[g.dataset.id ?? ""];
        const dly = 60 + (Number(g.dataset.w || 1) - 1) * 32;
        if (f && t) {
          A(g, [{ transform: `translate(${(f.x - t.x) / k}px,${(f.y - t.y) / k}px) scale(.55)`, opacity: 0.9 }, { transform: "none", opacity: 1 }], {
            duration: 720,
            delay: dly,
            easing: EASE,
            fill: "backwards",
          });
        }
        const tx = g.querySelector("text");
        if (tx) A(tx, [{ opacity: 0 }, { opacity: 1 }], { duration: 360, delay: dly + 420, fill: "backwards" });
      });
      lens.forEach(({ e, L }, i) => {
        if (L == null) {
          A(e, [{ opacity: 0 }, { opacity: 1 }], { duration: 400, delay: 620, fill: "backwards" });
          return;
        }
        A(e, [{ strokeDasharray: `${L} ${L}`, strokeDashoffset: L }, { strokeDasharray: `${L} ${L}`, strokeDashoffset: 0 }], {
          duration: 620,
          delay: 420 + i * 12,
          easing: "ease-out",
          fill: "backwards",
        });
      });
      S.querySelectorAll(".g-week, .g-milestone").forEach((el) => A(el, [{ opacity: 0 }, { opacity: 1 }], { duration: 400, delay: 520, fill: "backwards" }));
      if (G.lastElementChild) A(G.lastElementChild, [{ opacity: 0 }, { opacity: 1 }], { duration: 360, delay: 640, fill: "backwards" });
      later(done, 1500);
    } else {
      const weeks = [...W.querySelectorAll<HTMLDetailsElement>(".week")].map((w) => ({
        w,
        rows: w.open
          ? [...w.querySelectorAll<HTMLElement>(".stage")].map((r) => {
              const d = r.querySelector(".dot");
              return { r, d, t: d ? center(d) : null };
            })
          : null,
      }));
      A(out, [{ opacity: 1 }, { opacity: 0, transform: "scale(.985)" }], { duration: 260, easing: "ease-out", fill: "forwards" });
      A(B, [{ minHeight: `${p.h0}px` }, { minHeight: `${h1}px` }], { duration: 560, easing: EASE });
      weeks.forEach(({ w, rows }, i) => {
        if (rows) {
          rows.forEach(({ r, d, t }) => {
            const f = p.from[r.dataset.cid ?? ""];
            if (d && f && t) {
              A(d, [{ transform: `translate(${f.x - t.x}px,${f.y - t.y}px) scale(1.4)` }, { transform: "none" }], { duration: 680, delay: 40, easing: EASE, fill: "backwards" });
            }
            r.querySelectorAll(".wiki, .meta").forEach((x) =>
              A(x, [{ opacity: 0, transform: "translateX(-6px)" }, { opacity: 1, transform: "none" }], { duration: 360, delay: 380, easing: EASE, fill: "backwards" }),
            );
          });
          A(w, [{ borderColor: "transparent", backgroundColor: "transparent" }, {}], { duration: 500, delay: 200, fill: "backwards" });
        } else
          A(w, [{ opacity: 0, transform: "translateY(10px)" }, { opacity: 1, transform: "none" }], { duration: 420, delay: 80 + i * 34, easing: EASE, fill: "backwards" });
      });
      later(done, 900);
    }
    // Like the prototype, the faded-out pane leaves as soon as its fade ends. Waiting until `done`
    // cancelled the fade first, so the old pane flashed back at full opacity for a frame.
    later(() => setLeaving(null), 280);
  }, [view, stopAll]);

  useLayoutEffect(() => () => stopAll(), [stopAll]);

  const shown = (v: View) => view === v || leaving === v;
  return (
    <>
      <div className="row between rm-bar">
        <Seg tabs label={L.viewLabel} value={view} onChange={switchTo} options={[["graph", L.graph], ["weeks", L.weeks]] as const} />
        {aside}
      </div>
      <div className="rm-stage" ref={box}>
        <div className={`journey rm-weeks${leaving === "weeks" ? " rm-leaving" : ""}`} ref={wk} hidden={!shown("weeks")} aria-hidden={view !== "weeks" || undefined} data-pane="weeks">
          {model.groups.map((g) => (
            <WeekCard
              key={keyOf(g)}
              group={g}
              L={L}
              exams={model.exams}
              selected={peek}
              onPick={selectNode}
              open={open.has(keyOf(g))}
              onToggle={(o) =>
                setOpen((prev) => {
                  if (prev.has(keyOf(g)) === o) return prev;
                  const next = new Set(prev);
                  if (o) next.add(keyOf(g));
                  else next.delete(keyOf(g));
                  return next;
                })
              }
            />
          ))}
        </div>
        <div className={`card rm-graph${leaving === "graph" ? " rm-leaving" : ""}`} ref={gr} hidden={!shown("graph")} aria-hidden={view !== "graph" || undefined} data-pane="graph">
          <div className="rm-graph-vp" onPointerDown={onPanDown} onPointerMove={onPanMove} onPointerUp={onPanUp} onPointerCancel={onPanUp} onWheel={onGraphWheel}>
            <RoadmapGraph model={model} L={L} svgRef={svg} selected={peek} onSelect={selectNode} zoom={zoom} pan={pan} />
          </div>
          <div className="rm-legend">
            {/* The kit's Legend is English-only; K-12 learners get the Vietnamese status names. */}
            <div className="legend">
              {(Object.keys(L.status) as StatusTone[]).map((t) => (
                <span key={t} className={`st-${t}`}>
                  <i className="dot" />
                  {L.status[t]}
                </span>
              ))}
            </div>
            <div className="rm-zoom" role="group" aria-label="Zoom and pan">
              <button type="button" className="btn ghost sm" aria-label="Zoom out" onClick={() => setZoom((z) => clampZoom(z * 0.8))}>−</button>
              <button type="button" className="btn ghost sm mono" aria-label="Reset view" onClick={resetView}>{Math.round(zoom * 100)}%</button>
              <button type="button" className="btn ghost sm" aria-label="Zoom in" onClick={() => setZoom((z) => clampZoom(z * 1.25))}>+</button>
            </div>
          </div>
        </div>
      </div>
      {peekStage && (
        <StagePeek stage={peekStage} model={model} L={L} closing={peekClosing} onPick={selectNode} onClose={closePeek} />
      )}
    </>
  );
}
