import { useCrumb } from "../../shell/Shell";

/** Syllabus — placeholder until #338 lands. */
export default function Syllabus({ arg }: { arg?: string }) {
  useCrumb(["Syllabus"]);
  return (
    <div className="empty">
      <span className="serif">Syllabus</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
