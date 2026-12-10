import { useCrumb } from "../../shell/Shell";

/** Upload — placeholder until #417 lands. */
export default function Upload({ arg }: { arg?: string }) {
  useCrumb(["Upload"]);
  return (
    <div className="empty">
      <span className="serif">Upload</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
