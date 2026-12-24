/**
 * Preview (no backend) routes for the stage page. The recorded sample course has no manual
 * progress, stage check, exercise answers or per-stage uploads, so those live in previewState
 * for this tab.
 * Everything else (sources, exercises, the one sample Ask question, hints level 1, reviews) comes
 * from the recording.
 */
import { DEFAULT_PASS_THRESHOLD_PCT } from "../../../api/types";
import { previewRoute, previewState, recordedRequest } from "../../data/preview";
import type { AssessmentAttempt, AssessmentResult, PracticeOut, PracticeQuestion, StageAssessment } from "./api";

const NODE = /^\/roadmap-nodes\/([^/]+)/;
const re = (tail: string) => new RegExp(NODE.source + tail + "$");
const id = (m: RegExpMatchArray) => decodeURIComponent(m[1]);

/** Stage status the learner set in preview (mark as studied, passed check). */
export function previewStatus(nodeId: string): string | undefined {
  return previewState.read<Record<string, string>>("stage.status", {})[nodeId];
}
function setPreviewStatus(nodeId: string, status: string) {
  previewState.write("stage.status", { ...previewState.read<Record<string, string>>("stage.status", {}), [nodeId]: status });
}

/** Open the recorded stages whose strict prerequisites have all passed now, as the server's gate does. */
async function unlockAfter(nodeId: string): Promise<string[]> {
  const { responses } = (await import("../../../demo-data/course.json")).default;
  const strict = Object.entries(responses as Record<string, unknown>)
    .filter(([path]) => /^GET \/roadmaps\/[^/]+\/edges$/.test(path))
    .flatMap(([, edges]) => edges as { parent_id: string; child_id: string; kind: string }[])
    .filter((e) => e.kind === "strict");
  const opened = strict
    .filter((e) => e.parent_id === nodeId && !previewStatus(e.child_id))
    .map((e) => e.child_id)
    .filter((child) => strict.every((e) => e.child_id !== child || previewStatus(e.parent_id) === "verified_passed"));
  opened.forEach((child) => setPreviewStatus(child, "available"));
  return opened;
}

/** Files the learner added to a stage in preview (names only; nothing is uploaded). */
export function previewFiles(nodeId: string): string[] {
  return previewState.read<Record<string, string[]>>("stage.files", {})[nodeId] ?? [];
}
export function setPreviewFiles(nodeId: string, files: string[]) {
  previewState.write("stage.files", { ...previewState.read<Record<string, string[]>>("stage.files", {}), [nodeId]: files });
}

previewRoute("PATCH", re("/progress"), ({ match, body }) => {
  const status = String((body as Record<string, unknown> | null)?.status ?? "");
  if (status !== "self_marked" && status !== "in_progress") return Response.json({ detail: "invalid_status" }, { status: 422 });
  if (previewStatus(id(match)) !== "verified_passed") setPreviewStatus(id(match), status);
  return Response.json({ node_id: id(match), status: previewStatus(id(match)), course_progress_pct: status === "self_marked" ? 8 : 0 });
});

previewRoute("POST", re("/open"), () => new Response(null, { status: 204 }));

/** Four questions, one of each kind, all copied from the sample's own file (Practice.txt, page 1). */
const QUOTE = "To identify the stakeholders in a problem statement, list the end users, operational staff, project sponsors, and regulators affected by the system.";
const SOURCE = { origin: "user_material" as const, source_ref: "Practice.txt", source_page: 1, quote: QUOTE };
const QUESTIONS: StageAssessment["questions"] = [
  {
    id: "pv_q1",
    kind: "multiple_choice",
    prompt: "Who are the stakeholders to list when you frame a problem statement?",
    choices: ["Only the development team", "End users, operational staff, project sponsors, and regulators", "Only the project sponsor", "Competitors of the client"],
    ...SOURCE,
  },
  { id: "pv_q2", kind: "true_false", prompt: "Regulators can be stakeholders of a system even if they never use it.", choices: ["True", "False"], ...SOURCE },
  { id: "pv_q3", kind: "fill_blank", prompt: "List the end users, operational staff, project sponsors, and ____ affected by the system.", choices: [], ...SOURCE },
  { id: "pv_q4", kind: "short_answer", prompt: "In your own words: why list every stakeholder before you design a solution?", choices: [], ...SOURCE },
];
const norm = (t: string) => t.trim().toLowerCase().replace(/[.!?,;:]+$/, "");
/**
 * Preview grading only. The real server grades fill-in and written answers (planned contract,
 * see QuestionKind in api.ts); here a written answer counts when it names who is affected.
 */
