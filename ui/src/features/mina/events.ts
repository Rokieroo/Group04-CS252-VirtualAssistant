export const STUDY_CHANGED = "pathly:study-changed";

export function notifyStudyChange() {
  window.dispatchEvent(new Event(STUDY_CHANGED));
}
