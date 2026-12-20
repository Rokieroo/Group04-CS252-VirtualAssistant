import { memo, useRef, type KeyboardEvent, type RefObject } from "react";
import { curve, labelLines, type Model } from "./model";

/**
 * The graph drawing. It renders only when the graph itself (or a refused loop) changes:
 * selection, search, filter and scope are applied afterwards as classes on these same
 * elements (see paintGraph), so the CSS transitions animate every change in place.
 */
export const GraphSvg = memo(function GraphSvg({
  model,
  cycle,
  svgRef,
  vpRef,
  onPick,
  statusText,
  reduce,
  label,
}: {
  model: Model;
  /** A refused prerequisite loop, as [parent, child] links, drawn in red. */
  cycle: [string, string][] | null;
  svgRef: RefObject<SVGSVGElement | null>;
  vpRef: RefObject<SVGGElement | null>;
  onPick: (id: string) => void;
  statusText: (id: string) => string;
  reduce: boolean;
  label: string;
}) {
  const { pos, byId } = model;
  // Zoom can shrink a node below a fingertip. Keep the surrounding canvas pannable
  // and resolve only stationary taps to the nearest centre in screen pixels.
  const tap = useRef<{ id: number; x: number; y: number } | null>(null);
  const cyc = new Set((cycle ?? []).map(([a, b]) => `${a}>${b}`));
  const drawnKeys = new Set(model.drawn.map((e) => `${e.a}>${e.b}`));
  const lit = (a: string, b: string) => {
    const pa = byId.get(a)?.tone;
    return (pa === "done" || pa === "known") && byId.get(b)?.tone !== "locked";
  };
  const key = (id: string) => (e: KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onPick(id);
    }
  };
  return (
    <svg
      ref={svgRef}
      className="kg-svg"
      role="group"
      aria-label={label}
      onPointerDown={(e) => {
        tap.current = e.isPrimary && e.button === 0 && !(e.target as Element).closest(".g-node")
          ? { id: e.pointerId, x: e.clientX, y: e.clientY } : null;
      }}
      onPointerMove={(e) => {
        const start = tap.current;
        if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 4) tap.current = null;
      }}
      onPointerCancel={() => { tap.current = null; }}
      onPointerUp={(e) => {
        const start = tap.current;
        tap.current = null;
        if (!start || start.id !== e.pointerId || Math.hypot(e.clientX - start.x, e.clientY - start.y) > 4) return;
        const matrix = vpRef.current?.getScreenCTM();
        if (!matrix) return;
        let distance = e.pointerType === "mouse" ? 12 : 22;
        let nearest: string | undefined;
        for (const { id } of model.nodes) {
          const p = pos[id];
          if (!p) continue;
          const dx = matrix.a * p.x + matrix.c * p.y + matrix.e - e.clientX;
          const dy = matrix.b * p.x + matrix.d * p.y + matrix.f - e.clientY;
          const d = Math.hypot(dx, dy);
          if (d <= distance) {
            nearest = id;
            distance = d;
          }
        }
        if (nearest) onPick(nearest);
      }}
    >
      <g ref={vpRef} className="kg-vp">
        {model.blockLabels.map((l) => (
          <text key={l.key} className="g-week kg-block" x={l.x} y={l.y}>
            {l.text}
          </text>
        ))}
        {model.weekLabels.map((l) => (
          <text key={l.key} className="g-week" x={l.x} y={l.y} aria-hidden="true">
            {l.text}
          </text>
        ))}
        <g className="kg-edges" aria-hidden="true">
          {model.drawn.map((e) => {
            const a = pos[e.a];
            const b = pos[e.b];
            if (!a || !b) return null;
            const k = `${e.a}>${e.b}`;
            return (
              <path
                key={k}
                data-e={k}
                className={`g-edge${lit(e.a, e.b) ? " lit" : ""}${e.kind === "soft" ? " soft" : ""}${cyc.has(k) ? " cycle" : ""}`}
                d={curve(a, b)}
              />
            );
          })}
          {[...cyc]
            .filter((k) => !drawnKeys.has(k))
            .map((k) => {
              const [a, b] = k.split(">");
              return pos[a] && pos[b] ? <path key={"c" + k} className="g-edge cycle kg-would-be" data-cycle={k} d={curve(pos[a], pos[b])} /> : null;
            })}
        </g>
        {model.nodes.map((n) => {
          const p = pos[n.id];
          if (!p) return null;
          const r = n.tone === "progress" ? 9 : 7;
          const lines = labelLines(n.title);
          return (
            <g
              key={n.id}
              data-id={n.id}
              className={`g-node st-${n.tone}${n.milestone ? " g-milestone" : ""}${n.insufficient ? " insufficient" : ""}`}
              tabIndex={0}
              role="button"
              aria-label={`${n.title}, ${statusText(n.id)}`}
              onClick={() => onPick(n.id)}
              onKeyDown={key(n.id)}
            >
              <title>{n.title}</title>
              <circle className="halo" cx={p.x} cy={p.y} r={r * 2.4} />
              {n.milestone ? (
                <rect className="core" x={p.x - 8} y={p.y - 8} width={16} height={16} transform={`rotate(45 ${p.x} ${p.y})`} />
              ) : (
                <circle className="core" cx={p.x} cy={p.y} r={r} />
              )}
              {n.tone === "progress" && !reduce && (
                <circle className="kg-pulse" cx={p.x} cy={p.y} r={r + 6} fill="none" stroke="var(--progress)" strokeOpacity=".35">
                  <animate attributeName="r" values={`${r + 3};${r + 10};${r + 3}`} dur="2.4s" repeatCount="indefinite" />
                  <animate attributeName="stroke-opacity" values=".5;0;.5" dur="2.4s" repeatCount="indefinite" />
                </circle>
              )}
              <text x={p.x} y={p.y + r + 16} textAnchor="middle">
                {lines.map((l, i) => (
                  <tspan key={i} x={p.x} dy={i ? 14 : 0}>
                    {l}
                  </tspan>
                ))}
              </text>
            </g>
          );
        })}
      </g>
    </svg>
  );
});

/** Apply selection/dim classes in place: no React render, the CSS transitions do the fades. */
export function paintGraph(vp: SVGGElement | null, sel: string | null, dim: Set<string>, nb: Set<string>) {
  if (!vp) return;
  vp.querySelectorAll<SVGGElement>(".g-node").forEach((g) => {
    const id = g.dataset.id ?? "";
    const isSel = id === sel;
    g.classList.toggle("sel", isSel);
    g.classList.toggle("dim", dim.has(id));
    g.classList.toggle("nb", nb.has(id));
    g.classList.toggle("quiet", !!sel && !isSel && !nb.has(id) && !dim.has(id));
    if (isSel) g.setAttribute("aria-pressed", "true");
    else g.removeAttribute("aria-pressed");
  });
  vp.querySelectorAll<SVGPathElement>(".g-edge").forEach((e) => {
    const [a, b] = (e.dataset.e ?? e.dataset.cycle ?? ">").split(">");
    const hot = !!sel && (a === sel || b === sel);
    const off = dim.has(a) || dim.has(b);
    e.classList.toggle("hot", hot);
    e.classList.toggle("dim", off);
    e.classList.toggle("quiet", !!sel && !hot && !off);
  });
}
