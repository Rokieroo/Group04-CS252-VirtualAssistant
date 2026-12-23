/**
 * The learner's data → living-graph nodes and links (#416, #417).
 *
 * One course: a course hub, its concepts (roadmap topics) and their prerequisites. When a week
 * holds more than one concept, a small week node groups them (hub → week → concept); a week with
 * a single concept needs no extra node, the concept hangs off the hub (or its prerequisite).
 * Genesis builds the same nodes in `buildOrder` order, so the background it leaves behind is
 * exactly what the app syncs afterwards (nothing jumps or disappears when the build ends).
 */
import { courseTitle } from "../data/courseTitle";
import type { RoadmapGraphNode } from "../../api/graph";
import { toneOf } from "../screens/graph/model";
import type { GLinkInput, GNodeInput, GraphEngine, GStatus } from "./engine";
import type { GenesisOptions } from "./LivingGraph";

export interface TopicLike {
  id: string;
  title: string;
  type?: string;
  status?: string | null;
  known?: unknown;
  week?: number | null;
  resolved_week?: number | null;
  /** The saved stage status (self-marked, verified, gate lock): wins over `status`. */
  stage_status?: string | null;
  gate_locked?: boolean | null;
}

/** A concept's colour: the same effective status the roadmap and the knowledge graph page show. */
export const conceptStatus = (t: TopicLike): GStatus => toneOf(t as unknown as RoadmapGraphNode);
export interface EdgeLike {
  parent_id: string;
  child_id: string;
  kind?: string | null;
}
export interface CourseLike {
  id: string;
  title: string;
  code?: string | null;
}

export const courseHubId = (courseId: string) => "hub:" + courseId;
export const weekNodeId = (courseId: string, week: number) => `w:${courseId}:${week}`;
const short = (t: string, max = 38) => (t.length > max ? t.slice(0, max - 2) + "…" : t);

/** The course hub node (label = code, sub = title without the code prefix). */
export function courseHub(c: CourseLike): GNodeInput {
  return {
    id: courseHubId(c.id),
    kind: "hub",
    label: c.code || short(c.title),
    sub: c.code ? short(courseTitle(c)) : undefined,
    r: 7,
  };
}

/**
 * Topics ordered so every prerequisite is placed before what it unlocks, otherwise in their
 * given (week) order: each pick is the earliest remaining topic whose prerequisites are placed.
 */
export function genesisOrder<T extends { id: string }>(topics: T[], edges: EdgeLike[]) {
  const ids = new Set(topics.map((t) => t.id));
  const parents = new Map<string, string[]>();
  edges.forEach((e) => {
    if (e.kind !== "covers" && ids.has(e.parent_id) && ids.has(e.child_id) && e.parent_id !== e.child_id)
      parents.set(e.child_id, [...(parents.get(e.child_id) ?? []), e.parent_id]);
  });
  const placed = new Set<string>();
  const out: T[] = [];
  const rest = [...topics];
  while (rest.length) {
    let i = rest.findIndex((t) => (parents.get(t.id) ?? []).every((p) => placed.has(p)));
    if (i < 0) i = 0; // a loop: place it anyway
    const [t] = rest.splice(i, 1);
    placed.add(t.id);
    out.push(t);
  }
  return { order: out, parents };
}

/**
 * Nodes and links of one course's graph, in build order (hub first, each week node just before
 * its first concept). Concepts start with their real status unless `fresh` (genesis colours them
 * at the end).
 */
export function courseGraph(
  course: CourseLike,
  topicsIn: TopicLike[],
  edges: EdgeLike[],
  { vi = false, fresh = false }: { vi?: boolean; fresh?: boolean } = {},
) {
  const hub = courseHub(course);
  const topics = topicsIn.filter((n) => !n.type || n.type === "topic");
  const { order, parents } = genesisOrder(topics, edges);
  const weekOf = (t: TopicLike) => t.resolved_week ?? t.week ?? null;
  const perWeek = new Map<number, number>();
  topics.forEach((t) => {
    const w = weekOf(t);
    if (w != null) perWeek.set(w, (perWeek.get(w) ?? 0) + 1);
  });
  const nodes: GNodeInput[] = [hub];
  const links: GLinkInput[] = [];
  const weeks = new Set<number>();
  order.forEach((t) => {
    const w = weekOf(t);
    const grouped = w != null && (perWeek.get(w) ?? 0) > 1;
    if (grouped && !weeks.has(w)) {
      weeks.add(w);
      nodes.push({ id: weekNodeId(course.id, w), kind: "week", label: vi ? `Tuần ${w}` : `Week ${w}`, r: 3 });
      links.push({ source: hub.id, target: weekNodeId(course.id, w), cls: "spoke" });
    }
    nodes.push({ id: t.id, label: short(t.title), status: fresh ? "new" : conceptStatus(t) });
    const ps = parents.get(t.id) ?? [];
    ps.forEach((p) => links.push({ source: p, target: t.id }));
    if (grouped) links.push({ source: weekNodeId(course.id, w), target: t.id, cls: "week" });
    else if (!ps.length) links.push({ source: hub.id, target: t.id, cls: "spoke" });
  });
  return { nodes, links };
}

