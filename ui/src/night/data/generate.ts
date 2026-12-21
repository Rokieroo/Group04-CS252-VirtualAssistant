/**
 * Roadmap generation for the Night screens. The server commits the roadmap before it answers
 * the POST, so a failure while reading its edges afterwards must not look like a failed build:
 * a retry would generate a second roadmap with fresh node ids. The edges are only enrichment
 * (the build animation and the link count), so they are read twice and then given up on.
 */
import { BackendError, call } from "../../api/backend";
import { resolveRoadmapWeeks } from "../../api/assessmentWeek";
import type { Edge, RoadmapDraft } from "../../api/core";
import type { Roadmap } from "../../api/types";

export interface Generated {
  roadmap: RoadmapDraft;
  /** False when the roadmap was committed but its edges could not be read; `edges` is then []. */
  edgesRead: boolean;
}

/**
 * One Idempotency-Key per Build (#436). It is kept until the server answers, so Build again
 * after a lost response sends the same key and gets the first roadmap back instead of a
 * second one. Session storage keeps it across a reload of the tab.
 */
const KEY_PREFIX = "pathly.roadmap-generate-key.v1:";
const pendingKeys = new Map<string, string>();

function storage(): Storage | null {
  try {
    return globalThis.sessionStorage ?? null;
  } catch {
    return null;
  }
}

export function buildKey(courseId: string, syllabusId: string): string {
  const slot = `${KEY_PREFIX}${courseId}:${syllabusId}`;
  let stored: string | null = null;
  if (!pendingKeys.has(slot)) {
    try {
      stored = storage()?.getItem(slot) ?? null;
    } catch {
      /* storage blocked: fall back to in-memory key for this tab */
    }
  }
  let key = pendingKeys.get(slot) ?? stored;
  if (!key) {
    key = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    pendingKeys.set(slot, key);
    try {
      storage()?.setItem(slot, key);
    } catch {
      /* storage full or blocked: the in-memory key still covers this tab */
    }
  } else {
    pendingKeys.set(slot, key);
  }
  return key;
}

export function forgetBuildKey(courseId: string, syllabusId: string) {
  const slot = `${KEY_PREFIX}${courseId}:${syllabusId}`;
  pendingKeys.delete(slot);
  try {
    storage()?.removeItem(slot);
  } catch {
    /* nothing stored */
  }
}

export async function generateRoadmap(syllabusId: string, courseId: string): Promise<Generated> {
  let r: Roadmap;
  try {
    r = await call<Roadmap>(`/courses/${encodeURIComponent(courseId)}/roadmap:generate`, {
      method: "POST",
      headers: { "Idempotency-Key": buildKey(courseId, syllabusId) },
      body: JSON.stringify({ syllabus_id: syllabusId }),
    });
  } catch (error) {
    // A 4xx (except 408 Request Timeout) means the server refused the build, so nothing exists
    // under this key. On timeout, network error (status 0), or 5xx the build may still commit.
    if (error instanceof BackendError && error.status >= 400 && error.status < 500 && error.status !== 408) {
      forgetBuildKey(courseId, syllabusId);
    }
    throw error;
  }
  forgetBuildKey(courseId, syllabusId);
  return withEdges(r);
}

/** A stored roadmap as the build screens use it, with its edges when they can be read. */
export async function withEdges(r: Roadmap): Promise<Generated> {
  let edges: Edge[] | null = null;
  for (let attempt = 0; attempt < 2 && !edges; attempt++) {
    try {
      edges = await call<Edge[]>(`/roadmaps/${encodeURIComponent(r.id)}/edges`);
    } catch {
      /* the roadmap exists either way; the screen reloads it */
    }
  }
  return {
    roadmap: { id: r.id, course_id: r.course_id, nodes: resolveRoadmapWeeks(r.nodes ?? []), edges: edges ?? [], overloaded_weeks: [] },
    edgesRead: edges != null,
  };
}
