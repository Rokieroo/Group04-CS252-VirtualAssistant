import { PathlyLogo } from "../../../components/PathlyLogo";
import { useState, type FormEvent } from "react";
import { authenticate } from "../../../api/account";
import { BackendError, errorMessage } from "../../../api/backend";
import { isMinor, validateAuth, type AuthErrors, type AuthForm } from "../../../auth";
import { useApp } from "../../data/AppData";
import { navigate } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Legend, Seg } from "../../ui/kit";
import "./entry.css";

type Mode = "login" | "register";

/** Why sign-in failed, in the learner's words. */
export function authFailure(e: unknown, mode: Mode): string {
  if (e instanceof BackendError) {
    if (mode === "login" && e.status === 401) return "That email and password don’t match.";
    if (e.status === 429) return "Sign-in is paused after too many wrong passwords. Try again in 15 minutes.";
    if (e.status === 409) return "An account with this email already exists. Sign in instead.";
    if (e.status === 422 && /consent/i.test(e.code)) return "Under 18, a parent or guardian must agree before you register.";
    // FastAPI validation messages arrive as "Value error, …"; show only the sentence.
    if (e.status === 422) return e.code.replace(/(^|;\s*)Value error,\s*/g, "$1") || "Please check the form and try again.";
  }
  return errorMessage(e, "Sign-in failed. Please try again.");
}

/** What the server's Register schema also refuses: a password with no letter or no digit. */
export function weakPassword(password: string) {
  return !(/\p{L}/u.test(password) && /\d/.test(password));
}

/** Sign in / create account (#336): spec S1 checks from src/auth.ts. */
export default function SignIn() {
  useCrumb(["Sign in"]);
  const { setToken } = useApp();
  const [mode, setMode] = useState<Mode>("login");
  const [form, setForm] = useState<AuthForm>({ email: "", password: "", birthYear: "", level: "university" });
  const [errors, setErrors] = useState<AuthErrors>({});
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const up = mode === "register";

  const set = (key: keyof AuthForm, value: string | boolean) =>
    setForm((f) => (key === "email" || key === "birthYear" ? { ...f, [key]: value, parentalConsent: false } : { ...f, [key]: value }));

  const switchMode = (m: Mode) => {
    setMode(m);
    setErrors({});
    setFailure("");
    setForm((f) => ({ ...f, parentalConsent: false }));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const found = validateAuth(form, mode);
    if (up && !found.password && weakPassword(form.password)) found.password = "Password needs at least one letter and one digit.";
    setErrors(found);
    setFailure("");
    if (Object.keys(found).length) return;
    setBusy(true);
    try {
      const { token } = await authenticate(form, mode);
      setToken(token);
      navigate("courses");
    } catch (err) {
      setFailure(authFailure(err, mode));
    } finally {
      setBusy(false);
    }
  };

  const field = (key: "email" | "password" | "birthYear", label: string, type: string, extra: Record<string, string | number> = {}) => (
    <label className="field">
      {label}
      <input
        type={type}
        value={form[key]}
        onChange={(e) => set(key, e.target.value)}
        aria-invalid={!!errors[key]}
        aria-describedby={errors[key] ? `si-${key}-error` : undefined}
        autoComplete={key === "email" ? "email" : key === "password" ? (up ? "new-password" : "current-password") : "off"}
        {...extra}
      />
      {errors[key] && (
        <span id={`si-${key}-error`} className="si-error">
          {errors[key]}
        </span>
      )}
    </label>
  );

  return (
    <div className="auth">
      <div className="auth-hero">
        <div className="kicker"><PathlyLogo size={32} /> Pathly</div>
        <h1 style={{ marginTop: 14 }}>
          Every course is
          <br />a constellation.
        </h1>
        <p className="sub">Upload a syllabus. Pathly maps what you need to know, lights the path through it, and fits it into your week.</p>
        <div className="row" style={{ marginTop: 28 }}>
          <Legend />
        </div>
      </div>
      <div className="card auth-card">
        <div className="auth-brand-compact kicker">
          <PathlyLogo size={26} /> Pathly
        </div>
        <div style={{ marginBottom: 18 }}>
          <Seg
            tabs
            label="Account"
            options={[
              ["login", "Sign in"],
              ["register", "Create account"],
            ]}
            value={mode}
            onChange={switchMode}
          />
        </div>
        {failure && (
          <div style={{ marginBottom: 14 }}>
            <Alert tone="red">
              <b>{failure}</b>
            </Alert>
          </div>
        )}
        <form onSubmit={submit} noValidate aria-label={up ? "Create account" : "Sign in"}>
          {field("email", "Email", "email")}
          {field("password", "Password", "password")}
          {up && (
            <>
              {field("birthYear", "Birth year", "number", { min: 1900, max: new Date().getUTCFullYear(), inputMode: "numeric" })}
              <div className="field">
                Level
                <div className="levels" role="group" aria-label="Level">
                  <button type="button" className="level" aria-pressed={form.level === "university"} onClick={() => set("level", "university")}>
                    <b>University</b>
                    <small>Syllabi, CLOs, credits</small>
                  </button>
                  <button type="button" className="level" aria-pressed={form.level === "k12"} onClick={() => set("level", "k12")}>
                    <b>K-12</b>
                    <small>Chương trình THCS, THPT</small>
                  </button>
                </div>
              </div>
              {isMinor(form.birthYear) && (
                <label className="si-consent">
                  <input
                    type="checkbox"
                    checked={!!form.parentalConsent}
                    onChange={(e) => set("parentalConsent", e.target.checked)}
                    aria-invalid={!!errors.parentalConsent}
                    aria-describedby={errors.parentalConsent ? "si-parentalConsent-error" : undefined}
                  />
                  <span>My parent or guardian agrees to me using Pathly (required under 18).</span>
                </label>
              )}
              {errors.parentalConsent && (
                <span id="si-parentalConsent-error" className="si-error">
                  {errors.parentalConsent}
                </span>
              )}
            </>
          )}
          <button className="btn primary" type="submit" disabled={busy}>
            {busy ? "Working…" : up ? "Create account" : "Sign in"}
          </button>
          {up ? (
            <p className="faint" style={{ fontSize: 12, margin: 0 }}>
              We use your birth year only for age-appropriate features.
            </p>
          ) : (
            <p className="faint" style={{ fontSize: 12, margin: 0, textAlign: "center" }}>
              New to Pathly?{" "}
              <button type="button" className="btn ghost sm" onClick={() => switchMode("register")}>
                Create an account
              </button>
            </p>
          )}
        </form>
      </div>
    </div>
  );
}
