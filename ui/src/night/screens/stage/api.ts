import { call } from "../../../api/backend";
import type { ExerciseCitation } from "../../../api/exercises";
import type { RoadmapNode, Syllabus } from "../../../api/types";

/**
 * Stage endpoints of docs/contracts/pathly-v1.md §5.1–5.2 that src/api has no wrapper for yet
 * (manual progress, open tracking, stage check, Ask, hints). Kept here because only
 * the stage uses them.
 */
const node = (id: string) => `/roadmap-nodes/${encodeURIComponent(id)}`;

export type StageProgress = { node_id: string; status: string; course_progress_pct: number };
/** PATCH …/progress: "self_marked" (one-tap Mark as studied) or "in_progress" (undo). */
export function setStageProgress(nodeId: string, status: "self_marked" | "in_progress") {
  return call<StageProgress>(`${node(nodeId)}/progress`, { method: "PATCH", body: JSON.stringify({ status }) });
}

/** POST …/open logs that a material was opened; never blocks opening it. */
export function recordOpen(nodeId: string) {
  void call(`${node(nodeId)}/open`, { method: "POST" }).catch(() => undefined);
}

/**
 * Question kinds the stage check renders and the backend generates & grades
 * (`GET /roadmap-nodes/{id}/assessment?mode=mixed` + `POST .../assessment:submit`).
 * Choice kinds (`multiple_choice`, `true_false`) submit `selected_index`;
 * text kinds (`fill_blank`, `short_answer`) submit `answer_text`.
 */
export type QuestionKind = "multiple_choice" | "true_false" | "fill_blank" | "short_answer";
export type QuestionLevel = "recall" | "apply" | "analyze";
/** Marks the blank in a fill_blank prompt, e.g. "Merging two halves takes ____ time." */
export const BLANK = /_{3,}/;
export const kindOf = (q: { kind?: QuestionKind | null; choices?: string[] }): QuestionKind =>
  q.kind ?? (q.choices?.length === 2 && /^true$/i.test(q.choices[0]) && /^false$/i.test(q.choices[1]) ? "true_false" : "multiple_choice");

export type StageQuestion = {
  id: string;
  /** Absent: multiple choice. */
  kind?: QuestionKind | null;
  level?: QuestionLevel | null;
  prompt: string;
  /** Empty for fill_blank and short_answer. */
  choices: string[];
  origin: "catalog" | "user_material" | "ai_formative";
  source_id?: string | null;
  location?: string;
  source_ref: string;
  source_page?: number | null;
  quote: string;
};
export type StageAssessment = {
  node_id: string;
  title: string;
  threshold_pct: number;
  time_limit_seconds?: number;
  provider?: "llm" | "offline";
  check_tier?: "full" | "basic";
  fallback_reason?: string | null;
  questions: StageQuestion[];
};
export type QuestionResult = {
  question_id: string;
  level?: QuestionLevel | null;
  correct: boolean;
  selected_index?: number | null;
  correct_index?: number | null;
  /** fill_blank / short_answer: what the learner wrote and what the source accepts. */
  answer_text?: string | null;
  expected_answer?: string | null;
  explanation: string;
  choice_explanations?: string[];
  source_ref: string;
  source_page?: number | null;
  quote: string;
};
export type RecommendedResource = {
  id: string;
  title: string;
  url: string;
  format: string;
  proficiency_level: string;
  verified?: boolean;
  reason: string;
};
export type AssessmentResult = {
  score_pct: number;
  best_test_score: number;
  passed: boolean;
  threshold_pct: number;
  new_status: string;
  unlocked_next_node_ids?: string[];
  weak_topics?: string[];
  recommended_level: string;
  question_results?: QuestionResult[];
  recommended_resources?: RecommendedResource[];
};
export const fetchAssessment = (nodeId: string, mode: "mixed" | "mcq" = "mixed") =>
  call<StageAssessment>(`${node(nodeId)}/assessment?mode=${mode}`);
/** One past stage check, as GET …/assessment/attempts lists it (newest first). */
export type AssessmentAttempt = { attempt_id: string; submitted_at?: string | null; score_pct?: number | null; passed?: boolean | null };
export const fetchAssessmentHistory = (nodeId: string) =>
  call<{ attempts: AssessmentAttempt[] }>(`${node(nodeId)}/assessment/attempts?limit=10`).then((r) => r.attempts);
export type StageAnswer = { question_id: string; selected_index: number } | { question_id: string; answer_text: string };
export const submitAssessment = (nodeId: string, answers: StageAnswer[]) =>
  call<AssessmentResult>(`${node(nodeId)}/assessment:submit`, { method: "POST", body: JSON.stringify({ answers }) });


