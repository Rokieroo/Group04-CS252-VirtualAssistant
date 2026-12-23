import type { User } from "../../api";

/** This year where the learner lives, as the server's 18+ check counts it (#642). */
function yearIn(timezone: string): number {
  try {
    return Number(new Intl.DateTimeFormat("en", { timeZone: timezone || "UTC", year: "numeric" }).format(new Date()));
  } catch {
    return new Date().getUTCFullYear(); // not a zone we know: the server falls back to UTC too
  }
}

export function minaAccess(user?: User) {
  if (!user || user.account_level !== "university" || !user.birth_year ||
      yearIn(user.timezone) - user.birth_year < 18 || user.girlfriend_mode_allowed === false) {
    return "hidden";
  }
  return user.girlfriend_access ?? "hidden";
}
