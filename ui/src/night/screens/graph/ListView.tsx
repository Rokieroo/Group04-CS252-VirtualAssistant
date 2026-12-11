import { topologicalNodes } from "../../../api/graphState";
import { Status, STATUS_LABEL } from "../../ui/kit";
import { statusLabel, type Copy } from "./copy";
import type { KNode, Model } from "./model";

/** The keyboard and screen-reader path through the graph: a table in prerequisite order. */
export function ListView({
  model,
  visible,
  sel,
  k12,
  t,
  onOpen,
}: {
  model: Model;
  visible: (n: KNode) => boolean;
  sel: string | null;
  k12: boolean;
  t: Copy;
  onOpen: (id: string) => void;
}) {
  const rows = topologicalNodes(model.nodes, model.drawn.map((e) => ({ parent_id: e.a, child_id: e.b }))).filter(visible);
  const prereqs = (id: string) =>
    model.drawn
      .filter((e) => e.b === id)
      .map((e) => model.byId.get(e.a)?.title)
      .filter(Boolean)
      .join(", ");
  return (
    <div className="card kg-list" role="region" aria-label={t.listView}>
      <table>
        <caption className="sr-only">Concepts in prerequisite order, with week, status and mastery</caption>
        <thead>
          <tr>
            <th scope="col">Concept</th>
            <th scope="col">Week</th>
            <th scope="col">Status</th>
            <th scope="col">{t.learnFirst}</th>
            <th scope="col">Mastery</th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={5} className="muted">
                No concepts match the current filters.
              </td>
            </tr>
          ) : (
            rows.map((n) => (
              <tr key={n.id} aria-current={n.id === sel ? "true" : undefined}>
                <td>
                  <button type="button" className="btn ghost sm kg-list-open" onClick={() => onOpen(n.id)}>
                    {n.milestone ? "◆ " : ""}
                    {n.title}
                  </button>
                </td>
                <td className="mono">{n.week != null ? `W${n.week}` : "—"}</td>
                <td>
                  <Status tone={n.tone} label={statusLabel(n.tone, k12, STATUS_LABEL)} />
                </td>
                <td className="muted" style={{ fontSize: 12.5 }}>
                  {prereqs(n.id) || "None"}
                </td>
                <td className="mono">{n.milestone ? "—" : `${Math.round(n.mastery * 100)}%`}</td>
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
