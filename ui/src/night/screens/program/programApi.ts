/**
 * Typed client for the programme roadmap (#337): GET /program-map, prerequisite proposals and
 * learner-drawn course prerequisites (#322), plus the per-course material calls the cards use.
 * Everything goes through call() from api/backend, so the bearer and preview transport apply.
 */
import { BackendError, call } from "../../../api/backend";
import { uploadSource } from "../../../api/courses";
import { liveCoreService, type SyllabusDraft } from "../../../api/core";
import { fetchRoadmapGraph } from "../../../api/graph";
import { checkSyllabusInput, uploadSyllabus } from "../../../api/syllabus";
import type { Syllabus } from "../../../api/types";
import { generateRoadmap } from "../../data/generate";
import { dropDraft, readDraft } from "../entry/drafts";

/** Checked before every request after the first, so a run never continues under another session. */
type Guard = { check(): void };
const noGuard: Guard = { check() {} };

export type CourseStatus =
  | "locked"
  | "available"
  | "in_progress"
  | "self_marked"
  | "verified_passed"
  | "needs_review"
  | string;

export interface ProgramCourse {
  id: string;
  /** null until the course has a roadmap. */
  roadmap_id: string | null;
  code: string;
  title: string;
  tier: number;
  status: CourseStatus;
  progress_pct: number;
  origin: "curriculum_seed" | "syllabus_import" | string;
}
export interface ProgramEdge {
  parent_course_id: string;
  child_course_id: string;
  origin: "curriculum_seed" | "llm_inferred" | "user" | string;
  reason: string;
  confidence?: number | null;
}
export interface ProgramUpNext {
  course_id: string;
  roadmap_id: string;
  course_title: string;
  node_id: string;
  week?: number | null;
  title: string;
  reason: string;
}
export interface ProgramMap {
  track: "it_cs" | "k12_vn";
  up_next: ProgramUpNext | null;
  term_progress_pct: number;
  tiers: { tier: number; label: string }[];
  courses: ProgramCourse[];
  edges: ProgramEdge[];
}
export interface PrereqProposal {
  created_count: number;
  provider?: "llm" | "offline";
  fallback_reason?: string | null;
  edges: ProgramEdge[];
}
/** One stored page of an uploaded file (GET /courses/{id}/sources). */
export interface SourcePage {
  id: string;
  file_name: string;
  page: number;
  kind: "syllabus" | "material" | string;
  material_kind?: "slides" | "textbook" | "past_exam" | "other" | null;
}
/** A course's topics and their links, for sprouting on the background graph. */
export interface Sprout {
  topics: { id: string; title: string }[];
  links: { parent: string; child: string }[];
}

const enc = encodeURIComponent;

export const fetchProgramMap = () => call<ProgramMap>("/program-map");

/** Infer cycle-free cross-course prerequisites and save them. */
export const proposePrereqs = () =>
  call<PrereqProposal>("/program-map/prereqs:propose", { method: "POST" });

/** A learner-drawn edge: `parentId` must be taken before `courseId`. 409 on a cycle. */
export const addCoursePrereq = (courseId: string, parentId: string, reason = "") =>
  call<ProgramEdge & { id: string }>(`/courses/${enc(courseId)}/prereqs`, {
    method: "POST",
    body: JSON.stringify({ parent_course_id: parentId, reason }),
  });

export const removeCoursePrereq = (courseId: string, parentId: string) =>
  call<void>(`/courses/${enc(courseId)}/prereqs/${enc(parentId)}`, { method: "DELETE" });

export const fetchSources = (courseId: string) => call<SourcePage[]>(`/courses/${enc(courseId)}/sources`);

/**
 * Upload a syllabus file to the course and parse it into a draft (nothing is confirmed yet).
 * The file is stored first and the stored copy parsed, so the guard runs between the two.
 */
export async function addSyllabus(courseId: string, file: File, guard: Guard = noGuard): Promise<SyllabusDraft> {
  checkSyllabusInput(file);
  const body = new FormData();
  body.append("file", file);
  body.append("kind", "syllabus");
  const up = await call<{ file_name: string }>(`/courses/${enc(courseId)}/sources`, { method: "POST", body });
  guard.check();
  return uploadSyllabus(new File(["stored"], up.file_name), { courseId, storedAs: up.file_name });
}

/** Upload slides, a textbook or past exams; the backend maps them onto the roadmap in a job. */
export const addMaterial = (
  courseId: string,
  title: string,
  file: File,
  materialKind?: "slides" | "textbook" | "past_exam" | "other",
) => uploadSource(title, file, courseId, materialKind);

