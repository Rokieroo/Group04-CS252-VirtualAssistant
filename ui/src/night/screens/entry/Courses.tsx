import { useCrumb } from "../../shell/Shell";

/** Courses — placeholder until #336 lands. */
export default function Courses({ arg }: { arg?: string }) {
  useCrumb(["Courses"]);
  return (
    <div className="empty">
      <span className="serif">Courses</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
