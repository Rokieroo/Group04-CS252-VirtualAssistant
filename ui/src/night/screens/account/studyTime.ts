import { BackendError, call } from "../../../api/backend";

/**
 * Study-time budget from Settings: free hours per week and the most hours in one day.
 *
 * Sent to PATCH /me/learning-preferences as `weekly_hours` and `max_daily_minutes`. When the
 * server is unreachable or does not store them yet, the values fall back to localStorage
 * (`pathly.night.studyTime`), which `readStudyTime()` also reads.
 */
export interface LearningPreferences {
  guide_enabled: boolean;
  weekly_reminder: boolean;
  weekly_hours?: number | null;
  max_daily_minutes?: number | null;
}
export interface StudyTime {
  weeklyHours: number;
  dailyHours: number;
}
// Backend gap #428: older servers may ignore weekly_hours / max_daily_minutes.
export const STUDY_TIME_KEY = "pathly.night.studyTime";
export const DEFAULT_STUDY_TIME: StudyTime = { weeklyHours: 6, dailyHours: 2 };

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

export function readStudyTime(prefs?: LearningPreferences | null): StudyTime {
  let local: Partial<StudyTime> = {};
  try {
    local = JSON.parse(localStorage.getItem(STUDY_TIME_KEY) || "{}");
  } catch {
    /* ignore */
  }
  const weekly = prefs?.weekly_hours ?? local.weeklyHours ?? DEFAULT_STUDY_TIME.weeklyHours;
  const daily = prefs?.max_daily_minutes != null ? prefs.max_daily_minutes / 60 : (local.dailyHours ?? DEFAULT_STUDY_TIME.dailyHours);
  return { weeklyHours: Math.round(clamp(Number(weekly) || 6, 2, 30)), dailyHours: clamp(Number(daily) || 2, 0.5, 8) };
}

/** Whether a week of days at the daily limit can hold the weekly hours; the server refuses the rest (#678). */
export const fitsDailyLimit = (t: StudyTime) => t.weeklyHours <= 7 * t.dailyHours;
/** Hours to show, with at most one decimal. */
export const roundHours = (h: number) => Math.round(h * 10) / 10;

export const loadPreferences = () => call<LearningPreferences>("/me/learning-preferences");

export function savePreferences(patch: Partial<LearningPreferences>) {
  return call<LearningPreferences>("/me/learning-preferences", { method: "PATCH", body: JSON.stringify(patch) });
}

/** The browser refused to keep the budget (storage blocked or full). */
export class StudyTimeStorageError extends Error {}

/** Where a saved budget lives: the account (the server stored it) or only this browser. */
export type StudyTimeSaved = { where: "account" | "device"; prefs: LearningPreferences | null };

/**
 * Save the budget. A 4xx validation error (other than 404) is surfaced to the caller instead of
 * claiming it was saved on this device; network errors, 5xx, 404, or a server that ignores the
 * fields still fall back to localStorage.
 */
export async function saveStudyTime(t: StudyTime): Promise<StudyTimeSaved> {
  const minutes = Math.round(t.dailyHours * 60);
  let prefs: LearningPreferences | null = null;
  try {
    prefs = await savePreferences({ weekly_hours: t.weeklyHours, max_daily_minutes: minutes });
  } catch (e) {
    const canFallback = !(e instanceof BackendError) || e.status === 0 || e.status === 404 || e.status >= 500;
    if (!canFallback) throw e;
  }
  try {
    localStorage.setItem(STUDY_TIME_KEY, JSON.stringify(t));
  } catch {
    throw new StudyTimeStorageError("This browser couldn't store your study time. Check that site storage is allowed, then try again.");
  }
  const kept = prefs?.weekly_hours === t.weeklyHours && prefs?.max_daily_minutes === minutes;
  return { where: kept ? "account" : "device", prefs };
}
