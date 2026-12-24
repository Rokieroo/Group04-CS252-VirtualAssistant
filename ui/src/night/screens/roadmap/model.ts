/**
 * Pure helpers for the course roadmap: turn a course workspace (GET /courses/{id}/workspace)
 * into weeks, exams and a week-ordered graph. No React here, so tests can call them directly.
 */
import { assessmentWeek } from "../../../api/assessmentWeek";
import type { CourseWorkspace } from "../../../api/courseWorkspace";
import type { RoadmapGraphResponse } from "../../../api/graph";
import type { Roadmap, RoadmapNode, Syllabus } from "../../../api/types";
import type { StatusTone } from "../../ui/kit";

/** Workspace stages as the server sends them; newer servers add minutes and source pages. */
export type WorkspaceStage = CourseWorkspace["stages"][number] & {
  est_minutes?: number | null;
  source_page?: number | null;
  type?: string;
};
export type Workspace = Omit<CourseWorkspace, "stages" | "assessments" | "textbooks" | "outcomes"> & {
  stages: WorkspaceStage[];
  assessments: (CourseWorkspace["assessments"][number] & { kind?: string | null; source_page?: number | null })[];
  textbooks: (CourseWorkspace["textbooks"][number] & { required?: boolean; source_page?: number | null })[];
  outcomes: (CourseWorkspace["outcomes"][number] & { source_page?: number | null })[];
};

export interface Stage {
  id: string;
  title: string;
  week: number | null;
  tone: StatusTone;
  minutes: number;
  origin: string;
  /** undefined: the server did not say, so mark-as-known is not offered. */
  known: string | null | undefined;
  mastery?: number;
  best?: number | null;
}
export interface Exam {
  id: string;
  title: string;
  week: number | null;
  weight?: number;
}
export type WeekState = "lit" | "now" | "ahead" | "exam";
export type Group =
  | { kind: "week"; n: number | null; stages: Stage[]; state: WeekState }
  | { kind: "exam"; exam: Exam };

export interface RoadmapModel {
  stages: Stage[];
  exams: Exam[];
  groups: Group[];
  edges: [string, string][];
  /** Edges of one prerequisite loop, when there is one. */
  cycle: [string, string][] | null;
  next: Stage | null;
  current: number | null;
  weekCount: number;
  lit: number;
}

/**
 * The effective tone of a stage: known first, then its stage status; a live prerequisite lock
 * hides "available"/"in progress". The knowledge graph uses the same rule (graph/model.ts).
 */
export function stageTone(status: string | null | undefined, known: unknown, locked: boolean): StatusTone {
  let tone: StatusTone;
  if (known) tone = "known";
  else
    switch (status) {
      case "mastered":
      case "verified_passed":
      case "done":
        tone = "done";
        break;
      case "in_progress":
        tone = "progress";
        break;
      case "self_marked":
        tone = "known";
        break;
      case "review_due":
      case "needs_review":
        tone = "review";
        break;
      case "locked":
        tone = "locked";
        break;
      default:
        tone = "available";
    }
  if (locked && (tone === "available" || tone === "progress")) return "locked";
  return tone;
}

/** Older responses omit resolved_week. An explicit null means unscheduled. */
const weekOf = (s: { week: number | null; resolved_week?: number | null }) => (s.resolved_week === undefined ? s.week : s.resolved_week);

/**
 * Where to go from stage `id`. `next` is an open, unfinished stage: one that builds on this one,
 * else the first along the roadmap, else one left behind; null when there is none to open.
 * `after` is what "Learn next" lists: the stages that build on this one, else the one that follows.
 * `unlocked` holds what a stage check just opened: the roadmap on screen may still say locked.
 */
export function nextStage(
  id: string,
  nodes: RoadmapNode[],
  graph: RoadmapGraphResponse | null | undefined,
  unlocked: string[] = [],
): { next: RoadmapNode | null; after: RoadmapNode[] } {
  const order = [...nodes].sort((a, b) => (weekOf(a) ?? Infinity) - (weekOf(b) ?? Infinity));
  const at = order.findIndex((n) => n.id === id);
  const later = order.slice(at + 1).filter((n) => n.type !== "milestone");
  const others = [...later, ...order.slice(0, at).filter((n) => n.type !== "milestone")];
  const childIds = new Set((graph?.edges ?? []).filter((e) => e.kind !== "covers" && e.parent_id === id).map((e) => e.child_id));
  const children = others.filter((n) => childIds.has(n.id));
  const known = new Map((graph?.nodes ?? []).map((n) => [n.id, n.known]));
  const open = (n: RoadmapNode) => unlocked.includes(n.id) || (n.status !== "locked" && !n.gate_locked);
  const finished = (n: RoadmapNode) => ["done", "known"].includes(stageTone(n.status, known.get(n.id), false));
  const next = [...children, ...others].find((n) => open(n) && !finished(n)) ?? null;
  return { next, after: children.length ? children : next && later.includes(next) ? [next] : later.slice(0, 1) };
}

