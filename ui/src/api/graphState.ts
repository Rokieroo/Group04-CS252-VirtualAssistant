export function topologicalNodes<
  T extends { id: string; week?: number | null; title: string },
>(nodes: T[], edges: { parent_id: string; child_id: string }[]): T[] {
  const byId = new Map(nodes.map((n) => [n.id, n])),
    degree = new Map(nodes.map((n) => [n.id, 0])),
    next = new Map<string, string[]>();
  for (const e of edges) {
    if (!byId.has(e.parent_id) || !byId.has(e.child_id)) continue;
    degree.set(e.child_id, degree.get(e.child_id)! + 1);
    next.set(e.parent_id, [...(next.get(e.parent_id) || []), e.child_id]);
  }
  const compare = (a: T, b: T) =>
      (a.week ?? Infinity) - (b.week ?? Infinity) ||
      a.title.localeCompare(b.title) ||
      a.id.localeCompare(b.id),
    queue = nodes.filter((n) => degree.get(n.id) === 0).sort(compare),
    result: T[] = [];
  while (queue.length) {
    const n = queue.shift()!;
    result.push(n);
    for (const id of next.get(n.id) || []) {
      degree.set(id, degree.get(id)! - 1);
      if (degree.get(id) === 0) {
        queue.push(byId.get(id)!);
        queue.sort(compare);
      }
    }
  }
  return [
    ...result,
    ...nodes.filter((n) => !result.some((r) => r.id === n.id)).sort(compare),
  ];
}
