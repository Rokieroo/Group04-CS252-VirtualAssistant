/** The newest of a course's roadmaps (GET /courses/{id}/roadmaps), or null without one. */
export const latestRoadmap = <T extends { created_at?: string }>(list: T[]): T | null =>
  [...list].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""))[0] ?? null;
