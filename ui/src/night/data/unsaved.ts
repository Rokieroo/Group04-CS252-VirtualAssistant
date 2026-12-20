import { useEffect } from "react";

/**
 * Work on screen that is not on the server yet (syllabus edits, stage-check answers), so an
 * expired session does not lose it (#584).
 *
 * Held in memory only, never in storage. When the session expires the work is put aside for its
 * owner; it comes back only once the same account signs in again in this tab. A sign-out or any
 * other account drops it, so the next learner can never read it.
 */
const live = new Map<string, unknown>();
let held: { owner: string; open: boolean; items: Map<string, unknown> } | null = null;

/** Keep `value` while `dirty`: it would be lost if the screen closed now. Pass a stable value. */
export function useUnsaved(key: string, value: unknown, dirty: boolean) {
  useEffect(() => {
    if (!dirty) return;
    live.set(key, value);
    // The screen took the work over: the copy put aside is no longer the newest one.
    if (held?.open) held.items.delete(key);
    return () => void live.delete(key);
  }, [key, value, dirty]);
}

/** The session expired: put the work on screen aside for its owner. */
export function suspendUnsaved(owner: string | null | undefined) {
  held = owner && live.size ? { owner, open: false, items: new Map(live) } : null;
  live.clear();
}

/** An account signed in: its own work can be read again, anyone else's is dropped. */
export function claimUnsaved(userId: string | undefined) {
  if (held && held.owner === userId) held.open = true;
  else held = null;
}

export function forgetUnsaved() {
  held = null;
  live.clear();
}

/** Work put aside under `key` for the account now signed in, or null. */
export function readUnsaved<T>(key: string): T | null {
  return held?.open ? ((held.items.get(key) as T | undefined) ?? null) : null;
}

export const syllabusKey = (courseId: string) => `syllabus:${courseId}`;
export const checkKey = (nodeId: string) => `check:${nodeId}`;
