/**
 * Data for the Library, Schedule and Recap screens. Every call goes through `call()` from
 * api/backend (bearer and preview transport handled there).
 */
import type { BusyBlock, Entry, Goal, Notification, Plan, PlanRequest, Report, Task, Window as FreeWindow } from "../../../api";
import { BackendError, call } from "../../../api/backend";
import type { ApiMaterialKind } from "../../../api/courses";
import { fetchCourseWorkspace } from "../../../api/courseWorkspace";
import { domainOf, safeUrl, type LibraryItem } from "../../../api/personalLibrary";
import { fetchSavedSyllabus } from "../../../api/syllabus";
import type { Roadmap } from "../../../api/types";
import { postSource } from "../../../api/uploads";
import { latestRoadmap } from "../../data/AppData";

const enc = encodeURIComponent;
const json = (method: string, body?: unknown): RequestInit => ({ method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });

// ------------------------------------------------------------------ Library

export type ResourceKind = "user_material" | "textbook" | "external";
/** An item of the unified Library (GET /library). */
export interface Resource {
  id: string;
  course_id: string;
  kind: ResourceKind | string;
  title: string;
  proficiency_level?: string | null;
  url?: string | null;
  pages?: number | null;
  source_page?: number | null;
  format?: string | null;
}

/** Course files and saved-syllabus textbooks, for servers without GET /library. */
async function legacyResources(courseId: string, kind: string): Promise<Resource[]> {
  const base = "/courses/" + enc(courseId);
  const items: Resource[] = [];
  if (!kind || kind === "user_material") {
    const pages = await call<{ id: string; file_name: string; kind: string }[]>(base + "/sources");
    const files = new Map<string, Resource>();
    for (const page of pages) {
      if (page.kind !== "material") continue;
      const current = files.get(page.file_name);
      if (current) current.pages = (current.pages ?? 0) + 1;
      else files.set(page.file_name, { id: page.id, title: page.file_name, kind: "user_material", course_id: courseId, pages: 1 });
    }
    items.push(...files.values());
  }
  if (!kind || kind === "textbook") {
    try {
      const syllabus = await fetchSavedSyllabus(courseId);
      items.push(
        ...syllabus.textbooks.map((book, i) => ({ id: "book-" + i, course_id: courseId, kind: "textbook", title: book.title, source_page: book.source_page })),
      );
    } catch (error) {
      if (!(error instanceof BackendError && error.status === 404)) throw error;
    }
  }
  return items;
}

export interface LibraryResult {
  items: Resource[];
  /** The server has no unified Library; items come from course files and syllabi. */
  legacy: boolean;
}

/** GET /library with the classic filters, falling back to per-course files on older servers. */
export async function loadLibrary(f: { course: string; kind: string; level: string }, courseIds: string[]): Promise<LibraryResult> {
  const query = new URLSearchParams();
  if (f.course) query.set("course_id", f.course);
  if (f.kind) query.set("kind", f.kind);
  if (f.level) query.set("level", f.level);
  try {
    const result = await call<{ items: Resource[] }>(`/library${query.size ? "?" + query : ""}`);
    if (!Array.isArray(result.items)) throw new Error("Resource catalog unavailable.");
    return { items: result.items, legacy: false };
  } catch (error) {
    if (!(error instanceof BackendError && error.status === 404)) throw error;
  }
  if (f.level) return { items: [], legacy: true };
  const ids = f.course ? [f.course] : courseIds;
  const lists = await Promise.all(ids.map((id) => legacyResources(id, f.kind)));
  return { items: lists.flat(), legacy: true };
}

/**
 * Uploads first, keeping the server's access ranking within each tier (#413: a fresh upload
 * must not push the learner's files below textbooks on older servers).
 */
export function uploadsFirst<T extends { kind: string }>(items: T[]): T[] {
  return [...items].sort((a, b) => Number(b.kind === "user_material") - Number(a.kind === "user_material"));
}

/** Opening a resource still works on servers without the tracking route. */
export function recordLibraryOpen(id: string) {
  void call("/library/" + enc(id) + ":open", { method: "POST" }).catch(() => undefined);
}

export { domainOf, safeUrl };

export const fetchSaved = () => call<LibraryItem[]>("/me/library");

