import { useCrumb } from "../../shell/Shell";

/** Costs — placeholder until #419 lands. */
export default function Costs({ arg }: { arg?: string }) {
  useCrumb(["Costs"]);
  return (
    <div className="empty">
      <span className="serif">Costs</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
