import { useCrumb } from "../../shell/Shell";

/** Weekly recap — placeholder until #340 lands. */
export default function Recap({ arg }: { arg?: string }) {
  useCrumb(["Weekly recap"]);
  return (
    <div className="empty">
      <span className="serif">Weekly recap</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
