/**
 * Knowledge graph model: pure helpers that turn roadmap graphs into what the page draws
 * (nodes with a status tone, edges, a week-ordered horizontal layout) and decide which
 * classes each node/edge wears for a given selection, search, filter and scope.
 */
import type { RoadmapGraphNode, RoadmapGraphResponse } from "../../../api/graph";
import { computeLocalSubgraph } from "../../../api/graph";
import { stageTone } from "../roadmap/model";
import type { StatusTone } from "../../ui/kit";

export type Pt = { x: number; y: number };

/** One roadmap graph, labelled with the course it belongs to. */
export interface GraphBlock {
  courseId: string;
  label: string;
  roadmapId: string;
  graph: RoadmapGraphResponse;
}

/** Extra fields the server sends that the typed graph node does not declare. */
type RawExtras = {
  mastery?: number | null;
  stage_status?: string | null;
  gate_locked?: boolean | null;
  source_page?: number | null;
  summary?: string | null;
};

export interface KNode {
  id: string;
  title: string;
  /** null: unscheduled (drawn in a column after the last week). */
  week: number | null;
  tone: StatusTone;
  milestone: boolean;
  mastery: number;
  pages: number[];
  insufficient: boolean;
  roadmapId: string;
  courseId: string;
  courseLabel: string;
  estMinutes?: number;
  dueAt?: string | null;
  summary?: string | null;
}

export interface KEdge {
  a: string;
  b: string;
  kind: string;
  roadmapId: string;
}

export interface Model {
  nodes: KNode[];
  byId: Map<string, KNode>;
  /** Every edge, including milestone "covers" links. */
  edges: KEdge[];
  /** Prerequisite links (strict + soft); covers links are not drawn. */
  drawn: KEdge[];
  pos: Record<string, Pt>;
  weekLabels: { key: string; x: number; y: number; text: string }[];
  blockLabels: { key: string; x: number; y: number; text: string }[];
}

export const COL = 190;
const ROW = 140;
const X0 = 110;

/** Park–Miller generator: the same small jitter every time, like the prototype. */
function rng(seed: number) {
  return () => (seed = (seed * 16807) % 2147483647) / 2147483647;
}

/**
 * The status tone a node is drawn with: the same effective status the roadmap shows. The saved
 * stage status (self-marked, verified, live gate lock) wins; the Task-derived `status` is the
 * fallback for older servers that do not send stage_status.
 */
export function toneOf(n: RoadmapGraphNode & RawExtras): StatusTone {
  const gated = n.stage_status === "locked" || Boolean(n.gate_locked);
  const fromStage = n.stage_status ? stageTone(n.stage_status, n.known, gated) : null;
  // A plain "available" stage status adds nothing: keep the Task's done/review/progress tone.
  if (fromStage && fromStage !== "available") return fromStage;
  return stageTone(n.status, n.known, gated);
}

/**
 * The week a node is drawn in, or null for the unscheduled column. An explicit resolved_week wins,
 * null included: a Midterm/Final the server could not date (term_start=null, #408/#412) is
 * unscheduled, never week 1 and never its possibly stale `week`. Older servers without
 * resolved_week: a topic falls back to week, then layer; a milestone to its week, else after the
 * last topic week (the contract's anti-"Final in Week 1" rule).
 */
function weekOf(n: RoadmapGraphNode, lastTopicWeek: number | null): number | null {
  const pos = (w: number | null | undefined) => (w == null ? null : Math.max(1, w));
  if (n.resolved_week !== undefined) return pos(n.resolved_week);
  if (n.type === "milestone") return pos(n.week) ?? (lastTopicWeek == null ? null : lastTopicWeek + 1);
  return pos(n.week ?? n.layer);
}