/** How many files the learner uploaded to a course (distinct material file names), for the tab count. */
export async function countMaterials(courseId: string): Promise<number> {
  const pages = await call<{ file_name: string; kind: string }[]>(`/courses/${enc(courseId)}/sources`);
  return new Set(pages.filter((p) => p.kind === "material").map((p) => p.file_name)).size;
}

export type Book = { id: string; title: string; url?: string | null; source_page?: number | null; authors?: string; required?: boolean };
/** A course's textbooks: unified Library first, then the workspace, then the saved syllabus. */
export async function loadCourseBooks(id: string): Promise<{ books: Book[]; fromSyllabus: boolean }> {
  try {
    const result = await call<{ items: Book[] }>(`/library?course_id=${enc(id)}&kind=textbook`);
    return { books: result.items, fromSyllabus: false };
  } catch (error) {
    if (!(error instanceof BackendError && error.status === 404)) throw error;
  }
  try {
    const workspace = await fetchCourseWorkspace(id);
    return { books: workspace.textbooks, fromSyllabus: true };
  } catch (error) {
    if (!(error instanceof BackendError && error.status === 404)) throw error;
  }
  try {
    const syllabus = await fetchSavedSyllabus(id);
    return {
      books: syllabus.textbooks.map((book, index) => ({
        id: `${id}-${index}`,
        title: book.title,
        source_page: book.source_page,
        authors: book.author || undefined,
        required: book.required,
      })),
      fromSyllabus: true,
    };
  } catch (error) {
    if (error instanceof BackendError && error.status === 404) return { books: [], fromSyllabus: true };
    throw error;
  }
}

export type OverviewCounts = { byCourse: Record<string, number>; failed: Record<string, boolean> };
/** Batch material counts across courses via GET /library?kind=user_material, falling back per course only on 404. */
export async function loadAllCourseMaterialCounts(courseIds: string[]): Promise<OverviewCounts> {
  if (!courseIds.length) return { byCourse: {}, failed: {} };
  const byCourse: Record<string, number> = {};
  for (const id of courseIds) byCourse[id] = 0;
  try {
    const result = await call<{ items: { course_id: string; kind?: string }[] }>("/library?kind=user_material");
    if (!Array.isArray(result.items)) throw new Error("Resource catalog unavailable.");
    for (const item of result.items) {
      if (item.kind !== undefined && item.kind !== "user_material") continue;
      if (Object.prototype.hasOwnProperty.call(byCourse, item.course_id)) byCourse[item.course_id] += 1;
    }
    return { byCourse, failed: {} };
  } catch (error) {
    if (!(error instanceof BackendError && error.status === 404)) throw error;
  }
  const failed: Record<string, boolean> = {};
  const results = await Promise.allSettled(courseIds.map((id) => countMaterials(id)));
  results.forEach((res, i) => {
    const id = courseIds[i];
    if (res.status === "fulfilled") byCourse[id] = res.value;
    else {
      delete byCourse[id];
      failed[id] = true;
    }
  });
  return { byCourse, failed };
}

export type CourseBooksEntry = { books: Book[]; fromSyllabus: boolean; failed?: boolean };
/** Batch textbooks across courses via GET /library?kind=textbook, falling back per course only on 404. */
export async function loadAllCourseBooks(courseIds: string[]): Promise<Record<string, CourseBooksEntry>> {
  if (!courseIds.length) return {};
  const out: Record<string, CourseBooksEntry> = {};
  for (const id of courseIds) out[id] = { books: [], fromSyllabus: false };
  try {
    const result = await call<{ items: (Book & { course_id?: string; kind?: string })[] }>("/library?kind=textbook");
    if (!Array.isArray(result.items)) throw new Error("Resource catalog unavailable.");
    for (const item of result.items) {
      if (item.kind !== undefined && item.kind !== "textbook") continue;
      if (item.course_id && Object.prototype.hasOwnProperty.call(out, item.course_id)) out[item.course_id].books.push(item);
    }
    return out;
  } catch (error) {
    if (!(error instanceof BackendError && error.status === 404)) throw error;
  }
  const results = await Promise.allSettled(courseIds.map((id) => loadCourseBooks(id)));
  results.forEach((res, i) => {
    const id = courseIds[i];
    if (res.status === "fulfilled") out[id] = { books: res.value.books, fromSyllabus: res.value.fromSyllabus };
    else out[id] = { books: [], fromSyllabus: false, failed: true };
  });
  return out;
}

