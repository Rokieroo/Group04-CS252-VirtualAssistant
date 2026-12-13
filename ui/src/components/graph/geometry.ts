import {
  WHEEL_MAX_STEP_PX,
  type InternalNode,
  type Placed,
  type Point,
} from "./types";

/** Drawn radius: a milestone diamond reaches past its nominal radius. */
export const glyphRadius = (n: InternalNode) =>
  n.type === "milestone" ? n.radius * 1.15 : n.radius;

/**
 * Checks if adding `parentId -> childId` introduces a cycle.
 * Returns the cycle path (e.g. `['B', 'A', 'B']`) if cycle detected, or `null` if DAG is preserved.
 */
export function findCyclePath(
  edges: Array<{ parent_id: string; child_id: string }>,
  parentId: string,
  childId: string,
): string[] | null {
  if (parentId === childId) {
    return [parentId, parentId];
  }

  const adjacency = new Map<string, string[]>();
  for (const edge of edges) {
    if (!adjacency.has(edge.parent_id)) {
      adjacency.set(edge.parent_id, []);
    }
    adjacency.get(edge.parent_id)!.push(edge.child_id);
  }

  // BFS from childId to see if we can reach parentId
  const queue: Array<{ node: string; path: string[] }> = [
    { node: childId, path: [parentId, childId] },
  ];
  const visited = new Set<string>([childId]);

  while (queue.length > 0) {
    const { node, path } = queue.shift()!;
    if (node === parentId) {
      return path;
    }
    const children = adjacency.get(node) || [];
    for (const child of children) {
      if (child === parentId) {
        return [...path, parentId];
      }
      if (!visited.has(child)) {
        visited.add(child);
        queue.push({ node: child, path: [...path, child] });
      }
    }
  }

  return null;
}

export function normalizeWheelDeltaY(
  deltaY: number,
  deltaMode = 0,
  viewportHeight = 600,
): number {
  if (!Number.isFinite(deltaY) || deltaY === 0) return 0;
  const unitScale =
    deltaMode === 1
      ? 16
      : deltaMode === 2
        ? Math.max(400, viewportHeight * 0.8)
        : 1;
  const scaled = deltaY * unitScale;
  return Math.max(-WHEEL_MAX_STEP_PX, Math.min(WHEEL_MAX_STEP_PX, scaled));
}

/** The cubic curve of an edge, trimmed to both node rims along its own tangents. */
export function curve(a: Placed, b: Placed) {
  const dx = b.displayX - a.displayX;
  const dy = b.displayY - a.displayY;
  const horizontal = Math.abs(dx) >= Math.abs(dy);
  const pull = (horizontal ? dx : dy) * 0.5;
  const c1: Point = horizontal
    ? { x: a.displayX + pull, y: a.displayY }
    : { x: a.displayX, y: a.displayY + pull };
  const c2: Point = horizontal
    ? { x: b.displayX - pull, y: b.displayY }
    : { x: b.displayX, y: b.displayY - pull };
  const straight = Math.atan2(dy, dx);
  const startAngle =
    c1.x === a.displayX && c1.y === a.displayY
      ? straight
      : Math.atan2(c1.y - a.displayY, c1.x - a.displayX);
  const endAngle =
    c2.x === b.displayX && c2.y === b.displayY
      ? straight
      : Math.atan2(b.displayY - c2.y, b.displayX - c2.x);
  const rimB = b.type === "milestone" ? b.radius * 1.15 : b.radius;
  return {
    start: {
      x: a.displayX + Math.cos(startAngle) * (a.radius + 2),
      y: a.displayY + Math.sin(startAngle) * (a.radius + 2),
    },
    c1,
    c2,
    end: {
      x: b.displayX - Math.cos(endAngle) * (rimB + 3),
      y: b.displayY - Math.sin(endAngle) * (rimB + 3),
    },
    endAngle,
  };
}

export function pointOn(g: ReturnType<typeof curve>, t: number): Point {
  const mt = 1 - t;
  const k = [mt ** 3, 3 * mt ** 2 * t, 3 * mt * t ** 2, t ** 3];
  return {
    x: k[0] * g.start.x + k[1] * g.c1.x + k[2] * g.c2.x + k[3] * g.end.x,
    y: k[0] * g.start.y + k[1] * g.c1.y + k[2] * g.c2.y + k[3] * g.end.y,
  };
}
