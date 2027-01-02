/**
 * The upload pipeline behind the first-run page and "Add a course" (#336, #417).
 *
 * One course: create the course → store the file as its syllabus source → parse a draft →
 * confirm it → generate the roadmap → save its edges. There is no review step, but a draft
 * with blocking warnings stops before the confirm so the learner can fix it on the syllabus page.
 *
 * Whole curriculum: read the document's text in the browser (api/demoParser.readPages) and send
 * it to POST /program-map:import, which extracts the courses and their prerequisites.
 *
 * The backend answers each call only when it is done (no streaming), so callers get `step()`
 * after every call to show progress, then play the genesis animation from the result.
 */
import { BackendError, call, session } from "../../../api/backend";
import { liveCoreService, type RoadmapDraft, type SyllabusDraft, type Warning } from "../../../api/core";
import { readPages } from "../../../api/demoParser";
import { checkSyllabusInput, renameCourse, syllabusError, validateDraft } from "../../../api/syllabus";
import { applySyllabusChanges, fetchSyllabusChanges } from "../../../api/syllabusUpdate";
import type { Roadmap } from "../../../api/types";
import { postSource } from "../../../api/uploads";
import type { Level } from "../../../auth";
import { latestRoadmap, type Course } from "../../data/AppData";
import { generateRoadmap, withEdges } from "../../data/generate";
import { invalidateSproutCache } from "../program/programData";
import { keepDraft } from "./drafts";

export type Kind = "auto" | "subject" | "curriculum";
export const MAX_BYTES = 20 * 1024 * 1024;
const MAX_PROGRAM_TEXT = 200000;

/** A course on the program map, as POST /program-map:import and GET /program-map return it. */
export interface ProgramCourse {
  id: string;
  roadmap_id?: string | null;
  code?: string | null;
  title: string;
  tier?: number | null;
  status?: string | null;
  progress_pct?: number | null;
  origin?: string | null;
  /** Why the goal-first gate picked this course (#557); only on the diagnostic result. */
  selection_reason?: string | null;
}
export interface ProgramEdge {
  parent_course_id: string;
  child_course_id: string;
  origin?: string;
  reason?: string;
}
export interface ProgramMap {
  track?: string;
  tiers?: { tier: number; label: string }[];
  courses: ProgramCourse[];
  edges: ProgramEdge[];
}

export type StepFn = (index: number, note?: string) => void;

/** Refuse what the backend would refuse before anything is sent. */
export function checkFile(file: File) {
  if (file.size > MAX_BYTES) throw new BackendError(413, "file_too_large");
  if (!/\.(pdf|docx|txt)$/i.test(file.name)) throw new BackendError(415, "unsupported_type");
  if (file.size === 0) throw new BackendError(400, "invalid_file");
}

// Not "programming", nor "chương trình môn Toán": those name one course.
const CURRICULUM_NAME = /curricul|program(?!m)|programme|chuong.?trinh(?!.?mon)|chương.?trình(?!.?môn)|ctdt|ctđt|degree|khung/i;
const CURRICULUM_HEADING = /curriculum framework|khung chương trình|chương trình (?:đào tạo|giáo dục phổ thông)/i;
const CURRICULUM_WORDS = /curriculum|programme|program of study|study plan|chương trình|khung chương trình|tín chỉ|semester \d|học kỳ \d/i;

/** How many different values the first group of `re` takes in the text. */
const distinct = (text: string, re: RegExp) => new Set(Array.from(text.matchAll(re), (m) => m[1].toLowerCase().replace(/\s+/g, ""))).size;

/** What the plan of one course has: a schedule by week or unit, or a split of its grade. */
const looksLikeOneCourse = (text: string) =>
  distinct(text, /^\s*(?:week|tuần)\s*(\d{1,2})(?!\d)/gim) >= 2 ||
  distinct(text, /^[^\p{L}\d\n]*((?:chương|chapter|chủ đề|chuyên đề|module|bài|buổi|lecture|session|class|unit)\s+(?:\d{1,2}|[ivx]+))\s*[.:)\-–]/gimu) >= 2 ||
  distinct(text, /(midterm|final|quiz|homework|assignment|project|giữa kỳ|cuối kỳ|bài tập|đồ án|chuyên cần)[^\n%]{0,40}\d\s*%/gi) >= 2;

