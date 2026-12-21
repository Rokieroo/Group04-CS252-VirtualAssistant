/** Fallback pass mark matching backend PASS_THRESHOLD_PCT when an API response omits threshold_pct. */
export const DEFAULT_PASS_THRESHOLD_PCT = 80;

/** Proposed learning-check contract. Backend owners must review before deployment. */
export type Citation = { sourceId: string; fileName: string; page: number };
export type Question = {
  id: string;
  prompt: string;
  options: { id: string; text: string }[];
  citations: Citation[];
};
export type LearningCheck = {
  id: string;
  sessionId: string;
  title: string;
  kind: "subject" | "workflow-demo";
  threshold_pct?: number;
  questions: Question[];
};
export type Answer = { questionId: string; optionId: string };
export type CheckResult = {
  checkId: string;
  sessionId: string;
  score: number;
  passed: boolean;
  threshold_pct?: number;
  feedback: string;
  explanations: { questionId: string; text: string }[];
};
export type Submission = { attemptId: string; answers: Answer[] };
export type CheckSession = { id: string; courseId: string };
export interface LearningCheckService {
  load(session: CheckSession, signal?: AbortSignal): Promise<LearningCheck>;
  submit(
    check: LearningCheck,
    submission: Submission,
    signal?: AbortSignal,
  ): Promise<CheckResult>;
}

// Core loop (spec 8). Wire format in snake_case, as docs/openapi.json serves it;
// src/api/contract.test.ts fails when these drift from that file.
export type LearningOutcome = {
  id: string;
  syllabus_id: string;
  code: string;
  description: string;
  bloom_level: string;
  source_page?: number | null;
};
export type Assessment = {
  id: string;
  syllabus_id: string;
  name: string;
  kind?: string | null;
  weight: number;
  due_week: number | null;
  due_date?: string | null;
  resolved_week?: number | null;
  source_page?: number | null;
};
/** GET/POST/PUT /courses/{id}/syllabus (spec 8.1–8.2). */
export type Syllabus = {
  id: string;
  syllabus_id: string;
  course_id: string;
  raw_text: string;
  created_at: string;
  input_type?: "detailed_weekly" | "outcomes_or_topics" | "program_curriculum" | null;
  confidence?: number | null;
  guidance_message?: string | null;
  course_info?: Record<string, unknown> | null;
  learning_outcomes: LearningOutcome[];
  assessments: Assessment[];
  textbooks?: Record<string, unknown>[];
};
/** One step of a roadmap; a milestone ``covers`` the topic node ids it tests. */
export type RoadmapNode = {
  status?:
    | "locked"
    | "available"
    | "in_progress"
    | "done"
    | "self_marked"
    | "verified_passed"
    | "needs_review";
  gate_locked?: boolean;
  best_test_score?: number | null;
  id: string;
  roadmap_id: string;
  type: "topic" | "milestone";
  kind: "topic" | "milestone" | null;
  title: string;
  resolved_week?: number | null;
  week: number | null;
  origin?: "syllabus" | "user_custom";
  source_page?: number | null;
  duration_minutes: number | null;
  est_minutes: number | null;
  due_at: string | null;
  covers: string[];
};
/** POST /courses/{id}/roadmap:generate and GET /roadmaps/{id} (spec 8.3). */
export type Roadmap = {
  id: string;
  roadmap_id: string;
  course_id: string;
  user_id: string;
  title: string;
  created_at: string;
  nodes: RoadmapNode[];
  provider?: "llm" | "offline";
  fallback_reason?: string | null;
};
/** A web source chosen for a node (spec 8.6); the backend does not serve it yet. */
export type Resource = {
  id: string;
  rank: number;
  title: string;
  url: string;
  domain: string;
  format: "article" | "video" | "course" | "book" | "paper" | "exercise";
  language: string;
  duration_min: number | null;
  is_free: boolean;
  score: number;
  breakdown: Record<
    | "relevance"
    | "authority"
    | "level_fit"
    | "pedagogy"
    | "freshness"
    | "accessibility"
    | "community",
    number
  >;
  reason: string;
  evidence_quote: string;
  pinned: boolean;
};
/** GET /roadmap-nodes/{id}/resources (spec 8.6). */
export type NodeResources = {
  status: "searching" | "ready" | "insufficient";
  resources: Resource[];
  gaps: string[];
};

/** GET /admin/costs (issue #69): spend of resource searches, for admins. */
export type CostTotals = {
  searches: number;
  cache_hits: number;
  llm_calls: number;
  llm_calls_today: number;
  llm_cost_usd: number;
  search_cost_usd: number;
  cost_usd: number;
  cost_per_search_usd: number;
};

export type NodeCost = {
  node_id: string | null;
  node_title: string;
  searches: number;
  cache_hits: number;
  llm_calls: number;
  llm_cost_usd: number;
  search_cost_usd: number;
  cost_usd: number;
  last_search_at: string;
};

export type ProviderUsage = {
  provider: string;
  calls: number;
  errors: number;
  calls_today: number;
  error_rate: number; // errors / calls, 0..1
  avg_latency_ms: number;
  p95_latency_ms: number;
  max_latency_ms: number;
  cost_usd: number;
};

/** A provider failing more than 20% of its calls in the last hour (#161). */
export type ProviderAlert = { provider: string; calls: number; errors: number; error_rate: number };

export type DailyCost = {
  day: string;
  searches: number;
  cost_usd: number; // that day's source searches
  llm_cost_usd?: number; // every LLM call that day, searches and other features (#433)
  total_cost_usd?: number; // exact non-double-counted search_api + llm_cost_usd
};

/** LLM spend of one feature in the window (#433); "search" comes from the search log. */
export type FeatureCost = {
  feature: string;
  uses: number;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
};

export type CostReport = {
  days: number;
  since: string;
  totals: CostTotals;
  nodes: NodeCost[];
  providers: ProviderUsage[];
  daily: DailyCost[];
  by_feature?: FeatureCost[]; // #433
  alerts: ProviderAlert[];
};

/** GET /admin/catalog/health (issue #105): where the shared catalog lacks sources. */
export type SubjectGap = { subject_id: string; name: string; nodes: number };

export type ConnectorHealth = {
  connector: string;
  runs: number;
  errors: number;
  created: number;
  last_run_at: string | null;
  last_error: string | null;
};

export type DeadLink = {
  id: string;
  title: string;
  url: string;
  http_status: number | null;
  last_checked_at: string | null;
};

export type GapRun = {
  kind: "fill_gaps" | "rematch_sources";
  at: string;
  insufficient_before: number;
  insufficient_after: number;
  ingest_jobs: number;
};

export type ProviderStatus = {
  configured: boolean;
  requires_key: boolean;
  kind: "search" | "catalog" | "catalog+search";
};

export type CatalogHealth = {
  days: number;
  insufficient_nodes: number;
  gaps: SubjectGap[];
  resources: Record<string, number>;
  connectors: ConnectorHealth[];
  dead_links: number;
  dead: DeadLink[];
  gap_runs: GapRun[];
  providers?: Record<string, ProviderStatus>;
};
