import { useCrumb } from "../../shell/Shell";

/** Sign in — placeholder until #336 lands. */
export default function SignIn({ arg }: { arg?: string }) {
  useCrumb(["Sign in"]);
  return (
    <div className="empty">
      <span className="serif">Sign in</span>
      <p className="muted">Coming soon{arg ? ` · ${arg}` : ""}</p>
    </div>
  );
}