/** Edges [a, b] that close a loop, or null when the prerequisites are acyclic. */
export function findCycle(edges: [string, string][]): [string, string][] | null {
  const out = new Map<string, string[]>();
  edges.forEach(([a, b]) => out.set(a, [...(out.get(a) ?? []), b]));
  const state = new Map<string, 1 | 2>();
  const stack: string[] = [];
  let found: [string, string][] | null = null;
  const visit = (n: string): boolean => {
    state.set(n, 1);
    stack.push(n);
    for (const m of out.get(n) ?? []) {
      if (state.get(m) === 1) {
        const loop = stack.slice(stack.indexOf(m));
        found = loop.map((x, i) => [x, loop[i + 1] ?? m]);
        return true;
      }
      if (!state.has(m) && visit(m)) return true;
    }
    stack.pop();
    state.set(n, 2);
    return false;
  };
  for (const [a] of edges) if (!state.has(a) && visit(a)) break;
  return found;
}

export function buildModel(
  ws: Workspace,
  { graph, roadmap }: { graph?: RoadmapGraphResponse | null; roadmap?: Roadmap | null } = {},
): RoadmapModel {
  const gNodes = new Map((graph?.nodes ?? []).map((n) => [n.id, n]));
  const rNodes = new Map((roadmap?.nodes ?? []).map((n) => [n.id, n]));
  const stages: Stage[] = ws.stages
    .filter((s) => !s.hidden && s.type !== "milestone")
    .map((s) => {
      const g = gNodes.get(s.node_id);
      const r = rNodes.get(s.node_id);
      // A workspace that omits `known` is an older server: use the graph's flag if it has one.
      const known = s.known !== undefined ? s.known : g && "known" in g ? (g.known ?? null) : undefined;
      return {
        id: s.node_id,
        title: s.title,
        week: weekOf(s),
        tone: stageTone(s.status, known, s.gate_locked),
        minutes: s.est_minutes ?? r?.est_minutes ?? r?.duration_minutes ?? g?.est_minutes ?? 60,
        origin: s.origin,
        known,
        mastery: s.mastery,
        best: s.best_test_score,
      };
    })
    .map((s, i) => ({ s, i }))
    .sort((a, b) => (a.s.week ?? Infinity) - (b.s.week ?? Infinity) || a.i - b.i)
    .map(({ s }) => s);

  const topicWeeks = stages.flatMap((s) => (s.week != null ? [s.week] : []));
  // Midterm/Final sit at resolved_week; an older server without it never lands on week 1.
  const exams: Exam[] = ws.assessments.map((a) => ({
    id: a.id,
    title: a.title,
    week: assessmentWeek({ resolved_week: a.resolved_week }, topicWeeks),
    weight: a.weight,
  }));

  const next =
    stages.find((s) => s.tone === "progress") ?? stages.find((s) => s.tone === "available") ?? stages.find((s) => s.tone === "review") ?? null;
  const current = next?.week ?? null;
  const weekCount = Math.max(0, ...topicWeeks, ...exams.map((e) => e.week ?? 0));

  const groups: Group[] = [];
  const stateOf = (n: number, list: Stage[]): WeekState =>
    n === current ? "now" : list.every((s) => s.tone === "done" || s.tone === "known" || s.tone === "review") ? "lit" : "ahead";
  for (let n = 1; n <= weekCount; n++) {
    const list = stages.filter((s) => s.week === n);
    if (list.length) groups.push({ kind: "week", n, stages: list, state: stateOf(n, list) });
    exams.filter((e) => e.week === n).forEach((exam) => groups.push({ kind: "exam", exam }));
  }
  const undated = stages.filter((s) => s.week == null);
  if (undated.length) groups.push({ kind: "week", n: null, stages: undated, state: "ahead" });
  exams.filter((e) => e.week == null).forEach((exam) => groups.push({ kind: "exam", exam }));

  const ids = new Set(stages.map((s) => s.id));
  const edges: [string, string][] = (ws.edges ?? [])
    .filter((e) => e.kind !== "covers" && ids.has(e.parent_node_id) && ids.has(e.child_node_id))
    .map((e) => [e.parent_node_id, e.child_node_id]);

  return {
    stages,
    exams,
    groups,
    edges,
    cycle: findCycle(edges),
    next,
    current,
    weekCount,
    lit: stages.filter((s) => s.tone === "done" || s.tone === "known").length,
  };
}

