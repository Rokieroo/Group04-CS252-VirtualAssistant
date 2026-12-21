/**
 * Preview answers for sign-in and the upload pipeline (no backend). Uploading a syllabus
 * "creates" the recorded sample course: its stored syllabus is the parse result and its
 * recorded roadmap is the generated one, so `?fresh=1` runs start → genesis → roadmap end to
 * end. A curriculum returns the program map from the pathly-v1 contract mock.
 *
 * File names can trigger the error states: "scan" → image-only PDF, "notsy" → not a syllabus,
 * "broken" → damaged file.
 */
import { call } from "../../../api/backend";
import type { RoadmapNode } from "../../../api/types";
import mock from "../../../demo-data/pathly-v1-mock.json";
import type { Course } from "../../data/AppData";
import { isFreshPreview, previewRoute, previewState, recordedRequest } from "../../data/preview";
import { previewProgramMap } from "../program/preview";
import type { ProgramMap } from "./pipeline";

// Snapshot UUIDs change when the catalog is reseeded. Curriculum IDs use the separate crs_ routes.
const S = "([0-9a-f-]{36})";
const recorded = async <T,>(path: string): Promise<T> => (await recordedRequest("/api/v1" + path)).json() as Promise<T>;
const fail = (status: number, detail: string) => Response.json({ detail }, { status });

/**
 * Courses an upload, a curriculum import or the goal gate added. GET /courses lists them in
 * every preview: alone in a fresh one, after the recorded courses otherwise.
 */
function addPreviewCourses(list: Course[]) {
  const now = previewState.read<Course[]>("courses", []);
  previewState.write("courses", [...now, ...list.filter((c) => !now.some((x) => x.id === c.id))]);
}

previewRoute("GET", /^\/courses$/, async () => {
  const added = previewState.read<Course[]>("courses", []);
  if (isFreshPreview()) return Response.json(added);
  const base = await recorded<Course[]>("/courses");
  return Response.json([...base, ...added.filter((c) => !base.some((x) => x.id === c.id))]);
});

previewRoute("POST", /^\/auth\/(login|register)$/, () => Response.json({ access_token: "sample-session", token_type: "bearer" }));

previewRoute("POST", /^\/courses$/, async () => {
  const all = await recorded<Course[]>("/courses");
  const course = all.find((c) => c.code === "CSC10014");
  if (!course) return fail(404, "course_not_found");
  addPreviewCourses([course]);
  return Response.json(course, { status: 201 });
});

previewRoute("POST", new RegExp(`^/courses/${S}/sources$`), ({ body }) => {
  const file = body instanceof FormData ? body.get("file") : null;
  const name = file instanceof File ? file.name : "syllabus.pdf";
  if (/broken/i.test(name)) return fail(400, "invalid_file");
  return Response.json({ file_name: name, pages: 8, warning: /scan/i.test(name) ? "scanned_pdf" : null }, { status: 201 });
});

previewRoute("POST", new RegExp(`^/courses/${S}/syllabus:parse$`), async ({ body, match }) => {
  const req = (body && !(body instanceof FormData) ? body : {}) as { file_name?: string; text?: string };
  if (/notsy/i.test(req.file_name ?? "")) return fail(422, "not_a_syllabus");
  const saved = await recorded<{ raw_text: string }>(`/courses/${match[1]}/syllabus`);
  return Response.json({
    parsed: JSON.parse(saved.raw_text),
    warnings: [],
    pages: 8,
    file_name: req.file_name ?? "Pasted content",
    status: "draft",
    source_pages: { 1: req.text ?? "CSC10014 · Problem Framing and Solution Architecture" },
  });
});

previewRoute("POST", new RegExp(`^/courses/${S}/syllabus$`), async ({ match }) => {
  const { id } = await recorded<{ id: string }>(`/courses/${match[1]}/syllabus`);
  return Response.json({ id, syllabus_id: id, course_id: match[1] }, { status: 201 });
});

