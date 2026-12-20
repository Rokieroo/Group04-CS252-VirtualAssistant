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
import { Alert, Legend, Seg, type StatusTone } from "../../ui/kit";
import "./preview";
import "./entry.css";

type Mode = "login" | "register";

/** Detect Vietnamese browser language for pre-auth copy (navigator.language starts with "vi"). */
export function isVietnameseBrowser(lang = typeof navigator !== "undefined" ? navigator.language : ""): boolean {
  return (lang || "").toLowerCase().startsWith("vi");
}

const VI_LEGEND: Record<StatusTone, string> = {
  done: "Đã xong",
  progress: "Đang học",
  available: "Có thể học",
  locked: "Đang khoá",
  review: "Cần ôn lại",
  known: "Đã biết",
};

function copy(vi: boolean) {
  return vi
    ? {
        crumb: "Đăng nhập",
        heroLine1: "Mỗi môn học là",
        heroLine2: "một chòm sao.",
        heroSub: "Tải đề cương lên. Pathly lập bản đồ kiến thức cần học, soi đường qua từng chặng và xếp gọn vào tuần của bạn.",
        account: "Tài khoản",
        signIn: "Đăng nhập",
        createAccount: "Tạo tài khoản",
        sessionEnded: "Phiên đăng nhập đã hết hạn. Đăng nhập lại để tiếp tục.",
        email: "Email",
        password: "Mật khẩu",
        birthYear: "Năm sinh",
        level: "Cấp học",
        university: "Đại học",
        universitySub: "Đề cương, chuẩn đầu ra, tín chỉ",
        k12: "K-12",
        k12Sub: "Chương trình THCS, THPT",
        consent: "Phụ huynh hoặc người giám hộ đồng ý cho tôi dùng Pathly (bắt buộc dưới 18 tuổi).",
        working: "Đang xử lý…",
        birthNote: "Chúng tôi chỉ dùng năm sinh để hiển thị tính năng phù hợp lứa tuổi.",
        newHere: "Chưa có tài khoản?",
        createAnAccount: "Tạo tài khoản",
        emailInvalid: "Nhập địa chỉ email hợp lệ.",
        passwordShort: "Mật khẩu phải có ít nhất 8 ký tự.",
        passwordWeak: "Mật khẩu cần ít nhất một chữ cái và một chữ số.",
        birthRange: (year: number) => `Năm sinh phải nằm trong khoảng 1900 đến ${year}.`,
        consentRequired: "Dưới 18 tuổi cần có sự đồng ý của phụ huynh hoặc người giám hộ trước khi đăng ký.",
      }
    : {
        crumb: "Sign in",
        heroLine1: "Every course is",
        heroLine2: "a constellation.",
        heroSub: "Upload a syllabus. Pathly maps what you need to know, lights the path through it, and fits it into your week.",
        account: "Account",
        signIn: "Sign in",
        createAccount: "Create account",
        sessionEnded: "Your session ended. Sign in again to continue.",
        email: "Email",
        password: "Password",
        birthYear: "Birth year",
        level: "Level",
        university: "University",
        universitySub: "Syllabi, CLOs, credits",
        k12: "K-12",
        k12Sub: "Chương trình THCS, THPT",
        consent: "My parent or guardian agrees to me using Pathly (required under 18).",
        working: "Working…",
        birthNote: "We use your birth year only for age-appropriate features.",
        newHere: "New to Pathly?",
        createAnAccount: "Create an account",
        emailInvalid: "Enter a valid email address.",
        passwordShort: "Password must be at least 8 characters.",
        passwordWeak: "Password needs at least one letter and one digit.",
        birthRange: (year: number) => `Birth year must be between 1900 and ${year}.`,
        consentRequired: "Under 18, a parent or guardian must agree before you register.",
      };
}

/** Why sign-in failed, in the learner's words. */
export function authFailure(e: unknown, mode: Mode, vi = false): string {
  if (e instanceof BackendError) {
    if (e.status === 0) {
      return vi
        ? "Không thể kết nối tới Pathly. Kiểm tra kết nối mạng rồi thử lại."
        : "Cannot reach Pathly. Check your connection and try again.";
    }
    if (mode === "login" && e.status === 401)
      return vi ? "Email hoặc mật khẩu không đúng." : "That email and password don’t match.";
    if (e.status === 429)
      return vi
        ? "Đăng nhập tạm khóa do nhập sai mật khẩu quá nhiều lần. Vui lòng thử lại sau 15 phút."
        : "Sign-in is paused after too many wrong passwords. Try again in 15 minutes.";
    if (e.status === 409)
      return vi
        ? "Email này đã có tài khoản. Hãy đăng nhập."
        : "An account with this email already exists. Sign in instead.";
    if (e.status === 422 && /consent/i.test(e.code))
      return vi
        ? "Dưới 18 tuổi cần có sự đồng ý của phụ huynh hoặc người giám hộ trước khi đăng ký."
        : "Under 18, a parent or guardian must agree before you register.";
    // FastAPI validation messages arrive as "Value error, …"; show only the sentence.
    if (e.status === 422) {
      const cleaned = e.code.replace(/(^|;\s*)Value error,\s*/g, "$1");
      return cleaned || (vi ? "Vui lòng kiểm tra lại thông tin và thử lại." : "Please check the form and try again.");
    }
  }
  if (vi) return mode === "register" ? "Tạo tài khoản không thành công. Vui lòng thử lại." : "Đăng nhập không thành công. Vui lòng thử lại.";
  return errorMessage(e, "Sign-in failed. Please try again.");
}

/** What the server's Register schema also refuses: a password with no letter or no digit. */
export function weakPassword(password: string) {
  return !(/\p{L}/u.test(password) && /\d/.test(password));
}

/** Sign in / create account (#336): spec S1 checks from src/auth.ts. */
export default function SignIn() {
  const vi = isVietnameseBrowser();
  const L = copy(vi);
  useCrumb([L.crumb]);
  const { setToken, sessionExpired, returnTo } = useApp();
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
      const { token, userId } = await authenticate(form, mode);
      if (userId) claimAccountStorage(userId);
      claimUnsaved(userId);
      setToken(token);
      if (target && target.id !== "signin") navigate(target.id, target.arg, true);
      else navigate("courses");
    } catch (err) {
      setFailure(authFailure(err, mode, vi));
    } finally {
      setBusy(false);
    }
  };

  const field = (key: "email" | "password" | "birthYear", label: string, type: string, extra: Record<string, string | number> = {}) => (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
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
          <Legend labels={vi ? VI_LEGEND : undefined} />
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
