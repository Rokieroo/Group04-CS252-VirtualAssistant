import { useCrumb } from "../../shell/Shell";

/** Catalog — placeholder until #419 lands. */
export default function Catalog({ arg }: { arg?: string }) {
  useCrumb(["Catalog"]);
  return (
    <div className="empty">
      <span className="serif">Catalog</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
