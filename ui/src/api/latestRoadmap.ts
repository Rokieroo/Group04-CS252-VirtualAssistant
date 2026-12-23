import type { Roadmap } from "./types";

/** The newest of a course's roadmaps (GET /courses/{id}/roadmaps), or null without one. */
export const latestRoadmap = (list: Roadmap[]): Roadmap | null =>
  [...list].sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
