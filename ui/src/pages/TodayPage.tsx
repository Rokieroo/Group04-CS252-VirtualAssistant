import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Page } from "../navigation";
import type { RoadmapNode } from "../api/types";
import { BackendError } from "../api/backend";
import { submitReview, fetchDueReviews, type DueReviewCard } from "../api/reviews";
import { writeGraphState, defaultGraphFilters } from "../api/graphState";
import { DailyPlan, openScheduledStage } from "./DailyPlan";
import { today } from "../time";
import "./TodayPage.css";

function isConfirmedRejection(err: unknown): boolean {
  return err instanceof BackendError && err.status >= 400 && err.status < 500;
}

export type TodayPageProps = {
  go: (page: Page) => void;
  onOpenNodeOnGraph?: (nodeId: string, roadmapId?: string) => void;
  roadmapId?: string;
  nodes?: RoadmapNode[];
  livePlan?: boolean;
  revision?: number;
  k12?: boolean;
};

export function TodayPage({
  go,
  onOpenNodeOnGraph,
  roadmapId = "",
  nodes = [],
  livePlan = false,
  revision = 0,
  k12 = false,
}: TodayPageProps) {
  const [reviews, setReviews] = useState<DueReviewCard[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [unverifiedIds, setUnverifiedIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const requestVersion = useRef(0);

  const [reviewRevision, updatePlan] = useState(0);
  const [ratingBusy, setRatingBusy] = useState(false);
  const loadReviews = useCallback(
    async (
      preserveOnError = false,
      failureMessage = "Could not refresh due reviews. Try again.",
    ): Promise<DueReviewCard[] | null> => {
      const version = ++requestVersion.current;
      try {
        setLoading(true);
        setError("");
        const dueCards = await fetchDueReviews(20);
        if (version !== requestVersion.current) return null;
        setReviews(dueCards);
        setUnverifiedIds(new Set());
        return dueCards;
      } catch {
        if (version !== requestVersion.current) return null;
        if (preserveOnError) {
          setError(failureMessage);
        } else {
          // Graceful fallback for mock or demo mode
          if (livePlan) setError("Could not load due reviews.");
          setReviews([]);
        }
        return null;
      } finally {
        if (version === requestVersion.current) {
          setLoading(false);
        }
      }
    },
    [livePlan],
  );

  const handleRateReview = async (rev: DueReviewCard, rating: number) => {
    setRatingBusy(true);
    setError("");
    try {
      await submitReview(rev.item_id, rating, rev.node_id ?? undefined);
    } catch (err) {
      if (isConfirmedRejection(err)) {
        setError("Could not save your review. Try again.");
        setRatingBusy(false);
        return;
      }
      // Transport or 5xx error: the server may have committed the rating, so
      // lock this card and reconcile authoritative due cards before retrying.
      setUnverifiedIds((prev) => new Set(prev).add(rev.item_id));
      const refreshed = await loadReviews(
        true,
        "Review save status could not be confirmed. Refresh due reviews before trying again.",
      );
      if (refreshed?.some((card) => card.item_id === rev.item_id)) {
        setError("Could not save your review. Try again.");
      }
      updatePlan((v) => v + 1);
      setRatingBusy(false);
      return;
    }
    updatePlan(v => v + 1);
    setReviews((prev) => prev.filter((card) => card.item_id !== rev.item_id));
    try {
      await loadReviews(true);
    } finally {
      setRatingBusy(false);
    }
  };

  useEffect(() => {
    void loadReviews();
    return () => {
      ++requestVersion.current;
    };
  }, [loadReviews]);

  const openNode = (nodeId: string) => {
    if (livePlan) {
      void openScheduledStage(nodeId).catch(() => setError("Could not locate the review stage. Try again."));
      return;
    }
    writeGraphState(defaultGraphFilters, nodeId, "week");
    if (onOpenNodeOnGraph) {
      onOpenNodeOnGraph(nodeId, roadmapId);
    } else {
      if (roadmapId) {
        window.location.hash = `roadmaps/${encodeURIComponent(roadmapId)}/graph/${encodeURIComponent(nodeId)}`;
      }
      go("Roadmap");
    }
  };

  // Partition due topics and upcoming milestones in one pass when nodes change
  const { dueTopics, milestones } = useMemo(() => {
    const topics: RoadmapNode[] = [];
    const checks: RoadmapNode[] = [];
    for (const node of nodes) {
      if (node.type === "topic" || node.kind === "topic") topics.push(node);
      else if (node.type === "milestone" || node.kind === "milestone")
        checks.push(node);
    }
    return { dueTopics: topics, milestones: checks };
  }, [nodes]);

  const formattedDate = today().toLocaleDateString("en-US", {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
  });

  return (
    <div
      className={livePlan ? "today-page today-page--embedded" : "today-page"}
      aria-label="Today view"
    >
      <header className="today-header">
        <div className="today-header-content">
          <h2 className="today-title">
            {k12 && livePlan ? "Hôm nay" : "Today"}
          </h2>
          {!livePlan && <p className="today-date">📅 {formattedDate}</p>}
        </div>
      </header>

      {livePlan ? (
        <DailyPlan revision={revision + reviewRevision} k12={k12} />
      ) : (
        <>
      <section className="today-metrics-grid" aria-label="Today overview">
        <div className="today-metric-card">
          <span className="today-metric-icon">📍</span>
          <div className="today-metric-text">
            <strong>{dueTopics.length}</strong>
            <span>Stages to study</span>
          </div>
        </div>

        <div className="today-metric-card">
          <span className="today-metric-icon">🔄</span>
          <div className="today-metric-text">
            <strong>{reviews.length}</strong>
            <span>FSRS reviews</span>
          </div>
        </div>

        <div className="today-metric-card">
          <span className="today-metric-icon">💎</span>
          <div className="today-metric-text">
            <strong>{milestones.length}</strong>
            <span>Milestones</span>
          </div>
        </div>
      </section>
      </>
      )}
      {loading && (
        <div className="today-loading" role="status">
          <span>⏳ Loading today's study plan…</span>
        </div>
      )}

      {error && (
        <div className="row-error" role="alert">
          <p>{error}</p>
          <button
            type="button"
            className="button"
            onClick={() => void loadReviews(true)}
          >
            Retry
          </button>
        </div>
      )}

      {!livePlan && <>
      <section className="today-section" aria-label="Stages due today">
        <div className="today-section-header">
          <h3 className="today-section-title">📍 Stages due today</h3>
          <span className="today-section-badge">{dueTopics.length} stages</span>
        </div>

        {dueTopics.length === 0 ? (
          <div className="today-empty-card" role="status">
            <span aria-hidden="true">🎉</span>
            <p>Great work! You have no overdue learning stages today.</p>
          </div>
        ) : (
          <div className="today-cards-list">
            {dueTopics.map((node) => (
              <article key={node.id} className="today-card-item">
                <div className="today-card-main">
                  <h4 className="today-card-title">{node.title}</h4>
                  <div className="today-card-meta">
                    {node.week && (
                      <span className="today-chip">Week {node.week}</span>
                    )}
                    {(node.est_minutes || node.duration_minutes) && (
                      <span className="today-chip">
                        ⏱ {node.est_minutes || node.duration_minutes} min
                      </span>
                    )}
                    <span className="today-chip today-chip-status">Due</span>
                  </div>
                </div>
                <button
                  type="button"
                  className="today-action-btn"
                  onClick={() => openNode(node.id)}
                  aria-label={`Open stage ${node.title} on Knowledge Graph`}
                >
                  Open on Graph →
                </button>
              </article>
            ))}
          </div>
        )}
      </section>

      </>}
      <section className="today-section" aria-label="Due FSRS reviews">
        <div className="today-section-header">
          <h3 className="today-section-title">🔄 FSRS reviews</h3>
          <span className="today-section-badge">{reviews.length} reviews</span>
        </div>

        {reviews.length === 0 ? (
          <div className="today-empty-card" role="status">
            {loading ? (
              <p>Checking due FSRS review cards…</p>
            ) : error ? (
              <p>Refresh due reviews above to check remaining cards.</p>
            ) : (
              <>
                <span aria-hidden="true">✓</span>
                <p>You have completed all FSRS review cards due today.</p>
              </>
            )}
          </div>
        ) : (
          <div className="today-cards-list">
            {reviews.map((rev) => {
              const cardDisabled = ratingBusy || unverifiedIds.has(rev.item_id);
              return (
                <article key={rev.item_id} className="today-card-item">
                  <div className="today-card-main">
                    <h4 className="today-card-title">{rev.prompt}</h4>
                    <div className="today-card-meta">
                      <span className="today-chip">
                        {rev.type === "mcq" ? "Multiple choice" : "Short answer"}
                      </span>
                      <span className="today-chip today-chip-review">
                        Review due
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    className="today-action-btn"
                    onClick={() => {
                      if (rev.node_id) openNode(rev.node_id);
                      else go("Roadmap");
                    }}
                    aria-label={`Open review ${rev.prompt} on Knowledge Graph`}
                  >
                    Review stage →
                  </button>
                  <fieldset disabled={cardDisabled}>
                    <legend>Rate your recall</legend>
                    {["Again", "Hard", "Good", "Easy"].map((label, index) => (
                      <button
                        key={label}
                        type="button"
                        disabled={cardDisabled}
                        onClick={() => void handleRateReview(rev, index + 1)}
                      >
                        {label}
                      </button>
                    ))}
                  </fieldset>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {!livePlan && <>
      <section className="today-section" aria-label="Upcoming milestones">
        <div className="today-section-header">
          <h3 className="today-section-title">💎 Upcoming milestones</h3>
          <span className="today-section-badge">{milestones.length} milestones</span>
        </div>

        {milestones.length === 0 ? (
          <div className="today-empty-card" role="status">
            <p>No upcoming exams or milestones.</p>
          </div>
        ) : (
          <div className="today-cards-list">
            {milestones.map((node) => (
              <article key={node.id} className="today-card-item today-card-milestone">
                <div className="today-card-main">
                  <h4 className="today-card-title">💎 {node.title}</h4>
                  <div className="today-card-meta">
                    {node.week && (
                      <span className="today-chip">Week {node.week}</span>
                    )}
                    {node.covers && node.covers.length > 0 && (
                      <span className="today-chip">
                        Covers {node.covers.length} stages
                      </span>
                    )}
                  </div>
                </div>
                <button
                  type="button"
                  className="today-action-btn"
                  onClick={() => openNode(node.id)}
                  aria-label={`View milestone ${node.title} on Knowledge Graph`}
                >
                  View on Graph →
                </button>
              </article>
            ))}
          </div>
        )}
      </section></>}
    </div>
  );
}