/** Weeks the planner flagged as overloaded (numbers only; other formats are ignored). */
export function overloadedWeeks(roadmap: unknown): number[] {
  const raw = (roadmap as { overloaded_weeks?: unknown } | null)?.overloaded_weeks;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((w) => (typeof w === "number" ? w : typeof w === "string" && /^\s*(?:w(?:eek)?\s*)?\d+\s*$/i.test(w) ? Number(w.replace(/\D/g, "")) : NaN))
    .filter((w) => Number.isInteger(w) && w > 0);
}

// ---------------------------------------------------------------- graph layout
export const COL = 168;
export const X0 = 110;
export const Y0 = 330;
export const weekX = (w: number) => X0 + (w - 1) * COL;
function rng(seed: number) {
  return () => (seed = (seed * 16807) % 2147483647) / 2147483647;
}
/** Horizontal week-ordered layout: one column per week, a little jitter so it reads as a graph. */
export function layoutH(stages: Stage[]): Record<string, { x: number; y: number }> {
  const pos: Record<string, { x: number; y: number }> = {};
  const cols = new Map<number, Stage[]>();
  stages.forEach((s) => s.week != null && cols.set(s.week, [...(cols.get(s.week) ?? []), s]));
  const r = rng(7);
  [...cols.entries()]
    .sort((a, b) => a[0] - b[0])
    .forEach(([w, arr]) => {
      const gap = arr.length > 1 ? Math.min(150, 300 / (arr.length - 1)) : 0;
      arr.forEach((s, i) => {
        const off = i - (arr.length - 1) / 2;
        pos[s.id] = { x: weekX(w) + (r() - 0.5) * 26, y: Y0 + off * gap + (r() - 0.5) * 40 };
      });
    });
  return pos;
}
export function curve(a: { x: number; y: number }, b: { x: number; y: number }) {
  const mx = (a.x + b.x) / 2;
  return `M${a.x},${a.y} C${mx},${a.y} ${mx},${b.y} ${b.x},${b.y}`;
}
/** Width of the graph's viewBox for a short course; longer courses grow past it. */
export const VB_MIN_W = 1700;
/** viewBox of the roadmap graph: the prototype's 1700×440, wider for long courses. */
export function viewBox(weekCount: number) {
  const w = Math.max(VB_MIN_W, weekX(Math.max(1, weekCount)) + COL / 2 + 130);
  return { x: 20, y: 110, w, h: 440 };
}
/** Column x and vertical stack row for each exam; co-located exams share a diamond and stack labels. */
export function examLayout(exams: Exam[], cols: number): Array<{ exam: Exam; x: number; row: number }> {
  const perX = new Map<number, number>();
  return exams.map((exam) => {
    const x = Math.max(X0, weekX(exam.week ?? cols + 1) + COL / 2);
    const row = perX.get(x) ?? 0;
    perX.set(x, row + 1);
    return { exam, x, row };
  });
}
/** Truncate cleanly on a word boundary so SVG labels never chop a word (also satisfies WCAG 2.5.3). */
export function short(t: string, n = 26): string {
  if (t.length <= n) return t;
  const cut = t.slice(0, n - 1);
  let base = cut;
  if (!/[\s\p{P}]/u.test(t[n - 1])) {
    const boundary = cut.search(/[\s/–—-][^\s/–—-]*$/);
    if (boundary > 0) base = cut.slice(0, boundary);
  }
  // Drop an unclosed "(" so visible text stays a contiguous prefix of the full accessible label.
  const open = base.lastIndexOf("(");
  if (open > base.lastIndexOf(")")) base = base.slice(0, open);
  const clean = base.replace(/[\s,;:·–—/(-]+$/, "");
  return (clean || cut.trimEnd()) + "…";
}

// ---------------------------------------------------------------- fallback workspace
type EdgeRow = { parent_id: string; child_id: string; kind: string; reason?: string };
type SyllabusLike = Partial<Syllabus> & {
  course_info?: Record<string, unknown> | null;
  textbooks?: Record<string, unknown>[];
};
/**
 * A workspace from the saved roadmap, edges and syllabus, for servers (and the recorded preview)
 * that have no workspace endpoint. Same shape as GET /courses/{id}/workspace.
 */
export function workspaceFromParts({
  courseId,
  title,
  roadmap,
  edges = [],
  syllabus,
  graph,
}: {
  courseId: string;
  title?: string;
  roadmap: Roadmap | null;
  edges?: EdgeRow[];
  syllabus?: SyllabusLike | null;
  graph?: RoadmapGraphResponse | null;
}): Workspace {
  const info = (syllabus?.course_info ?? {}) as Record<string, unknown>;
  const str = (v: unknown) => (typeof v === "string" ? v : v == null ? "" : String(v));
  const gNodes = new Map((graph?.nodes ?? []).map((n) => [n.id, n]));
  const nodes = roadmap?.nodes ?? [];
  const topics = nodes.filter((n) => n.type === "topic");
  const milestones = nodes.filter((n) => n.type === "milestone");
  const sAssess = syllabus?.assessments ?? [];
  const termStart = typeof info.term_start === "string" && info.term_start ? info.term_start : undefined;
  const topicWeeks = topics.flatMap((n) => {
    const w = n.resolved_week === undefined ? n.week : n.resolved_week;
    return w == null ? [] : [w];
  });
  // Servers without resolved_week: derive it like the backend (#412): due_week, else
  // floor((due_date - term_start) / 7) + 1 (null when term_start is null), else the week after
  // the last topic, else unscheduled. Never week 1 by default.
  const resolve = (r: number | null | undefined, dueWeek: number | null | undefined, dueDate: string | null | undefined) =>
    r !== undefined ? r : assessmentWeek({ due_week: dueWeek ?? null, due_date: dueDate ?? null }, topicWeeks, termStart);
  const assessments = milestones.length
    ? milestones.map((m) => {
        const a = sAssess.find((x) => x.name === m.title);
        return {
          id: m.id,
          title: m.title,
          // A dated milestone's own `week` can be stale after a term_start change (#408): its date wins.
          resolved_week: resolve(
            m.resolved_week !== undefined ? m.resolved_week : a?.resolved_week,
            a?.due_week ?? (a?.due_date || m.due_at ? null : m.week),
            a?.due_date ?? m.due_at,
          ),
          weight: a?.weight,
          kind: a?.kind ?? null,
          source_page: a?.source_page ?? m.source_page ?? null,
        };
      })
    : sAssess.map((a, i) => ({
        id: a.id ?? `assessment-${i}`,
        title: a.name,
        resolved_week: resolve(a.resolved_week, a.due_week, a.due_date),
        weight: a.weight,
        kind: a.kind ?? null,
        source_page: a.source_page ?? null,
      }));
  return {
    roadmap_id: roadmap?.id ?? null,
    course_info: {
      id: courseId,
      title: str(info.title) || title || roadmap?.title || "",
      code: str(info.code),
      description: str(info.description),
      credits: typeof info.credits === "number" ? info.credits : info.credits ? Number(info.credits) : null,
      term_start: (info.term_start as string | null) ?? null,
      term_end: (info.term_end as string | null) ?? null,
    },
    outcomes: (syllabus?.learning_outcomes ?? []).map((o) => ({ code: o.code, text: o.description, source_page: o.source_page ?? null })),
    textbooks: (syllabus?.textbooks ?? []).map((b, i) => ({
      id: str(b.id) || `textbook-${i}`,
      title: str(b.title),
      authors: str(b.authors ?? b.author),
      required: typeof b.required === "boolean" ? b.required : undefined,
      source_page: typeof b.source_page === "number" ? b.source_page : null,
    })),
    assessments,
    edges: edges.map((e) => ({ parent_node_id: e.parent_id, child_node_id: e.child_id, kind: e.kind, reason: e.reason })),
    stages: topics.map((n) => {
      const g = gNodes.get(n.id) as (RoadmapGraphResponse["nodes"][number] & { mastery?: number }) | undefined;
      return {
        node_id: n.id,
        title: n.title,
        week: n.week,
        resolved_week: n.resolved_week,
        mastery: g?.mastery,
        best_test_score: n.best_test_score ?? null,
        status: n.status ?? "available",
        gate_locked: Boolean(n.gate_locked),
        origin: n.origin ?? "syllabus",
        known: g ? (g.known ?? null) : undefined,
        est_minutes: n.est_minutes ?? n.duration_minutes,
        source_page: n.source_page ?? null,
      };
    }),
  };
}
