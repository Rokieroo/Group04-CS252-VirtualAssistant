import type { GraphNode } from "./types";

/**
 * Canvas colors come from CSS tokens on the container (GraphCanvas.css), so the graph
 * follows the app theme and accent. Canvas cannot read `var(--x)`, so each token is
 * resolved through a hidden swatch's computed `color`. These are the fallbacks when a
 * token cannot be resolved (tests, very old browsers).
 */
export const GRAPH_FALLBACK = {
  surface: "#ffffff",
  band: "#f4f6fb",
  grid: "#dfe4ee",
  ink: "#182439",
  muted: "#66748a",
  edge: "#8a96ab",
  accent: "#6654d9",
  success: "#13805c",
  warning: "#b7791f",
  danger: "#c0392b",
};
export type GraphPalette = typeof GRAPH_FALLBACK;
export const PALETTE_KEYS = Object.keys(
  GRAPH_FALLBACK,
) as (keyof GraphPalette)[];

/** Canvas geometry and motion; mirrors the `--graph-*` tokens in GraphCanvas.css. */
export const GRAPH_METRICS_FALLBACK = {
  nodeRadiusMin: 16,
  nodeRadiusMax: 28,
  edgeWidth: 1.2,
  edgeWidthStrong: 1.8,
  edgeWidthCycle: 2.5,
  ringWidth: 1.5,
  ringWidthActive: 2.5,
  ringWidthSelected: 3,
  motionDurationMs: 220, // --duration-base
};
export type GraphMetrics = typeof GRAPH_METRICS_FALLBACK;
type LengthMetric = Exclude<keyof GraphMetrics, "motionDurationMs">;

const LENGTH_TOKENS: Record<LengthMetric, string> = {
  nodeRadiusMin: "--graph-node-radius-min",
  nodeRadiusMax: "--graph-node-radius-max",
  edgeWidth: "--graph-edge-width",
  edgeWidthStrong: "--graph-edge-width-strong",
  edgeWidthCycle: "--graph-edge-width-cycle",
  ringWidth: "--graph-ring-width",
  ringWidthActive: "--graph-ring-width-active",
  ringWidthSelected: "--graph-ring-width-selected",
};

export function readGraphMetrics(container: HTMLElement | null): GraphMetrics {
  const metrics = { ...GRAPH_METRICS_FALLBACK };
  if (!container || typeof getComputedStyle !== "function") return metrics;
  const style = getComputedStyle(container);
  for (const [key, token] of Object.entries(LENGTH_TOKENS) as [
    LengthMetric,
    string,
  ][]) {
    const px = parseFloat(style.getPropertyValue(token));
    if (px > 0) metrics[key] = px;
  }
  metrics.nodeRadiusMax = Math.max(
    metrics.nodeRadiusMin,
    metrics.nodeRadiusMax,
  );
  const duration = style.getPropertyValue("--graph-motion-duration").trim();
  const value = parseFloat(duration);
  if (value >= 0) {
    const seconds = duration.endsWith("s") && !duration.endsWith("ms");
    metrics.motionDurationMs = seconds ? value * 1000 : value;
  }
  return metrics;
}

export function computeNodeRadius(node: GraphNode, m: GraphMetrics): number {
  const clamped = Math.max(30, Math.min(node.est_minutes ?? 60, 240));
  return (
    m.nodeRadiusMin +
    ((clamped - 30) / 210) * (m.nodeRadiusMax - m.nodeRadiusMin)
  );
}

/** Per-frame lerp factor: the default duration keeps `baseFactor`, slower tokens ease gentler. */
export function motionEase(durationMs: number, baseFactor: number): number {
  if (durationMs <= 0) return 1;
  const scaled =
    baseFactor * (GRAPH_METRICS_FALLBACK.motionDurationMs / durationMs);
  return Math.min(0.95, Math.max(0.08, scaled));
}

export function readPalette(swatches: HTMLElement | null): GraphPalette {
  const palette = { ...GRAPH_FALLBACK };
  if (!swatches || typeof getComputedStyle !== "function") return palette;
  const declared = getComputedStyle(swatches);
  for (const key of PALETTE_KEYS) {
    // An undeclared token would resolve to the inherited text colour; keep the fallback.
    if (!declared.getPropertyValue(`--graph-${key}`).trim()) continue;
    const el = swatches.querySelector<HTMLElement>(`[data-token="${key}"]`);
    const color = el ? toRgb(getComputedStyle(el).color) : "";
    if (color) palette[key] = color;
  }
  return palette;
}

/** Any CSS colour (oklab, color-mix results, …) as `rgb(r, g, b)`, or "" if unknown. */
let probe: CanvasRenderingContext2D | null | undefined;
export function toRgb(color: string): string {
  if (!color) return "";
  if (/^rgba?\(/.test(color)) return color;
  if (probe === undefined) {
    try {
      probe = document
        .createElement("canvas")
        .getContext("2d", { willReadFrequently: true });
    } catch {
      probe = null;
    }
  }
  if (!probe || typeof probe.getImageData !== "function") return "";
  try {
    probe.clearRect(0, 0, 1, 1);
    probe.fillStyle = "#000";
    probe.fillStyle = color;
    probe.fillRect(0, 0, 1, 1);
    const [r, g, b] = probe.getImageData(0, 0, 1, 1).data;
    return `rgb(${r}, ${g}, ${b})`;
  } catch {
    return "";
  }
}

/** `rgb(1, 2, 3)` / `#abc` with an alpha, for faint versions of a token. */
export function withAlpha(color: string, alpha: number): string {
  const rgb = color.match(/rgba?\(([^)]+)\)/);
  if (rgb) {
    const [r, g, b] = rgb[1].split(/[ ,/]+/).filter(Boolean);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }
  const hex = color.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (hex) {
    const h =
      hex[1].length === 3 ? [...hex[1]].map((c) => c + c).join("") : hex[1];
    const n = parseInt(h, 16);
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
  }
  return color;
}
