import type { User } from "../../api";

export function minaAccess(user?: User) {
  if (!user || user.account_level !== "university" || !user.birth_year ||
      new Date().getFullYear() - user.birth_year < 18 || user.girlfriend_mode_allowed === false) {
    return "hidden";
  }
  return user.girlfriend_access ?? "hidden";
}
