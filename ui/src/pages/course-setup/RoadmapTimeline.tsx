import { resolveRoadmapWeeks, weekLabel } from "../../api/assessmentWeek";
import { useState } from "react";
import type { NodeStatus, RoadmapDraft, SyllabusDraft } from "../../api/core";
import { NodeMaterials } from "./NodeMaterials";

type Props = {
  roadmap: RoadmapDraft;
  draft: SyllabusDraft | null;
  weekly: number;
  onWeeklyChange: (minutes: number) => void;
  /** The roadmap is saved on the backend, so its nodes have sources to show. */
  live?: boolean;
};

const STATUS_LABEL: Record<NodeStatus, string> = {
  locked: "Locked",
  available: "Available",
  in_progress: "In progress",
  done: "Done",
  self_marked: "Self-marked",
  verified_passed: "Verified passed",
  needs_review: "Needs review",
};

/** S5 overview and selected-week detail share the same approved syllabus data. */
export function RoadmapTimeline({
  roadmap,
  draft,
  weekly,
  onWeeklyChange,
  live = false,
}: Props) {
  const [selected, setSelected] = useState<number | null>();
  const scheduled = resolveRoadmapWeeks(roadmap.nodes);
  const weeks = [...new Set(scheduled.map((n) => n.week))].sort(
    (a, b) => (a ?? Infinity) - (b ?? Infinity),
  );
  const nodes = scheduled.filter((n) => n.week === selected);
  const milestones = scheduled.filter((n) => n.type === "milestone");
  // Approve already refuses outside this range (CoreJourney); say why here (#292).
  const weeklyOk = Number.isInteger(weekly) && weekly >= 25 && weekly <= 10080;
  return (
    <div className="core-roadmap-columns">
      <section className="card core-panel">
        <div>
          <h3>Learning path by week</h3>
          <p>Select a week to inspect topics and prerequisites.</p>
        </div>
        <div className="core-week-grid">
          {weeks.map((week) => {
            const items = scheduled.filter((n) => n.week === week);
            return (
              <button
                key={week ?? "unscheduled"}
                className={`core-week ${selected === week ? "selected" : ""}`}
                aria-pressed={selected === week}
                onClick={() => setSelected(selected === week ? undefined : week)}
              >
                <span className="core-week-number">
                  {week === null ? "—" : String(week).padStart(2, "0")}
                </span>
                <span>
                  <strong>
                    {weekLabel(week)}
                    {items.some((n) => n.type === "milestone")
                      ? " · Milestone"
                      : ""}
                  </strong>
                  <small>
                    {items
                      .map(
                        (n) =>
                          `${n.title} · ${n.est_minutes ?? n.duration_minutes ?? 0} min · ${STATUS_LABEL[n.status || "available"]}`,
                      )
                      .join(" · ")}
                  </small>
                </span>
              </button>
            );
          })}
        </div>
        {selected !== undefined && (
          <section
            key={selected}
            className="core-week-detail"
            aria-label={`${weekLabel(selected)} details`}
          >
            <div className="core-week-detail-head">
              <h3>{weekLabel(selected)} · Details</h3>
              <button onClick={() => setSelected(undefined)}>Close</button>
            </div>
            {nodes.map((node) => (
              <div key={node.id}>
                <strong>{node.title}</strong>
                <p
                  className={`roadmap-status status-${node.status || "available"}`}
                >
                  {STATUS_LABEL[node.status || "available"]}
                </p>
                <p>{node.est_minutes ?? node.duration_minutes ?? 0} minutes</p>
                <p>
                  Prerequisites:{" "}
                  {roadmap.edges
                    .filter((e) => e.child_id === node.id)
                    .map(
                      (e) =>
                        roadmap.nodes.find((n) => n.id === e.parent_id)?.title,
                    )
                    .join(", ") || "None specified"}
                </p>
                {live && node.type !== "milestone" && <NodeMaterials nodeId={node.id} />}
              </div>
            ))}
          </section>
        )}
      </section>
      <aside className="card core-panel core-plan-settings">
        <h3>Plan settings</h3>
        <label>
          Weekly study time (minutes)
          <input
            type="number"
            min="25"
            max="10080"
            value={weekly}
            aria-invalid={!weeklyOk}
            aria-describedby={weeklyOk ? undefined : "weekly-error"}
            onChange={(e) => onWeeklyChange(Number(e.target.value))}
          />
        </label>
        {!weeklyOk && (
          <p id="weekly-error" className="auth-error">
            Enter whole minutes from 25 to 10,080; a week has 10,080.
          </p>
        )}
        <div>
          <span className="core-field-label">Planned duration</span>
          <strong>{Math.max(...weeks.map(w => w ?? 0), 0)} weeks</strong>
        </div>
        <hr />
        <div>
          <span className="core-field-label">Milestones</span>
          {milestones.map((n) => (
            <p className="core-milestone" key={n.id}>
              {/* No term start to place a deadline in a week, but it is still a schedule. */}
              {n.title} · {n.week === null && n.due_at ? `Due ${n.due_at.slice(0, 10)}` : weekLabel(n.week)}
            </p>
          ))}
        </div>
        <div>
          <span className="core-field-label">Learning goals</span>
          <ul>
            {draft?.outcomes.map((o) => (
              <li key={o.code}>{o.description}</li>
            ))}
          </ul>
        </div>
      </aside>
    </div>
  );
}
