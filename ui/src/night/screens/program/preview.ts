/**
 * Preview answers for the programme roadmap (no backend): the program map from the pathly-v1
 * contract mock, plus the per-course calls the cards make (files, syllabus parse/confirm,
 * roadmap generation, prerequisite edits). Added materials live in previewState.
 */
import mock from "../../../demo-data/pathly-v1-mock.json";
import { previewRoute, previewState } from "../../data/preview";
import type { ProgramEdge, ProgramMap } from "./programApi";

const KEY = "program";
interface CourseExtra {
  roadmap_id?: string | null;
  syllabus?: string | null;
  confirmed?: boolean;
  files?: string[];
}
interface State {
  courses: Record<string, CourseExtra>;
  edges: ProgramEdge[] | null;
}
const BASE = mock.program_map as unknown as ProgramMap;
/** CS205 starts without a syllabus so the add-materials flow can be tried. */
const DEFAULT: State = { courses: { crs_cs205: { roadmap_id: null } }, edges: null };
const read = (): State => previewState.read<State>(KEY, DEFAULT);
const write = (s: State) => previewState.write(KEY, s);
const patch = (id: string, p: CourseExtra) => {
  const s = read();
  write({ ...s, courses: { ...s.courses, [id]: { ...s.courses[id], ...p } } });
};

/** Topic outlines for the mock courses (CS163's come from its mock workspace). */
const TOPICS: Record<string, string[]> = {
  crs_cs161: ["Variables & types", "Control flow", "Functions", "Arrays", "Recursion"],
  crs_cs162: ["Classes & objects", "Encapsulation", "Inheritance", "Polymorphism", "Design patterns"],
  crs_cs205: ["ER modelling", "Normal forms", "SQL queries", "Joins", "Indexes & B-trees", "Transactions"],
};
function topicsOf(courseId: string): string[] {
  const ws = (mock.course_workspaces as Record<string, { stages: { title: string; type: string }[] }>)[courseId];
  if (ws) return ws.stages.filter((s) => s.type === "topic").map((s) => s.title);
  return TOPICS[courseId] ?? ["Week 1 topic", "Week 2 topic", "Week 3 topic"];
}
const courseOfRoadmap = (rm: string) => {
  const s = read();
  return BASE.courses.find((c) => (s.courses[c.id]?.roadmap_id ?? c.roadmap_id) === rm)?.id;
};
function roadmapNodes(courseId: string, rm: string) {
  return topicsOf(courseId).map((title, i) => ({
    id: `${rm}_n${i + 1}`,
    roadmap_id: rm,
    type: "topic",
    kind: "topic",
    title,
    week: i + 1,
    duration_minutes: 90,
    est_minutes: 90,
    due_at: null,
    covers: [],
    status: "available",
  }));
}
function roadmapEdges(rm: string, n: number) {
  return Array.from({ length: Math.max(0, n - 1) }, (_, i) => ({
    parent_id: `${rm}_n${i + 1}`,
    child_id: `${rm}_n${i + 2}`,
    kind: "strict",
    origin: "week_order",
    confidence: 1,
    reason: "",
  }));
}

export function previewProgramMap(): ProgramMap {
  const s = read();
  return {
    ...BASE,
    courses: BASE.courses.map((c) => {
      const x = s.courses[c.id];
      return x && "roadmap_id" in x ? { ...c, roadmap_id: x.roadmap_id ?? null, progress_pct: x.roadmap_id ? c.progress_pct : 0 } : c;
    }),
    edges: s.edges ?? BASE.edges,
  };
}

const known = (id: string) => BASE.courses.some((c) => c.id === id);
const COURSE = /^\/courses\/(crs_[^/]+)/;

previewRoute("GET", /^\/program-map$/, () => Response.json(previewProgramMap()));

previewRoute("GET", new RegExp(COURSE.source + /\/sources$/.source), ({ match }) => {
  if (!known(match[1])) return undefined;
  const x = read().courses[match[1]] ?? {};
  const rows = [
    ...(x.syllabus ? [{ id: `${match[1]}-syl`, file_name: x.syllabus, page: 1, kind: "syllabus", text: "" }] : []),
    ...(x.files ?? []).map((f, i) => ({ id: `${match[1]}-f${i}`, file_name: f, page: 1, kind: "material", text: "" })),
  ];
  return Response.json(rows);
});

previewRoute("POST", new RegExp(COURSE.source + /\/sources$/.source), ({ match, body }) => {
  if (!known(match[1]) || !(body instanceof FormData)) return undefined;
  const file = body.get("file");
  const name = file instanceof File ? file.name : "file.pdf";
  const kind = body.get("kind") === "syllabus" ? "syllabus" : "material";
  const x = read().courses[match[1]] ?? {};
  if (kind === "syllabus") patch(match[1], { syllabus: name, confirmed: false });
  else patch(match[1], { files: [...(x.files ?? []).filter((f) => f !== name), name] });
  return Response.json({ file_name: name, pages: 1, kind, status: "processed", warning: null }, { status: 201 });
});

