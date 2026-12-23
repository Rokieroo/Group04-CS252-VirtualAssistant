import rawMock from "../demo-data/pathly-v1-mock.json";

export type AccountTrack = "it_cs" | "k12_vn";
export type InputType = "detailed_weekly" | "outcomes_or_topics" | "program_curriculum";
export type TopicOrigin = "syllabus" | "user_custom";
export type CourseOrigin = "curriculum_seed" | "syllabus_import" | "ai_draft";
export type CourseEdgeOrigin = "curriculum_seed" | "llm_inferred" | "user";
export type StageEdgeKind = "strict" | "soft";
export type StageEdgeOrigin = "llm" | "user" | "week_order";
export type QuestionOrigin = "catalog" | "user_material" | "ai_formative";
export type QuestionKind = "multiple_choice" | "true_false" | "fill_blank" | "short_answer";
export type ProficiencyLevel = "basic" | "intermediate" | "advanced";
export type StageStatus =
  | "locked"
  | "available"
  | "in_progress"
  | "self_marked"
  | "verified_passed"
  | "needs_review";
export type ProposalAction =
  | "adjust_minutes"
  | "skip_known"
  | "add_foundation"
  | "split_week"
  | "reorder_within_week";
export type LibraryKind = "textbook" | "user_material" | "external";
export type InsightTone = "encourage" | "nudge" | "celebrate";
export type CompanionMode = "off" | "buddy" | "mentor" | "girlfriend";
export type GirlfriendAccess = "hidden" | "locked" | "confirm" | "available";
export type ProviderKind = "llm" | "offline";

export interface LabelMap {
  course_info: string;
  outcomes: string;
  content: string;
  assessment: string;
  textbook: string;
  tab_roadmap: string;
  tab_library: string;
  tab_schedule: string;
}

export type QuestionLevel = "recall" | "apply" | "analyze";
export type CheckTier = "full" | "basic";

export interface CitedQuestion {
  id: string;
  kind?: QuestionKind;
  level?: QuestionLevel;
  prompt: string;
  choices: string[];
  origin: QuestionOrigin;
  /** As served by the API (DiagnosticQuestionOut / StageQuestionOut). */
  source_id: string | null;
  /** "p.<page>", or the source reference when there is no page. */
  location: string;
  source_ref: string;
  source_page: number | null;
  quote: string;
}

export interface DiagnosticQuestion extends CitedQuestion {
  course_code: string;
  topic: string;
  quote_kind?: "verbatim" | "summary";
}

export interface DiagnosticStartOut {
  diagnostic_id: string;
  track: AccountTrack;
  provider: ProviderKind;
  fallback_reason: string | null;
  questions: DiagnosticQuestion[];
}

export interface ParseWarning {
  code: string;
  message: string;
  blocking: boolean;
  path?: string;
}

export interface CourseInfo {
  id?: string;
  code: string;
  title: string;
  credits: number | null;
  language?: string;
  term_start: string | null;
  term_end: string | null;
  description: string;
  source_page: number | null;
}

export interface SyllabusOutcome {
  code: string;
  text: string;
  bloom_level: string;
  source_page: number | null;
}

export interface SyllabusAssessment {
  id?: string;
  title: string;
  kind: string;
  weight: number;
  due_week: number | null;
  due_date: string | null;
  resolved_week: number | null;
  source_page: number | null;
}

export interface SyllabusTextbook {
  id?: string;
  title: string;
  authors: string;
  required: boolean;
  url?: string | null;
  source_page: number | null;
}

export interface SyllabusParseOut {
  syllabus_id: string;
  input_type: InputType;
  confidence: number;
  guidance_message: string;
  provider: ProviderKind;
  fallback_reason: string | null;
  warnings: ParseWarning[];
  course_info: CourseInfo;
  outcomes: SyllabusOutcome[];
  weeks: {
    week: number;
    estimated: boolean;
    source_page: number | null;
    topics: { title: string; origin: TopicOrigin; source_page: number | null }[];
  }[];
  assessments: SyllabusAssessment[];
  textbooks: SyllabusTextbook[];
  program_courses: {
    code: string;
    title: string;
    credits: number | null;
    tier: number;
    source_page: number | null;
  }[];
  program_edges: {
    parent_course_code: string;
    child_course_code: string;
    origin: CourseEdgeOrigin;
    reason: string;
  }[];
}

export interface ProgramMapOut {
  track: AccountTrack;
  up_next: {
    course_id: string;
    roadmap_id: string;
    course_title: string;
    node_id: string;
    week: number | null;
    title: string;
    reason: string;
  } | null;
  term_progress_pct: number;
  tiers: { tier: number; label: string }[];
  courses: {
    id: string;
    roadmap_id: string | null;
    code: string;
    title: string;
    tier: number;
    status: StageStatus;
    progress_pct: number;
    origin: CourseOrigin;
  }[];
  edges: {
    parent_course_id: string;
    child_course_id: string;
    origin: CourseEdgeOrigin;
    reason: string;
  }[];
}

