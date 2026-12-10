/**
 * Unconfirmed syllabus drafts waiting for review (#syllabus/<courseId>), shared by the uploader
 * (entry/pipeline.ts), the program page (program/programApi.ts) and the review page.
 *
 * Kept in session storage under the classic CoreJourney key. When storage is blocked or full,
 * the draft stays in memory for this page instead, so the review page still finds it. Type
 * imports only: the review page can use this without loading the PDF reader.
 */
import type { SyllabusDraft } from "../../../api/core";

/** Where the classic syllabus review keeps an unconfirmed draft (CoreJourney's draftKey). */
export const draftKey = (courseId: string) => "pathly.syllabusDraft." + courseId;

// Only drafts that storage refused; a later successful write removes the entry.
const memory = new Map<string, string>();

/** Keep a draft for the review page. Never throws. */
export function keepDraft(courseId: string, draft: SyllabusDraft) {
  const raw = JSON.stringify(draft);
  try {
    sessionStorage.setItem(draftKey(courseId), raw);
    memory.delete(courseId);
  } catch {
    memory.set(courseId, raw);
    try {
      // An older draft left in storage must not win over this one.
      sessionStorage.removeItem(draftKey(courseId));
    } catch {
      /* storage blocked entirely */
    }
  }
}

/** The kept draft for a course, or null. */
export function readDraft(courseId: string): SyllabusDraft | null {
  try {
    let raw = memory.get(courseId) ?? null;
    if (raw === null) {
      try {
        raw = sessionStorage.getItem(draftKey(courseId));
      } catch {
        raw = null;
      }
    }
    return raw ? (JSON.parse(raw) as SyllabusDraft) : null;
  } catch {
    return null;
  }
}

/**
 * Forget every kept draft. Called when the session ends or changes, so the next learner in this
 * tab can never open the previous learner's unconfirmed syllabus.
 */
export function clearDrafts() {
  memory.clear();
  try {
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const k = sessionStorage.key(i);
      if (k?.startsWith("pathly.syllabusDraft.")) sessionStorage.removeItem(k);
    }
  } catch {
    /* storage blocked */
  }
}

/** Forget the kept draft (it was confirmed). */
export function dropDraft(courseId: string) {
  memory.delete(courseId);
  try {
    sessionStorage.removeItem(draftKey(courseId));
  } catch {
    /* nothing kept */
  }
}
