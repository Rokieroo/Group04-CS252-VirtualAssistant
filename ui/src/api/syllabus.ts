import { BackendError, call } from "./backend";
import { courseId, currentCourse } from "./courses";
import type { SyllabusDraft, UploadOptions, Warning } from "./core";
import {
  calendarWeekBound,
  isChapterHeading,
  isExamOnlyWeek,
  isExamTitle,
  isReviewTitle,
  repeatsByDesign,
} from "./syllabusRows";
import type { Syllabus } from "./types";
import { postSource } from "./uploads";

export {
  calendarWeekBound,
  isChapterHeading,
  isExamOnlyWeek,
  isExamTitle,
  isReviewTitle,
  repeatsByDesign,
};

const MAX_FILE_BYTES = 20 * 1024 * 1024;
const MAX_TEXT_CHARS = 120000;
type Parsed = {
  course: NonNullable<SyllabusDraft["course"]>;
  outcomes: {
    code: string;
    text: string;
    bloom_level?: string;
    source_page?: number;
  }[];
  weeks: (Omit<SyllabusDraft["weeks"][number], "topics"> & { topics: (string | ({ title: string } & import("./core").TopicDetail))[] })[];
  assessments: {
    title: string;
    weight?: number | null;
    due?: string;
    due_week?: number | null;
    due_date?: string;
    resolved_week?: number | null;
    kind?: string;
    source_page?: number;
  }[];
  textbooks: {
    title: string;
    authors?: string;
    required?: boolean;
    source_page?: number;
  }[];
};
export type Preview = {
  parsed: Parsed;
  warnings: Warning[];
  pages: number;
  file_name?: string;
  status: string;
  source_pages: Record<number, string>;
};
export const warningKey = (w: Warning) => `${w.code}:${w.path || ""}`;
/** Warnings the learner clears by ticking that they checked the source page. */
export const manuallyReviewable = new Set([
  "missing_source",
  "ungrounded_field",
  "unverified_field",
]);
const recalculated = new Set([
  "weights_sum",
  "weight_range",
  "missing_weights",
  "week_order",
  "weeks_order",
  "missing_due",
  "due_outside_weeks",
  "date_outside_term",
  "invalid_due_date",
  "invalid_term_date",
  "term_order",
  "duplicate_topic",
  "empty_week",
  "missing_weeks",
  "missing_assessments",
  "unknown_term",
  "unverified_estimate",
]);
export function validateDraft(d: SyllabusDraft): Warning[] {
  const hasEnteredContent =
    d.weeks.length > 0 || d.outcomes.length > 0 || d.assessments.length > 0;
  const result = d.warnings.filter(
    (w) =>
      !recalculated.has(w.code) &&
      !(w.code === "offline_unreadable" && hasEnteredContent) &&
      !(
        manuallyReviewable.has(w.code) &&
        d.reviewed_warnings?.includes(warningKey(w))
      ),
  );
  const add = (code: string, message: string, path = "", blocking = true) =>
    result.push({ code, message, path, blocking });
  if (!d.weeks.length)
    add("weeks_empty", "Add at least one study week.", "weeks");
  const weeks = d.weeks.map((w) => w.week);
  if (
    weeks.some(
      (w, i) =>
        !Number.isInteger(w) || w < 1 || w > 52 || (i > 0 && w <= weeks[i - 1]),
    )
  )
    add(
      "week_order",
      "Weeks must be strictly increasing, unique, and between 1 and 52.",
      "weeks",
    );
  const maxWeek = Math.max(0, ...weeks.filter(Number.isFinite));
  if (
    maxWeek <= 52 &&
    Array.from({ length: maxWeek }, (_, i) => i + 1).some(
      (w) => !weeks.includes(w),
    )
  )
    add("missing_weeks", "There are missing weeks in the schedule.", "weeks", false);
  if (!d.assessments.length)
    add(
      "missing_assessments",
      "No assessments found; please check the syllabus.",
      "assessments",
      false,
    );
  const seen = new Map<string, number>();
  d.weeks.forEach((w, i) => {
    if (!w.topics.some((t) => t.trim()))
      add("empty_week", "Each week needs at least one topic.", `weeks.${i}`);
    w.topics.forEach((t, j) => {
      if (!t.trim() || w.topic_details?.[j]?.hidden) return;
      const k = t.trim().toLocaleLowerCase();
      if (seen.has(k) && seen.get(k) !== w.week && !repeatsByDesign(t))
        add("duplicate_topic", `Topic ${t} appears in multiple weeks.`, `weeks.${i}`);
      seen.set(k, w.week);
    });
  });
  d.outcomes.forEach((o, i) => {
    if (!o.description.trim())
      add(
        "outcome_empty",
        "Enter a description for the learning outcome.",
        `outcomes.${i}`,
      );
  });
  d.textbooks.forEach((b, i) => {
    if (!b.title.trim())
      add("book_empty", "Enter the textbook title.", `textbooks.${i}`);
  });
  if (d.assessments.length) {
    const weighted = d.assessments.filter((a) => a.weight != null);
    if (!weighted.length) {
      add(
        "missing_weights",
        "No assessment weights were specified.",
        "assessments",
        false,
      );
    } else {
      const outOfRange = weighted.some(
        (a) => !Number.isFinite(a.weight!) || a.weight! < 0 || a.weight! > 100,
      );
      if (outOfRange)
        add(
          "weight_range",
          "Each assessment weight must be between 0% and 100%.",
          "assessments",
        );
      const sum = weighted.reduce((n, a) => n + a.weight!, 0);
      if (!Number.isFinite(sum) || Math.abs(sum - 100) > 1 + 1e-9)
        add(
          "weights_sum",
          `Total weight is ${sum}%; expected 100% ± 1.`,
          "assessments",
        );
    }
  }
  const startRaw = String(d.course?.term_start?.value || "").trim(),
    endRaw = String(d.course?.term_end?.value || "").trim();
  const start = startRaw ? normalizeDate(startRaw) : "",
    end = endRaw ? normalizeDate(endRaw) : "";
  if (startRaw && !start)
    add(
      "invalid_term_date",
      "Invalid start date. Use YYYY-MM-DD or DD/MM/YYYY.",
      "course.term_start",
    );
  if (endRaw && !end)
    add(
      "invalid_term_date",
      "Invalid end date. Use YYYY-MM-DD or DD/MM/YYYY.",
      "course.term_end",
    );
  if (start && end && start > end)
    add("term_order", "Start date must be before end date.", "course");
  d.weeks.forEach((w, i) => {
    if (
      w.estimated &&
      (!start ||
        !end ||
        start > end ||
        w.week >
          Math.ceil(
            (Date.parse(end) - Date.parse(start) + 86400000) / 604800000,
          ))
    )
      add(
        "unverified_estimate",
        "Enter the course start and end dates under Course information, or untick Estimated week.",
        "weeks." + i,
        false, // a notice, as in the backend (#328): chapter-based syllabi often print no term dates
      );
  });
  const maxDatedWeek = calendarWeekBound(d.weeks);
  d.assessments.forEach((a, i) => {
    const path = `assessments.${i}`;
    if (!a.name.trim()) add("assessment_empty", "Enter the assessment name.", path);
    if (!a.due_week && !a.due_date)
      add("missing_due", "No assessment week or date specified.", path, false);
    if (
      a.due_week !== null &&
      (!Number.isInteger(a.due_week) ||
        a.due_week < 1 ||
        a.due_week > 52 ||
        (maxDatedWeek > 0 && a.due_week > maxDatedWeek))
    )
      add(
        "due_outside_weeks",
        "Assessment week must fall within the course schedule (1–52).",
        path,
      );
    const dueRaw = String(a.due_date || "").trim();
    const due = dueRaw ? normalizeDate(dueRaw) : "";
    if (dueRaw && (!start || !end))
      add("unknown_term", "Term dates are incomplete to check the due date.", path, false);
    if (dueRaw && !due)
      add("invalid_due_date", "Invalid due date.", path);
    if (due && ((start && due < start) || (end && due > end)))
      add("date_outside_term", "Assessment date falls outside the term.", path);
  });
  return result;
}
export function normalizeDate(value: string): string {
  const trimmed = value.trim();
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(trimmed);
  const local = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$/.exec(trimmed);
  const iso = parts
    ? trimmed
    : local
      ? local[3] +
        "-" +
        local[2].padStart(2, "0") +
        "-" +
        local[1].padStart(2, "0")
      : "";
  const time = Date.parse(iso);
  return Number.isFinite(time) &&
    new Date(time).toISOString().slice(0, 10) === iso
    ? iso
    : "";
}
/** Rejects input the backend would refuse, so mock and live uploads fail alike.
 *  Accents stored apart from their letters do not count toward the text limit (#638). */
