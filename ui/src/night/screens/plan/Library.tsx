import { useCrumb } from "../../shell/Shell";

/** Library — placeholder until #340 lands. */
export default function Library({ arg }: { arg?: string }) {
  useCrumb(["Library"]);
  return (
    <div className="empty">
      <span className="serif">Library</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