/** Build the model for one or more stacked roadmap graphs. */
export function buildModel(blocks: GraphBlock[], unscheduledLabel = "Unscheduled"): Model {
  const nodes: KNode[] = [];
  const edges: KEdge[] = [];
  const pos: Record<string, Pt> = {};
  const weekLabels: Model["weekLabels"] = [];
  const blockLabels: Model["blockLabels"] = [];
  let top = 0;
  for (const block of blocks) {
    const topicWeeks = block.graph.nodes.flatMap((n) => {
      const w = n.type === "milestone" ? null : weekOf(n, null);
      return w == null ? [] : [w];
    });
    const lastTopicWeek = topicWeeks.length ? Math.max(...topicWeeks) : null;
    const local: KNode[] = block.graph.nodes.map((raw) => {
      const n = raw as RoadmapGraphNode & RawExtras;
      const tone = toneOf(n);
      const pages = n.source_pages?.length ? n.source_pages : n.source_page ? [n.source_page] : [];
      return {
        id: n.id,
        title: n.title,
        week: weekOf(n, lastTopicWeek),
        tone,
        milestone: n.type === "milestone",
        mastery: Math.max(0, Math.min(1, n.mastery ?? (tone === "done" || tone === "known" ? 1 : 0))),
        pages,
        insufficient: n.type !== "milestone" && n.sources_status === "insufficient",
        roadmapId: block.roadmapId,
        courseId: block.courseId,
        courseLabel: block.label,
        estMinutes: n.est_minutes,
        dueAt: n.due_at,
        summary: n.summary,
      };
    });
    const ids = new Set(local.map((n) => n.id));
    for (const e of block.graph.edges)
      if (ids.has(e.parent_id) && ids.has(e.child_id) && e.parent_id !== e.child_id)
        edges.push({ a: e.parent_id, b: e.child_id, kind: e.kind, roadmapId: block.roadmapId });

    // Week columns: topics first, milestones last, spread around the block's middle row.
    const dated = local.flatMap((n) => (n.week == null ? [] : [n.week]));
    const undatedCol = (dated.length ? Math.max(...dated) : 0) + 1;
    const cols = new Map<number, KNode[]>();
    local.forEach((n) => {
      const c = n.week ?? undatedCol;
      cols.set(c, [...(cols.get(c) ?? []), n]);
    });
    const tallest = Math.max(1, ...[...cols.values()].map((c) => c.length));
    const mid = top + 90 + ((tallest - 1) * ROW) / 2 + 40;
    const r = rng(7);
    [...cols.entries()]
      .sort((a, b) => a[0] - b[0])
      .forEach(([w, arr]) => {
        arr.sort((a, b) => Number(a.milestone) - Number(b.milestone));
        arr.forEach((n, i) => {
          const off = i - (arr.length - 1) / 2;
          pos[n.id] = { x: X0 + (w - 1) * COL + (r() - 0.5) * 26, y: mid + off * ROW + (r() - 0.5) * 36 };
        });
        const undated = arr.every((n) => n.week == null);
        weekLabels.push({ key: `${block.roadmapId}-w${w}`, x: X0 + (w - 1) * COL - 8, y: top + 40, text: undated ? unscheduledLabel : `W${w}` });
      });
    if (blocks.length > 1) blockLabels.push({ key: block.roadmapId, x: 40, y: top + 12, text: block.label.toUpperCase() });
    nodes.push(...local);
    top = mid + ((tallest - 1) * ROW) / 2 + 150;
  }
  return {
    nodes,
    byId: new Map(nodes.map((n) => [n.id, n])),
    edges,
    drawn: edges.filter((e) => e.kind !== "covers"),
    pos,
    weekLabels,
    blockLabels,
  };
}

/** Horizontal S-curve from a to b. */
export function curve(a: Pt, b: Pt) {
  const mx = (a.x + b.x) / 2;
  return `M${a.x},${a.y} C${mx},${a.y} ${mx},${b.y} ${b.x},${b.y}`;
}