export function checkSyllabusInput(input: File | string): void {
  if (
    typeof input === "string"
      ? !input.trim() || input.normalize("NFC").length > MAX_TEXT_CHARS
      : input.size === 0
  )
    throw new BackendError(422, "invalid_text");
  if (typeof input === "string") return;
  if (input.size > MAX_FILE_BYTES)
    throw new BackendError(413, "file_too_large");
  if (!/\.(pdf|docx|txt)$/i.test(input.name))
    throw new BackendError(415, "unsupported_type");
}
export async function uploadSyllabus(
  input: File | string,
  {
    goals = false,
    courseId: selectedCourseId,
    ai = false,
    storedAs,
  }: UploadOptions = {},
): Promise<SyllabusDraft> {
  checkSyllabusInput(input);
  const id = selectedCourseId || (await courseId(currentCourse.name));
  let file_name = storedAs ?? "Pasted content";
  if (typeof input !== "string" && !storedAs) {
    const body = new FormData();
    body.append("file", input);
    body.append("kind", "syllabus");
    ({ file_name } = await postSource<{ file_name: string }>(id, body));
  }
  const request = {
    ...(typeof input === "string"
      ? { text: input, ...(goals ? { kind: "goals" } : {}) }
      : { file_name }),
    ...((ai || import.meta.env.VITE_SYLLABUS_USE_LLM === "true") ? { use_llm: true } : {}),
  };
  const result = await call<Preview>(`/courses/${id}/syllabus:parse`, {
    method: "POST",
    body: JSON.stringify(request),
  });
  const { source_pages } = result;
  const p = result.parsed;
  return {
    id: "",
    course_id: id,
    course: p.course,
    raw_text: Object.values(source_pages).join("\n\n"),
    file_name,
    pages: result.pages,
    status: "draft",
    warnings: result.warnings,
    source_pages,
    outcomes: p.outcomes.map((o) => ({ ...o, description: o.text })),
    weeks: p.weeks.map(w => ({
      ...w,
      topics: w.topics.map(t => typeof t === "string" ? t : t.title),
      topic_details: w.topics.map((t, i) => typeof t === "string"
        ? w.topic_details?.[i] ?? { origin: "syllabus" }
        // Inline fields win over the parallel topic_details[i]; either one can hide the topic.
        : {
          origin: t.origin ?? w.topic_details?.[i]?.origin,
          source_page: t.source_page ?? w.topic_details?.[i]?.source_page,
          hidden: t.hidden || w.topic_details?.[i]?.hidden,
        }),
    })),
    assessments: p.assessments.map((a) => ({
      name: a.title,
      weight: a.weight ?? undefined,
      resolved_week: a.resolved_week,
      due_week: a.due_week ?? (a.due?.match(/^(?:week|tuần)\s*(\d+)$/i)
        ? Number(a.due.match(/\d+/)![0])
        : null),
      due_date: a.due_date ?? (
        a.due && !/^(week|tuần)/i.test(a.due)
          ? normalizeDate(a.due) || a.due
          : ""),
      kind: a.kind,
      source_page: a.source_page,
    })),
    textbooks: p.textbooks.map((b) => ({
      title: b.title,
      author: b.authors ?? "",
      required: b.required,
      source_page: b.source_page,
    })),
  };
}
export function confirmationPayload(d: SyllabusDraft) {
  // SyllabusIn.parsed is serialized by the existing API into raw_text, retaining
  // fields without dedicated database columns and their original evidence.
  const course = d.course
    ? Object.fromEntries(
        Object.entries(d.course).map(([k, v]) => [
          k,
          (k === "term_start" || k === "term_end") && v?.value
            ? { ...v, value: normalizeDate(String(v.value)) || v.value }
            : v,
        ]),
      )
    : {};
  const assessments = d.assessments.map((a) =>
    a.due_date
      ? { ...a, due_date: normalizeDate(a.due_date) || a.due_date }
      : a,
  );
  return {
    parsed: {
      course,
      outcomes: d.outcomes.map((o) => ({ ...o, text: o.description })),
      weeks: d.weeks,
      assessments: assessments.map((a) => ({
        ...a,
        title: a.name,
        weight: a.weight ?? null,
        due: a.due_date || (a.due_week ? `week ${a.due_week}` : null),
      })),
      textbooks: d.textbooks.map((b) => ({ ...b, authors: b.author })),
      original_text: d.raw_text,
      source_pages: d.source_pages,
      file_name: d.file_name,
      reviewed_warnings: d.reviewed_warnings ?? [],
    },
    learning_outcomes: d.outcomes,
    assessments,
  };
}
export async function confirmSyllabus(
  d: SyllabusDraft,
): Promise<SyllabusDraft> {
  if (validateDraft(d).some((w) => w.blocking))
    throw new BackendError(422, "has_blocking_warnings");
  const id = d.course_id ?? (await courseId(currentCourse.name));
  const saved = await call<Syllabus>(
    `/courses/${id}/syllabus${d.id ? `/${encodeURIComponent(d.id)}` : ""}`,
    {
      method: d.id ? "PUT" : "POST",
      body: JSON.stringify(confirmationPayload(d)),
    },
  );
  return { ...d, id: saved.id, course_id: id, status: "confirmed" };
}

