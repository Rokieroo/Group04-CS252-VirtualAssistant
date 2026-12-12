/**
 * Preview (no backend) routes for the stage page. The recorded sample course has no manual
 * progress, stage check, exercise answers or per-stage uploads, so those live in previewState
 * for this tab.
 * Everything else (sources, exercises, the one sample Ask question, hints level 1, reviews) comes
 * from the recording.
 */
import { sampleRequest } from "../../../demo/sampleRequest";
import { previewRoute, previewState } from "../../data/preview";
import type { AssessmentResult, StageAssessment } from "./api";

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

/** One question copied from the sample's own file (Practice.txt, page 1). */
const QUOTE = "To identify the stakeholders in a problem statement, list the end users, operational staff, project sponsors, and regulators affected by the system.";
const CHOICES = [
  "Only the development team",
  "End users, operational staff, project sponsors, and regulators",
  "Only the project sponsor",
  "Competitors of the client",
];
const CORRECT = 1;

previewRoute("GET", re("/assessment"), ({ match }) => {
  const out: StageAssessment = {
    node_id: id(match),
    title: "Stage check",
    threshold_pct: 70,
    time_limit_seconds: 600,
    questions: [
      {
        id: "pv_q1",
        prompt: "Who are the stakeholders to list when you frame a problem statement?",
        choices: CHOICES,
        origin: "user_material",
        source_id: "00000000-0000-0000-0000-000000000152",
        source_ref: "Practice.txt",
        source_page: 1,
        quote: QUOTE,
      },
    ],
  };
  return Response.json(out);
});

previewRoute("POST", re("/assessment:submit"), ({ match, body }) => {
  const answers = ((body as Record<string, unknown> | null)?.answers ?? []) as { question_id: string; selected_index: number }[];
  const picked = answers.find((a) => a.question_id === "pv_q1")?.selected_index ?? -1;
  const passed = picked === CORRECT;
  const score = passed ? 100 : 0;
  if (passed) setPreviewStatus(id(match), "verified_passed");
  const out: AssessmentResult = {
    score_pct: score,
    best_test_score: score,
    passed,
    threshold_pct: 70,
    new_status: passed ? "verified_passed" : "needs_review",
    unlocked_next_node_ids: [],
    weak_topics: passed ? [] : ["Problem framing"],
    recommended_level: passed ? "intermediate" : "basic",
    question_results: [
      {
        question_id: "pv_q1",
        correct: passed,
        selected_index: picked,
        correct_index: CORRECT,
        explanation: "The source lists four groups affected by the system.",
        source_ref: "Practice.txt",
        source_page: 1,
        quote: QUOTE,
      },
    ],
    recommended_resources: [],
  };
  return Response.json(out);
});

/**
 * Answers to practice exercises. The recording has no attempts, and its exercises carry no
 * automatic key (auto_grade: false), so the answer is kept for this tab and left unmarked,
 * as the server does for such exercises.
 */
previewRoute("POST", re("/exercises/([^/]+)/attempts"), ({ match, body }) => {
  const response = String((body as Record<string, unknown> | null)?.response ?? "").trim();
  if (!response) return Response.json({ detail: "empty_response" }, { status: 422 });
  const exerciseId = decodeURIComponent(match[2]);
  const all = previewState.read<Record<string, string[]>>("stage.attempts", {});
  const mine = [...(all[exerciseId] ?? []), response];
  previewState.write("stage.attempts", { ...all, [exerciseId]: mine });
  return Response.json({ id: `pv-attempt-${exerciseId}-${mine.length}`, exercise_id: exerciseId, correct: null });
});

/** Lay the preview's added files over the recorded materials of a stage. */
previewRoute("GET", re("/materials"), ({ match, url }) => {
  const extra = previewFiles(id(match));
  if (!extra.length) return undefined;
  return (async () => {
    const base = await sampleRequest(url.toString(), { method: "GET" });
    const raw = (base.ok ? await base.json() : { node_id: id(match), files: [] }) as { node_id: string; files: { file_name: string }[] };
    const files = [
      ...raw.files.filter((f) => !extra.includes(f.file_name)),
      ...extra.map((name, i) => ({ file_name: name, status: "attached", pages: [{ source_id: `pv-${i}-${name}`, page: 1, confidence: 1, method: "manual" }] })),
    ];
    return Response.json({ ...raw, files });
  })();
});
