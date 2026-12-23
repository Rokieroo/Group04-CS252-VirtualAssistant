import { BackendError, call } from "../../api/backend";
import { latestRoadmap } from "../../api/latestRoadmap";
import type { Roadmap } from "../../api/types";

/**
 * The course whose latest roadmap holds this node, for an address or a /today item that names
 * only the node. Null when none does; throws when a roadmap that could hold it was not readable.
 */
export async function courseOfNode(nodeId: string, courseIds: string[]): Promise<string | null> {
  const reads = await Promise.allSettled(courseIds.map((id) => call<Roadmap[]>(`/courses/${encodeURIComponent(id)}/roadmaps`)));
  const at = reads.findIndex((r) => r.status === "fulfilled" && latestRoadmap(r.value)?.nodes.some((n) => n.id === nodeId));
  if (at >= 0) return courseIds[at];
  // A course deleted meanwhile (404) holds nothing.
  const failed = reads.find((r) => r.status === "rejected" && !(r.reason instanceof BackendError && r.reason.status === 404));
  if (failed) throw (failed as PromiseRejectedResult).reason;
  return null;
}