function grade(q: (typeof QUESTIONS)[number], a: { selected_index?: number; answer_text?: string } | undefined) {
  if (q.id === "pv_q1") return { correct: a?.selected_index === 1, selected_index: a?.selected_index ?? -1, correct_index: 1, explanation: "The source lists four groups affected by the system." };
  if (q.id === "pv_q2") return { correct: a?.selected_index === 0, selected_index: a?.selected_index ?? -1, correct_index: 0, explanation: "Regulators are named among the groups affected by the system." };
  const text = a?.answer_text ?? "";
  if (q.id === "pv_q3")
    return { correct: norm(text) === "regulators" || norm(text) === "regulator", answer_text: text, expected_answer: "regulators", explanation: "The fourth group in the list is the regulators." };
  const named = /(user|staff|sponsor|regulator|affect|everyone|need)/i.test(text) && text.trim().length >= 15;
  return {
    correct: named,
    answer_text: text,
    expected_answer: "So the solution serves everyone it affects: end users, staff, sponsors and regulators.",
    explanation: "The page asks you to list everyone affected before designing, so no group's needs are missed.",
  };
}

previewRoute("GET", re("/assessment"), async ({ match }) => {
  // The catalog seed changes the UUIDs each time the sample is exported.
  const { responses } = (await import("../../../demo-data/course.json")).default;
  const pages = Object.entries(responses as Record<string, unknown>)
    .filter(([path]) => path.startsWith("GET /courses/") && path.endsWith("/sources"))
    .flatMap(([, rows]) => rows as { id: string; file_name: string; page: number; text: string }[]);
  const source = pages.find((p) => p.file_name === SOURCE.source_ref && p.page === SOURCE.source_page && p.text?.includes(QUOTE));
  const questions = QUESTIONS.map((q) => ({ ...q, source_id: source?.id ?? null }));
  const out: StageAssessment = { node_id: id(match), title: "Stage check", threshold_pct: DEFAULT_PASS_THRESHOLD_PCT, time_limit_seconds: 600, questions };
  return Response.json(out);
});

const PRACTICE_QUESTIONS: Omit<PracticeQuestion, "source_id">[] = [
  {
    prompt: "Which operational group should you include alongside end users and sponsors when framing a system?",
    choices: ["Operational staff", "Unrelated departments", "Competing vendors", "External advertisers"],
    correct_index: 0,
    explanation: "The page explicitly names operational staff among the stakeholders affected by the system.",
    origin: "ai_formative",
    location: "p.1",
    source_ref: "Practice.txt",
    source_page: 1,
    quote: QUOTE,
  },
  {
    prompt: "Why does the sample text instruct teams to identify regulators during problem framing?",
    choices: [
      "They write all user stories",
      "They are affected by the system and must be considered as stakeholders",
      "They replace project sponsors",
      "They run daily stand-ups",
    ],
    correct_index: 1,
    explanation: "The passage lists regulators as one of the groups affected by the system.",
    origin: "ai_formative",
    location: "p.1",
    source_ref: "Practice.txt",
    source_page: 1,
    quote: QUOTE,
  },
  {
    prompt: "Which choice is NOT listed as a stakeholder group in the problem-statement note?",
    choices: ["End users", "Operational staff", "Project sponsors", "Social media influencers"],
    correct_index: 3,
    explanation: "Only end users, operational staff, project sponsors, and regulators are named.",
    origin: "ai_formative",
    location: "p.1",
    source_ref: "Practice.txt",
    source_page: 1,
    quote: QUOTE,
  },
];

previewRoute("POST", re("/practice:generate"), async ({ match, body }) => {
  const { responses } = (await import("../../../demo-data/course.json")).default;
  const pages = Object.entries(responses as Record<string, unknown>)
    .filter(([path]) => path.startsWith("GET /courses/") && path.endsWith("/sources"))
    .flatMap(([, rows]) => rows as { id: string; file_name: string; page: number; text: string }[]);
  const source = pages.find((p) => p.file_name === SOURCE.source_ref && p.page === SOURCE.source_page && p.text?.includes(QUOTE));
  const rawAvoid = (body as { avoid?: unknown } | null)?.avoid;
  const avoid = new Set(
    Array.isArray(rawAvoid)
      ? rawAvoid.map((item) => String(item).trim().toLowerCase().replace(/\s+/g, " "))
      : [],
  );
  const questions: PracticeQuestion[] = PRACTICE_QUESTIONS
    .filter((q) => !avoid.has(q.prompt.trim().toLowerCase().replace(/\s+/g, " ")))
    .map((q) => ({ ...q, source_id: source?.id ?? null }));
  const out: PracticeOut = {
    node_id: id(match),
    provider: "offline",
    fallback_reason: "preview",
    questions,
  };
  return Response.json(out);
});