/** Wrap a long title into at most two short lines for the canvas (full title stays in <title>). */
export function labelLines(title: string, max = 22): string[] {
  const lines: string[] = [];
  for (const w of title.replace(/\s+/g, " ").trim().split(" ")) {
    const cur = lines[lines.length - 1];
    if (cur !== undefined && (cur + " " + w).length <= max) lines[lines.length - 1] = cur + " " + w;
    else lines.push(w);
  }
  const cut = (s: string) => (s.length > max ? s.slice(0, max - 1).trimEnd() + "…" : s);
  if (lines.length <= 2) return lines.map(cut);
  return [cut(lines[0]), lines[1].slice(0, max - 1).replace(/[,.;:\s]+$/, "") + "…"];
}

/** Links that make two nodes neighbours: prerequisite links, plus a selected milestone's covers. */
export function linkEdges(model: Model, sel: string | null): KEdge[] {
  const n = sel ? model.byId.get(sel) : undefined;
  if (!n?.milestone) return model.drawn;
  return [...model.drawn, ...model.edges.filter((e) => e.kind === "covers" && e.b === sel)];
}

/** Shortest directed path from → to as a list of [parent, child] links, or null. */
export function pathBetween(from: string, to: string, edges: { a: string; b: string }[]): [string, string][] | null {
  const prev = new Map<string, string | null>([[from, null]]);
  const q = [from];
  while (q.length) {
    const x = q.shift()!;
    if (x === to) break;
    for (const e of edges)
      if (e.a === x && !prev.has(e.b)) {
        prev.set(e.b, x);
        q.push(e.b);
      }
  }
  if (!prev.has(to)) return null;
  const path: [string, string][] = [];
  let x = to;
  while (prev.get(x) != null) {
    const p = prev.get(x)!;
    path.unshift([p, x]);
    x = p;
  }
  return path;
}

export type Scope = "course" | "all" | "local";
export type Filter = "all" | StatusTone;

export interface View {
  sel: string | null;
  q: string;
  filter: Filter;
  scope: Scope;
  k: number;
}

export interface Paint {
  dim: Set<string>;
  nb: Set<string>;
  matches: number;
}

export const matchesQuery = (n: KNode, q: string) => !q.trim() || n.title.toLocaleLowerCase().includes(q.trim().toLocaleLowerCase());

/** Which nodes are dimmed (filtered out / outside the local graph) and which neighbour the selection. */
export function paintState(model: Model, v: View): Paint {
  const dim = new Set<string>();
  let matches = 0;
  for (const n of model.nodes) {
    const ok = (v.filter === "all" || n.tone === v.filter) && matchesQuery(n, v.q);
    if (ok) matches++;
    else dim.add(n.id);
  }
  const links = linkEdges(model, v.sel);
  if (v.scope === "local" && v.sel && model.byId.has(v.sel)) {
    const near = computeLocalSubgraph(
      v.sel,
      v.k,
      "both",
      model.nodes,
      links.map((e) => ({ parent_id: e.a, child_id: e.b, kind: "strict" as const, origin: "user" as const, confidence: 1 })),
    ).nodeIds;
    model.nodes.forEach((n) => !near.has(n.id) && dim.add(n.id));
  }
  const nb = new Set<string>();
  if (v.sel)
    for (const e of links) {
      if (e.a === v.sel) nb.add(e.b);
      if (e.b === v.sel) nb.add(e.a);
    }
  return { dim, nb, matches };
}

/** The node the local graph centres on when nothing is selected: the one in progress, else the next available. */
export function defaultFocus(model: Model): string | null {
  const topics = model.nodes.filter((n) => !n.milestone);
  return (
    topics.find((n) => n.tone === "progress")?.id ??
    topics.find((n) => n.tone === "review")?.id ??
    topics.find((n) => n.tone === "available")?.id ??
    topics[0]?.id ??
    null
  );
}

/** Bounds of the drawn graph in world units. */
export function bounds(pos: Record<string, Pt>) {
  const P = Object.values(pos);
  if (!P.length) return { x0: 0, x1: 1, y0: 0, y1: 1 };
  return {
    x0: Math.min(...P.map((p) => p.x)) - 100,
    x1: Math.max(...P.map((p) => p.x)) + 110,
    y0: Math.min(...P.map((p) => p.y)) - 90,
    y1: Math.max(...P.map((p) => p.y)) + 60,
  };
}
