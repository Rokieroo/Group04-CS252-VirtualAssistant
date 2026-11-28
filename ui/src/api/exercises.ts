import { call } from "./backend";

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
  type: "mcq" | "numeric" | "short" | "proof" | "code";
  prompt: string;
  choices: string[];
  citation: ExerciseCitation;
};

export type NodeExercisesOut = {
  node_id: string;
  count: number;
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
  limit = 10,
): Promise<NodeExercisesOut> {
  return await call<NodeExercisesOut>(
    `${node(nodeId)}/exercises?limit=${limit}`,
  );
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
