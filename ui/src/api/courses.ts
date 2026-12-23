import { checkFile } from "../concepts";
import { BackendError, call, session } from "./backend";
import { postSource } from "./uploads";

// Spec 8.1–8.2 on the real backend.
export type UploadResult = {
  file_name: string;
  pages: number;
  status: "processing" | "processed" | "error";
  warning?: "scanned_pdf" | "unreadable_pages" | null;
  unreadable_pages?: number[];
  /** The same words were stored already, so nothing changed (#626). */
  unchanged?: boolean;
};
type Code =
  | "not_pdf"
  | "unsupported_type"
  | "file_too_large"
  | "invalid_pdf"
  | "invalid_file"
  | "scanned_pdf"
  | "concepts_unavailable"
  | "items_unavailable"
  | "upload_in_progress";
const CODES: readonly string[] = [
  "not_pdf",
  "unsupported_type",
  "file_too_large",
  "invalid_pdf",
  "invalid_file",
  "scanned_pdf",
  "concepts_unavailable",
  "items_unavailable",
  "upload_in_progress",
];
export class ApiError extends Error {
  constructor(public code: Code) {
    super(code);
  }
}

// shortcut: one fixed course until the course list (S2) lets the user pick one.
export const currentCourse = {
  id: "csc10014",
  name: "CS252 - Computational Thinking",
};

/** Known backend codes become ApiError (shown from ERRORS); others keep their message. */
async function backend<T>(path: string, init?: RequestInit): Promise<T> {
  try {
    return await call<T>(path, init);
  } catch (err) {
    if (err instanceof BackendError && CODES.includes(err.code))
      throw new ApiError(err.code as Code);
    throw err;
  }
}

const courseIds = new Map<string, Promise<string>>();
/** The signed-in user's course with this title, created on first use. */
export function courseId(title: string): Promise<string> {
  const key = `${session.get()}|${title}`;
  let id = courseIds.get(key);
  if (!id) {
    id = backend<{ id: string; title: string }[]>("/courses").then(
      async (courses) =>
        courses.find((c) => c.title === title)?.id ??
        (
          await backend<{ id: string }>("/courses", {
            method: "POST",
            body: JSON.stringify({ title }),
          })
        ).id,
    );
    id.catch(() => courseIds.delete(key)); // retry the lookup next time
    courseIds.set(key, id);
  }
  return id;
}

export type ApiMaterialKind = "slides" | "textbook" | "past_exam" | "other";

export async function uploadSource(
  course: string,
  file: File,
  selectedCourseId?: string,
  materialKind?: ApiMaterialKind,
): Promise<UploadResult> {
  const rejected = checkFile(file);
  if (rejected) throw new ApiError(rejected);
  const form = new FormData();
  form.append("file", file);
  if (materialKind) form.append("material_kind", materialKind);
  // Slow on purpose: the vision model reads the slides before this returns.
  const result = await postSource<UploadResult>(
    selectedCourseId || (await courseId(course)),
    form,
    backend,
  );
  return { ...result, warning: result.warning ?? undefined };
}
