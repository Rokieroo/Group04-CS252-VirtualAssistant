type AssessmentTiming = {
  resolved_week?: number | null;
  due_week?: number | null;
  due_date?: string | null;
};

export function assessmentWeek(a: AssessmentTiming, topicWeeks: number[], termStart?: string) {
  if (a.due_week != null) return a.due_week;
  if (a.resolved_week !== undefined) return a.resolved_week;
  if (a.due_date) {
    const days = (Date.parse(a.due_date) - Date.parse(termStart || "")) / 86400000;
    return Number.isFinite(days) && days >= 0 ? Math.floor(days / 7) + 1 : null;
  }
  return topicWeeks.length ? Math.max(...topicWeeks) + 1 : null;
}

export function resolveRoadmapWeeks<T extends {
  type: string; week?: number | null; resolved_week?: number | null; due_at?: string | null;
}>(nodes: T[]) {
  const weeks = nodes.flatMap(n => n.type === "topic" && n.week != null ? [n.week] : []);
  return nodes.map(n => ({
    ...n,
    week: n.type === "milestone"
      ? assessmentWeek({ resolved_week: n.resolved_week, due_week: n.resolved_week === undefined ? n.week : undefined, due_date: n.due_at }, weeks)
      : n.week ?? null,
  }));
}

export const weekLabel = (week: number | null) => week === null ? "Unscheduled" : `Week ${week}`;
