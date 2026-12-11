/**
 * Roadmap generation for the Night screens. The server commits the roadmap before it answers
 * the POST, so a failure while reading its edges afterwards must not look like a failed build:
 * a retry would generate a second roadmap with fresh node ids. The edges are only enrichment
 * (the build animation and the link count), so they are read twice and then given up on.
 */
import { call } from "../../api/backend";
import { resolveRoadmapWeeks } from "../../api/assessmentWeek";
import type { Edge, RoadmapDraft } from "../../api/core";
import type { Roadmap } from "../../api/types";

export interface Generated {
  roadmap: RoadmapDraft;
  /** False when the roadmap was committed but its edges could not be read; `edges` is then []. */
  edgesRead: boolean;
}

export async function generateRoadmap(syllabusId: string, courseId: string): Promise<Generated> {
  const r = await call<Roadmap>(`/courses/${encodeURIComponent(courseId)}/roadmap:generate`, {
    method: "POST",
    body: JSON.stringify({ syllabus_id: syllabusId }),
  });
  let edges: Edge[] | null = null;
  for (let attempt = 0; attempt < 2 && !edges; attempt++) {
    try {
      edges = await call<Edge[]>(`/roadmaps/${encodeURIComponent(r.id)}/edges`);
    } catch {
      /* the roadmap exists either way; the screen reloads it */
    }
  }
  return {
    roadmap: { id: r.id, course_id: r.course_id, nodes: resolveRoadmapWeeks(r.nodes), edges: edges ?? [], overloaded_weeks: [] },
    edgesRead: edges != null,
  };
}
