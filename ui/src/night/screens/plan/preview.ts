/**
 * Preview-only answers (no backend) for the Schedule and Library screens: own tasks, a simple
 * replan, check-ins, course insights and material uploads for the recorded sample course.
 * The recording has GET /tasks, /schedule … but no writes; these keep writes in sessionStorage.
 */
import type { Entry, Plan, Task, Window as FreeWindow } from "../../../api";
import { call } from "../../../api/backend";
import type { Roadmap } from "../../../api/types";
import { previewRoute, previewState, recordedRequest } from "../../data/preview";
import { BUILTIN_PREPARED_ID, readEnrollment, writeEnrollment } from "./api";

const TASKS = "plan.tasks";
const ENTRIES = "plan.entries";
const WINDOWS = "plan.windows";
const UPLOADS = "plan.uploads";
const tasks = () => previewState.read<Task[]>(TASKS, []);
const entries = () => previewState.read<Entry[]>(ENTRIES, []);
const windows = () => previewState.read<FreeWindow[]>(WINDOWS, []);
const uid = () => (globalThis.crypto?.randomUUID?.() ?? `p-${Date.now()}-${Math.random().toString(16).slice(2)}`);
const recorded = async <T>(url: URL, path: string): Promise<T | null> => {
  const res = await recordedRequest(new URL("/api/v1" + path, url).toString());
  return res.ok ? ((await res.json()) as T) : null;
};

previewRoute("GET", /^\/tasks$/, () => Response.json(tasks()));
previewRoute("POST", /^\/tasks$/, ({ body }) => {
  if (!body || body instanceof FormData) return undefined;
  const task: Task = {
    id: uid(),
    owner_id: "preview",
    assignee_id: "preview",
    goal_id: (body.goal_id as string | null) ?? null,
    team_id: null,
    title: String(body.title ?? ""),
    description: "",
    duration_minutes: Number(body.duration_minutes) || 45,
    completed_minutes: 0,
    priority: Number(body.priority) || 2,
    due_at: String(body.due_at ?? new Date().toISOString()),
    status: "pending",
  };
  previewState.write(TASKS, [...tasks(), task]);
  return Response.json(task, { status: 201 });
});
previewRoute("PATCH", /^\/tasks\/([^/]+)$/, ({ match, body }) => {
  if (!body || body instanceof FormData) return undefined;
  const list = tasks();
  const task = list.find((t) => t.id === match[1]);
  if (!task) return Response.json({ detail: "not_found" }, { status: 404 });
  const next = { ...task, ...body } as Task;
  previewState.write(TASKS, list.map((t) => (t === task ? next : t)));
  return Response.json(next);
});

previewRoute("GET", /^\/schedule$/, () => Response.json(entries()));
previewRoute("GET", /^\/availability$/, () => Response.json(windows()));
previewRoute("PUT", /^\/availability$/, ({ body }) => {
  if (!body || body instanceof FormData || !Array.isArray(body.windows)) return undefined;
  const next: FreeWindow[] = (body.windows as { starts_at: string; ends_at: string }[]).map((w) => ({
    id: uid(),
    starts_at: String(w.starts_at),
    ends_at: String(w.ends_at),
  }));
  previewState.write(WINDOWS, next);
  const now = Date.now();
  if (!body.keep_sessions) previewState.write(ENTRIES, entries().filter((e) => e.status !== "planned" || Date.parse(e.starts_at) < now));
  return Response.json(next);
});

const previewPreparedCourse = (enrolled: boolean) => ({ id: BUILTIN_PREPARED_ID, title: "Getting Started", lessons: [], enrolled });
previewRoute("GET", /^\/prepared-courses$/, () => Response.json([previewPreparedCourse(readEnrollment())]));
const setEnrollment = (enrolled: boolean) => ({ match }: { match: RegExpMatchArray }) => {
  if (decodeURIComponent(match[1]) !== BUILTIN_PREPARED_ID) return notFound();
  try {
    writeEnrollment(enrolled);
    return Response.json(previewPreparedCourse(enrolled));
  } catch {
    return Response.json({ detail: "Could not save enrollment in this browser." }, { status: 500 });
  }
};
previewRoute("PUT", /^\/prepared-courses\/([^/]+)\/enrollment$/, setEnrollment(true));
previewRoute("DELETE", /^\/prepared-courses\/([^/]+)\/enrollment$/, setEnrollment(false));

