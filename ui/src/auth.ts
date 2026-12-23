export type Level = "university" | "k12";
export type AuthForm = {
  email: string;
  password: string;
  birthYear: string;
  level: Level;
  parentalConsent?: boolean;
};
export type AuthErrors = Partial<Record<keyof AuthForm, string>>;

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function validBirthYear(year: number, currentYear: number) {
  return Number.isInteger(year) && year >= 1900 && year <= currentYear;
}

/** Registration uses the backend's UTC calendar year. */
export function isMinor(birthYear: string, now = new Date()) {
  const year = Number(birthYear);
  const currentYear = now.getUTCFullYear();
  return validBirthYear(year, currentYear) && currentYear - year <= 18;
}

/** Client-side checks for spec S1. Login only needs email + password. */
export function validateAuth(
  form: AuthForm,
  mode: "login" | "register",
  now = new Date(),
): AuthErrors {
  const errors: AuthErrors = {};
  if (!EMAIL.test(form.email.trim())) errors.email = "Enter a valid email address.";
  if (form.password.length < 8)
    errors.password = "Password must be at least 8 characters.";
  if (mode === "register") {
    const year = Number(form.birthYear);
    if (!validBirthYear(year, now.getUTCFullYear()))
      errors.birthYear = `Birth year must be between 1900 and ${now.getUTCFullYear()}.`;
    else if (isMinor(form.birthYear, now) && !form.parentalConsent)
      errors.parentalConsent = "If you turn 18 this year or are younger, a parent or guardian must agree before you register.";
  }
  return errors;
}
