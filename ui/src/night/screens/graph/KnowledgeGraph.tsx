import { useCrumb } from "../../shell/Shell";

/** Knowledge graph — placeholder until #418 lands. */
export default function KnowledgeGraph({ arg }: { arg?: string }) {
  useCrumb(["Knowledge graph"]);
  return (
    <div className="empty">
      <span className="serif">Knowledge graph</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
