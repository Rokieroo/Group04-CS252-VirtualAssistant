import { useEffect } from "react";
import { session } from "../../api/backend";

/**
 * Work on screen that is not on the server yet (syllabus edits, stage-check answers, open
 * dialogs), so neither an expired session nor a page reload loses it (#584).
 *
 * Held in memory. When the session expires the work is put aside for its owner; it comes back
 * only once the same account signs in again in this tab. A sign-out or any other account drops
 * it, so the next learner can never read it. Session storage is used only to cross a reload:
 * written as the page goes away, removed as it starts, and read only under the same session.
 * Values must survive JSON.
 */
const RELOAD_KEY = "pathly.unsaved";
const live = new Map<string, unknown>();
let owner: string | null = null;
let held: { owner: string | null; open: boolean; items: Map<string, unknown> } | null = null;

function dropReloadCopy() {
  try {
    sessionStorage.removeItem(RELOAD_KEY);
  } catch {
    /* storage blocked */
  }
}

/** Non-secret synchronous fingerprint of the session token so reload state never stores the bearer token. */
export function sessionTag(token: string): string {
  let h1 = 0x811c9dc5;
  let h2 = 0x01000193;
  for (let i = 0; i < token.length; i++) {
    const c = token.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ (c + i), 0x85ebca6b) >>> 0;
  }
  return `${h1.toString(16).padStart(8, "0")}${h2.toString(16).padStart(8, "0")}`;
}

/** Put this tab's work where the reloaded page finds it. */
export function saveForReload() {
  const token = session.get();
  const items = [...(held?.open ? held.items : []), ...live];
  if (!token || !items.length) return;
  try {
    sessionStorage.setItem(RELOAD_KEY, JSON.stringify({ session: sessionTag(token), owner: owner ?? held?.owner ?? null, items }));
  } catch {
    /* storage blocked or full: a reload loses the work, as before */
  }
}

/** Take back what the page kept before a reload, if this is still the same session. */
export function restoreAfterReload() {
  try {
    const raw = sessionStorage.getItem(RELOAD_KEY);
    dropReloadCopy();
    if (!raw) return;
    const kept = JSON.parse(raw) as { session: string; owner: string | null; items: [string, unknown][] };
    const current = session.get();
    if (current && kept.session && kept.session === sessionTag(current)) held = { owner: kept.owner, open: true, items: new Map(kept.items) };
  } catch {
    /* storage blocked or an unreadable copy */
  }
}

if (typeof window !== "undefined") {
  restoreAfterReload();
  window.addEventListener("pagehide", saveForReload);
  // Shown again from the back/forward cache: the work is still on screen.
  window.addEventListener("pageshow", dropReloadCopy);
}

/** The signed-in account, once known. Work kept for another account is dropped. */
export function setUnsavedOwner(userId: string | null | undefined) {
  owner = userId ?? null;
  if (owner && held?.open && held.owner && held.owner !== owner) held = null;
}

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
export function suspendUnsaved(userId: string | null | undefined) {
  // Right after a reload the account may not have loaded: the kept copy knows its owner.
  const who = userId ?? held?.owner ?? null;
  const items = new Map([...(held?.open && held.owner === who ? held.items : []), ...live]);
  held = who && items.size ? { owner: who, open: false, items } : null;
  live.clear();
  dropReloadCopy();
}

/** An account signed in: its own work can be read again, anyone else's is dropped. */
export function claimUnsaved(userId: string | undefined) {
  if (held && userId && held.owner === userId) held.open = true;
  else held = null;
}

export function forgetUnsaved() {
  held = null;
  live.clear();
  dropReloadCopy();
}

/** Work put aside under `key` for the account now signed in, or null. */
export function readUnsaved<T>(key: string): T | null {
  return held?.open ? ((held.items.get(key) as T | undefined) ?? null) : null;
}

export const syllabusKey = (courseId: string) => `syllabus:${courseId}`;
export const checkKey = (nodeId: string) => `check:${nodeId}`;
export const FREE_TIME_KEY = "free-time";
export const TASK_KEY = "task";
