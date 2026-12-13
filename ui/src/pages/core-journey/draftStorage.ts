import type { SyllabusDraft } from "../../api/core";
import type { RoadmapNode } from "../../api/types";

export const SELF_EDGE_ERROR = "A stage cannot be linked to itself.";

const DRAFT_PREFIX = "pathly.syllabusDraft.";
export const draftKey = (courseId: string) => DRAFT_PREFIX + courseId;
export const confirmingKey = (courseId: string) =>
  draftKey(courseId) + ":confirming";

/** Sign-out forgets every kept draft, so the next account in this tab never sees one. */
export function forgetSyllabusDrafts() {
  try {
    for (const key of Object.keys(sessionStorage))
      if (key.startsWith(DRAFT_PREFIX)) sessionStorage.removeItem(key);
  } catch {
    // Storage blocked: nothing was kept.
  }
}

export function store(key: string, value: string | null) {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
  } catch {
    // Storage blocked or full: the draft still lives in this view.
  }
}

export function confirmingNow(courseId: string) {
  try {
    return sessionStorage.getItem(confirmingKey(courseId)) !== null;
  } catch {
    return false;
  }
}

export function keptDraft(courseId: string): SyllabusDraft | null {
  try {
    return JSON.parse(sessionStorage.getItem(draftKey(courseId)) || "null");
  } catch {
    return null;
  }
}

export const title = (node: RoadmapNode | undefined) =>
  node?.title || "Untitled stage";
