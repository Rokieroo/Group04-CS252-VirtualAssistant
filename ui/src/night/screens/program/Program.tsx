import { useCrumb } from "../../shell/Shell";

/** Your roadmap — placeholder until #337 lands. */
export default function Program({ arg }: { arg?: string }) {
  useCrumb(["Your roadmap"]);
  return (
    <div className="empty">
      <span className="serif">Your roadmap</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