/** Place each pending task's remaining minutes at 19:00 on the following days. */
previewRoute("POST", /^\/schedule\/replan$/, ({ body }) => {
  if (!body || body instanceof FormData) return undefined;
  const now = Date.now();
  const start = Math.max(now, Date.parse(String(body.starts_at)));
  const end = Date.parse(String(body.ends_at));
  const max = Number(body.max_session_minutes) || 60;
  const daily = Number(body.daily_limit_minutes) || 180;
  const kept = entries().filter((e) => e.status !== "planned" || Date.parse(e.starts_at) < now);
  const expired = entries().filter((e) => e.status === "planned" && Date.parse(e.ends_at) < now).length;
  const plan: Plan = { committed: Boolean(body.commit), expired_sessions: expired, entries: [], unscheduled: [] };
  // 19:00 for the sample learner (Asia/Ho_Chi_Minh, UTC+7).
  const day = new Date(start);
  day.setUTCHours(12, 0, 0, 0);
  if (day.getTime() < start) day.setDate(day.getDate() + 1);
  const used = new Map<string, number>();
  for (const task of tasks().filter((t) => t.status === "pending" || t.status === "in_progress")) {
    let left = task.duration_minutes - task.completed_minutes;
    let cursor = new Date(day);
    while (left > 0 && cursor.getTime() < end) {
      const key = cursor.toDateString();
      const room = daily - (used.get(key) ?? 0);
      if (room > 0) {
        const len = Math.min(max, left, room);
        const at = new Date(cursor.getTime() + (used.get(key) ?? 0) * 60_000);
        plan.entries.push({ task_id: task.id, starts_at: at.toISOString(), ends_at: new Date(at.getTime() + len * 60_000).toISOString() });
        used.set(key, (used.get(key) ?? 0) + len);
        left -= len;
      }
      cursor = new Date(cursor.getTime() + 86_400_000);
    }
    if (left > 0) plan.unscheduled.push({ task_id: task.id, minutes: left, reason: "no_free_time" });
  }
  if (body.commit) {
    const old = kept.map((e) => (e.status === "planned" && Date.parse(e.ends_at) < now ? { ...e, status: "missed" } : e));
    previewState.write(ENTRIES, [...old, ...plan.entries.map((e) => ({ ...e, id: uid(), status: "planned", actual_minutes: 0 }))]);
  }
  return Response.json(plan);
});
previewRoute("POST", /^\/schedule\/([^/]+)\/check-in$/, ({ match, body }) => {
  if (!body || body instanceof FormData) return undefined;
  const list = entries();
  const entry = list.find((e) => e.id === match[1]);
  if (!entry) return Response.json({ detail: "not_found" }, { status: 404 });
  const next = { ...entry, status: String(body.status), actual_minutes: Number(body.actual_minutes) || 0 };
  previewState.write(ENTRIES, list.map((e) => (e === entry ? next : e)));
  if (next.status === "completed")
    previewState.write(TASKS, tasks().map((t) => (t.id === entry.task_id ? { ...t, completed_minutes: t.completed_minutes + next.actual_minutes } : t)));
  return Response.json(next);
});

/** A course insight computed from the recorded roadmap (the recording has none). */
previewRoute("GET", /^\/courses\/([^/]+)\/insights$/, async ({ match, url }) => {
  const maps = await recorded<Roadmap[]>(url, `/courses/${match[1]}/roadmaps`);
  const map = maps?.[0];
  if (!map) return Response.json({ detail: "not_found" }, { status: 404 });
  const stages = map.nodes.filter((n) => n.type !== "milestone");
  const passed = stages.filter((n) => n.status === "verified_passed" || n.status === "done").length;
  const self = stages.filter((n) => n.status === "self_marked").length;
  return Response.json({
    course_id: match[1],
    total_stages: stages.length,
    verified_passed_count: passed,
    self_marked_count: self,
    last_test_score_pct: null,
    tone: "nudge",
    message_vi: `Bạn đã hoàn thành ${passed}/${stages.length} bước học. Dành 25 phút hôm nay cho bước học tiếp theo để giữ nhịp nhé.`,
    message_en: `You have completed ${passed}/${stages.length} stages. Spend 25 minutes today on the next stage to keep your momentum.`,
  });
});

/** Uploads to the sample course are remembered so My materials can list them. */
const SAMPLE = /^\/courses\/(0{8}-[^/]+)\/sources$/;
previewRoute("GET", SAMPLE, async ({ match, url }) => {
  const base = (await recorded<unknown[]>(url, `/courses/${match[1]}/sources`)) ?? [];
  const mine = previewState.read<Record<string, string[]>>(UPLOADS, {})[match[1]] ?? [];
  return Response.json([
    ...base,
    ...mine.map((name, i) => ({ id: `${match[1]}-up${i}`, file_name: name, page: 1, kind: "material", text: "Uploaded in preview. Pathly indexes it page by page." })),
  ]);
});
previewRoute("POST", SAMPLE, ({ match, body }) => {
  if (!(body instanceof FormData)) return undefined;
  const file = body.get("file");
  const name = file instanceof File ? file.name : "file.pdf";
  const all = previewState.read<Record<string, string[]>>(UPLOADS, {});
  all[match[1]] = [...(all[match[1]] ?? []).filter((n) => n !== name), name];
  previewState.write(UPLOADS, all);
  return Response.json({ file_name: name, pages: 1, kind: "material", status: "processed", warning: null }, { status: 201 });
});

/** The recorded files with their stages, then those added in preview, which have none yet. */
previewRoute("GET", /^\/courses\/([^/]+)\/materials$/, async ({ match, path, url }) => {
  const known = await recorded<{ files: { file_name: string }[] }>(url, path);
  const pages = await call<{ id: string; file_name: string; kind: string }[]>(`/courses/${match[1]}/sources`);
  const files = known?.files ?? [];
  const added = pages.filter((p) => p.kind === "material" && !files.some((f) => f.file_name === p.file_name));
  return Response.json({
    course_id: match[1],
    files: [...files, ...added.map((p) => ({ source_id: p.id, file_name: p.file_name, pages: 1, exercise_count: 0, stages: [] }))],
    reserved_names: pages.filter((p) => p.kind !== "material").map((p) => p.file_name),
  });
});

/** The recording has no unified Library: answer 404 so the screens use course files and syllabi, as on older servers. */
const notFound = () => Response.json({ detail: "not_found" }, { status: 404 });
previewRoute("GET", /^\/library$/, notFound);
previewRoute("POST", /^\/library\/[^/]+:open$/, () => new Response(null, { status: 204 }));
previewRoute("GET", /^\/courses\/0{8}-[^/]+\/workspace$/, notFound);
/** A sample course without a recorded syllabus has none (404), as on the server. */
previewRoute("GET", /^\/courses\/(0{8}-[^/]+)\/syllabus$/, async ({ match, url }) => {
  const syllabus = await recorded<unknown>(url, `/courses/${match[1]}/syllabus`);
  return syllabus ? Response.json(syllabus) : notFound();
});