export interface WorkspaceStage {
  node_id: string;
  week: number | null;
  title: string;
  type: "topic" | "milestone";
  origin: TopicOrigin;
  source_page: number | null;
  status: StageStatus;
  gate_locked: boolean;
  mastery: number;
  best_test_score: number | null;
  est_minutes: number;
  outcome_codes: string[];
}

export interface WorkspaceEdge {
  parent_node_id: string;
  child_node_id: string;
  kind: StageEdgeKind;
  origin: StageEdgeOrigin;
  reason: string;
}

export interface CourseWorkspaceOut {
  roadmap_id: string;
  course_info: CourseInfo & { id: string };
  outcomes: SyllabusOutcome[];
  textbooks: (SyllabusTextbook & { id: string })[];
  assessments: (SyllabusAssessment & { id: string })[];
  stages: WorkspaceStage[];
  edges: WorkspaceEdge[];
}

export interface LibraryOut {
  items: {
    id: string;
    course_id: string;
    kind: LibraryKind;
    title: string;
    proficiency_level: ProficiencyLevel | null;
    verified: boolean;
    url?: string | null;
    source_page?: number | null;
    pages?: number;
  }[];
}

export interface CourseInsightsOut {
  course_id: string;
  current_week: number;
  total_stages: number;
  verified_passed_count: number;
  self_marked_count: number;
  remaining_to_pass_stage: number;
  avg_study_to_test_hours: number | null;
  last_test_score_pct: number | null;
  tone: InsightTone;
  provider: ProviderKind;
  fallback_reason: string | null;
  message_vi: string;
  message_en?: string;
}

export interface RoadmapProposalOut {
  proposal_id: string;
  provider: ProviderKind;
  fallback_reason: string | null;
  summary: string;
  changes: {
    node_id: string;
    action: ProposalAction;
    from_value: number | string | null;
    to_value: number | string | null;
    reason: string;
  }[];
}

export interface StageAssessmentAttemptSummaryOut {
  attempt_id: string;
  submitted_at: string | null;
  score_pct: number | null;
  best_test_score: number | null;
  passed: boolean | null;
  threshold_pct: number;
  new_status: StageStatus;
  weak_topics: string[];
  recommended_level: ProficiencyLevel | null;
}

export interface StageAssessmentOut {
  node_id: string;
  title: string;
  threshold_pct: number;
  time_limit_seconds: number;
  provider: ProviderKind;
  check_tier?: CheckTier;
  fallback_reason: string | null;
  questions: CitedQuestion[];
  last_attempt?: StageAssessmentAttemptSummaryOut | null;
}

export interface QuestionResultOut {
  question_id: string;
  level?: QuestionLevel;
  correct: boolean;
  selected_index: number | null;
  correct_index: number | null;
  answer_text?: string | null;
  expected_answer?: string | null;
  explanation: string;
  choice_explanations?: string[];
  source_ref: string;
  source_page: number | null;
  quote: string;
}

export interface AssessmentSubmitOut {
  attempt_id?: string | null;
  submitted_at?: string | null;
  score_pct: number;
  best_test_score: number;
  passed: boolean;
  threshold_pct: number;
  new_status: StageStatus;
  unlocked_next_node_ids: string[];
  weak_topics: string[];
  recommended_level: ProficiencyLevel;
  question_results: QuestionResultOut[];
  recommended_resources: {
    id: string;
    title: string;
    url: string;
    format: string;
    proficiency_level: ProficiencyLevel;
    verified: boolean;
    reason: string;
  }[];
}

export interface CompanionChatOut {
  reply: string;
  provider: ProviderKind;
  fallback_reason: string | null;
  safety_flag: boolean;
}

export interface CompanionSample extends CompanionChatOut {
  mode: CompanionMode;
  girlfriend_access: GirlfriendAccess;
}

export interface PathlyV1Mock {
  contract_version: "pathly-v1";
  gating_pass_threshold: number;
  label_maps: Record<"university" | "k12", LabelMap>;
  diagnostic: DiagnosticStartOut;
  mock_answer_key: Record<string, number>;
  syllabus_parse_sample: SyllabusParseOut;
  program_map: ProgramMapOut;
  course_workspaces: Record<string, CourseWorkspaceOut>;
  library: LibraryOut;
  insights: Record<string, CourseInsightsOut>;
  roadmap_proposal_sample: RoadmapProposalOut;
  stage_assessment_sample: StageAssessmentOut;
  stage_assessment_submit_sample: AssessmentSubmitOut;
  companion_sample: CompanionSample;
}

const typedMock = rawMock as PathlyV1Mock;

/** Load the bundled pathly-v1 contract mock data for parallel UI development (#315). */
export function loadPathlyV1Mock(): PathlyV1Mock {
  return typedMock;
}