/**
 * "Detect for me", from the text and then the file name. Null when they disagree or say too
 * little: the learner is asked. Many course codes alone may be one course's prerequisites (#691).
 */
export function detectTextKind(source: string, name = ""): Exclude<Kind, "auto"> | null {
  const text = source.normalize("NFC"); // some files store accents apart from their letters
  const codes = CURRICULUM_WORDS.test(text) ? distinct(text, /\b([A-Z]{2,5}\s?\d{3,5}[A-Z]?)\b/g) : 0;
  if (codes >= 20) return "curriculum"; // no one course names so many, whatever else the handbook has
  if (looksLikeOneCourse(text)) return "subject";
  if (codes >= 6) return "curriculum";
  return CURRICULUM_NAME.test(name.normalize("NFC")) || CURRICULUM_HEADING.test(text) ? null : "subject";
}

export async function detectKind(file: File, chosen: Kind): Promise<Exclude<Kind, "auto"> | null> {
  if (chosen !== "auto") return chosen;
  // Unreadable here (scanned, unusual DOCX…): only the name is left, and the server says what is wrong.
  const pages = await readPages(file).catch((): string[] => []);
  return detectTextKind(pages.join("\n"), file.name);
}

/**
 * A title and code for a new course, from the file name or the pasted goals. The server repeats the
 * file rule (_named_after_file in routes_syllabus.py); both are tested on course_naming.json.
 */
export function courseNaming(input: File | string): { title: string; code: string | null } {
  if (typeof input === "string") {
    const first = input.split("\n").map((l) => l.trim()).find(Boolean) ?? "My goal";
    return { title: first.length > 80 ? first.slice(0, 78) + "…" : first, code: null };
  }
  const base = input.name.replace(/\.[^.]+$/, "").replace(/[_\-.]+/g, " ").replace(/\s+/g, " ").trim() || "New course";
  const code = base.match(/\b([A-Za-z]{2,5}\s?\d{3,5}[A-Za-z]?)\b/)?.[1]?.replace(/\s/g, "").toUpperCase() ?? null;
  return { title: base.length > 120 ? base.slice(0, 118) + "…" : base, code };
}

// "CS 250", "CS-250" and "cs250" are one code (same rule as _code_key in preview_validate.py).
const codeKey = (code: unknown) => String(code ?? "").replace(/[\s\-–—_.]/g, "").toLowerCase();
const titleKey = (title: unknown) => String(title ?? "").normalize("NFC").trim().toLowerCase();

/** The learner's course with this code or title, if any. */
export function findSameCourse(courses: Course[] | null | undefined, { title, code }: { title?: unknown; code?: unknown }): Course | null {
  const t = titleKey(title);
  const k = codeKey(code);
  return courses?.find((c) => (k && codeKey(c.code) === k) || (t && titleKey(c.title) === t)) ?? null;
}

/** Finds an existing course by the file's name, before the file is read (#443). */
export const findDuplicateCourse = (courses: Course[] | null | undefined, input: File | string) =>
  findSameCourse(courses, courseNaming(input));

const K12_CUE = /\b(thpt|gdtx|lớp\s*(?:10|11|12)|lop\s*(?:10|11|12)|toán\s*(?:10|11|12)|toan\s*(?:10|11|12)|vật\s*l[ýí]\s*(?:10|11|12)|hóa\s*học\s*(?:10|11|12)|ngữ\s*văn\s*(?:10|11|12)|tiếng\s*anh\s*(?:10|11|12)|trung\s*học\s*phổ\s*thông)\b/i;
const UNI_CUE = /\b(university|đại\s*học|dai\s*hoc|tín\s*chỉ|credits?|clo\s*\d|[A-Z]{2,5}\s?\d{3,5}[A-Z]?)\b/i;

/** Returns a soft warning key when the file/text clearly looks meant for the other account level (#443). */
export function detectLevelMismatch(accountLevel: Level, input: File | string): "k12_uploaded_uni" | "uni_uploaded_k12" | null {
  const sample = typeof input === "string" ? input : input.name.replace(/[_\-.]+/g, " ");
  const looksK12 = K12_CUE.test(sample);
  const looksUni = UNI_CUE.test(sample);
  if (accountLevel === "k12" && looksUni && !looksK12) return "k12_uploaded_uni";
  if (accountLevel !== "k12" && looksK12 && !looksUni) return "uni_uploaded_k12";
  return null;
}

