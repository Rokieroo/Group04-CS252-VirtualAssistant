import { call } from "./backend";

/**
 * Self-study onboarding (#330, pathly-v1 §2): goal → self level → cited diagnostic → programme map.
 * The start call never returns answer keys; grading happens on submit.
 */
export type SelfLevel = "basic" | "intermediate" | "advanced";
export type Track = "it_cs" | "k12_vn";

export interface DiagnosticQuestion {
  id: string;
  course_code: string;
  topic: string;
  prompt: string;
  choices: string[];
  origin: "catalog" | "user_material" | "ai_formative" | string;
  source_id?: string;
  location?: string;
  source_ref: string;
  source_page: number | null;
  quote: string;
  quote_kind?: "verbatim" | "summary";
}

export interface DiagnosticStart {
  diagnostic_id: string;
  track: Track;
  provider: "llm" | "offline";
  fallback_reason?: string | null;
  questions: DiagnosticQuestion[];
}

export interface DiagnosticAnswer {
  question_id: string;
  selected_index: number | null;
  unsure: boolean;
}

export interface DiagnosticResult<Map> {
  diagnostic_summary: {
    score_pct: number;
    skill_bands: { area: string; level: SelfLevel; score_pct: number }[];
  };
  program_map: Map;
  /** Set when the chosen weekly hours cannot finish the plan by the deadline (#557). */
  pacing_warning?: string | null;
}

export function startDiagnostic(body: {
  track?: Track;
  goal_text: string;
  self_level: SelfLevel;
  weekly_hours?: number;
  target_deadline?: string | null;
}): Promise<DiagnosticStart> {
  return call("/onboarding/diagnostic:start", { method: "POST", body: JSON.stringify(body) });
}

/** Placeholder route key for an unsaved AI-drafted outline (#588); no course exists until confirmed. */
export const AI_DRAFT_ID = "ai-draft";

/** An outline the model wrote for a goal no course covers (#588): unsaved until confirmed. */
export interface GoalDraft {
  title: string;
  level: "university" | "k12";
  language: "en" | "vi";
  outcomes: { code: string; text: string }[];
  weeks: { week: number; topics: string[] }[];
}

export function draftGoalSyllabus(body: { goal_text: string; self_level: SelfLevel; weekly_hours: number }): Promise<GoalDraft> {
  return call("/syllabus:draft", { method: "POST", body: JSON.stringify(body) });
}

export function confirmGoalSyllabus(body: {
  title: string;
  level: "university" | "k12";
  language: "en" | "vi";
  syllabus: unknown;
}): Promise<{
  course: { id: string; title: string; code?: string | null; origin?: string; level?: string; gating_mode?: string };
  syllabus: { id: string; course_id: string };
}> {
  return call("/syllabus:draft/confirm", { method: "POST", body: JSON.stringify(body) });
}

export function submitDiagnostic<Map>(diagnosticId: string, answers: DiagnosticAnswer[]): Promise<DiagnosticResult<Map>> {
  return call(`/onboarding/diagnostic/${encodeURIComponent(diagnosticId)}:submit`, {
    method: "POST",
    body: JSON.stringify({ answers }),
  });
}
