import { useCrumb } from "../../shell/Shell";

/** Stage — placeholder until #339 lands. */
export default function Stage({ arg }: { arg?: string }) {
  useCrumb(["Stage"]);
  return (
    <div className="empty">
      <span className="serif">Stage</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
