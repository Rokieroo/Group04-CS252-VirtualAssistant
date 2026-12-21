import { uiLanguage, type CompanionAction, type Language, type User } from "../../api";
import { notifyStudyChange } from "./events";

export type ActionRequester = <T = unknown>(
  path: string,
  method: "PATCH" | "POST" | "PUT" | "GET",
  body?: unknown,
) => Promise<T>;

export type ApplyActionResult = {
  kind: CompanionAction["kind"];
  updatedUser?: User;
  /** A replan that placed no session, and why: "applied" alone would claim a new plan. */
  nothingPlanned?: "no_availability" | "nothing_due";
};

const VI_CARD_CHAR_RE =
  /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i;

export function stripNullish<T extends Record<string, unknown>>(obj: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(obj).filter(([, value]) => value !== null && value !== undefined),
  ) as Partial<T>;
}

export function cardLanguageFor(
  user: Pick<User, "language" | "account_level"> | null | undefined,
  action: Pick<CompanionAction, "title">,
): Language {
  if (user?.language === "vi" || user?.language === "en") return user.language;
  if (user?.account_level === "k12") return "vi";
  return VI_CARD_CHAR_RE.test(action.title) ? "vi" : uiLanguage(user ?? undefined);
}

/**
 * Apply a Mina confirmation card through the existing backend endpoints.
 * Callers supply their own HTTP transport (`ApiClient.request` or `call`) and
 * handle updating local/app profile state and companion status afterwards.
 */
export async function applyCompanionAction(
  action: CompanionAction,
  request: ActionRequester,
): Promise<ApplyActionResult> {
  if (action.kind === "update_preferences") {
    await request("/me/learning-preferences", "PATCH", stripNullish(action.payload));
    notifyStudyChange();
    return { kind: action.kind };
  }
  if (action.kind === "update_profile") {
    const updatedUser = await request<User>("/me", "PATCH", stripNullish(action.payload));
    notifyStudyChange();
    return { kind: action.kind, updatedUser };
  }
  if (action.kind === "add_busy_block") {
    await request("/busy-blocks", "POST", action.payload);
    notifyStudyChange();
    return { kind: action.kind };
  }
  if (action.kind === "set_availability") {
    await request("/availability", "PUT", action.payload);
    notifyStudyChange();
    return { kind: action.kind };
  }
  if (action.kind === "replan_schedule") {
    const currentMinute = Math.floor(Date.now() / 60_000) * 60_000;
    const payload = { ...action.payload };
    if (
      Date.parse(payload.starts_at) < currentMinute &&
      Date.parse(payload.ends_at) > currentMinute
    ) {
      payload.starts_at = new Date(currentMinute).toISOString();
    }
    const plan = await request<{ entries?: unknown[]; empty_reason?: string | null } | undefined>(
      "/schedule/replan", "POST", payload,
    );
    notifyStudyChange();
    if (plan?.entries?.length !== 0) return { kind: action.kind };
    return {
      kind: action.kind,
      nothingPlanned: plan.empty_reason === "no_availability" ? "no_availability" : "nothing_due",
    };
  }
  const exhaustive: never = action;
  throw new Error(`Unsupported companion action: ${JSON.stringify(exhaustive)}`);
}