/**
 * Genesis steps: one per node, in order, each adding the node next to a neighbour already on
 * screen together with its links to the nodes placed before it.
 */
export function buildSteps(engine: GraphEngine, nodes: GNodeInput[], links: GLinkInput[]): (() => void)[] {
  const rank = new Map(nodes.map((n, i) => [n.id, i]));
  const byTarget = new Map<string, GLinkInput[]>();
  links.forEach((l) => {
    // A link is drawn with whichever end comes later.
    const later = (rank.get(l.source) ?? -1) > (rank.get(l.target) ?? -1) ? l.source : l.target;
    byTarget.set(later, [...(byTarget.get(later) ?? []), l]);
  });
  return nodes.map((n) => () => {
    const own = byTarget.get(n.id) ?? [];
    const near = own.map((l) => (l.source === n.id ? l.target : l.source)).find((id) => engine.has(id));
    engine.node(n, near);
    own.forEach((l) => engine.link(l.source, l.target, l.cls ?? ""));
  });
}

/**
 * Prepare lazy engine setup, genesis steps, and status illuminations so upload and syllabus-build
 * play the exact same construction sequence without wiping an active job before this one starts.
 */
function prepareCourseGenesis(
  engine: GraphEngine,
  course: CourseLike,
  topics: TopicLike[],
  edges: EdgeLike[],
  { vi = false }: { vi?: boolean } = {},
) {
  const { nodes, links } = courseGraph(course, topics, edges, { vi, fresh: true });
  return {
    setup: () => {
      engine.clear();
      engine.mode = "subject";
      engine.node(nodes[0]);
    },
    steps: buildSteps(engine, nodes.slice(1), links),
    after: topics.map((n) => () => engine.status(n.id, conceptStatus(n))),
  };
}

export interface CourseGenesisInput {
  engine: GraphEngine;
  course: CourseLike;
  topics: TopicLike[];
  edges: EdgeLike[];
  kicker: string;
  counts: { weeks: number; outcomes: number; assessments: number; pages?: number };
  vi?: boolean;
  onDone?: () => void;
}

/** Canonical genesis configuration shared by upload and syllabus-review course builds. */
export function courseGenesisOptions({
  engine,
  course,
  topics,
  edges,
  kicker,
  counts,
  vi = false,
  onDone,
}: CourseGenesisInput): GenesisOptions {
  const topicNodes = topics.filter((n) => !n.type || n.type === "topic");
  const { setup, steps, after } = prepareCourseGenesis(engine, course, topicNodes, edges, { vi });
  const links = edges.length;
  const lead =
    counts.pages != null
      ? [vi ? `Đọc ${counts.pages} trang` : `Reading ${counts.pages} page${counts.pages === 1 ? "" : "s"}`]
      : [];
  const lines = vi
    ? [
        ...lead,
        `Tìm thấy ${counts.weeks} tuần · ${counts.outcomes} mục tiêu · ${counts.assessments} bài kiểm tra`,
        `Dựng ${topicNodes.length} chặng`,
        `Nối ${links} điều kiện tiên quyết`,
        "Xếp các chặng vào thời gian rảnh",
      ]
    : [
        ...lead,
        `Found ${counts.weeks} weeks · ${counts.outcomes} outcomes · ${counts.assessments} assessments`,
        `Mapping ${topicNodes.length} stages`,
        `Linking ${links} prerequisites`,
        "Placing stages into your free time",
      ];
  return {
    kicker,
    title: course.title,
    lines,
    setup,
    steps,
    after,
    doneTitle: vi ? "Bản đồ môn học đã sẵn sàng" : "Your course map is ready",
    doneLine: vi ? "Đang mở lộ trình" : "Opening your roadmap",
    onDone,
  };
}
