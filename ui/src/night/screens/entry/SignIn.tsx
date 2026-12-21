import { PathlyLogo } from "../../../components/PathlyLogo";
import { useState, type FormEvent } from "react";
import { authenticate } from "../../../api/account";
import { BackendError, errorMessage } from "../../../api/backend";
import { isMinor, validateAuth, type AuthErrors, type AuthForm } from "../../../auth";
import { useApp } from "../../data/AppData";
import { claimAccountStorage } from "../../data/endSession";
import { claimUnsaved } from "../../data/unsaved";
import { navigate } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Legend, Seg } from "../../ui/kit";
import { statusLabels } from "../graph/copy";
import { isVietnameseBrowser, signInCopy } from "./signInCopy";
import "./preview";
import "./entry.css";

type Mode = "login" | "register";

/** Why sign-in failed, in the learner's words. */
export function authFailure(e: unknown, mode: Mode, vi = false): string {
  const L = signInCopy(vi);
  if (e instanceof BackendError) {
    if (e.status === 0) return L.offline;
    if (mode === "login" && e.status === 401) return L.wrongPassword;
    if (e.status === 429) return L.tooMany;
    if (e.status === 409) return L.exists;
    if (e.status === 422 && /consent/i.test(e.code)) return L.consentRequired;
    // FastAPI validation messages arrive as "Value error, …"; show only the sentence.
    if (e.status === 422) return e.code.replace(/(^|;\s*)Value error,\s*/g, "$1") || L.checkForm;
  }
  // Server messages are English: a Vietnamese learner gets the plain sentence instead.
  return vi ? L.failed(mode === "register") : errorMessage(e, L.failed(mode === "register"));
}

/** What the server's Register schema also refuses: a password with no letter or no digit. */
export function weakPassword(password: string) {
  return !(/\p{L}/u.test(password) && /\d/.test(password));
}

/** Sign in / create account (#336): spec S1 checks from src/auth.ts. */
export default function SignIn() {
  const vi = isVietnameseBrowser();
  const L = signInCopy(vi);
  useCrumb([L.crumb]);
  const { setToken, sessionExpired, returnTo, returnOwner } = useApp();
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
    const raw = validateAuth(form, mode);
    const found: AuthErrors = {};
    if (raw.email) found.email = L.emailInvalid;
    if (raw.password) found.password = L.passwordShort;
    else if (up && weakPassword(form.password)) found.password = L.passwordWeak;
    if (raw.birthYear) found.birthYear = L.birthRange(new Date().getUTCFullYear());
    if (raw.parentalConsent) found.parentalConsent = L.consentRequired;
    setErrors(found);
    setFailure("");
    if (Object.keys(found).length) return;
    setBusy(true);
    try {
      const target = returnTo;
      const targetOwner = returnOwner;
      const { token, userId } = await authenticate(form, mode);
      claimAccountStorage(userId);
      claimUnsaved(userId);
      setToken(token);
      if (target && targetOwner && userId && targetOwner === userId) navigate(target.id, target.arg, true);
      else navigate("courses");
    } catch (err) {
      setFailure(authFailure(err, mode, vi));
    } finally {
      setBusy(false);
    }
  };

  const field = (key: "email" | "password" | "birthYear", label: string, type: string, extra: Record<string, string | number> = {}) => (
    <div className="si-field">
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
      </label>
      {errors[key] && (
        <span id={`si-${key}-error`} className="si-error">
          {errors[key]}
        </span>
      )}
    </div>
  );

  return (
    <div className="auth">
      <div className="auth-hero">
        <div className="kicker"><PathlyLogo size={32} /> Pathly</div>
        <h1 style={{ marginTop: 14 }}>
          {L.heroLine1}
          <br />
          {L.heroLine2}
        </h1>
        <p className="sub">{L.heroSub}</p>
        <div className="row" style={{ marginTop: 28 }}>
          <Legend labels={statusLabels(vi)} />
        </div>
      </div>
      <div className="card auth-card">
        <div style={{ marginBottom: 18 }}>
          <Seg
            tabs
            label={L.account}
            options={[
              ["login", L.signIn],
              ["register", L.createAccount],
            ]}
            value={mode}
            onChange={switchMode}
          />
        </div>
        {sessionExpired && (
          <div style={{ marginBottom: 14 }}>
            <Alert>
              <b>{L.sessionEnded}</b>
            </Alert>
          </div>
        )}
        {failure && (
          <div style={{ marginBottom: 14 }}>
            <Alert tone="red">
              <b>{failure}</b>
            </Alert>
          </div>
        )}
        <form onSubmit={submit} noValidate aria-label={up ? L.createAccount : L.signIn}>
          {field("email", L.email, "email")}
          {field("password", L.password, "password")}
          {up && (
            <>
              {field("birthYear", L.birthYear, "number", { min: 1900, max: new Date().getUTCFullYear(), inputMode: "numeric" })}
              <div className="field">
                {L.level}
                <div className="levels" role="group" aria-label={L.level}>
                  <button type="button" className="level" aria-pressed={form.level === "university"} onClick={() => set("level", "university")}>
                    <b>{L.university}</b>
                    <small>{L.universitySub}</small>
                  </button>
                  <button type="button" className="level" aria-pressed={form.level === "k12"} onClick={() => set("level", "k12")}>
                    <b>{L.k12}</b>
                    <small>{L.k12Sub}</small>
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
                  <span>{L.consent}</span>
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
            {busy ? L.working : up ? L.createAccount : L.signIn}
          </button>
          {up ? (
            <p className="faint" style={{ fontSize: 12, margin: 0 }}>
              {L.birthNote}
            </p>
          ) : (
            <p className="faint" style={{ fontSize: 12, margin: 0, textAlign: "center" }}>
              {L.newHere}{" "}
              <button type="button" className="btn ghost sm" onClick={() => switchMode("register")}>
                {L.createAnAccount}
              </button>
            </p>
          )}
        </form>
      </div>
    </div>
  );
}
