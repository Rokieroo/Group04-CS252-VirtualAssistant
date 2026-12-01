import { useCallback, useEffect, useRef, useState } from "react";
import { BackendError, errorMessage } from "../../api/backend";
import type { Roadmap } from "../../api/types";
import {
  applySyllabusChanges,
  fetchSyllabusChanges,
  undoSyllabusUpdate,
  type SyllabusChange,
  type SyllabusChanges,
} from "../../api/syllabusUpdate";

const MESSAGES: Record<string, string> = {
  proposal_stale:
    "Your syllabus or roadmap changed in the meantime. Here is the up-to-date list.",
  nothing_to_undo: "There is no update to undo.",
  undo_stale:
    "Your schedule was planned again after this update, so it can no longer be undone.",
};

const weekLabel = (week: number | null) =>
  week === null ? "no week" : `week ${week}`;

/** What one change does, in the learner's words. */
export function describeChange(change: SyllabusChange): string {
  const { action, title, week, before_title: from, before_week: was } = change;
  if (action === "drop")
    return `Remove “${title}” (${weekLabel(week)}); its reviews and notes are archived, not deleted`;
  if (action === "add")
    return change.node_id
      ? `Bring back “${title}” in ${weekLabel(week)}, with its earlier progress`
      : `Add “${title}” in ${weekLabel(week)}`;
  const renamed = from !== title;
  const moved = was !== week;
  if (renamed && moved)
    return `Rename “${from}” to “${title}” and move it from ${weekLabel(was)} to ${weekLabel(week)}`;
  return renamed
    ? `Rename “${from}” to “${title}”`
    : `Move “${title}” from ${weekLabel(was)} to ${weekLabel(week)}`;
}

/**
 * #230: the changes a new syllabus makes to the course's roadmap. Topics are matched
 * by concept, so the ones the learner keeps keep their reviews, notes and sources;
 * nothing is saved until the learner applies the changes they chose, and the latest
 * update can be undone.
 */
export function SyllabusUpdate({
  roadmapId,
  onRoadmap,
  onBack,
  onDone,
}: {
  roadmapId: string;
  /** The roadmap as an apply or an undo left it. */
  onRoadmap: (roadmap: Roadmap) => void;
  onBack: () => void;
  onDone: () => void;
}) {
  const [proposal, setProposal] = useState<SyllabusChanges | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [applied, setApplied] = useState(0); // changes in the update just applied
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const request = useRef(0); // only the newest load may replace the list

  const load = useCallback(async () => {
    const id = ++request.current;
    setProposal(null);
    try {
      const found = await fetchSyllabusChanges(roadmapId);
      if (id !== request.current) return;
      setProposal(found);
      setSelected(new Set(found.changes.map((c) => c.key)));
    } catch (e) {
      if (id === request.current)
        setError(errorMessage(e, "Could not compare your syllabus with your roadmap."));
    }
  }, [roadmapId]);

  useEffect(() => {
    heading.current?.focus();
    setError("");
    void load();
  }, [load]);

  const act = async (work: () => Promise<void>, failure: string) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      const known = e instanceof BackendError ? MESSAGES[e.code] : undefined;
      if (e instanceof BackendError && e.status === 409) await load();
      setError(known ?? errorMessage(e, failure));
    } finally {
      setBusy(false);
    }
  };
  const apply = () =>
    act(async () => {
      onRoadmap(await applySyllabusChanges(roadmapId, [...selected]));
      setApplied(selected.size);
    }, "Could not apply the changes.");
  const undo = () =>
    act(async () => {
      onRoadmap(await undoSyllabusUpdate(roadmapId));
      setApplied(0);
      await load();
    }, "Could not undo the update.");
  const reload = () => {
    setError("");
    void load();
  };

  const toggle = (key: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  const total = proposal?.changes.length ?? 0;
  const allSelected = total > 0 && selected.size === total;
  const toggleAll = () =>
    setSelected(
      allSelected ? new Set() : new Set(proposal?.changes.map((c) => c.key)),
    );

  return (
    <section
      className="card core-panel"
      aria-labelledby="syllabus-update-title"
      aria-busy={busy || (!proposal && !error)}
    >
      <span className="core-kicker">Syllabus update</span>
      <h2 id="syllabus-update-title" ref={heading} tabIndex={-1}>
        Update your roadmap
      </h2>
      {error && (
        <div role="alert" className="row-error">
          <span>{error}</span>
          <button type="button" onClick={reload} disabled={busy}>
            Try again
          </button>
        </div>
      )}
      {applied > 0 ? (
        <div role="status">
          <p>
            Applied {applied} {applied === 1 ? "change" : "changes"}. Topics you
            kept keep their reviews, notes and sources, and the rest of your
            schedule was planned again.
          </p>
          <div className="core-actions">
            <button type="button" onClick={() => void undo()} disabled={busy}>
              Undo this update
            </button>
            <button type="button" className="primary-action" onClick={onDone}>
              View roadmap →
            </button>
          </div>
        </div>
      ) : !proposal ? (
        !error && <p role="status">Comparing your syllabus with your roadmap…</p>
      ) : total === 0 ? (
        <div role="status">
          <p>Your roadmap already matches this syllabus.</p>
          <div className="core-actions">
            {proposal.can_undo && (
              <button type="button" onClick={() => void undo()} disabled={busy}>
                Undo last update
              </button>
            )}
            <button type="button" onClick={onBack} disabled={busy}>
              Back
            </button>
            <button type="button" className="primary-action" onClick={onDone}>
              View roadmap →
            </button>
          </div>
        </div>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void apply();
          }}
        >
          <p>
            Your syllabus changed. Choose the changes to apply; nothing changes
            until you do.
          </p>
          <fieldset className="core-choices" disabled={busy}>
            <legend>Changes to your roadmap</legend>
            <label>
              <input type="checkbox" checked={allSelected} onChange={toggleAll} />
              All changes
            </label>
            <ul>
              {proposal.changes.map((change) => (
                <li key={change.key}>
                  <label>
                    <input
                      type="checkbox"
                      checked={selected.has(change.key)}
                      onChange={() => toggle(change.key)}
                    />
                    {describeChange(change)}
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
          <ScheduleImpact schedule={proposal.schedule} />
          <div className="core-actions">
            {proposal.can_undo && (
              <button type="button" onClick={() => void undo()} disabled={busy}>
                Undo last update
              </button>
            )}
            <button type="button" onClick={onBack} disabled={busy}>
              Back
            </button>
            <button
              type="submit"
              className="primary-action"
              disabled={busy || selected.size === 0}
            >
              Apply {selected.size} of {total}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

function ScheduleImpact({ schedule }: { schedule: SyllabusChanges["schedule"] }) {
  const lines = (
    [
      ["Sessions move for", schedule.moved],
      ["New sessions for", schedule.added],
      ["Sessions removed for", schedule.dropped],
    ] as const
  ).filter(([, titles]) => titles.length > 0);
  return (
    <section aria-labelledby="syllabus-update-schedule">
      <h3 id="syllabus-update-schedule">Your schedule if you apply every change</h3>
      {lines.length > 0 ? (
        <ul>
          {lines.map(([label, titles]) => (
            <li key={label}>
              {label}: {titles.join(", ")}
            </li>
          ))}
        </ul>
      ) : (
        <p>Your schedule does not change.</p>
      )}
      <p className="sm muted">Sessions already past stay as they are.</p>
    </section>
  );
}