/** Sum of the weights the learner can see (unset or unreadable weights add nothing). */
export const weightTotal = (assessments: SyllabusDraft["assessments"]) =>
  assessments.reduce((n, a) => n + (a.weight != null && Number.isFinite(a.weight) ? a.weight : 0), 0);

type Named = { id: string; title?: string | null; code?: string | null };

/**
 * Give a course the title and code its syllabus header names (empty values change nothing).
 * Returns the renamed course, or null when nothing differed.
 */
export async function renameCourse<C extends Named>(course: C, header: { title?: unknown; code?: unknown }): Promise<C | null> {
  const patch: { title?: string; code?: string } = {};
  const title = String(header.title ?? "").trim();
  const code = String(header.code ?? "").trim();
  if (title && title !== (course.title ?? "").trim()) patch.title = title;
  if (code && code !== (course.code ?? "").trim()) patch.code = code;
  if (!Object.keys(patch).length) return null;
  const saved = await call<C | null>(`/courses/${encodeURIComponent(course.id)}`, { method: "PATCH", body: JSON.stringify(patch) });
  return saved?.id ? saved : { ...course, ...patch };
}

export function syllabusError(error: unknown): string {
  if (!(error instanceof BackendError))
    return error instanceof Error
      ? error.message
      : "Something went wrong. Please try again.";
  const codes: Record<string, string> = {
    syllabus_too_long:
      "This document is too long (limit 120,000 characters). Upload only the syllabus pages.",
    not_a_syllabus:
      "This does not look like a syllabus. Choose the right document or paste syllabus text.",
    garbled_syllabus:
      "Text in this PDF is garbled, so the syllabus could not be read. Upload the DOCX or TXT, or a PDF saved with embedded fonts.",
    file_too_large: "File exceeds 20 MB. Compress or split the file first.",
    invalid_text: "Text must be between 1 and 120,000 characters.",
    has_blocking_warnings: "Resolve blocking warnings before confirming.",
    scanned_pdf: "Scanned image PDFs are not supported yet. Paste the syllabus text instead.",
    llm_unavailable: "The parsing service is busy. Please try again.",
    invalid_llm_response: "The parsing result was invalid. Please try again.",
  };
  return (
    codes[error.code] ??
    (
      {
        0: "Could not connect to the server. Check your connection and try again.",
        400: "The file is invalid or corrupted. Please choose another file.",
        401: "Your session has expired. Please sign in again.",
        403: "You do not have permission to access this course.",
        404: "Course or source page not found. Please reload.",
        409: "The file is currently being processed. Wait a moment and try again.",
        413: "This server does not accept a file this large. Compress it or split it.",
        415: "Only PDF, DOCX or TXT files are supported.",
        422: "Invalid content. Check your syllabus and try again.",
        502: "The parsing result was invalid. Please try again.",
        503: "The service is temporarily busy. Please try again.",
      } as Record<number, string>
    )[error.status] ??
    "Could not process your request. Please try again."
  );
}

