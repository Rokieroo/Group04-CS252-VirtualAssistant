export function GraphToolbar({
  layout,
  zoom,
  onLayoutModeChange,
  onZoomOut,
  onZoomIn,
  onFitView,
  onResetView,
}: {
  layout: "week" | "force";
  zoom: number;
  onLayoutModeChange?: (mode: "week" | "force") => void;
  onZoomOut: () => void;
  onZoomIn: () => void;
  onFitView: () => void;
  onResetView: () => void;
}) {
  return (
    <div className="graph-toolbar">
      <div className="graph-segmented" role="group" aria-label="Layout mode">
        <button
          type="button"
          className={layout === "week" ? "active" : ""}
          aria-pressed={layout === "week"}
          onClick={() => onLayoutModeChange?.("week")}
          title="Arrange by syllabus week"
        >
          By week
        </button>
        <button
          type="button"
          className={layout === "force" ? "active" : ""}
          aria-pressed={layout === "force"}
          onClick={() => onLayoutModeChange?.("force")}
          title="Obsidian-style force layout"
        >
          Force (Obsidian)
        </button>
      </div>

      <div className="graph-zoom" role="group" aria-label="Zoom">
        <button
          type="button"
          onClick={onZoomOut}
          title="Zoom out (-)"
          aria-label="Zoom out"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M3.5 8h9" />
          </svg>
        </button>
        <span className="graph-zoom-level">{Math.round(zoom * 100)}%</span>
        <button
          type="button"
          onClick={onZoomIn}
          title="Zoom in (+)"
          aria-label="Zoom in"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M3.5 8h9M8 3.5v9" />
          </svg>
        </button>
        <span className="graph-zoom-divider" aria-hidden="true" />
        <button
          type="button"
          onClick={onFitView}
          title="Fit view: show entire course"
          aria-label="Fit view"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10" />
          </svg>
        </button>
        <button
          type="button"
          className="graph-zoom-text"
          onClick={onResetView}
          title="Reset to 100% (0)"
          aria-label="Reset view"
        >
          Reset
        </button>
      </div>
    </div>
  );
}

export function GraphCycleAlert({
  message,
  onDismiss,
}: {
  message: string;
  onDismiss: () => void;
}) {
  return (
    <div className="graph-cycle-alert" role="alert">
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M8 1.8 15 14H1z" />
        <path d="M8 6v3.6M8 11.6v.1" />
      </svg>
      <span>{message}</span>
      <button type="button" onClick={onDismiss} aria-label="Dismiss alert">
        ×
      </button>
    </div>
  );
}

export function GraphLegend() {
  return (
    <div className="graph-legend" aria-label="Legend">
      <span className="graph-legend-item">
        <i className="glyph glyph-topic" /> Topic
      </span>
      <span className="graph-legend-item">
        <i className="glyph glyph-progress" /> In progress
      </span>
      <span className="graph-legend-item">
        <i className="glyph glyph-done" /> Mastered
      </span>
      <span className="graph-legend-item">
        <i className="glyph glyph-attention" /> Needs attention
      </span>
      <span className="graph-legend-item">
        <i className="glyph glyph-milestone" /> Milestone
      </span>
      <span className="graph-legend-item">
        <i className="glyph glyph-strict" /> Required
      </span>
      <span className="graph-legend-item">
        <i className="glyph glyph-soft" /> Recommended
      </span>
      <span className="graph-legend-hint">
        <kbd>Shift</kbd> + drag to connect two stages
      </span>
    </div>
  );
}
