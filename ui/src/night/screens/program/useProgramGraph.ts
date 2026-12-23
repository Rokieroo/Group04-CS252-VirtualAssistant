/**
 * The background graph on the programme roadmap: a programme hub, one node per course
 * (needs / ready / built), "pre" links between courses, and the topics of mapped courses
 * sprouting around their course node. This screen owns the background (NightApp does not
 * sync it on #program) and registers how explore mode describes these nodes.
 */
import { useCallback, useEffect, useRef } from "react";
import type { GLinkInput, GNodeInput, GraphEngine } from "../../graph/engine";
import { useLivingGraph, type Describe } from "../../graph/LivingGraph";
import { courseName, type CourseState, type Labels } from "./model";
import type { ProgramCourse, ProgramMap, Sprout } from "./programApi";

export const HUB_ID = "prog";
export const courseNodeId = (courseId: string) => "c:" + courseId;
export const topicNodeId = (courseId: string, topicId: string) => `t:${courseId}:${topicId}`;
/** Keep the background readable: at most this many topics per course. */
const MAX_SPROUT = 24;
const STACK_FROM_TOPICS = 5;
const short = (s: string) => (s.length > 34 ? s.slice(0, 32) + "…" : s);

function sproutGraph(courseId: string, sprout: Sprout) {
  const topics = sprout.topics.slice(0, MAX_SPROUT);
  const ids = new Set(topics.map((t) => t.id));
  const hasParent = new Set<string>();
  const links: GLinkInput[] = [];
  sprout.links.forEach((l) => {
    if (!ids.has(l.parent) || !ids.has(l.child)) return;
    links.push({ source: topicNodeId(courseId, l.parent), target: topicNodeId(courseId, l.child) });
    hasParent.add(l.child);
  });
  topics
    .filter((t) => !hasParent.has(t.id))
    .forEach((t) => links.unshift({ source: courseNodeId(courseId), target: topicNodeId(courseId, t.id) }));
  const nodes: GNodeInput[] = topics.map((t) => ({ id: topicNodeId(courseId, t.id), label: short(t.title), status: "new", r: 3.5 }));
  return { nodes, links };
}

/** Steps that grow one course's topics next to its node, in link order (for genesis). */
export function sproutSteps(engine: GraphEngine, courseId: string, sprout: Sprout): (() => void)[] {
  const { nodes, links } = sproutGraph(courseId, sprout);
  const parentOf = new Map<string, string>();
  links.forEach((l) => !parentOf.has(l.target) && parentOf.set(l.target, l.source));
  return nodes.map((n) => () => {
    engine.node(n, parentOf.get(n.id) ?? courseNodeId(courseId));
    links.filter((l) => l.target === n.id).forEach((l) => engine.link(l.source, l.target, l.cls ?? ""));
  });
}

export function programGraph(
  map: ProgramMap,
  states: Record<string, CourseState>,
  sprouts: Record<string, Sprout>,
  hubLabel: string,
  vi = false,
) {
  const n = map.courses.length;
  const sub = vi ? `${n} môn` : `${n} course${n === 1 ? "" : "s"}`;
  const nodes: GNodeInput[] = [{ id: HUB_ID, kind: "hub", island: "kingdom", label: hubLabel, sub, r: 7 }];
  const links: GLinkInput[] = [];
  const ids = new Set(map.courses.map((c) => c.id));
  map.courses.forEach((c) => {
    const count = sprouts[c.id]?.topics.length ?? 0;
    const island = c.status === "locked" ? "lock" : count >= STACK_FROM_TOPICS ? "stack" : "open";
    nodes.push({ id: courseNodeId(c.id), kind: "course", island, label: courseName(c), sub: c.code ? short(c.title) : undefined, r: 7, status: states[c.id] ?? "needs" });
    links.push({ source: HUB_ID, target: courseNodeId(c.id), cls: "spoke" });
  });
  map.edges.forEach((e) => {
    if (ids.has(e.parent_course_id) && ids.has(e.child_course_id))
      links.push({ source: courseNodeId(e.parent_course_id), target: courseNodeId(e.child_course_id), cls: "pre" });
  });
  map.courses.forEach((c) => {
    const s = sprouts[c.id];
    if (!s || states[c.id] !== "built") return;
    const g = sproutGraph(c.id, s);
    nodes.push(...g.nodes);
    links.push(...g.links);
  });
  return { nodes, links };
}

