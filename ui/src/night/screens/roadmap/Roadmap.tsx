import { useCrumb } from "../../shell/Shell";

/** Roadmap — placeholder until #338 lands. */
export default function Roadmap({ arg }: { arg?: string }) {
  useCrumb(["Roadmap"]);
  return (
    <div className="empty">
      <span className="serif">Roadmap</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