/** The latest roadmap of each course, for stage status and for finding a stage's course. */
export async function latestRoadmaps(courseIds: string[]): Promise<Map<string, Roadmap>> {
  return (await loadCourseMaps(courseIds)).maps;
}

async function loadCourseMaps(courseIds: string[]) {
  const maps = new Map<string, Roadmap>();
  let failed = false;
  await Promise.all(
    courseIds.map(async (id) => {
      try {
        const list = await call<Roadmap[]>(`/courses/${enc(id)}/roadmaps`);
        const latest = latestRoadmap(list);
        if (latest) maps.set(id, latest);
      } catch {
        failed = true;
      }
    }),
  );
  return { maps, failed };
}

/** /today gives a node id but no course: find the course whose roadmap holds it. */
export async function courseOfNode(nodeId: string, courseIds: string[]): Promise<string | null> {
  const { maps, failed } = await loadCourseMaps(courseIds);
  for (const [course, map] of maps) if (map.nodes.some((n) => n.id === nodeId)) return course;
  // Partial results are fine for status badges, but cannot prove a stage is missing.
  if (failed) throw new Error("Could not check all course roadmaps.");
  return null;
}

// ------------------------------------------------------------------ Schedule

export interface ScheduleSnapshot {
  tasks: Task[];
  goals: Goal[];
  windows: FreeWindow[];
  blocks: BusyBlock[];
  entries: Entry[];
  notifications: Notification[];
}
export async function loadSchedule(): Promise<ScheduleSnapshot> {
  const [tasks, goals, windows, blocks, entries, notifications] = await Promise.all([
    call<Task[]>("/tasks?limit=500"),
    call<Goal[]>("/goals"),
    call<FreeWindow[]>("/availability"),
    call<BusyBlock[]>("/busy-blocks"),
    call<Entry[]>("/schedule"),
    call<Notification[]>("/notifications"),
  ]);
  return { tasks, goals, windows, blocks, entries, notifications };
}
export const fetchNotifications = () => call<Notification[]>("/notifications");

export type TaskInput = { title: string; duration_minutes: number; priority: number; due_at: string; goal_id: string | null };
export const addTask = (t: TaskInput) => call<Task>("/tasks", json("POST", t));
export const editTask = (id: string, change: Partial<Pick<Task, "title" | "priority" | "duration_minutes" | "status">>) =>
  call<Task>(`/tasks/${enc(id)}`, json("PATCH", change));
export const addGoal = (title: string, due_at?: string | null) => call<Goal>("/goals", json("POST", due_at === undefined ? { title } : { title, due_at }));
export const editGoal = (id: string, title: string, due_at?: string | null) => call<Goal>(`/goals/${enc(id)}`, json("PATCH", { title, due_at }));
/** `keepSessions`: planned sessions that still fit the new windows stay (extending free time). */
export const putAvailability = (windows: { starts_at: string; ends_at: string }[], keepSessions = false) =>
  call("/availability", json("PUT", { windows, ...(keepSessions ? { keep_sessions: true } : {}) }));
export const addBusyBlock = (b: { title: string; starts_at: string; ends_at: string }) => call<BusyBlock>("/busy-blocks", json("POST", b));
export const removeBusyBlock = (id: string) => call(`/busy-blocks/${enc(id)}`, { method: "DELETE" });
export const replan = (r: PlanRequest, commit = false) => call<Plan>("/schedule/replan", json("POST", commit ? { ...r, commit: true } : r));
export const checkIn = (id: string, status: "completed" | "missed", actual_minutes?: number) =>
  call(`/schedule/${enc(id)}/check-in`, json("POST", status === "completed" ? { status, actual_minutes } : { status }));
export const markRead = (id: string) => call(`/notifications/${enc(id)}/read`, { method: "POST" });

export type Activity = { title: string; minutes: number; reason: string; kind: "review" | "study"; node_id?: string | null };
export type Day = { day: string; timezone?: string; total_minutes: number; free_minutes: number; items: Activity[]; deferred: Activity[] };
export async function fetchToday(): Promise<Day> {
  const day = await call<Day>("/today");
  if (!Array.isArray(day.items) || !Array.isArray(day.deferred)) throw new Error("Daily plan unavailable.");
  return day;
}

