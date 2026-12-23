import { call } from "./backend";
import type { ReviewSubmitResult } from "./reviews";

export type ExerciseCitation = {
  source_id: string | null;
  resource_id: string | null;
  title: string;
  page: number | null;
  url: string | null;
  institution: string | null;
  license: string;
};

export type ExerciseItem = {
  id: string;
  origin?: "catalog" | "user_material";
  location?: string;
  type: "mcq" | "numeric" | "short" | "proof" | "code";
  prompt: string | null; // null for a catalog exercise that only links to its source
  choices: string[];
  citation: ExerciseCitation;
};

export type NodeExercisesOut = {
  node_id: string;
  count: number;
  total?: number;
  exercises: ExerciseItem[];
};

/** An exercise quoted from the learner's own file, as the review lists it (#226). */
export type ReviewExercise = ExerciseItem & {
  location: string; // the file's own number, e.g. "Câu 3."
  answer: string | null; // the file's own answer, if it prints one
  removed: boolean;
};

const node = (id: string) => `/roadmap-nodes/${encodeURIComponent(id)}`;

/**
 * Fetch exercises with citations for a roadmap node (issue #115, #109).
 */
export async function fetchNodeExercises(
  nodeId: string,
  limit = 50,
  offset = 0,
): Promise<NodeExercisesOut> {
  const qs = offset > 0 ? `?limit=${limit}&offset=${offset}` : `?limit=${limit}`;
  return await call<NodeExercisesOut>(`${node(nodeId)}/exercises${qs}`);
}

/** Exercises quoted from the learner's material on a node, removed ones included. */
export async function fetchExerciseReview(
  nodeId: string,
): Promise<ReviewExercise[]> {
  return (
    await call<{ exercises: ReviewExercise[] }>(
      `${node(nodeId)}/exercises:review`,
    )
  ).exercises;
}

/** Take a wrong quote out of practice, or bring it back. */
export function reviewExercise(
  nodeId: string,
  exerciseId: string,
  removed: boolean,
): Promise<ReviewExercise> {
  return call<ReviewExercise>(
    `${node(nodeId)}/exercises/${encodeURIComponent(exerciseId)}/review`,
    { method: "PUT", body: JSON.stringify({ removed }) },
  );
}

const rate = <T>(path: string, rating: number) =>
  call<T>(`${path}/reviews`, { method: "POST", body: JSON.stringify({ rating }) });

/** Rate a practice card quoted from the learner's own file; it comes back in Review when due (#633). */
export const rateExercise = (nodeId: string, exerciseId: string, rating: number) =>
  rate<ReviewSubmitResult>(`${node(nodeId)}/exercises/${encodeURIComponent(exerciseId)}`, rating);

/** The learner's own 1-4 confidence after doing a pointer's exercises (#227). */
export type PointerRating = 1 | 2 | 3 | 4;

/** Where to do a source's own exercises; the exercises themselves are never stored (#227). */
export type ExercisePointer = {
  id: string;
  provider: string; // e.g. "OpenStax"
  title: string;
  url: string;
  section: string; // e.g. "chapter 2"
  exercises: string; // e.g. "the Review Questions"
  license: string;
  license_name: string;
  license_url: string | null;
  no_ai_ingest: boolean;
  review: { rating: PointerRating; reviewed_at: string; due_at: string } | null;
};

/** Exercise pointers whose subjects this node is tagged with. */
export async function fetchExercisePointers(
  nodeId: string,
): Promise<ExercisePointer[]> {
  return (
    await call<{ pointers: ExercisePointer[] }>(
      `${node(nodeId)}/exercise-pointers`,
    )
  ).pointers;
}

/** Mark a pointer's exercises done, with how well they went; returns the pointer with its next date. */
export const ratePointer = (nodeId: string, pointerId: string, rating: PointerRating) =>
  rate<ExercisePointer>(`${node(nodeId)}/exercise-pointers/${encodeURIComponent(pointerId)}`, rating);
