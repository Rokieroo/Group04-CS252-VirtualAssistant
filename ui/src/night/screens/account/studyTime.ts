import { call } from "../../../api/backend";

/**
 * Study-time budget from Settings: free hours per week and the most hours in one day.
 *
 * Sent to PATCH /me/learning-preferences as `weekly_hours` and `max_daily_minutes`. The backend
 * keeps only guide_enabled / weekly_reminder today, so the values are also kept in localStorage
 * (`pathly.night.studyTime`) and `readStudyTime()` is what the Schedule screen should read.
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
// Backend gap #428: /me/learning-preferences does not store these yet.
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
  return { weeklyHours: clamp(Number(weekly) || 6, 2, 30), dailyHours: clamp(Number(daily) || 2, 0.5, 8) };
}

export const loadPreferences = () => call<LearningPreferences>("/me/learning-preferences");

export function savePreferences(patch: Partial<LearningPreferences>) {
  return call<LearningPreferences>("/me/learning-preferences", { method: "PATCH", body: JSON.stringify(patch) });
}

/** The browser refused to keep the budget (storage blocked or full). */
export class StudyTimeStorageError extends Error {}

/** Where a saved budget lives: the account (the server stored it) or only this browser. */
export type StudyTimeSaved = { where: "account" | "device"; prefs: LearningPreferences | null };

/**
 * Save the budget. While the server ignores it (#428) the browser copy is what Schedule reads, so
 * the local write decides success; the PATCH is best effort and only reports "account" when the
 * server echoes the values back.
 */
export async function saveStudyTime(t: StudyTime): Promise<StudyTimeSaved> {
  const minutes = Math.round(t.dailyHours * 60);
  try {
    localStorage.setItem(STUDY_TIME_KEY, JSON.stringify(t));
  } catch {
    throw new StudyTimeStorageError("This browser couldn't store your study time. Check that site storage is allowed, then try again.");
  }
  const prefs = await savePreferences({ weekly_hours: t.weeklyHours, max_daily_minutes: minutes }).catch(() => null);
  const kept = prefs?.weekly_hours === t.weeklyHours && prefs?.max_daily_minutes === minutes;
  return { where: kept ? "account" : "device", prefs };
}