const DEFINITIVE_REFUSAL = new Set([400, 413, 415, 422]);

/** True when the server definitively rejected the file or content and retrying it cannot help. */
export function isDefinitiveRefusal(e: unknown): boolean {
  return e instanceof BackendError && DEFINITIVE_REFUSAL.has(e.status);
}

export type CourseOutcome =
  /** `unread`: pages with no readable text, such as scans in an otherwise typed PDF. */
  | { status: "built"; course: Course; draft: SyllabusDraft; roadmap: RoadmapDraft; pages: number; unread: number; progressKept?: boolean }
  | { status: "review"; course: Course; draft: SyllabusDraft; unread: number; warnings: Warning[] }
  /** The document is for `course`, which the learner already has: nothing was kept (#694). */
  | { status: "duplicate"; course: Course; cleanupFailed?: boolean };

export { draftKey } from "./drafts";

/** The learner who started an upload signed out, or another learner signed in: nothing more is sent. */
export class SessionChanged extends Error {
  constructor() {
    super("session_changed");
  }
}

/**
 * Binds a run to the session that started it. `check()` throws SessionChanged once the bearer
 * token differs from the one at the start, or once `current()` (e.g. the app's session number)
 * says false. Call it right before each request: call() reads the bearer synchronously when it
 * starts, so nothing reaches the server under a successor's session.
 */
export function bindSession(current: () => boolean = () => true) {
  const token = session.get();
  const ok = () => session.get() === token && current();
  return {
    ok,
    check() {
      if (!ok()) throw new SessionChanged();
    },
  };
}
export type SessionGuard = ReturnType<typeof bindSession>;

/**
 * Two inputs with the same key would create the same course, so a retry after a run that
 * failed once the course existed reuses that course instead of adding a duplicate.
 */
export function namingKey(input: File | string) {
  const { title, code } = courseNaming(input);
  return `${code ?? ""}\u0000${title}`;
}

const bytesOf = (f: Blob): Promise<ArrayBuffer> =>
  typeof f.arrayBuffer === "function"
    ? f.arrayBuffer()
    : new Promise((resolve, reject) => {
        const r = new FileReader();
        r.onload = () => resolve(r.result as ArrayBuffer);
        r.onerror = () => reject(r.error);
        r.readAsArrayBuffer(f);
      });

/**
 * True when `b` is the same input as `a`: the same pasted text, or the same document (the same
 * File, or a file with the same name and the same bytes). A derived title is not enough: two
 * different documents named "syllabus.pdf" must not resume the same failed import.
 */
export async function sameInput(a: File | string, b: File | string): Promise<boolean> {
  if (a === b) return true;
  if (typeof a === "string" || typeof b === "string") return false;
  if (a.name !== b.name || a.size !== b.size || a.type !== b.type) return false;
  try {
    const [x, y] = await Promise.all([bytesOf(a), bytesOf(b)]);
    const u = new Uint8Array(x);
    const v = new Uint8Array(y);
    if (u.length !== v.length) return false;
    for (let i = 0; i < u.length; i++) if (u[i] !== v[i]) return false;
    return true;
  } catch {
    return false;
  }
}

