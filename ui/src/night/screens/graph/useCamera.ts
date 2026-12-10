import { useCallback, useEffect, useMemo, useRef, type RefObject } from "react";
import { bounds, type Pt } from "./model";

export type Cam = { x: number; y: number; k: number };

const ease = (t: number) => 1 - Math.pow(1 - t, 3);
const MIN = 0.3;
const MAX = 3;
const clampK = (k: number) => Math.max(MIN, Math.min(MAX, k));
const raf = (fn: FrameRequestCallback) => (typeof requestAnimationFrame === "function" ? requestAnimationFrame(fn) : (setTimeout(() => fn(performance.now()), 16) as unknown as number));
const caf = (id: number) => (typeof cancelAnimationFrame === "function" ? cancelAnimationFrame(id) : clearTimeout(id));

/**
 * Camera for the knowledge graph. It writes the viewport <g>'s transform directly (no React
 * render per frame): every move glides with an ease-out curve, the wheel eases toward a target
 * around the cursor, and a drag pans with a little inertia on release. With reduced motion every
 * move snaps.
 */
export function useCamera({
  svg,
  vp,
  canvas,
  panelWidth,
  reduce,
  ready,
}: {
  svg: RefObject<SVGSVGElement | null>;
  vp: RefObject<SVGGElement | null>;
  canvas: RefObject<HTMLDivElement | null>;
  /** Width of the canvas the side panel covers right now (0 when closed or on small screens). */
  panelWidth: () => number;
  reduce: boolean;
  /** Attach the pointer/wheel handlers once the svg is mounted. */
  ready: boolean;
}) {
  const t = useRef<Cam>({ x: 0, y: 0, k: 1 });
  const frame = useRef(0);
  const panelW = useRef(panelWidth);
  panelW.current = panelWidth;

  const size = useCallback(() => {
    const r = svg.current?.getBoundingClientRect();
    return { w: r && r.width > 0 ? r.width : 1200, h: r && r.height > 0 ? r.height : 800, left: r?.left ?? 0, top: r?.top ?? 0 };
  }, [svg]);

  const apply = useCallback(() => {
    const c = t.current;
    vp.current?.setAttribute("transform", `translate(${c.x.toFixed(2)},${c.y.toFixed(2)}) scale(${c.k.toFixed(4)})`);
  }, [vp]);

  const stop = useCallback(() => caf(frame.current), []);

  const glide = useCallback(
    (to: Cam, dur = 560) => {
      caf(frame.current);
      if (reduce || dur <= 0) {
        t.current = { ...to };
        apply();
        return;
      }
      const from = { ...t.current };
      const t0 = performance.now();
      const step = (now: number) => {
        const p = Math.min(1, (now - t0) / dur);
        const e = ease(p);
        t.current = { x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, k: from.k + (to.k - from.k) * e };
        apply();
        if (p < 1) frame.current = raf(step);
      };
      frame.current = raf(step);
    },
    [apply, reduce],
  );

  const fitT = useCallback(
    (pos: Record<string, Pt>): Cam => {
      const { w, h } = size();
      const W = w - panelW.current();
      const b = bounds(pos);
      const top = 80;
      const bot = 110;
      const k = clampK(Math.min(W / (b.x1 - b.x0), (h - top - bot) / (b.y1 - b.y0)));
      return { k, x: (W - (b.x1 - b.x0) * k) / 2 - b.x0 * k, y: top + (h - top - bot - (b.y1 - b.y0) * k) / 2 - b.y0 * k };
    },
    [size],
  );

  const fit = useCallback((pos: Record<string, Pt>, dur?: number) => glide(fitT(pos), dur), [glide, fitT]);

  /** First view: start slightly zoomed out and off to the side, then glide into the fit. */
  const intro = useCallback(
    (pos: Record<string, Pt>) => {
      const to = fitT(pos);
      if (reduce) return glide(to, 0);
      t.current = { k: to.k * 0.92, x: to.x + 30, y: to.y };
      apply();
      glide(to, 700);
    },
    [apply, fitT, glide, reduce],
  );

  const inView = useCallback(
    (p: Pt | undefined) => {
      if (!p) return true;
      const { w, h } = size();
      const c = t.current;
      const x = c.x + p.x * c.k;
      const y = c.y + p.y * c.k;
      return x > 60 && x < w - panelW.current() - 60 && y > 90 && y < h - 120;
    },
    [size],
  );

  const centerOn = useCallback(
    (p: Pt | undefined) => {
      if (!p) return;
      const { w, h } = size();
      const W = w - panelW.current();
      const k = Math.max(t.current.k, 0.6);
      glide({ k, x: W / 2 - p.x * k, y: (h - 30) / 2 - p.y * k }, 640);
    },
    [glide, size],
  );

  const zoomBy = useCallback(
    (z: number) => {
      const { w, h } = size();
      const cx = (w - panelW.current()) / 2;
      const cy = h / 2;
      const c = t.current;
      const k = clampK(c.k * z);
      const f = k / c.k;
      glide({ k, x: cx - (cx - c.x) * f, y: cy - (cy - c.y) * f }, 380);
    },
    [glide, size],
  );

  // Wheel zoom and drag-to-pan. Native listeners: the wheel one must not be passive.
  useEffect(() => {
    const el = svg.current;
    const box = canvas.current;
    if (!ready || !el) return;
    let target: Cam | null = null;
    let wheelTimer = 0;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = size();
      const mx = e.clientX - r.left;
      const my = e.clientY - r.top;
      const base = target ?? { ...t.current };
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
      const k = clampK(base.k * Math.exp(-dy * 0.0016));
      const f = k / base.k;
      target = { k, x: mx - (mx - base.x) * f, y: my - (my - base.y) * f };
      glide(target, 220);
      clearTimeout(wheelTimer);
      wheelTimer = window.setTimeout(() => (target = null), 240);
    };
    let drag: { x: number; y: number; vx: number; vy: number; lx: number; ly: number; lt: number } | null = null;
    const onDown = (e: PointerEvent) => {
      if (e.button !== 0 || (e.target as Element).closest?.(".g-node")) return;
      caf(frame.current);
      target = null;
      drag = { x: e.clientX - t.current.x, y: e.clientY - t.current.y, vx: 0, vy: 0, lx: e.clientX, ly: e.clientY, lt: performance.now() };
      box?.classList.add("drag");
      el.setPointerCapture?.(e.pointerId);
    };
    const onMove = (e: PointerEvent) => {
      if (!drag) return;
      const now = performance.now();
      const dt = Math.max(1, now - drag.lt);
      drag.vx = (e.clientX - drag.lx) / dt;
      drag.vy = (e.clientY - drag.ly) / dt;
      drag.lx = e.clientX;
      drag.ly = e.clientY;
      drag.lt = now;
      t.current = { ...t.current, x: e.clientX - drag.x, y: e.clientY - drag.y };
      apply();
    };
    const onUp = () => {
      if (!drag) return;
      const { vx, vy, lt } = drag;
      drag = null;
      box?.classList.remove("drag");
      if (!reduce && performance.now() - lt < 80 && Math.hypot(vx, vy) > 0.15)
        glide({ ...t.current, x: t.current.x + vx * 220, y: t.current.y + vy * 220 }, 520);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    el.addEventListener("pointerdown", onDown);
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onUp);
    return () => {
      clearTimeout(wheelTimer);
      el.removeEventListener("wheel", onWheel);
      el.removeEventListener("pointerdown", onDown);
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp);
      el.removeEventListener("pointercancel", onUp);
    };
  }, [ready, svg, canvas, size, glide, apply, reduce]);

  useEffect(() => () => caf(frame.current), []);

  // One stable object: effects that list the camera as a dependency must not re-run every render
  // (that cancelled a pending centre-on glide whenever anything else re-rendered).
  return useMemo(
    () => ({ t, apply, glide, fit, fitT, intro, inView, centerOn, zoomBy, stop }),
    [apply, glide, fit, fitT, intro, inView, centerOn, zoomBy, stop],
  );
}
