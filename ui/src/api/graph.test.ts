import { describe, expect, it } from "vitest";
import { computeLocalSubgraph } from "./graph";
import type { Edge } from "./core";

describe("computeLocalSubgraph", () => {
  it("extracts 1-hop neighborhood around node", () => {
    const nodes = [{ id: "P" }, { id: "C" }, { id: "S" }, { id: "Far" }];
    const edges: Edge[] = [
      { parent_id: "P", child_id: "C", kind: "strict", confidence: 1, origin: "week_order" },
      { parent_id: "C", child_id: "S", kind: "strict", confidence: 1, origin: "week_order" },
      { parent_id: "S", child_id: "Far", kind: "strict", confidence: 1, origin: "week_order" },
    ];

    const { nodeIds, edges: subEdges } = computeLocalSubgraph("C", 1, "both", nodes, edges);
    expect(nodeIds.has("C")).toBe(true);
    expect(nodeIds.has("P")).toBe(true);
    expect(nodeIds.has("S")).toBe(true);
    expect(nodeIds.has("Far")).toBe(false);
    expect(subEdges).toHaveLength(2);
  });
});