export async function runCoursePipeline(
  input: File | string,
  {
    goals = false,
    level,
    existing,
    separate = Boolean(existing),
    onCourse,
    guard = bindSession(),
  }: {
    goals?: boolean;
    level: Level;
    /** The session the run belongs to; checked before every request. */
    guard?: SessionGuard;
    /** A course an earlier failed run created for this same input: reuse it. */
    existing?: Course | null;
    /** The learner chose where this input goes: do not ask about a course they already have. */
    separate?: boolean;
    /** Called once the course exists, so a later failure can tell what was left behind. */
    onCourse?: (course: Course) => void;
  },
  step: StepFn,
): Promise<CourseOutcome> {
  if (typeof input === "string") checkSyllabusInput(input);
  else checkFile(input);
  const { title, code } = courseNaming(input);
  const createdHere = !existing;
  guard.check();
  let course =
    existing ??
    (await call<Course>("/courses", {
      method: "POST",
      body: JSON.stringify({ title, ...(code ? { code } : {}), level }),
    }));
  onCourse?.(course);
  const discard = () =>
    call(`/courses/${encodeURIComponent(course.id)}?confirm=true`, { method: "DELETE" }).then(
      () => true,
      () => false,
    );
  let draft: SyllabusDraft;
  let pages = 1;
  let unread = 0;
  let scanned = false;
  try {
    let storedAs: string | undefined;
    if (typeof input !== "string") {
      const body = new FormData();
      body.append("file", input);
      body.append("kind", "syllabus");
      guard.check();
      const up = await postSource<{ file_name: string; pages: number; warning?: string | null; unreadable_pages?: number[] }>(course.id, body);
      scanned = up.warning === "scanned_pdf";
      unread = up.unreadable_pages?.length ?? 0;
      storedAs = up.file_name;
      pages = up.pages;
    }
    step(0, typeof input === "string" ? undefined : `${pages} page${pages === 1 ? "" : "s"}`);

    // storedAs: parse the copy just stored instead of uploading the file a second time.
    guard.check();
    draft = await liveCoreService.upload(input, { courseId: course.id, goals, storedAs });
    step(1, `${draft.weeks.length} weeks · ${draft.outcomes.length} outcomes · ${draft.assessments.length} assessments`);
  } catch (error) {
    // The few typed pages of a scan may hold the syllabus, so it fails only once they do not.
    const e = scanned && error instanceof BackendError && error.code === "not_a_syllabus" ? new BackendError(422, "scanned_pdf") : error;
    if (createdHere && isDefinitiveRefusal(e) && guard.ok()) await discard();
    throw e;
  }

  const header = { title: draft.course?.title?.value, code: draft.course?.code?.value };
  if (!separate && (header.title || header.code)) {
    // The file's name may say nothing ("Syllabus.docx"): compare what is written inside it (#694).
    guard.check();
    const mine = await call<Course[]>("/courses").catch(() => []); // best effort: the build goes on
    const same = findSameCourse(mine?.filter((c) => c.id !== course.id), header);
    if (same) {
      guard.check();
      const cleaned = await discard();
      return { status: "duplicate", course: same, ...(cleaned ? {} : { cleanupFailed: true }) };
    }
  }

  // Also on a retry or an update: a course still named after its file takes the subject's name.
  if (course.title === title) {
    try {
      guard.check();
      const renamed = await renameCourse(course, header);
      if (renamed) {
        course = renamed;
        onCourse?.(course);
      }
    } catch (e) {
      if (e instanceof SessionChanged) throw e; // naming is best effort: the build goes on
    }
  }

  const blocking = validateDraft(draft).filter((w) => w.blocking);
  if (blocking.length) {
    // A late reply from an ended session must not leave a draft behind for the next learner.
    guard.check();
    // Falls back to memory when storage is full, so the syllabus page still finds the draft.
    keepDraft(course.id, draft);
    return { status: "review", course, draft, unread, warnings: blocking };
  }
  guard.check();
  const saved = await liveCoreService.confirm(draft);
  step(2);
  if (existing) {
    // Updating a course keeps its roadmap (and the learner's progress on it): apply the changes.
    guard.check();
    const current = latestRoadmap(await call<Roadmap[]>(`/courses/${encodeURIComponent(course.id)}/roadmaps`));
    if (current) {
      guard.check();
      const { changes } = await fetchSyllabusChanges(current.id);
      guard.check();
      const updated = changes.length ? await applySyllabusChanges(current.id, changes.map((c) => c.key)) : current;
      invalidateSproutCache(updated.id);
      guard.check();
      const { roadmap } = await withEdges(updated);
      const topics = roadmap.nodes.filter((n) => n.type === "topic").length;
      step(3, `${topics} stage${topics === 1 ? "" : "s"}`);
      step(4, `${roadmap.edges.length} link${roadmap.edges.length === 1 ? "" : "s"}`);
      return { status: "built", course, draft: saved, roadmap, pages, unread, progressKept: true };
    }
  }
  guard.check();
  // The server commits the roadmap before it answers: a failed edges read afterwards is not a
  // failed build (a retry would generate a second roadmap).
  const { roadmap: generated, edgesRead } = await generateRoadmap(saved.id, course.id);
  invalidateSproutCache(generated.id);
  const topics = generated.nodes.filter((n) => n.type === "topic").length;
  step(3, `${topics} stage${topics === 1 ? "" : "s"}`);
  // Without the stored edges, save() would DELETE every stored edge missing from the empty list.
  let roadmap = generated;
  if (edgesRead) {
    guard.check();
    roadmap = await liveCoreService.save(generated);
  }
  step(4, `${roadmap.edges.length} link${roadmap.edges.length === 1 ? "" : "s"}`);
  return { status: "built", course, draft: saved, roadmap, pages, unread };
}

