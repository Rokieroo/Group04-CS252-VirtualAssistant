import { useCrumb } from "../../shell/Shell";

/** Settings — placeholder until #419 lands. */
export default function Settings({ arg }: { arg?: string }) {
  useCrumb(["Settings"]);
  return (
    <div className="empty">
      <span className="serif">Settings</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