/** Reopen the reviewed data saved by confirmationPayload; never re-run the parser. */
export function restoreSavedSyllabus(saved: Syllabus): SyllabusDraft {
  let parsed: Partial<ReturnType<typeof confirmationPayload>["parsed"]> = {};
  try {
    const value = JSON.parse(saved.raw_text);
    if (value && !Array.isArray(value) && typeof value === "object")
      parsed = value;
  } catch {
    /* Older syllabuses store plain text without review metadata. */
  }
  const source_pages = parsed.source_pages || {};
  return {
    id: saved.id,
    course_id: saved.course_id,
    status: "confirmed",
    raw_text: parsed.original_text ?? saved.raw_text,
    file_name: parsed.file_name || "Saved syllabus",
    pages: Math.max(
      0,
      ...Object.keys(source_pages).map(Number).filter(Number.isFinite),
    ),
    course: parsed.course || {},
    source_pages,
    reviewed_warnings: parsed.reviewed_warnings || [],
    warnings: [],
    outcomes: saved.learning_outcomes.map((o) => ({
      ...o,
      source_page:
        o.source_page ?? parsed.outcomes?.find((p) => p.code === o.code)?.source_page,
    })),
    weeks: parsed.weeks || [],
    assessments: saved.assessments.map((a) => {
      // shortcut: backend Assessment.weight is non-null Float default 0.0 (models.py, schemas.py,
      // parse.py:_number), so null is coerced to 0 on save. Keep restoring p.weight === null &&
      // a.weight === 0 as undefined until assessments.weight becomes nullable; explicit 0% sent by
      // confirmationPayload keeps p.weight === 0 and therefore survives reload as 0.
      const p = parsed.assessments?.find((row) => row.name === a.name);
      return {
        ...p,
        ...a,
        weight:
          p && p.weight === null && a.weight === 0
            ? undefined
            : (a.weight ?? p?.weight ?? undefined),
        kind: a.kind ?? p?.kind,
        due_date: a.due_date ?? p?.due_date,
        source_page: a.source_page ?? p?.source_page,
      };
    }),
    textbooks: (parsed.textbooks || []).map((b) => ({
      ...b,
      author: b.author ?? b.authors ?? "",
    })),
  };
}
export async function fetchSavedSyllabus(courseId: string) {
  return restoreSavedSyllabus(
    await call<Syllabus>(`/courses/${encodeURIComponent(courseId)}/syllabus`),
  );
}
