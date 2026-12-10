/**
 * Typed client for the programme roadmap (#337): GET /program-map, prerequisite proposals and
 * learner-drawn course prerequisites (#322), plus the per-course material calls the cards use.
 * Everything goes through call() from api/backend, so the bearer and preview transport apply.
 */
import { BackendError, call } from "../../../api/backend";
import { uploadSource } from "../../../api/courses";
import { liveCoreService, type SyllabusDraft } from "../../../api/core";
import { fetchRoadmapGraph } from "../../../api/graph";
import { uploadSyllabus } from "../../../api/syllabus";
import type { Syllabus } from "../../../api/types";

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

/** Upload a syllabus file to the course and parse it into a draft (nothing is confirmed yet). */
export const addSyllabus = (courseId: string, file: File) => uploadSyllabus(file, { courseId });

/** Upload slides, a textbook or past exams; the backend maps them onto the roadmap in a job. */
export const addMaterial = (courseId: string, title: string, file: File) => uploadSource(title, file, courseId);

/** The course's confirmed syllabus, or null when it has none (404). Other errors are thrown. */
async function savedSyllabus(courseId: string): Promise<Syllabus | null> {
  try {
    return await call<Syllabus>(`/courses/${enc(courseId)}/syllabus`);
  } catch (e) {
    if (e instanceof BackendError && e.status === 404) return null;
    throw e;
  }
}

/** Where the syllabus review page (roadmap/Syllabus.tsx) looks for an unconfirmed draft. */
export const draftKey = (courseId: string) => "pathly.syllabusDraft." + courseId;

/** Keep a draft for the review page, which reads it when the server has no syllabus yet. */
export function keepDraft(courseId: string, draft: SyllabusDraft) {
  try {
    sessionStorage.setItem(draftKey(courseId), JSON.stringify(draft));
  } catch {
    /* storage blocked: the review page parses again */
  }
}

export type BuildResult =
  | { ok: true; roadmapId: string; sprout: Sprout }
  /** The parsed syllabus has problems the learner should fix on the review page first. */
  | { ok: false; review: true; draft: SyllabusDraft | null };

/**
 * Turn a course's syllabus into its roadmap. A syllabus uploaded in this session (`draft`)
 * wins, so "Replace" really replaces; else the confirmed syllabus; else a fresh parse of the
 * stored syllabus file `storedAs`. A draft with blocking warnings goes to review instead.
 */
export async function buildRoadmap(
  courseId: string,
  { draft, storedAs }: { draft?: SyllabusDraft | null; storedAs?: string | null } = {},
): Promise<BuildResult> {
  let syllabusId = draft ? undefined : (await savedSyllabus(courseId))?.id;
  if (!syllabusId) {
    let d = draft ?? null;
    if (!d && storedAs) {
      // Parse the copy already stored on the server; the placeholder file is never uploaded.
      d = await uploadSyllabus(new File(["stored"], storedAs), { courseId, storedAs });
    }
    if (!d) return { ok: false, review: true, draft: null };
    try {
      syllabusId = (await liveCoreService.confirm(d)).id;
      try {
        sessionStorage.removeItem(draftKey(courseId));
      } catch {
        /* nothing kept */
      }
    } catch (e) {
      if (e instanceof Error && e.message === "has_blocking_warnings") return { ok: false, review: true, draft: d };
      throw e;
    }
  }
  const roadmap = await liveCoreService.generate(syllabusId, courseId);
  const topics = roadmap.nodes.filter((n) => n.type === "topic").map((n) => ({ id: n.id, title: n.title }));
  const ids = new Set(topics.map((t) => t.id));
  const links = roadmap.edges
    .filter((e) => ids.has(e.parent_id) && ids.has(e.child_id))
    .map((e) => ({ parent: e.parent_id, child: e.child_id }));
  return { ok: true, roadmapId: roadmap.id, sprout: { topics, links } };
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
