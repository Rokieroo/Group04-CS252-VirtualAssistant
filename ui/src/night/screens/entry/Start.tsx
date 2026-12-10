import { useCrumb } from "../../shell/Shell";

/** Start — placeholder until #336 lands. */
export default function Start({ arg }: { arg?: string }) {
  useCrumb(["Start"]);
  return (
    <div className="empty">
      <span className="serif">Start</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