previewRoute("POST", new RegExp(COURSE.source + /\/syllabus:parse$/.source), ({ match, body }) => {
  if (!known(match[1])) return undefined;
  const topics = topicsOf(match[1]);
  const name = (body && !(body instanceof FormData) && typeof body.file_name === "string" && body.file_name) || "syllabus.pdf";
  if (!read().courses[match[1]]?.syllabus) patch(match[1], { syllabus: name });
  return Response.json({
    parsed: {
      course: {},
      outcomes: [{ code: "CLO1", text: `Apply the core ideas of ${topics[0]}.`, source_page: 1 }],
      weeks: topics.map((t, i) => ({ week: i + 1, topics: [t], source_page: 1 })),
      assessments: [{ title: "Final exam", weight: 100, due_week: topics.length, source_page: 1 }],
      textbooks: [],
    },
    warnings: [],
    pages: 1,
    file_name: name,
    status: "draft",
    source_pages: { 1: topics.join("\n") },
  });
});

previewRoute("GET", new RegExp(COURSE.source + /\/syllabus$/.source), ({ match }) => {
  if (!known(match[1])) return undefined;
  return read().courses[match[1]]?.confirmed
    ? Response.json({ id: `syl_${match[1]}`, syllabus_id: `syl_${match[1]}`, course_id: match[1], raw_text: "{}", created_at: new Date().toISOString(), learning_outcomes: [], assessments: [] })
    : Response.json({ detail: "Syllabus not found" }, { status: 404 });
});

previewRoute("POST", new RegExp(COURSE.source + /\/syllabus$/.source), ({ match }) => {
  if (!known(match[1])) return undefined;
  patch(match[1], { confirmed: true });
  return Response.json(
    { id: `syl_${match[1]}`, syllabus_id: `syl_${match[1]}`, course_id: match[1], raw_text: "{}", created_at: new Date().toISOString(), learning_outcomes: [], assessments: [] },
    { status: 201 },
  );
});

previewRoute("POST", new RegExp(COURSE.source + /\/roadmap:generate$/.source), ({ match }) => {
  if (!known(match[1])) return undefined;
  const rm = `rm_preview_${match[1]}`;
  patch(match[1], { roadmap_id: rm });
  const now = new Date().toISOString();
  return Response.json(
    { id: rm, roadmap_id: rm, course_id: match[1], user_id: "preview", title: "Roadmap", created_at: now, nodes: roadmapNodes(match[1], rm) },
    { status: 201 },
  );
});

previewRoute("GET", /^\/roadmaps\/(rm_[^/]+)\/edges$/, ({ match }) => {
  const c = courseOfRoadmap(match[1]);
  return c ? Response.json(roadmapEdges(match[1], topicsOf(c).length)) : undefined;
});

previewRoute("GET", /^\/roadmaps\/(rm_[^/]+)\/graph$/, ({ match }) => {
  const c = courseOfRoadmap(match[1]);
  if (!c) return undefined;
  const nodes = roadmapNodes(c, match[1]);
  const edges = roadmapEdges(match[1], nodes.length).map((e) => ({ parent: e.parent_id, child: e.child_id, kind: e.kind, origin: e.origin, confidence: 1, reason: "" }));
  return Response.json({ nodes, edges });
});

function edges(): ProgramEdge[] {
  return read().edges ?? BASE.edges;
}
function reaches(from: string, to: string, list: ProgramEdge[]): boolean {
  const seen = new Set<string>();
  const stack = [from];
  while (stack.length) {
    const cur = stack.pop()!;
    if (cur === to) return true;
    if (seen.has(cur)) continue;
    seen.add(cur);
    list.filter((e) => e.parent_course_id === cur).forEach((e) => stack.push(e.child_course_id));
  }
  return false;
}

previewRoute("POST", new RegExp(COURSE.source + /\/prereqs$/.source), ({ match, body }) => {
  const child = match[1];
  const parent = body && !(body instanceof FormData) ? String(body.parent_course_id ?? "") : "";
  if (!known(child) || !known(parent)) return Response.json({ detail: "Course not found" }, { status: 404 });
  const list = edges();
  if (parent === child || reaches(child, parent, list))
    return Response.json({ detail: { error: "dependency_cycle", cycle: [child, parent] } }, { status: 409 });
  const edge: ProgramEdge = { parent_course_id: parent, child_course_id: child, origin: "user", reason: String((body as Record<string, unknown>).reason ?? "") || "Added by you." };
  if (!list.some((e) => e.parent_course_id === parent && e.child_course_id === child)) write({ ...read(), edges: [...list, edge] });
  return Response.json({ id: `${parent}>${child}`, ...edge, confidence: 1 }, { status: 201 });
});

previewRoute("DELETE", new RegExp(COURSE.source + /\/prereqs\/([^/]+)$/.source), ({ match }) => {
  const list = edges();
  const next = list.filter((e) => !(e.child_course_id === match[1] && e.parent_course_id === decodeURIComponent(match[2])));
  if (next.length === list.length) return Response.json({ detail: "Course prerequisite not found" }, { status: 404 });
  write({ ...read(), edges: next });
  return new Response(null, { status: 204 });
});

previewRoute("POST", /^\/program-map\/prereqs:propose$/, () => {
  const list = edges();
  const proposal: ProgramEdge = {
    parent_course_id: "crs_cs162",
    child_course_id: "crs_cs205",
    origin: "llm_inferred",
    reason: "Modelling objects and their relationships prepares you for entity-relationship design.",
  };
  const fresh = !list.some((e) => e.parent_course_id === proposal.parent_course_id && e.child_course_id === proposal.child_course_id);
  if (fresh) write({ ...read(), edges: [...list, proposal] });
  return Response.json({ created_count: fresh ? 1 : 0, provider: "offline", fallback_reason: "not_configured", edges: fresh ? [proposal] : [] });
});
