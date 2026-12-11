/**
 * Preview answers for sign-in and the upload pipeline (no backend). Uploading a syllabus
 * "creates" the recorded sample course: its stored syllabus is the parse result and its
 * recorded roadmap is the generated one, so `?fresh=1` runs start → genesis → roadmap end to
 * end. A curriculum returns the program map from the pathly-v1 contract mock.
 *
 * File names can trigger the error states: "scan" → image-only PDF, "notsy" → not a syllabus,
 * "broken" → damaged file.
 */
import mock from "../../../demo-data/pathly-v1-mock.json";
import { sampleRequest } from "../../../demo/sampleRequest";
import type { Course } from "../../data/AppData";
import { isFreshPreview, previewRoute, previewState } from "../../data/preview";
import type { ProgramMap } from "./pipeline";

export const SAMPLE_COURSE = "00000000-0000-0000-0000-00000000013a";
const SAMPLE_ROADMAP = "00000000-0000-0000-0000-000000000143";
const SAMPLE_SYLLABUS = "00000000-0000-0000-0000-00000000013b";
const S = SAMPLE_COURSE.replace(/-/g, "\\-");

const recorded = async <T,>(path: string): Promise<T> => (await sampleRequest("/api/v1" + path)).json() as Promise<T>;
const fail = (status: number, detail: string) => Response.json({ detail }, { status });

/** The courses GET /courses returns in a fresh preview. */
function addPreviewCourses(list: Course[]) {
  if (!isFreshPreview()) return;
  const now = previewState.read<Course[]>("courses", []);
  previewState.write("courses", [...now, ...list.filter((c) => !now.some((x) => x.id === c.id))]);
}

previewRoute("POST", /^\/auth\/(login|register)$/, () => Response.json({ access_token: "sample-session", token_type: "bearer" }));

previewRoute("POST", /^\/courses$/, async () => {
  const all = await recorded<Course[]>("/courses");
  const course = all.find((c) => c.id === SAMPLE_COURSE)!;
  addPreviewCourses([course]);
  return Response.json(course, { status: 201 });
});

previewRoute("POST", new RegExp(`^/courses/${S}/sources$`), ({ body }) => {
  const file = body instanceof FormData ? body.get("file") : null;
  const name = file instanceof File ? file.name : "syllabus.pdf";
  if (/broken/i.test(name)) return fail(400, "invalid_file");
  return Response.json({ file_name: name, pages: 8, warning: /scan/i.test(name) ? "scanned_pdf" : null }, { status: 201 });
});

previewRoute("POST", new RegExp(`^/courses/${S}/syllabus:parse$`), async ({ body }) => {
  const req = (body && !(body instanceof FormData) ? body : {}) as { file_name?: string; text?: string };
  if (/notsy/i.test(req.file_name ?? "")) return fail(422, "not_a_syllabus");
  const saved = await recorded<{ raw_text: string }>(`/courses/${SAMPLE_COURSE}/syllabus`);
  return Response.json({
    parsed: JSON.parse(saved.raw_text),
    warnings: [],
    pages: 8,
    file_name: req.file_name ?? "Pasted content",
    status: "draft",
    source_pages: { 1: req.text ?? "CSC10014 · Problem Framing and Solution Architecture" },
  });
});

previewRoute("POST", new RegExp(`^/courses/${S}/syllabus$`), () =>
  Response.json({ id: SAMPLE_SYLLABUS, syllabus_id: SAMPLE_SYLLABUS, course_id: SAMPLE_COURSE }, { status: 201 }),
);

previewRoute("POST", new RegExp(`^/courses/${S}/roadmap:generate$`), async () =>
  Response.json(await recorded(`/roadmaps/${SAMPLE_ROADMAP}`), { status: 201 }),
);

previewRoute("POST", /^\/program-map:import$/, () => {
  const map = mock.program_map as unknown as ProgramMap;
  addPreviewCourses(
    map.courses.map((c) => ({ id: c.id, title: c.code ? `${c.code} · ${c.title}` : c.title, code: c.code ?? null, origin: "curriculum_seed", level: "university" })),
  );
  return Response.json(map, { status: 201 });
});

/** Course cards on #courses for the curriculum's courses: a small roadmap shaped by progress_pct. */
previewRoute("GET", /^\/courses\/(crs_[^/]+)\/roadmaps$/, ({ match }) => {
  const c = (mock.program_map as unknown as ProgramMap).courses.find((x) => x.id === match[1]);
  if (!c?.roadmap_id) return Response.json([]);
  const rm = c.roadmap_id;
  const done = Math.round(((c.progress_pct ?? 0) / 100) * 5);
  const nodes = Array.from({ length: 5 }, (_, i) => ({
    id: `${rm}_n${i + 1}`,
    roadmap_id: rm,
    type: "topic",
    kind: "topic",
    title: `${c.code ?? c.title} · week ${i + 1}`,
    week: i + 1,
    duration_minutes: 90,
    due_at: null,
    covers: [],
    status: i < done ? "done" : i === done ? "available" : "locked",
  }));
  return Response.json([{ id: rm, roadmap_id: rm, course_id: c.id, user_id: "u", title: c.title, created_at: "2026-11-01T00:00:00Z", nodes }]);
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
