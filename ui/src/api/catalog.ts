import { call } from "./backend";

// Must match `licenses` in data/policy/catalog_sources.yaml: verify rejects any other.
export const CATALOG_LICENSES = [
  "CC-BY-3.0",
  "CC-BY-4.0",
  "CC-BY-SA-4.0",
  "CC-BY-NC-SA-3.0",
  "CC-BY-NC-SA-4.0",
  "CC0-1.0",
  "VN-LEGAL-TEXT",
  "ALL-RIGHTS-RESERVED",
];

export type VerificationCheck = {
  check: string;
  result: "pass" | "fail" | "warn" | "skip" | "review" | string;
  reason: string;
  checked_at: string;
};

export type CatalogReviewItem = {
  id: string;
  title: string;
  url: string;
  provider: string;
  license: string | null;
  verification_status: "pending" | "verified" | "rejected" | string;
  checks: VerificationCheck[];
};

export type SubjectReviewLabel = {
  resource_id: string;
  title: string;
  subject_id: string;
  confidence: number;
  method: string;
};

export type DecisionOut = {
  id: string;
  verification_status: string;
  license: string | null;
};

/**
 * Fetch resources requiring admin review from GET /admin/catalog/review-queue (issue #101, #104).
 */
export async function fetchCatalogReviewQueue(limit = 100): Promise<CatalogReviewItem[]> {
  const data = await call<{ resources: CatalogReviewItem[] }>(
    `/admin/catalog/review-queue?limit=${limit}`
  );
  return data.resources;
}

/**
 * Approve and verify a catalog resource via POST /admin/catalog/resources/{id}:verify.
 */
export async function verifyCatalogResource(
  id: string,
  reason: string,
  license?: string | null
): Promise<DecisionOut> {
  return await call<DecisionOut>(`/admin/catalog/resources/${encodeURIComponent(id)}:verify`, {
    method: "POST",
    body: JSON.stringify({ reason, license: license || null }),
  });
}

/**
 * Reject a catalog resource via POST /admin/catalog/resources/{id}:reject.
 */
export async function rejectCatalogResource(
  id: string,
  reason: string
): Promise<DecisionOut> {
  return await call<DecisionOut>(`/admin/catalog/resources/${encodeURIComponent(id)}:reject`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

/**
 * Fetch subject labeling review queue via GET /admin/catalog/subject-review-queue (#99, #104).
 */
export async function fetchSubjectReviewQueue(limit = 100): Promise<SubjectReviewLabel[]> {
  const data = await call<{ labels: SubjectReviewLabel[] }>(
    `/admin/catalog/subject-review-queue?limit=${limit}`
  );
  return data.labels;
}

/** A hand-entered exercise pointer (#227): a link and a location, never the exercises. */
export type ExercisePointerIn = {
  provider: string; // an id of data/policy/catalog_sources.yaml, e.g. "openstax"
  title: string;
  url: string;
  section: string;
  exercises: string;
  license: string;
  no_ai_ingest: boolean;
  subjects: string[];
};

export type AdminExercisePointer = ExercisePointerIn & {
  id: string;
  license_name: string;
  license_url: string | null;
  http_status: number | null;
  last_checked_at: string | null;
  alive: boolean; // false after two dead HEAD checks: hidden from learners
};

const POINTERS = "/admin/catalog/exercise-pointers";

export function fetchExercisePointers(): Promise<AdminExercisePointer[]> {
  return call<AdminExercisePointer[]>(POINTERS);
}

export function addExercisePointer(pointer: ExercisePointerIn): Promise<AdminExercisePointer> {
  return call<AdminExercisePointer>(POINTERS, {
    method: "POST",
    body: JSON.stringify(pointer),
  });
}

export function removeExercisePointer(id: string): Promise<void> {
  return call<void>(`${POINTERS}/${encodeURIComponent(id)}`, { method: "DELETE" });
}