export function useProgramGraph({
  map,
  states,
  sprouts,
  t,
  vi,
  onOpen,
  onAddMaterials,
  onShow,
}: {
  map: ProgramMap | undefined;
  states: Record<string, CourseState>;
  sprouts: Record<string, Sprout>;
  t: Labels;
  vi: boolean;
  onOpen: (c: ProgramCourse) => void;
  onAddMaterials: (c: ProgramCourse) => void;
  /** Open a mapped course's stage or knowledge graph (explore mode's card). */
  onShow?: (c: ProgramCourse, route: "stage" | "graph", nodeId?: string) => void;
}) {
  const graph = useLivingGraph();
  const { engine, building, setDescribe, focus } = graph;
  const hubLabel = vi ? "Chương trình của bạn" : "Your programme";

  useEffect(() => {
    if (!map || building) return;
    const { nodes, links } = programGraph(map, states, sprouts, hubLabel, vi);
    engine.sync(nodes, links, "curriculum");
  }, [map, states, sprouts, building, engine, hubLabel, vi]);

  // Clear the highlight when leaving the page.
  useEffect(() => () => focus(null), [focus]);

  const ref = useRef({ map, states, sprouts, hubLabel, vi, t, onOpen, onAddMaterials, onShow });
  ref.current = { map, states, sprouts, hubLabel, vi, t, onOpen, onAddMaterials, onShow };
  const syncNow = useCallback(() => {
    const { map: m, states: st, sprouts: sp, hubLabel: hl, vi: isVi } = ref.current;
    if (!m) return;
    const { nodes, links } = programGraph(m, st, sp, hl, isVi);
    engine.sync(nodes, links, "curriculum");
  }, [engine]);
  useEffect(() => {
    const describe: Describe = (n) => {
      const { map: m, states: st, t: tt, onOpen: open, onAddMaterials: add, onShow: show } = ref.current;
      if (!m) return null;
      if (n.id === HUB_ID)
        return { kicker: vi ? "Chương trình" : "Programme", title: `${n.label} · ${n.sub ?? ""}`.replace(/ · $/, ""), actions: [] };
      const courseId = n.id.startsWith("c:") ? n.id.slice(2) : n.id.startsWith("t:") ? n.id.split(":")[1] : null;
      const c = courseId ? m.courses.find((x) => x.id === courseId) : undefined;
      if (!c) return null;
      const s = st[c.id] ?? "needs";
      const actions =
        s === "built"
          ? [{ label: tt.open, run: () => open(c) }, { label: tt.upload, run: () => add(c) }]
          : [{ label: s === "needs" ? tt.addSyllabus : tt.upload, run: () => add(c) }];
      const full = vi ? "Xem trong đồ thị đầy đủ" : "View in full graph";
      if (n.kind === "course")
        return {
          kicker: `${courseName(c)} · ${vi ? "môn học" : "course"}`,
          title: c.title,
          status: { label: tt.state[s], tone: s },
          actions: s === "built" && show ? [actions[0], { label: full, run: () => show(c, "graph") }] : actions,
        };
      // A topic of a mapped course: open its stage, or find it in the course's knowledge graph.
      const topicId = n.id.split(":").slice(2).join(":");
      return {
        kicker: `${courseName(c)} · ${vi ? "chủ đề" : "topic"}`,
        title: n.label,
        actions:
          s === "built" && show && topicId
            ? [
                { label: vi ? "Mở chặng" : "Open stage", run: () => show(c, "stage", topicId) },
                { label: full, run: () => show(c, "graph", topicId) },
              ]
            : actions.slice(0, 1),
      };
    };
    // NightApp re-registers its own describer after every graph change; ours goes in after it.
    setDescribe(describe);
    const id = window.setTimeout(() => setDescribe(describe), 0);
    return () => window.clearTimeout(id);
  }, [graph, setDescribe, vi]);

  return { ...graph, syncNow };
}
