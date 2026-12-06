import React, { useEffect, useRef, useState } from "react";
import { Button } from "@astryxdesign/core/Button";
import { Icon } from "@astryxdesign/core/Icon";
import { defaultGraphFilters } from "../api/graphState";
import "./GraphFilterBar.css";

export interface FilterState {
  search: string;
  weekMin: number;
  weekMax: number;
  status:
    | "all"
    | "mastered"
    | "in_progress"
    | "review_due"
    | "not_started"
    | "locked"
    | "available";
  clo: string;
  verifiedOnly: boolean;
  hideSoftEdges: boolean;
  transitiveReduction: boolean;
  selectedMilestone: string;
  isLocalGraph: boolean;
  localDepth: number;
  viewMode: "graph" | "list";
}

export interface GraphFilterBarProps {
  nodes: Array<{
    id: string;
    title: string;
    type: "topic" | "milestone";
    week?: number | null;
    status?: string;
    clo?: string[];
    sources_status?: string;
  }>;
  filters: FilterState;
  onChange: (updated: FilterState) => void;
  onSelectNode: (nodeId: string) => void;
  visibleCount?: number;
  totalCount?: number;
  hiddenSelectedNode?: { id: string; title: string } | null;
  onRevealSelected?: () => void;
  className?: string;
}