previewRoute("POST", new RegExp(`^/courses/${S}/roadmap:generate$`), async ({ match }) => {
  const [roadmap] = await recorded<{ id: string }[]>(`/courses/${match[1]}/roadmaps`);
  if (!roadmap) return fail(404, "roadmap_not_found");
  return Response.json(await recorded(`/roadmaps/${roadmap.id}`), { status: 201 });
});
previewRoute("POST", /^\/program-map:import$/, () => {
  const map = mock.program_map as unknown as ProgramMap;
  addPreviewCourses(
    map.courses.map((c) => ({ id: c.id, title: c.code ? `${c.code} · ${c.title}` : c.title, code: c.code ?? null, origin: "curriculum_seed", level: "university" })),
  );
  return Response.json(map, { status: 201 });
});

/**
 * Course cards on #courses for the curriculum's courses: the course's current roadmap (the one
 * the programme preview generated, once it has), with the nodes its graph route serves, shaped
 * by progress_pct.
 */
previewRoute("GET", /^\/courses\/(crs_[^/]+)\/roadmaps$/, async ({ match }) => {
  const c = previewProgramMap().courses.find((x) => x.id === match[1]);
  if (!c?.roadmap_id) return Response.json([]);
  const rm = c.roadmap_id;
  const graph = await call<{ nodes: RoadmapNode[] }>(`/roadmaps/${encodeURIComponent(rm)}/graph`).catch(() => null);
  const base = graph?.nodes.length
    ? graph.nodes
    : Array.from({ length: 5 }, (_, i) => ({ id: `${rm}_n${i + 1}`, title: `${c.code || c.title} · week ${i + 1}`, week: i + 1 }));
  const done = Math.round(((c.progress_pct ?? 0) / 100) * base.length);
  const nodes = base.map((n, i) => ({
    id: n.id,
    roadmap_id: rm,
    type: "topic",
    kind: "topic",
    title: n.title,
    week: n.week ?? i + 1,
    duration_minutes: 90,
    due_at: null,
    covers: [],
    status: i < done ? "done" : i === done ? "available" : "locked",
  }));
  const created = rm.startsWith("rm_preview_") ? new Date().toISOString() : "2026-11-01T00:00:00Z";
  return Response.json([{ id: rm, roadmap_id: rm, course_id: c.id, user_id: "u", title: c.title, created_at: created, nodes }]);
});

/**
 * The self-study gate (#330): questions from the contract mock, then the mock programme map,
 * scored against the mock answer key. A goal containing "offline" shows the error state.
 */
previewRoute("POST", /^\/onboarding\/diagnostic:start$/, ({ body }) => {
  const goal = String((body as { goal_text?: string } | null)?.goal_text ?? "");
  if (/offline/i.test(goal)) return Response.json({ detail: "diagnostic_unavailable" }, { status: 503 });
  return Response.json(mock.diagnostic);
});

previewRoute("POST", /^\/onboarding\/diagnostic\/[^/]+:submit$/, ({ body }) => {
  const answers = ((body as { answers?: { question_id: string; selected_index: number | null }[] } | null)?.answers ?? []);
  const key = mock.mock_answer_key as Record<string, number>;
  const right = answers.filter((a) => key[a.question_id] === a.selected_index).length;
  const score = answers.length ? Math.round((right / answers.length) * 1000) / 10 : 0;
  const map = mock.program_map as unknown as ProgramMap;
  addPreviewCourses(
    map.courses.map((c) => ({ id: c.id, title: c.code ? `${c.code} · ${c.title}` : c.title, code: c.code ?? null, origin: "curriculum_seed", level: "university" })),
  );
  return Response.json({
    diagnostic_summary: {
      score_pct: score,
      skill_bands: [
        { area: "Programming Basics", level: score >= 50 ? "intermediate" : "basic", score_pct: score },
        { area: "Data Structures", level: "basic", score_pct: Math.max(0, score - 20) },
      ],
    },
    program_map: map,
  });
});
