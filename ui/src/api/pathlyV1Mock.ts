import rawMock from "../demo-data/pathly-v1-mock.json";

export type AccountTrack = "it_cs" | "k12_vn";
export type QuestionOrigin = "catalog" | "user_material" | "ai_formative";
export type StageStatus =
  | "locked"
  | "available"
  | "in_progress"
  | "self_marked"
  | "verified_passed"
  | "needs_review";

export type PathlyV1Mock = typeof rawMock;

/** Load the bundled pathly-v1 contract mock data for parallel UI development (#315). */
export function loadPathlyV1Mock(): PathlyV1Mock {
  return rawMock;
}