export function GraphFilterBar({
  nodes,
  filters,
  onChange,
  onSelectNode,
  visibleCount,
  totalCount,
  hiddenSelectedNode = null,
  onRevealSelected,
  className = "",
}: GraphFilterBarProps) {
  const searchInputRef = useRef<HTMLInputElement>(null);
  const [activeSuggestion, setActiveSuggestion] = useState(0);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const lastWeek = Math.max(52, ...nodes.map(n => n.week ?? 0), Number.isFinite(filters.weekMax) ? filters.weekMax : filters.weekMin);
  const endWeek = Math.min(filters.weekMax, lastWeek);
  // Count hidden dimensions, not visible search, milestone or view choices.
  const activeFilters = [
    filters.status !== "all" &&
      {
        mastered: "Mastered",
        in_progress: "In progress",
        review_due: "Review due",
        not_started: "Not started",
        locked: "Locked",
        available: "Available",
      }[filters.status],
    filters.clo,
    (filters.weekMin !== 1 || Number.isFinite(filters.weekMax)) &&
      `Weeks ${filters.weekMin}–${endWeek}`,
    filters.verifiedOnly && "Verified sources",
    filters.hideSoftEdges && "Hide soft week edges",
    filters.transitiveReduction && "Transitive reduction",
    filters.isLocalGraph && `Local graph · ${filters.localDepth}`,
  ].filter(Boolean);
  const selectedMilestoneTitle = filters.selectedMilestone
    ? nodes.find((n) => n.id === filters.selectedMilestone)?.title ||
      filters.selectedMilestone
    : "";
  const summaryDetails = [
    filters.search.trim() && `Search: “${filters.search.trim()}”`,
    selectedMilestoneTitle && `Milestone: ${selectedMilestoneTitle}`,
    ...activeFilters,
  ].filter(Boolean);
  const hasFilters =
    activeFilters.length > 0 || !!filters.search || !!filters.selectedMilestone;
  const hasCounts =
    typeof visibleCount === "number" && typeof totalCount === "number";
  const showSummary =
    hasFilters ||
    Boolean(hiddenSelectedNode) ||
    (hasCounts && visibleCount < totalCount);

  // Global keydown listener for '/' shortcut to focus search
  useEffect(() => {
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      const activeEl = document.activeElement;
      const isInput =
        activeEl instanceof HTMLInputElement ||
        activeEl instanceof HTMLTextAreaElement ||
        activeEl instanceof HTMLSelectElement;

      if (
        e.key === "/" &&
        !isInput &&
        !(
          activeEl instanceof HTMLElement &&
          (activeEl.isContentEditable ||
            activeEl.closest("[role=dialog],dialog"))
        )
      ) {
        e.preventDefault();
        searchInputRef.current?.focus();
        setSuggestionsOpen(true);
      } else if (e.key === "Escape") {
        setSuggestionsOpen(false);
      }
    };

    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, []);

  // Collect unique CLOs and Milestones
  const availableClos = Array.from(
    new Set(nodes.flatMap((n) => n.clo || []).filter(Boolean)),
  ).sort();

  const milestones = nodes.filter((n) => n.type === "milestone");

  // Autocomplete matching suggestions
  const suggestions =
    filters.search.trim().length > 0
      ? nodes
          .filter((n) =>
            n.title.toLowerCase().includes(filters.search.toLowerCase()),
          )
          .slice(0, 6)
      : [];

  const handleUpdate = (part: Partial<FilterState>) => {
    onChange({ ...filters, ...part });
  };

  return (
    <div
      className={`kg-filter-bar ${className}`}
      role="search"
      aria-label="Knowledge Graph filters"
    >
      <div className="filter-row-primary">
        {/* Search input with '/' shortcut badge */}
        <div className="search-box-wrapper">
          <label htmlFor="kg-topic-search" className="sr-only">
            Search stages (press /)
          </label>
          <div className="search-input-container">
            <span className="search-icon" aria-hidden="true">
              <Icon icon="search" size="sm" />
            </span>
            <input
              id="kg-topic-search"
              ref={searchInputRef}
              type="search"
              role="combobox"
              aria-controls="kg-suggestions"
              aria-activedescendant={
                suggestionsOpen && suggestions[activeSuggestion]
                  ? `kg-suggestion-${activeSuggestion}`
                  : undefined
              }
              onKeyDown={(e) => {
                if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                  e.preventDefault();
                  setSuggestionsOpen(true);
                  setActiveSuggestion(
                    (i) =>
                      (i +
                        (e.key === "ArrowDown" ? 1 : -1) +
                        Math.max(1, suggestions.length)) %
                      Math.max(1, suggestions.length),
                  );
                } else if (
                  e.key === "Enter" &&
                  suggestionsOpen &&
                  suggestions.length
                ) {
                  e.preventDefault();
                  const item = suggestions[activeSuggestion] || suggestions[0];
                  handleUpdate({ search: item.title });
                  onSelectNode(item.id);
                  setSuggestionsOpen(false);
                } else if (e.key === "Escape") setSuggestionsOpen(false);
              }}
              className="kg-search-input"
              placeholder="Search stage topics..."
              value={filters.search}
              onChange={(e) => {
                setActiveSuggestion(0);
                handleUpdate({ search: e.target.value });
                setSuggestionsOpen(true);
              }}
              onFocus={() => setSuggestionsOpen(true)}
              aria-expanded={suggestionsOpen && suggestions.length > 0}
              aria-autocomplete="list"
            />
            <kbd
              className="search-shortcut"
              title="Shortcut: /"
              aria-hidden="true"
            >
              /
            </kbd>
          </div>

          {/* Autocomplete suggestions dropdown */}
          {suggestionsOpen && suggestions.length > 0 && (
            <ul
              id="kg-suggestions"
              className="search-suggestions-dropdown"
              role="listbox"
              aria-label="Matching topics"
            >
              {suggestions.map((item, index) => (
                <li
                  key={item.id}
                  role="option"
                  id={`kg-suggestion-${index}`}
                  aria-selected={activeSuggestion === index}
                  className="suggestion-item"
                  onMouseDown={() => {
                    handleUpdate({ search: item.title });
                    onSelectNode(item.id);
                    setSuggestionsOpen(false);
                  }}
                >
                  <span className="suggestion-type">
                    {item.type === "milestone" ? "Milestone" : "Topic"}
                  </span>
                  <span className="suggestion-title">{item.title}</span>
                  {item.week && (
                    <span className="suggestion-week">Week {item.week}</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Milestone selector: Up to milestone (Exam prep) */}
        <div className="filter-item milestone-filter">
          <label htmlFor="kg-milestone-select">Up to milestone:</label>
          <select
            id="kg-milestone-select"
            value={filters.selectedMilestone}
            onChange={(e) =>
              handleUpdate({ selectedMilestone: e.target.value })
            }
          >
            <option value="">Entire course</option>
            {milestones.map((m) => (
              <option value={m.id} key={m.id}>
                {m.title} {m.week ? `(Week ${m.week})` : ""}
              </option>
            ))}
          </select>
        </div>

        {/* View mode toggle (Graph vs List) */}
        <div className="view-mode-toggle" role="group" aria-label="View mode">
          <button
            type="button"
            className={filters.viewMode === "graph" ? "active" : ""}
            onClick={() => handleUpdate({ viewMode: "graph" })}
            title="View as Graph Canvas"
            aria-pressed={filters.viewMode === "graph"}
          >
            Graph
          </button>
          <button
            type="button"
            className={filters.viewMode === "list" ? "active" : ""}
            onClick={() => handleUpdate({ viewMode: "list" })}
            title="View as accessible list table (WCAG)"
            aria-pressed={filters.viewMode === "list"}
          >
            List
          </button>
        </div>
        <Button
          label={`Filters${activeFilters.length ? ` (${activeFilters.length})` : ""}`}
          icon={<Icon icon="funnel" size="sm" />}
          size="lg"
          className="study-button filter-disclosure"
          aria-expanded={filtersOpen}
          aria-controls="kg-filter-options"
          onClick={() => setFiltersOpen(!filtersOpen)}
        />
      </div>
      {showSummary && (
        <div
          className={`filter-summary${hiddenSelectedNode ? " has-hidden-selected" : ""}`}
        >
          <div className="filter-summary-text" role="status">
            {hasCounts && (
              <span className="filter-count">
                Showing {visibleCount}/{totalCount} stages
              </span>
            )}
            {summaryDetails.length > 0 && (
              <span className="filter-active-list">
                {hasCounts ? " · " : ""}
                {summaryDetails.map((item, idx) => (
                  <React.Fragment key={String(item)}>
                    {idx > 0 && " · "}
                    <span>{item}</span>
                  </React.Fragment>
                ))}
              </span>
            )}
            {hiddenSelectedNode && (
              <span className="filter-hidden-selected">
                {" "}
                · Selected stage “{hiddenSelectedNode.title}” is hidden by
                filters.
              </span>
            )}
          </div>
          <div className="filter-summary-actions">
            {hiddenSelectedNode && onRevealSelected && (
              <Button
                label="Show selected stage"
                variant="ghost"
                className="study-button"
                onClick={onRevealSelected}
              />
            )}
            {hasFilters && (
              <Button
                label="Clear filters"
                variant="ghost"
                className="study-button"
                onClick={() =>
                  onChange({
                    ...defaultGraphFilters,
                    viewMode: filters.viewMode,
                  })
                }
              />
            )}
          </div>
        </div>
      )}

      <div
        id="kg-filter-options"
        className="filter-row-secondary"
        hidden={!filtersOpen}
      >
        {/* Status filter */}
        <div className="filter-item">
          <label htmlFor="kg-status-filter">Status:</label>
          <select
            id="kg-status-filter"
            value={filters.status}
            onChange={(e) =>
              handleUpdate({
                status: e.target.value as FilterState["status"],
              })
            }
          >
            <option value="all">All</option>
            <option value="mastered">Mastered</option>
            <option value="in_progress">In progress</option>
            <option value="review_due">Review due</option>
            <option value="locked">Locked</option>
            <option value="available">Available</option>
            <option value="not_started">Not started</option>
          </select>
        </div>

        {/* CLO filter */}
        {availableClos.length > 0 && (
          <div className="filter-item">
            <label htmlFor="kg-clo-filter">CLO:</label>
            <select
              id="kg-clo-filter"
              value={filters.clo}
              onChange={(e) => handleUpdate({ clo: e.target.value })}
            >
              <option value="">All CLOs</option>
              {availableClos.map((c) => (
                <option value={c} key={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        )}

        {/* Week range */}
        <div className="filter-item week-range-filter">
          <label htmlFor="kg-week-min">Week:</label>
          <input
            id="kg-week-min"
            type="number"
            min={1}
            max={endWeek}
            value={filters.weekMin}
            onChange={(e) =>
              handleUpdate({
                weekMin: Math.min(
                  filters.weekMax,
                  Math.max(
                    1,
                    Math.min(endWeek, Math.trunc(Number(e.target.value) || 1)),
                  ),
                ),
              })
            }
            aria-label="Start week"
          />
          <span>–</span>
          <input
            id="kg-week-max"
            type="number"
            min={filters.weekMin}
            max={lastWeek}
            value={endWeek}
            onChange={(e) =>
              handleUpdate({
                weekMax: Math.min(
                  lastWeek,
                  Math.max(
                    filters.weekMin,
                    Math.trunc(Number(e.target.value) || 1),
                  ),
                ),
              })
            }
            aria-label="End week"
          />
        </div>

        {/* Checkbox: Verified sources only */}
        <label className="checkbox-item">
          <input
            type="checkbox"
            checked={filters.verifiedOnly}
            onChange={(e) => handleUpdate({ verifiedOnly: e.target.checked })}
          />
          <span>Verified sources</span>
        </label>

        <h3 className="filter-advanced-heading">Advanced</h3>
        {/* Checkbox: Hide soft edges */}
        <label className="checkbox-item">
          <input
            type="checkbox"
            checked={filters.hideSoftEdges}
            onChange={(e) => handleUpdate({ hideSoftEdges: e.target.checked })}
          />
          <span>Hide soft week edges</span>
        </label>

        {/* Checkbox: Transitive reduction */}
        <label
          className="checkbox-item"
          title="Hide implied transitive edges (if a→b→c, hide a→c)"
        >
          <input
            type="checkbox"
            checked={filters.transitiveReduction}
            onChange={(e) =>
              handleUpdate({ transitiveReduction: e.target.checked })
            }
          />
          <span>Transitive reduction</span>
        </label>

        {/* Local graph controls */}
        <div className="local-graph-controls">
          <label className="checkbox-item">
            <input
              type="checkbox"
              checked={filters.isLocalGraph}
              onChange={(e) => handleUpdate({ isLocalGraph: e.target.checked })}
            />
            <span>Local graph</span>
          </label>
          {filters.isLocalGraph && (
            <div className="depth-slider-container">
              <label htmlFor="kg-depth-slider">
                Depth: <strong>{filters.localDepth}</strong>
              </label>
              <input
                id="kg-depth-slider"
                type="range"
                min={1}
                max={3}
                value={filters.localDepth}
                onChange={(e) =>
                  handleUpdate({ localDepth: Number(e.target.value) })
                }
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
