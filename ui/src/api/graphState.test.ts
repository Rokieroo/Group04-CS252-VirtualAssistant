import { expect, it } from "vitest";
import { topologicalNodes } from "./graphState";
import { normalizeGraph, computeLocalSubgraph } from "./graph";
it("normalizes actual server fields", () => {
  const graph = normalizeGraph({
    nodes: [
      {
        id: "a",
        title: "A",
        type: "topic",
        week: 1,
        status: "completed",
        outcome_ids: ["CLO1"],
        source_count: 2,
        sources_status: "ready",
      },
      {
        id: "b",
        title: "B",
        type: "topic",
        week: 2,
        status: "pending",
        outcome_ids: ["CLO2"],
        source_count: 0,
      },
    ],
    edges: [{ parent: "a", child: "b", kind: "strict" }],
  });
  expect(graph.edges[0]).toMatchObject({ parent_id: "a", child_id: "b" });
  expect(graph.nodes[0]).toMatchObject({
    status: "mastered",
    sources_status: "sufficient",
    sources_count: 2,
    clo: ["CLO1"],
  });
  expect(
    normalizeGraph({
      nodes: [{ id: "x", title: "Unknown", type: "topic" }],
      edges: [],
    }).nodes[0].status,
  ).toBeUndefined();
});
it("orders prerequisites before alphabetically earlier children", () => {
  const nodes = [
    { id: "child", title: "A child", week: 1 },
    { id: "parent", title: "Z parent", week: 2 },
  ];
  expect(
    topologicalNodes(nodes, [{ parent_id: "parent", child_id: "child" }]).map(
      (n) => n.id,
    ),
  ).toEqual(["parent", "child"]);
});
it("local graph both traverses mixed directions without unrelated nodes", () => {
  const edges = [
    { parent_id: "p", child_id: "a" },
    { parent_id: "p", child_id: "b" },
  ].map((e) => ({
    ...e,
    kind: "strict" as const,
    origin: "user" as const,
    confidence: 1,
  }));
  expect(
    [
      ...computeLocalSubgraph(
        "a",
        2,
        "both",
        [{ id: "a" }, { id: "b" }, { id: "p" }, { id: "other" }],
        edges,
      ).nodeIds,
    ].sort(),
  ).toEqual(["a", "b", "p"]);
});

it("does not count personal uploads as verified catalog sources", () => {
  const graph = normalizeGraph({
    nodes: [
      {
        id: "private",
        title: "Private uploads",
        type: "topic",
        source_count: 2,
        user_material_count: 2,
        sources_status: "ready",
      },
    ],
    edges: [],
  });
  expect(graph.nodes[0].sources_count).toBe(2);
  expect(graph.nodes[0].verified_sources_count).toBe(0);
});

it("places an undated final after week 52", () => {
  const { nodes } = normalizeGraph({ nodes: [
    { id: "topic", title: "Last topic", type: "topic", week: 52 },
    { id: "final", title: "Final", type: "milestone", week: null },
  ], edges: [] });
  expect(nodes.map(n => n.week)).toEqual([52, 53]);
});