/** The course's confirmed syllabus, or null when it has none (404). Other errors are thrown. */
async function savedSyllabus(courseId: string): Promise<Syllabus | null> {
  try {
    return await call<Syllabus>(`/courses/${enc(courseId)}/syllabus`);
  } catch (e) {
    if (e instanceof BackendError && e.status === 404) return null;
    throw e;
  }
}

// Unconfirmed drafts for the review page live in one place, shared with the uploader.
export { draftKey, keepDraft } from "../entry/drafts";

export type BuildResult =
  /**
   * `edgesRead` is false when the roadmap was committed but its links could not be read: the
   * sprout then has topics without links and must be replaced by a later graph read.
   */
  | { ok: true; roadmapId: string; sprout: Sprout; edgesRead: boolean }
  /** The parsed syllabus has problems the learner should fix on the review page first. */
  | { ok: false; review: true; draft: SyllabusDraft | null };

/**
 * Turn a course's syllabus into its roadmap. A syllabus uploaded in this session (`draft`, or
 * the pending draft kept for review, which survives leaving the page) wins, so "Replace"
 * really replaces; else the confirmed syllabus; else a fresh parse of the
 * stored syllabus file `storedAs`. A draft with blocking warnings goes to review instead.
 */
export async function buildRoadmap(
  courseId: string,
  {
    draft: given,
    storedAs,
    guard = noGuard,
    onConfirmed,
    syllabusId: confirmed,
  }: {
    /** A syllabus this screen already confirmed for a Build that then failed: retry from it. */
    syllabusId?: string | null;
    draft?: SyllabusDraft | null;
    storedAs?: string | null;
    guard?: Guard;
    /** Runs as soon as the draft is confirmed, so a retry after a failed generate never confirms it again. */
    onConfirmed?: (syllabusId: string) => void;
  } = {},
): Promise<BuildResult> {
  // A draft is always newer than an earlier confirmed syllabus (confirming drops the draft).
  const draft = given ?? readDraft(courseId);
  let syllabusId = draft ? undefined : confirmed || (await savedSyllabus(courseId))?.id;
  if (!syllabusId) {
    let d = draft ?? null;
    if (!d && storedAs) {
      guard.check();
      // Parse the copy already stored on the server; the placeholder file is never uploaded.
      d = await uploadSyllabus(new File(["stored"], storedAs), { courseId, storedAs });
    }
    if (!d) return { ok: false, review: true, draft: null };
    try {
      guard.check();
      syllabusId = (await liveCoreService.confirm(d)).id;
      dropDraft(courseId);
      onConfirmed?.(syllabusId);
    } catch (e) {
      if (e instanceof Error && e.message === "has_blocking_warnings") return { ok: false, review: true, draft: d };
      throw e;
    }
  }
  guard.check();
  const { roadmap, edgesRead } = await generateRoadmap(syllabusId, courseId);
  const topics = roadmap.nodes.filter((n) => n.type === "topic").map((n) => ({ id: n.id, title: n.title }));
  const ids = new Set(topics.map((t) => t.id));
  const links = roadmap.edges
    .filter((e) => ids.has(e.parent_id) && ids.has(e.child_id))
    .map((e) => ({ parent: e.parent_id, child: e.child_id }));
  return { ok: true, roadmapId: roadmap.id, sprout: { topics, links }, edgesRead };
}

/**
 * The course's newest roadmap id, or null when the server confirms it has none. Throws when
 * the list can't be read. Used after a failed build: the POST may have committed a roadmap
 * whose reply was lost, and Build must not generate a second one.
 */
export async function committedRoadmap(courseId: string): Promise<string | null> {
  const list = await call<{ id: string; created_at?: string }[]>(`/courses/${enc(courseId)}/roadmaps`);
  const latest = [...list].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""))[0];
  return latest?.id ?? null;
}

/** Topics of a mapped course, for the background graph. */
export async function fetchSprout(roadmapId: string): Promise<Sprout> {
  const g = await fetchRoadmapGraph(roadmapId);
  const topics = g.nodes.filter((n) => n.type === "topic").map((n) => ({ id: n.id, title: n.title }));
  const ids = new Set(topics.map((t) => t.id));
  return {
    topics,
    links: g.edges
      .filter((e) => ids.has(e.parent_id) && ids.has(e.child_id) && e.kind !== "covers")
      .map((e) => ({ parent: e.parent_id, child: e.child_id })),
  };
}