export interface CurriculumOutcome {
  map: ProgramMap;
  pages: number;
  name: string;
}

export async function runCurriculumPipeline(
  input: File | string,
  { level, guard = bindSession() }: { level: Level; guard?: SessionGuard },
  step: StepFn,
): Promise<CurriculumOutcome> {
  let pages: string[];
  if (typeof input === "string") {
    checkSyllabusInput(input);
    pages = [input];
  } else {
    checkFile(input);
    try {
      pages = await readPages(input);
    } catch (e) {
      if (e instanceof BackendError) throw e;
      // pdf.js/zip errors: the file is damaged or not what its name says.
      throw new BackendError(400, "invalid_file");
    }
  }
  // Cutting the text would drop later courses and prerequisites and still report success.
  // Accents stored apart from their letters are joined first, so they do not count (#638).
  const raw = pages.join("\n\n").normalize("NFC");
  if (raw.length > MAX_PROGRAM_TEXT) throw new BackendError(422, "curriculum_too_long");
  step(0, `${pages.length} page${pages.length === 1 ? "" : "s"}`);
  // Reading a large file takes a while: the learner may have signed out meanwhile.
  guard.check();
  const map = await call<ProgramMap>("/program-map:import", {
    method: "POST",
    body: JSON.stringify({ raw_text: raw, level }),
  });
  if (!map.courses?.length) throw new BackendError(422, "no_courses");
  const edges = map.edges ?? [];
  step(1, `${map.courses.length} courses`);
  step(2, `${edges.length} link${edges.length === 1 ? "" : "s"}`);
  const name = typeof input === "string" ? "Your curriculum" : courseNaming(input).title;
  return { map: { ...map, edges }, pages: pages.length, name };
}

export type ProblemKind = "big" | "type" | "corrupt" | "image" | "notsy" | "text" | "other";
export interface Problem {
  kind: ProblemKind;
  title: string;
  detail: string;
}