export type Insight = {
  course_id: string;
  total_stages: number;
  verified_passed_count: number;
  self_marked_count: number;
  last_test_score_pct: number | null;
  message_vi: string;
  /** Older servers sent the Vietnamese note only. */
  message_en?: string;
  tone: string;
};
export type ProgressRow = { id: string; title: string; insight?: Insight };
export async function loadProgress(courses: { id: string; title: string }[]): Promise<ProgressRow[]> {
  return Promise.all(
    courses.map(async (course) => {
      try {
        const insight = await call<Insight>(`/courses/${enc(course.id)}/insights`);
        if (insight.course_id !== course.id) return { id: course.id, title: course.title };
        return { id: course.id, title: course.title, insight };
      } catch {
        return { id: course.id, title: course.title };
      }
    }),
  );
}
/** Overall verified progress; each course's passes are clamped before summing. */
export function overall(rows: ProgressRow[]) {
  let total = 0;
  let passed = 0;
  for (const r of rows) {
    const t = r.insight?.total_stages ?? 0;
    total += t;
    passed += Math.max(0, Math.min(r.insight?.verified_passed_count ?? 0, t));
  }
  return { total, passed };
}

// ------------------------------------------------------------------ Weekly

export async function loadWeekly(): Promise<{ report: Report; goals: Goal[] }> {
  const [report, goals] = await Promise.all([call<Report>("/reports/weekly"), call<Goal[]>("/goals")]);
  return { report, goals };
}
export const setWeeklyReminder = (enabled: boolean) => call("/me/learning-preferences", json("PATCH", { weekly_reminder: enabled }));
export const fetchReminder = () => call<{ reminder_due: boolean; seconds_to_change: number }>("/me/weekly-reminder");
export const isEmptyWeek = (r: Report) => !r.total_tasks && !r.planned_minutes && !r.review_count && !r.completed_minutes && !r.completed_nodes;

// ------------------------------------------------------------------ Uploads and prepared courses

export type UploadResult = { file_name?: string; mapping_job_id?: string; warning?: string | null; pages?: number; unreadable_pages?: number[]; unchanged?: boolean };
/** POST /courses/{id}/sources as the classic My materials upload (kind=material). */
export async function uploadMaterial(
  courseId: string,
  file: File,
  name = file.name,
  materialKind?: ApiMaterialKind,
): Promise<UploadResult> {
  const form = new FormData();
  form.append("file", file, name);
  form.append("kind", "material");
  if (materialKind) form.append("material_kind", materialKind);
  try {
    return await postSource<UploadResult>(courseId, form);
  } catch (error) {
    if (error instanceof BackendError) {
      if (error.code === "file_too_large") throw new Error("File exceeds the 20 MB limit.");
      // Refused before it reached Pathly: a host may allow less, as Vercel does.
      if (error.status === 413) throw new Error("This server does not accept a file this large. Compress it or split it.");
      if (error.status === 415) throw new Error("Unsupported file format.");
    }
    throw error;
  }
}

export interface PreparedLesson {
  title: string;
  text: string;
}
export interface PreparedCourse {
  id: string;
  title: string;
  lessons: PreparedLesson[];
  enrolled: boolean;
}
/** The built-in Getting Started course; the UI shows its own localized title and lessons. */
export const BUILTIN_PREPARED_ID = "builtin:getting-started:v1";
export const fetchPreparedCourses = () => call<PreparedCourse[]>("/prepared-courses");
export const enrollPreparedCourse = (id: string) => call<PreparedCourse>(`/prepared-courses/${enc(id)}/enrollment`, { method: "PUT" });
export const leavePreparedCourse = (id: string) => call<PreparedCourse>(`/prepared-courses/${enc(id)}/enrollment`, { method: "DELETE" });

/** Preview-only localStorage fallback for built-in prepared course enrollment (live mode uses /prepared-courses). */
export const PREPARED_KEY = "pathly.preview.tutorial-enrollment.v1";
export function readEnrollment(): boolean {
  try {
    const value = JSON.parse(localStorage.getItem(PREPARED_KEY) || "null");
    if (value && value.initialized === true && typeof value.enrolled === "boolean") return value.enrolled;
  } catch {
    /* storage unavailable */
  }
  return true;
}
export function writeEnrollment(enrolled: boolean) {
  localStorage.setItem(PREPARED_KEY, JSON.stringify({ initialized: true, enrolled }));
}

export const fetchPreferences = () => call<{ weekly_reminder?: boolean; guide_enabled?: boolean }>("/me/learning-preferences");
