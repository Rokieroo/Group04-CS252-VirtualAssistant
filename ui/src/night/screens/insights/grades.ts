import type { CourseWorkspace } from "../../../api/courseWorkspace";
import { DEFAULT_PASS_THRESHOLD_PCT } from "../../../api/types";
import { stageTone } from "../roadmap/model";

/**
 * Performance and a grade estimate for one course, from its workspace (GET /courses/{id}/workspace).
 * There is no grade API: the estimate is the learner's own evidence on the weeks each assessment
 * covers, weighted like the syllabus. It is a guide, never a grade, and says how much it rests on.
 */
type WsStage = CourseWorkspace["stages"][number] & { type?: string };
type WsLike = Omit<CourseWorkspace, "stages"> & { stages: WsStage[] };

/** Topic stages only (milestones are exams/deadlines, not study stages; matches roadmap/model.ts). */
const isTopicStage = (s: WsStage) => !s.hidden && s.type !== "milestone";

const clamp = (n: number) => Math.max(0, Math.min(1, n));
const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
const weekOf = (s: WsStage) => s.resolved_week ?? s.week ?? null;

/** A stage's evidence (0–1): its best stage-check score, else its mastery once study started; null when nothing is known. */
export function stageScore(s: WsStage): number | null {
  if (s.best_test_score != null) return clamp(s.best_test_score / 100);
  if (s.mastery != null && s.mastery > 0) return clamp(s.mastery);
  return null;
}

export type AssessmentEstimate = {
  id: string;
  title: string;
  week: number | null;
  weight: number;
  /** 0–1, or null when no covered stage has evidence yet. */
  estimate: number | null;
  /** Covered stages with evidence / all covered stages. */
  evidence: number;
  covered: number;
};

export type CourseEstimate = {
  assessments: AssessmentEstimate[];
  /** Weighted estimate over the assessments that have one (0–1), or null. */
  grade: number | null;
  /** Share of the total weight the grade estimate rests on (0–1). */
  basis: number;
  mastery: number | null;
  avgCheck: number | null;
  checks: number;
  verified: number;
  total: number;
  /** Up to three stages scoring under the pass mark (80%), weakest first. */
  weakest: { id: string; title: string; score: number }[];
};

export function estimateCourse(ws: WsLike): CourseEstimate {
  const stages = ws.stages.filter(isTopicStage);
  const assessments = ws.assessments.map((a): AssessmentEstimate => {
    const W = a.resolved_week;
    // An assessment covers every week up to its own; one with no week covers the whole course.
    const covered = stages.filter((s) => W == null || (weekOf(s) != null && weekOf(s)! <= W));
    const scores = covered.map(stageScore).filter((x): x is number => x != null);
    return { id: a.id, title: a.title, week: W, weight: a.weight ?? 0, estimate: mean(scores), evidence: scores.length, covered: covered.length };
  });
  const weightTotal = assessments.reduce((n, a) => n + Math.max(0, a.weight), 0);
  const known = assessments.filter((a) => a.estimate != null && a.weight > 0);
  const weightKnown = known.reduce((n, a) => n + a.weight, 0);
  const grade = weightKnown ? known.reduce((n, a) => n + a.weight * a.estimate!, 0) / weightKnown : null;
  const checks = stages.filter((s) => s.best_test_score != null);
  const weakest = stages
    .map((s) => ({ id: s.node_id, title: s.title, score: stageScore(s) }))
    .filter((s): s is { id: string; title: string; score: number } => s.score != null && s.score < DEFAULT_PASS_THRESHOLD_PCT / 100)
    .sort((a, b) => a.score - b.score)
    .slice(0, 3);
  return {
    assessments,
    grade,
    basis: weightTotal ? weightKnown / weightTotal : 0,
    mastery: mean(stages.map((s) => clamp(s.mastery ?? 0))),
    avgCheck: mean(checks.map((s) => clamp((s.best_test_score ?? 0) / 100))),
    checks: checks.length,
    verified: stages.filter((s) => s.status === "verified_passed").length,
    total: stages.length,
    weakest,
  };
}

/** Stage counts by status for a stacked bar. Known stages count as done (both are "lit" on the roadmap). */
export type StatusMix = { done: number; review: number; progress: number; available: number; locked: number };
export const MIX_ORDER = ["done", "review", "progress", "available", "locked"] as const;

export function statusMix(ws: WsLike): StatusMix {
  const mix: StatusMix = { done: 0, review: 0, progress: 0, available: 0, locked: 0 };
  for (const s of ws.stages) {
    if (!isTopicStage(s)) continue;
    const t = stageTone(s.status, s.known, s.gate_locked);
    mix[t === "known" ? "done" : t] += 1;
  }
  return mix;
}

/** Mean mastery (0–1) of each dated week's stages, in week order. */
export function masteryByWeek(ws: WsLike): { week: number; mastery: number; stages: number }[] {
  const by = new Map<number, number[]>();
  for (const s of ws.stages) {
    const w = weekOf(s);
    if (!isTopicStage(s) || w == null) continue;
    by.set(w, [...(by.get(w) ?? []), clamp(s.mastery ?? 0)]);
  }
  return [...by.entries()].sort((a, b) => a[0] - b[0]).map(([week, xs]) => ({ week, mastery: mean(xs)!, stages: xs.length }));
}