/** An ungraded AI question: it carries its answer, since practice never changes progress (#600). */
export type PracticeQuestion = {
  level?: QuestionLevel | null;
  prompt: string;
  choices: string[];
  choice_explanations?: string[];
  correct_index: number;
  explanation: string;
  origin?: "ai_formative";
  source_id: string | null;
  location?: string;
  source_ref: string;
  source_page: number;
  quote: string;
};
export type PracticeOut = {
  node_id: string;
  provider: "llm" | "offline";
  check_tier?: "full" | "basic";
  fallback_reason: string | null;
  questions: PracticeQuestion[];
};
export const generatePractice = (nodeId: string, avoid: string[]) =>
  call<PracticeOut>(`${node(nodeId)}/practice:generate`, { method: "POST", body: JSON.stringify({ avoid }) });

export type Hint = { level: number; content: string; refused: boolean; reason: string | null; citation: ExerciseCitation };
export const fetchHint = (nodeId: string, exerciseId: string, level: number) =>
  call<Hint>(`${node(nodeId)}/exercises/${encodeURIComponent(exerciseId)}/hints`, { method: "POST", body: JSON.stringify({ level }) });

/**
 * POST …/exercises/{id}/attempts (#115, #163): marks an answer against the source's key and gives back what
 * the source prints, if anything; on a milestone only the mark.
 */
export type AttemptResult = { id: string; exercise_id: string; correct: boolean | null; source_answer: string | null; solution_ref: string | null };
export const submitAttempt = (nodeId: string, exerciseId: string, response: string) =>
  call<AttemptResult>(`${node(nodeId)}/exercises/${encodeURIComponent(exerciseId)}/attempts`, { method: "POST", body: JSON.stringify({ response }) });

/**
 * ADR 004: an AI-written check question must quote its source and name the page. Catalog and
 * learner-material questions are verbatim copies and only need their reference.
 */
export function isGrounded(q: StageQuestion): boolean {
  if (!q.source_ref?.trim() || !q.quote?.trim()) return false;
  return q.origin !== "ai_formative" || (typeof q.source_page === "number" && q.source_page >= 1);
}

export type Recommendation = { id: string; node_id: string; resource_ref: string; kind: string; url?: string | null; title?: string | null };
/** GET …/recommendations (#410): the node's recommendation rows, to attach feedback to. */
export const fetchRecommendations = (nodeId: string) =>
  call<{ node_id: string; recommendations: Recommendation[] }>(`${node(nodeId)}/recommendations?limit=20`).then((r) => r.recommendations ?? []);
export type RecommendationEvent = "shown" | "opened" | "helpful" | "not_helpful" | "pinned";
export const sendRecommendationEvent = (id: string, event: RecommendationEvent) =>
  call(`/recommendations/${encodeURIComponent(id)}/events`, { method: "POST", body: JSON.stringify({ event }) });
/** POST /roadmap-nodes/{node_id}/sources:feedback (#432): stores helpfulness + optional reason and hides on thumbs-down/report. */
export type SourceFeedbackOut = { status: "ok"; hidden: boolean };
export const sendSourceFeedback = (
  nodeId: string,
  body: { source_key: string; helpful: boolean; reason?: string | null },
) => call<SourceFeedbackOut>(`${node(nodeId)}/sources:feedback`, { method: "POST", body: JSON.stringify(body) });
/** The recommendation row behind a ranked source (catalog:/material: id, or the same URL). */
export function matchRecommendation(recs: Recommendation[], source: { id: string; url: string | null }): Recommendation | undefined {
  return recs.find((r) => r.resource_ref === `catalog:${source.id}` || r.resource_ref === `material:${source.id}`) ?? (source.url ? recs.find((r) => r.url === source.url) : undefined);
}

export const fetchSyllabus = (courseId: string) => call<Syllabus>(`/courses/${encodeURIComponent(courseId)}/syllabus`);

export type CourseSource = { id: string; file_name: string; kind?: string; page: number; text?: string };
export const fetchCourseSources = (courseId: string) => call<CourseSource[]>(`/courses/${encodeURIComponent(courseId)}/sources`);

/** Attach every page of an uploaded file to this stage (POST …/materials). */
export async function attachUpload(courseId: string, nodeId: string, fileName: string) {
  const pages = (await fetchCourseSources(courseId)).filter((s) => s.file_name === fileName && (s.kind ?? "material") === "material");
  for (const p of pages) await call(`${node(nodeId)}/materials`, { method: "POST", body: JSON.stringify({ source_id: p.id }) });
  return pages.length;
}

/** The format group a source belongs to, for the filter chips. */
export function formatGroup(format?: string | null): "Video" | "Article" | "Interactive" {
  const f = (format || "").toLowerCase();
  if (f.includes("video") || f.includes("lecture")) return "Video";
  if (f.includes("interactive") || f.includes("exercise") || f.includes("course") || f.includes("quiz")) return "Interactive";
  return "Article";
}

export { domainOf } from "../../../api/personalLibrary";

export const isHttp = (url?: string | null): url is string => Boolean(url && /^https?:\/\//i.test(url));
