import { useEffect, useRef } from "react";
import { useLivingGraph } from "../graph/LivingGraph";
import { clearDrafts } from "../screens/entry/drafts";
import { invalidateSproutCache } from "../screens/program/programData";
import { useApp } from "./AppData";

const ACCOUNT_STORAGE_KEYS = [
  "pathly.night.course",
  "pathly.night.studyTime",
  "pathly.night.minaMood",
  "pathly.mina.reminders",
  "pathly.night.guide.hidden",
  "pathly.night.hiddenCourses",
  "pathly.night.program.kinds",
  "pathly.preview.tutorial-enrollment.v1",
] as const;

const ACCOUNT_STORAGE_PREFIXES = ["pathly.mina.trigger."] as const;

const SESSION_STORAGE_PREFIXES = [
  "materials.jobs:",
  "pathly.roadmap-generate-key.v1:",
  "rm.mapped.dismissed.",
] as const;

/** Whose settings this browser holds: the account id of the last sign-in. */
const ACCOUNT_OWNER_KEY = "pathly.night.accountOwner";

/**
 * Call when an account signs in. Settings kept in this browser belong to one learner: another
 * account starts from the defaults (#584), while the same learner coming back, for example
 * after the hourly session expiry, keeps theirs. Device preferences (theme, accent, Mina's
 * position) always stay.
 */
export function claimAccountStorage(userId: string | undefined) {
  try {
    if (userId && localStorage.getItem(ACCOUNT_OWNER_KEY) === userId) return;
    clearAccountStorage();
    invalidateSproutCache();
    // An unknown account cannot prove it owns what is kept: start it from the defaults too.
    if (userId) localStorage.setItem(ACCOUNT_OWNER_KEY, userId);
    else localStorage.removeItem(ACCOUNT_OWNER_KEY);
  } catch {
    /* localStorage unavailable or blocked: nothing was kept either */
  }
}

function clearAccountStorage() {
  try {
    if (typeof localStorage === "undefined") return;
    for (const key of ACCOUNT_STORAGE_KEYS) {
      if (localStorage.getItem(key) !== null) localStorage.removeItem(key);
    }
    const prefixed: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && ACCOUNT_STORAGE_PREFIXES.some((p) => k.startsWith(p))) prefixed.push(k);
    }
    for (const k of prefixed) localStorage.removeItem(k);
  } catch {
    /* localStorage unavailable or blocked */
  }
}

function clearSessionStorage() {
  try {
    if (typeof sessionStorage === "undefined") return;
    const prefixed: string[] = [];
    for (let i = 0; i < sessionStorage.length; i++) {
      const k = sessionStorage.key(i);
      if (k && SESSION_STORAGE_PREFIXES.some((p) => k.startsWith(p))) prefixed.push(k);
    }
    for (const k of prefixed) sessionStorage.removeItem(k);
  } catch {
    /* sessionStorage unavailable or blocked */
  }
}

/**
 * Ends the previous learner's work when their session ends: a running build (which would
 * re-add their nodes), the background graph and any unconfirmed syllabus drafts.
 */
export function useEndSessionWork() {
  const app = useApp();
  const { engine, abortGenesis } = useLivingGraph();
  const signedIn = Boolean(app.token);
  // Signed out (sign-out or an expired session): drop the previous learner's graph at once.
  // The provider stays mounted behind the sign-in page, so its titles would otherwise remain.
  useEffect(() => {
    if (!signedIn) {
      abortGenesis(); // a running build must not re-add the previous learner's nodes
      engine.clear();
      clearDrafts(); // nor leave their unconfirmed syllabus for the next learner
      invalidateSproutCache();
      clearSessionStorage();
    }
  }, [signedIn, engine, abortGenesis]);
  // Any other session change (a new token without a sign-out in between) ends the previous
  // learner's build and drafts too.
  const sessionGen = app.session;
  const seenGen = useRef(sessionGen);
  useEffect(() => {
    if (seenGen.current === sessionGen) return;
    seenGen.current = sessionGen;
    abortGenesis();
    engine.clear();
    clearDrafts();
    invalidateSproutCache();
    clearSessionStorage();
  }, [sessionGen, engine, abortGenesis]);
}
