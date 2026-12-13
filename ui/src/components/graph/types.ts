export interface GraphNode {
  id: string;
  title: string;
  type: "topic" | "milestone";
  week?: number | null;
  layer?: number | null;
  est_minutes?: number;
  status?:
    | "not_started"
    | "in_progress"
    | "mastered"
    | "review_due"
    | "locked"
    | "available";
  sources_status?: "sufficient" | "insufficient" | "pending";
  known?: string | null;
  clo?: string[];
  covers?: string[];
  x?: number;
  y?: number;
  pinned?: boolean;
}

export interface GraphEdge {
  parent_id: string;
  child_id: string;
  kind?: "strict" | "soft" | "covers";
  origin?: "week_order" | "llm" | "user" | "milestone_covers";
  confidence?: number;
  reason?: string;
}

export interface GraphCanvasProps {
  graphId?: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  cycleEdges?: GraphEdge[];
  layout?: "week" | "force";
  selectedId?: string | null;
  highlightedIds?: string[];
  onSelect?: (nodeId: string | null) => void;
  onEdgeCreate?: (
    parentId: string,
    childId: string,
  ) => Promise<boolean | void> | boolean | void;
  onLayoutChange?: (
    positions: Array<{
      node_id: string;
      x: number;
      y: number;
      pinned: boolean;
    }>,
  ) => void;
  onLayoutModeChange?: (mode: "week" | "force") => void;
  cyclePath?: string[] | null;
  className?: string;
}

export interface InternalNode extends GraphNode {
  vx: number;
  vy: number;
  radius: number;
  displayX: number;
  displayY: number;
  /** Where the node is easing to after a layout change; unset once it arrives. */
  targetX?: number;
  targetY?: number;
}

export type Point = { x: number; y: number };

export interface Placed {
  displayX: number;
  displayY: number;
  radius: number;
  type: "topic" | "milestone";
}

export const EDGE_LABEL: Record<string, string> = {
  strict: "Required prerequisite",
  soft: "Recommended prerequisite",
  covers: "Covered by milestone",
};

export const COLUMN_WIDTH = 180;
export const ROW_HEIGHT = 85;
export const FONT_STACK = 'Geist, "Segoe UI", Arial, sans-serif';
export const HEADER_FONT = `600 10.5px ${FONT_STACK}`;
export const TAG_FONT = `500 11px ${FONT_STACK}`;
export const MAX_ZOOM = 3.0;
export const DEFAULT_MIN_ZOOM = 0.2;
export const FIT_MIN_ZOOM_FLOOR = 0.05;
export const WHEEL_SENSITIVITY = Math.log(1.1) / 100;
export const WHEEL_MAX_STEP_PX = 240;
export const WHEEL_BURST_WINDOW_MS = 80;
export const WHEEL_BURST_CAP_PX = 450;
