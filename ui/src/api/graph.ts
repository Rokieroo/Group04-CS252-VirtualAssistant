import { resolveRoadmapWeeks } from "./assessmentWeek";
import { call } from "./backend";
import type { Edge } from "./core";
import type { Known } from "./placement";
export type RoadmapGraphEdge = Omit<Edge, "kind" | "origin"> & {
  kind: Edge["kind"] | "covers";
  origin: Edge["origin"] | "milestone_covers";
};

export interface RoadmapGraphNode {
  id: string;
  title: string;
  type: "topic" | "milestone";
  resolved_week?: number | null;
  due_at?: string | null;
  week?: number | null;
  layer?: number | null;
  est_minutes?: number;
  outcome_ids?: string[];
  source_pages?: number[];
  sources_count?: number;
  verified_sources_count?: number;
  status?:
    | "not_started"
    | "in_progress"
    | "mastered"
    | "review_due"
    | "locked"
    | "available";
  sources_status?: "sufficient" | "insufficient" | "pending";
  known?: Known | null; // already known: the planner skips it (#166)
  clo?: string[];
  covers?: string[];
  x?: number;
  y?: number;
  pinned?: boolean;
}

export interface RoadmapGraphResponse {
  nodes: RoadmapGraphNode[];
  edges: RoadmapGraphEdge[];
  center_id?: string;
  depth?: number;
}

/**
 * Fetch full roadmap graph from server.
 * GET /api/v1/roadmaps/{roadmapId}/graph?reduce={reduce}
 */
export async function fetchRoadmapGraph(
  roadmapId: string,
  reduce = false,
): Promise<RoadmapGraphResponse> {
  const query = reduce ? "?reduce=true" : "";
  return normalizeGraph(
    await call<RawGraph>(
      `/roadmaps/${encodeURIComponent(roadmapId)}/graph${query}`,
    ),
  );
}

/**
 * Client-side Local Subgraph extractor.
 */
export function computeLocalSubgraph(
  centerId: string,
  depth: number,
  direction: "both" | "ancestors" | "descendants",
  nodes: Array<{ id: string }>,
  edges: RoadmapGraphEdge[],
): { nodeIds: Set<string>; edges: RoadmapGraphEdge[] } {
  const forwardAdj = new Map<string, string[]>();
  const reverseAdj = new Map<string, string[]>();

  edges.forEach((e) => {
    if (!forwardAdj.has(e.parent_id)) forwardAdj.set(e.parent_id, []);
    forwardAdj.get(e.parent_id)!.push(e.child_id);

    if (!reverseAdj.has(e.child_id)) reverseAdj.set(e.child_id, []);
    reverseAdj.get(e.child_id)!.push(e.parent_id);
  });

  const subgraphNodes = new Set<string>([centerId]);

  const known = new Set(nodes.map((n) => n.id));
  let frontier = known.has(centerId) ? [centerId] : [];
  if (!known.has(centerId)) subgraphNodes.clear();
  for (let d = 0; d < depth; d++) {
    const next: string[] = [];
    for (const id of frontier) {
      const adjacent = [
        ...(direction !== "ancestors" ? forwardAdj.get(id) || [] : []),
        ...(direction !== "descendants" ? reverseAdj.get(id) || [] : []),
      ];
      for (const neighbor of adjacent)
        if (known.has(neighbor) && !subgraphNodes.has(neighbor)) {
          subgraphNodes.add(neighbor);
          next.push(neighbor);
        }
    }
    frontier = next;
    if (!frontier.length) break;
  }

  const subgraphEdges = edges.filter(
    (e) => subgraphNodes.has(e.parent_id) && subgraphNodes.has(e.child_id),
  );

  return { nodeIds: subgraphNodes, edges: subgraphEdges };
}

type RawGraph = {
  nodes: (Omit<RoadmapGraphNode, "status" | "sources_status"> & {
    status?: string;
    sources_status?: string;
    source_count?: number;
    user_material_count?: number;
    duration_minutes?: number | null;
  })[];
  edges: (Partial<RoadmapGraphEdge> & { parent?: string; child?: string })[];
};
export function normalizeGraph(raw: RawGraph): RoadmapGraphResponse {
  return {
    nodes: resolveRoadmapWeeks(raw.nodes).map((n) => ({
      ...n,
      est_minutes: n.est_minutes ?? n.duration_minutes ?? undefined,
      clo: n.clo ?? n.outcome_ids ?? [],
      sources_count: n.sources_count ?? n.source_count ?? 0,
      // Catalog counts include private uploads, which are not verified catalog sources.
      verified_sources_count:
        n.verified_sources_count ??
        Math.max(
          0,
          (n.sources_count ?? n.source_count ?? 0) -
            (n.user_material_count ?? 0),
        ),
      status: (
        {
          completed: "mastered",
          done: "mastered",
          mastered: "mastered",
          pending: "not_started",
          available: "available",
          locked: "locked",
          in_progress: "in_progress",
          needs_review: "review_due",
          review_due: "review_due",
        } as Record<string, RoadmapGraphNode["status"]>
      )[n.status || ""],
      sources_status:
        n.sources_status === "ready" || n.sources_status === "sufficient"
          ? "sufficient"
          : n.sources_status === "insufficient"
            ? "insufficient"
            : "pending",
    })),
    edges: raw.edges.map((e) => ({
      parent_id: e.parent_id ?? e.parent ?? "",
      child_id: e.child_id ?? e.child ?? "",
      kind: e.kind || "strict",
      origin: e.origin || "user",
      confidence: e.confidence ?? 1,
      ...(e.reason ? { reason: e.reason } : {}),
    })),
  };
}
