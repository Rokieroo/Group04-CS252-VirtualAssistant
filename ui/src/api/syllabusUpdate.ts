import { call } from "./backend";
import type { Roadmap } from "./types";

/** One change a new syllabus makes to the roadmap (#230); ``before_*`` is the stored node. */
export type SyllabusChange = {
  key: string;
  action: "add" | "update" | "drop";
  kind: string;
  title: string;
  week: number | null;
  /** The stored node; on an "add" it is an archived node coming back with its history. */
  node_id: string | null;
  before_title: string | null;
  before_week: number | null;
};

/** GET /roadmaps/{id}/syllabus-changes: nothing is saved until the changes are applied. */
export type SyllabusChanges = {
  roadmap_id: string;
  changes: SyllabusChange[];
  /** Titles of the tasks whose future sessions move, appear or go if every change is applied. */
  schedule: { moved: string[]; added: string[]; dropped: string[] };
  can_undo: boolean;
};

const changesPath = (roadmapId: string) =>
  `/roadmaps/${encodeURIComponent(roadmapId)}/syllabus-changes`;

export function fetchSyllabusChanges(roadmapId: string): Promise<SyllabusChanges> {
  return call(changesPath(roadmapId));
}

/** Apply the accepted changes and replan the rest of the term; returns the roadmap. */
export function applySyllabusChanges(roadmapId: string, keys: string[]): Promise<Roadmap> {
  return call(`${changesPath(roadmapId)}:apply`, {
    method: "POST",
    body: JSON.stringify({ accept: keys }),
  });
}

/** Put back the roadmap, graph and schedule from before the latest update. */
export function undoSyllabusUpdate(roadmapId: string): Promise<Roadmap> {
  return call(`${changesPath(roadmapId)}:undo`, { method: "POST" });
}

/** The course's newest roadmap, which a new syllabus updates; null before the first. */
export async function latestRoadmapId(courseId: string): Promise<string | null> {
  const roadmaps = await call<Roadmap[]>(
    `/courses/${encodeURIComponent(courseId)}/roadmaps`,
  );
  return roadmaps[0]?.id ?? null;
}