previewRoute("GET", re("/assessment/attempts"), ({ match, url }) => {
  const nodeId = id(match);
  const raw = Number(url.searchParams.get("limit"));
  const limit = Number.isFinite(raw) && raw > 0 ? raw : 10;
  const mine = previewState.read<Record<string, (AssessmentAttempt & AssessmentResult)[]>>("stage.checkAttempts", {})[nodeId] ?? [];
  return Response.json({ node_id: nodeId, attempts: mine.slice(0, limit) });
});

previewRoute("POST", re("/assessment:submit"), async ({ match, body }) => {
  const answers = ((body as Record<string, unknown> | null)?.answers ?? []) as { question_id: string; selected_index?: number; answer_text?: string }[];
  const results = QUESTIONS.map((q) => ({ question_id: q.id, source_ref: "Practice.txt", source_page: 1, quote: QUOTE, ...grade(q, answers.find((x) => x.question_id === q.id)) }));
  const score = Math.round((results.filter((r) => r.correct).length / QUESTIONS.length) * 100);
  const passed = score >= DEFAULT_PASS_THRESHOLD_PCT;
  const nodeId = id(match);
  if (passed) setPreviewStatus(nodeId, "verified_passed");
  const out: AssessmentResult = {
    score_pct: score,
    best_test_score: score,
    passed,
    threshold_pct: DEFAULT_PASS_THRESHOLD_PCT,
    new_status: passed ? "verified_passed" : "needs_review",
    unlocked_next_node_ids: passed ? await unlockAfter(nodeId) : [],
    weak_topics: passed ? [] : ["Problem framing"],
    recommended_level: passed ? "intermediate" : "basic",
    question_results: results,
    recommended_resources: [],
  };
  const all = previewState.read<Record<string, (AssessmentAttempt & AssessmentResult)[]>>("stage.checkAttempts", {});
  const mine = all[nodeId] ?? [];
  const attempt: AssessmentAttempt & AssessmentResult = {
    attempt_id: `pv-check-${nodeId}-${mine.length + 1}`,
    submitted_at: new Date().toISOString(),
    ...out,
  };
  previewState.write("stage.checkAttempts", { ...all, [nodeId]: [attempt, ...mine] });
  return Response.json(out);
});

/**
 * Answers to practice exercises. The recording has no attempts, and its exercises carry no
 * automatic key (auto_grade: false), so the answer is kept for this tab and left unmarked,
 * as the server does for such exercises. The recorded quote review holds the source's answer.
 */
previewRoute("POST", re("/exercises/([^/]+)/attempts"), async ({ match, body }) => {
  const response = String((body as Record<string, unknown> | null)?.response ?? "").trim();
  if (!response) return Response.json({ detail: "empty_response" }, { status: 422 });
  const exerciseId = decodeURIComponent(match[2]);
  const all = previewState.read<Record<string, string[]>>("stage.attempts", {});
  const mine = [...(all[exerciseId] ?? []), response];
  previewState.write("stage.attempts", { ...all, [exerciseId]: mine });
  return Response.json({ id: `pv-attempt-${exerciseId}-${mine.length}`, exercise_id: exerciseId, correct: null, source_answer: await recordedAnswer(exerciseId), solution_ref: null });
});

async function recordedAnswer(exerciseId: string): Promise<string | null> {
  const { responses } = (await import("../../../demo-data/course.json")).default;
  const quotes = Object.entries(responses as Record<string, unknown>)
    .filter(([path]) => path.endsWith("/exercises:review"))
    .flatMap(([, reply]) => (reply as { exercises: { id: string; answer: string | null }[] }).exercises);
  return quotes.find((q) => q.id === exerciseId)?.answer ?? null;
}

/** A practice rating is accepted, but the recorded review queue does not change. */
previewRoute("POST", re("/exercises/([^/]+)/reviews"), ({ match, body }) =>
  Response.json({ item_id: decodeURIComponent(match[2]), node_id: id(match), rating: body && "rating" in body ? body.rating : null }, { status: 201 }),
);

/** Lay the preview's added files over the recorded materials of a stage. */
previewRoute("GET", re("/materials"), ({ match, url }) => {
  const extra = previewFiles(id(match));
  if (!extra.length) return undefined;
  return (async () => {
    const base = await recordedRequest(url.toString(), { method: "GET" });
    const raw = (base.ok ? await base.json() : { node_id: id(match), files: [] }) as { node_id: string; files: { file_name: string }[] };
    const files = [
      ...raw.files.filter((f) => !extra.includes(f.file_name)),
      ...extra.map((name, i) => ({ file_name: name, status: "attached", pages: [{ source_id: `pv-${i}-${name}`, page: 1, confidence: 1, method: "manual" }] })),
    ];
    return Response.json({ ...raw, files });
  })();
});
