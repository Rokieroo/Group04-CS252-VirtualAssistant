import { isMinor, validateAuth, type AuthForm } from "../auth";
import { BackendError, call, session } from "./backend";

/** Signs in or registers; the demo passes its own fake one to AuthScreen. */
export type Authenticate = (
  form: AuthForm,
  mode: "login" | "register",
) => Promise<{ token: string; userId?: string }>;

export function assertValid(form: AuthForm, mode: "login" | "register") {
  if (Object.keys(validateAuth(form, mode)).length)
    throw new Error("Please fix the highlighted fields.");
}

/** Signs in or registers against the backend and keeps the session for this tab. */
export const authenticate: Authenticate = async (form, mode) => {
  assertValid(form, mode);
  const email = form.email.trim();
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const body =
    mode === "login"
      ? { email, password: form.password }
      : {
          email,
          password: form.password,
          // shortcut: S1 asks for no name; use the email's local part until a name field exists.
          name: email.split("@")[0],
          ...(timezone ? { timezone } : {}),
          birth_year: Number(form.birthYear),
          account_level: form.level,
          parental_consent: isMinor(form.birthYear) && !!form.parentalConsent,
        };
  const send = (payload: object) => call<{ access_token: string; user?: { id: string } }>(
    mode === "login" ? "/auth/login" : "/auth/register",
    { method: "POST", body: JSON.stringify(payload) },
  );
  const auth = await send(body).catch((e: unknown) => {
    // A browser can report a zone newer than the server's tz data; register on the server default.
    if (mode === "register" && "timezone" in body && e instanceof BackendError
        && e.status === 422 && e.message.includes("IANA timezone")) {
      const { timezone: _unknown, ...rest } = body;
      return send(rest);
    }
    throw e;
  });
  session.set(auth.access_token);
  return { token: auth.access_token, userId: auth.user?.id };
};