/** What went wrong, in the learner's words (prototype error states + syllabusError). */
export function describeProblem(e: unknown, { vi = false, file, curriculum = false }: { vi?: boolean; file?: File; curriculum?: boolean } = {}): Problem {
  const err = e instanceof BackendError ? e : null;
  const code = err?.code ?? "";
  const mb = file ? Math.max(21, Math.round(file.size / 1048576)) : null;
  if (code === "curriculum_too_long")
    return vi
      ? { kind: "text", title: "Tài liệu có hơn 200.000 ký tự, quá dài để đọc một lần.", detail: "Hãy tải lên bản ngắn hơn, ví dụ chỉ danh sách môn học và điều kiện tiên quyết." }
      : { kind: "text", title: "This document has more than 200,000 characters of text, too long to read at once.", detail: "Upload a shorter version, for example only the course list and prerequisites." };
  if (code === "syllabus_too_long")
    return vi
      ? { kind: "text", title: "Tài liệu vượt quá giới hạn 120.000 ký tự nên quá dài.", detail: "Hãy chỉ tải lên các trang đề cương (hoặc dán phần nội dung đề cương)." }
      : { kind: "text", title: "This document is too long (limit 120,000 characters).", detail: "Upload only the syllabus pages, or paste the syllabus section instead." };
  // A small DOCX can unpack to far more text and formatting than the browser should read.
  if (code === "document_too_large")
    return vi
      ? { kind: "text", title: "Tài liệu này có quá nhiều nội dung và định dạng để đọc một lần.", detail: "Hãy tải lên bản ngắn hơn, bản PDF, hoặc dán nội dung vào." }
      : { kind: "text", title: "This document has too much text and formatting to read at once.", detail: "Upload a shorter version or a PDF, or paste the text instead." };
  if (code === "file_too_large")
    return vi
      ? { kind: "big", title: mb ? `Tệp nặng ${mb} MB. Giới hạn là 20 MB.` : "Tệp vượt quá 20 MB.", detail: "Hãy nén PDF, hoặc chỉ tải lên các trang đề cương." }
      : { kind: "big", title: mb ? `This file is ${mb} MB. The limit is 20 MB.` : "This file is over 20 MB.", detail: "Try a compressed PDF, or upload only the syllabus pages." };
  // Refused before it reached Pathly: a host may allow less than our 20 MB, as Vercel does.
  if (err?.status === 413)
    return vi
      ? { kind: "big", title: "Máy chủ này không nhận tệp lớn như vậy.", detail: "Hãy nén PDF, hoặc chỉ tải lên các trang đề cương." }
      : { kind: "big", title: "This server does not accept a file this large.", detail: "Try a compressed PDF, or upload only the syllabus pages." };
  if (code === "unsupported_type" || code === "not_pdf" || err?.status === 415)
    return vi
      ? { kind: "type", title: "Pathly đọc được tệp PDF, DOCX hoặc TXT.", detail: "Hãy xuất tài liệu sang một trong các định dạng này, hoặc dán nội dung vào." }
      : { kind: "type", title: "Pathly reads PDF, DOCX or TXT files.", detail: "Export the document to one of these, or paste the text instead." };
  if (code === "invalid_pdf" || code === "invalid_file" || (err?.status === 400 && code !== "no_courses"))
    return vi
      ? { kind: "corrupt", title: "Không mở được tệp này.", detail: "Tệp có thể bị hỏng, có mật khẩu hoặc không đúng định dạng. Hãy xuất lại tệp, hoặc dán nội dung vào." }
      : { kind: "corrupt", title: "We couldn’t open this file.", detail: "It may be damaged, password-protected or not really a PDF, DOCX or TXT. Try exporting it again, or paste the text instead." };
  if (code === "scanned_pdf")
    return vi
      ? { kind: "image", title: "PDF này chỉ có ảnh chụp trang.", detail: "Pathly chưa đọc chữ trong ảnh. Hãy dán nội dung, hoặc tải bản DOCX." }
      : { kind: "image", title: "This PDF only contains images of pages.", detail: "We don’t read text from page images yet. Paste the text, or upload the DOCX version." };
  if (code === "garbled_syllabus")
    return vi
      ? {
          kind: "corrupt",
          title: "Chữ trong tệp PDF này bị vỡ nên không đọc được đề cương.",
          detail: "Thường gặp khi PDF dùng font thiếu chữ tiếng Việt. Hãy tải bản DOCX/TXT hoặc PDF có nhúng font.",
        }
      : {
          kind: "corrupt",
          title: "Text in this PDF is garbled, so we couldn’t read the syllabus.",
          detail: "This often happens with a PDF whose font lacks Vietnamese letters. Upload the DOCX or TXT, or a PDF saved with embedded fonts.",
        };
  if (code === "not_a_syllabus" || code === "no_courses" || code === "invalid_syllabus")
    return curriculum || code === "no_courses"
      ? vi
        ? { kind: "notsy", title: "Không tìm thấy môn học nào trong tài liệu này.", detail: "Hãy chọn đúng chương trình đào tạo, hoặc thử tải lên như đề cương một môn." }
        : { kind: "notsy", title: "We found no courses in this document.", detail: "Check it is the curriculum, or upload it as one course syllabus instead." }
      : vi
        ? { kind: "notsy", title: "Tài liệu này không giống đề cương.", detail: "Không tìm thấy tuần học, mục tiêu hay bài kiểm tra. Hãy chọn đúng tài liệu, hoặc dán nội dung đề cương." }
        : { kind: "notsy", title: "This doesn’t look like a syllabus.", detail: "We found no weeks, outcomes or assessments. Check it is the right document, or paste the syllabus text." };
  if (code === "invalid_text")
    return vi
      ? { kind: "text", title: "Nội dung cần từ 1 đến 120.000 ký tự.", detail: "" }
      : { kind: "text", title: "Text must be between 1 and 120,000 characters.", detail: "" };
  return { kind: "other", title: syllabusError(e), detail: "" };
}
