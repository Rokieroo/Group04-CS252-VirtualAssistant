import { useCrumb } from "../../shell/Shell";

/** Review — placeholder until #339 lands. */
export default function Review({ arg }: { arg?: string }) {
  useCrumb(["Review"]);
  return (
    <div className="empty">
      <span className="serif">Review</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
