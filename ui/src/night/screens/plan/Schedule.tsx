import { useCrumb } from "../../shell/Shell";

/** Schedule — placeholder until #340 lands. */
export default function Schedule({ arg }: { arg?: string }) {
  useCrumb(["Schedule"]);
  return (
    <div className="empty">
      <span className="serif">Schedule</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
