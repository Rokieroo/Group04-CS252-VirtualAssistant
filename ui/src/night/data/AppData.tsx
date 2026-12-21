import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { uiLanguage, type CompanionMode, type User } from "../../api";
import { backendEnabled, BackendError, call, session, SESSION_ENDED } from "../../api/backend";
import { fetchRoadmapGraph, type RoadmapGraphResponse } from "../../api/graph";
import type { Roadmap } from "../../api/types";
import { parseHash, type Route } from "../router";
import { forgetUnsaved, setUnsavedOwner, suspendUnsaved } from "./unsaved";

/** A course as GET /courses returns it. */
export interface Course {
  id: string;
  title: string;
  code?: string | null;
  origin?: string;
  level?: string;
  gating_mode?: string;
}

/**
 * App-wide data every Night screen can read: who is signed in, their courses, the course in
 * focus with its latest roadmap and graph. Screens load their own detail data with src/api
 * functions (see useAsync); call `reload*` after a change other screens should see.
 */
export interface AppData {
  /** live = real backend; preview = recorded sample data (no backend configured). */
  mode: "live" | "preview";
  token: string | null;
  /**
   * Authentication generation: changes on every sign-in, sign-out, token change and session
   * expiry. Bind account-owned async work to it and drop results whose generation has passed.
   */
  session: number;
  /**
   * The generation as it is now, read when called. Unlike `session` it stays current inside a
   * continuation that outlives the screen that started it (the provider stays mounted).
   */
  liveSession: () => number;
  setToken: (t: string | null) => void;
  signOut: () => void;
  /** True when the session ended due to a 401 expiry (never on normal sign-out). */
  sessionExpired: boolean;
  /** Internal #hash route to return to after signing back in from an expired session. */
  returnTo: Route | null;
  /** Account id that owned the expired session for `returnTo`. */
  returnOwner: string | null;
  user: User | null;
  /** A K-12 account (safety rules and K-12 content). Not the language: use `vi` for that. */
  k12: boolean;
  /** Show the app and Mina's notes in Vietnamese: the learner's choice, else K-12's default. */
  vi: boolean;
  companionMode: CompanionMode | null;
  setUser: (u: User) => void;
  /** Why GET /me failed (null once it loads); `user` stays null until a retry succeeds. */
  userError: string | null;
  reloadUser: () => void;
  /** null until the first successful load; a failed reload keeps the previous list. */
  courses: Course[] | null;
  /** Why the last course load failed (null after a successful load); retry with reloadCourses. */
  coursesError: string | null;
  reloadCourses: () => Promise<Course[]>;
  course: Course | null;
  setCourseId: (id: string | null) => void;
  /** Latest roadmap of `course` (null when it has none yet; undefined while loading). */
  roadmap: Roadmap | null | undefined;
  graph: RoadmapGraphResponse | null;
  reloadRoadmap: () => Promise<void>;
  /** Reload the shared roadmap only if this course is still the selected one (never selects it).
   *  Pass `{ reset: true }` for post-build reloads so `null` transitions to loading (`undefined`).
   *  Safe to call from a screen that has since unmounted. */
  reloadRoadmapIfSelected: (courseId: string, opts?: { reset?: boolean }) => Promise<void>;
  /** Why the last roadmap load failed (null after a successful one); the last roadmap is kept. */
  roadmapError: string | null;
}

const Ctx = createContext<AppData | null>(null);
export function useApp() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useApp outside <AppDataProvider>");
  return v;
}

/** Pick English or Vietnamese copy for the learner's active UI language. */
export function useT() {
  const { vi } = useApp();
  return useCallback((en: string, vn: string) => (vi ? vn : en), [vi]);
}

/** The newest of a course's roadmaps (GET /courses/{id}/roadmaps), or null without one. */
export const latestRoadmap = (list: Roadmap[]): Roadmap | null =>
  [...list].sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;

/** Accept only a known internal #hash route (never external URLs or #signin). */
export function safeInternalRoute(hash: string): Route | null {
  if (!hash.startsWith("#") || hash.startsWith("#//")) return null;
  const parsed = parseHash(hash);
  if (!parsed || parsed.id === "signin") return null;
  return parsed;
}

const COURSE_KEY = "pathly.night.course";
const readCourse = () => {
  const params = new URLSearchParams(location.search);
  const q = params.get("course");
  if (q) {
    // A link that opened this tab in its own course (?course=): apply it once, then take it out of
    // the address and store it like any selection, so a refresh after picking another course
    // keeps that one instead of jumping back.
    params.delete("course");
    const search = params.toString();
    try {
      history.replaceState(history.state, "", `${location.pathname}${search ? `?${search}` : ""}${location.hash}`);
      localStorage.setItem(COURSE_KEY, q);
    } catch {
      /* the selection still applies to this tab */
    }
    return q;
  }
  try {
    return localStorage.getItem(COURSE_KEY);
  } catch {
    return null;
  }
};

export function AppDataProvider({ children }: { children: ReactNode }) {
  const mode: AppData["mode"] = backendEnabled ? "live" : "preview";
  const [token, setTokenState] = useState<string | null>(() => session.get() || null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [returnTo, setReturnTo] = useState<Route | null>(null);
  const [returnOwner, setReturnOwner] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [userError, setUserError] = useState<string | null>(null);
  const [userRun, setUserRun] = useState(0);
  const [courses, setCourses] = useState<Course[] | null>(null);
  const [coursesError, setCoursesError] = useState<string | null>(null);
  const [courseId, setCourseIdState] = useState<string | null>(readCourse);
  const [roadmap, setRoadmap] = useState<Roadmap | null | undefined>(undefined);
  const [roadmapError, setRoadmapError] = useState<string | null>(null);
  const [graph, setGraph] = useState<RoadmapGraphResponse | null>(null);
  /** The roadmap id the published graph was read for (null when no graph is published). */
  const graphFor = useRef<string | null>(null);

  // Authentication generation. Every account-owned load captures it and drops its result once
  // it has moved on, so a reply for the previous learner never lands in the next one's session.
  const [gen, setGen] = useState(0);
  const genRef = useRef(0);
  const tokenRef = useRef(token);
  const userRef = useRef(user);
  userRef.current = user;
  useEffect(() => setUnsavedOwner(user?.id), [user]);
  const coursesRef = useRef(courses);
  coursesRef.current = courses;
  /** Start a new generation and drop everything the previous account owned. */
  const liveSession = useCallback(() => genRef.current, []);
  const resetAccount = useCallback(() => {
    genRef.current += 1;
    setGen(genRef.current);
    setUser(null);
    setUserError(null);
    setCourses(null);
    setCoursesError(null);
    setRoadmap(undefined);
    setRoadmapError(null);
    graphFor.current = null;
    setGraph(null);
  }, []);

  const setToken = useCallback(
    (t: string | null) => {
      if (t) {
        session.set(t);
        setSessionExpired(false);
        setReturnTo(null);
        setReturnOwner(null);
      } else {
        session.clear();
      }
      if (t !== tokenRef.current) {
        tokenRef.current = t;
        resetAccount();
      }
      setTokenState(t);
    },
    [resetAccount],
  );

  const signOut = useCallback(() => {
    if (token && mode === "live") void call("/auth/logout", { method: "POST" }).catch(() => {});
    session.clear();
    forgetUnsaved();
    tokenRef.current = null;
    setSessionExpired(false);
    setReturnTo(null);
    setReturnOwner(null);
    setTokenState(null);
    resetAccount();
  }, [token, mode, resetAccount]);

  useEffect(() => {
    const end = (expired: boolean) => {
      if (expired) {
        // Only the first report of an expiry still has the learner's work on screen.
        if (tokenRef.current) {
          suspendUnsaved(userRef.current?.id);
          setReturnOwner(userRef.current?.id ?? null);
        }
        setReturnTo(safeInternalRoute(location.hash));
        setSessionExpired(true);
      } else {
        forgetUnsaved();
        setReturnTo(null);
        setReturnOwner(null);
        setSessionExpired(false);
      }
      tokenRef.current = null;
      setTokenState(null);
      resetAccount();
    };
    const onExpired = () => end(true);
    const adopt = (next: string | null) => {
      if (mode !== "live" || next === tokenRef.current) return;
      session.setLocal(next);
      if (next) {
        forgetUnsaved(); // another tab signed in, perhaps as someone else
        tokenRef.current = next;
        setSessionExpired(false);
        setReturnTo(null);
        setReturnOwner(null);
        resetAccount();
        setTokenState(next);
      } else {
        end(false);
      }
    };
    const readSharedSession = (fallback: () => string | null): string | null => {
      try {
        if (typeof localStorage !== "undefined") return localStorage.getItem("pathly.session");
      } catch {
        /* localStorage unavailable or blocked */
      }
      return fallback();
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key !== "pathly.session") return;
      adopt(readSharedSession(() => e.newValue) || null);
    };
    // A frozen (sleeping) tab can miss the storage event of a sign-in or sign-out made in
    // another tab: re-read the shared token when it is shown again (#529).
    const onShow = () => {
      if (!document.hidden) adopt(readSharedSession(() => session.get()) || null);
    };
    window.addEventListener(SESSION_ENDED, onExpired);
    window.addEventListener("storage", onStorage);
    document.addEventListener("visibilitychange", onShow);
    return () => {
      window.removeEventListener(SESSION_ENDED, onExpired);
      window.removeEventListener("storage", onStorage);
      document.removeEventListener("visibilitychange", onShow);
    };
  }, [mode, resetAccount]);

  useEffect(() => {
    document.documentElement.lang = uiLanguage(user);
  }, [user]);

  useEffect(() => {
    if (!token) return;
    let on = true;
    const g = genRef.current;
    call<User>("/me").then(
      (u) => {
        if (!on || g !== genRef.current) return;
        setUser(u);
        setUserError(null);
      },
      // Not a silent default: without /me the app cannot tell K-12, language or staff rights.
      (e) => {
        if (on && g === genRef.current)
          setUserError(e instanceof BackendError && e.status === 0 ? e.message : "The server could not load your account.");
      },
    );
    return () => {
      on = false;
    };
  }, [token, gen, userRun]);
  const reloadUser = useCallback(() => {
    setUserError(null);
    setUserRun((n) => n + 1);
  }, []);

  // Overlapping loads (start-up, an upload, a retry, a build) have no order on the wire: only the
  // latest one may write, so an older reply never drops a course that was just created.
  // A superseded load hands back the latest load's result (the list that is, or will be,
  // committed), so a caller never acts on a list the provider did not keep.
  const coursesRun = useRef(0);
  const latestCourses = useRef<Promise<Course[]> | null>(null);
  const reloadCourses = useCallback((): Promise<Course[]> => {
    const g = genRef.current;
    const run = ++coursesRun.current;
    const p = (async () => {
      try {
        const list = await call<Course[]>("/courses");
        if (g !== genRef.current) return [];
        if (run !== coursesRun.current) return latestCourses.current ?? coursesRef.current ?? [];
        setCourses(list);
        setCoursesError(null);
        return list;
      } catch (e) {
        if (g !== genRef.current) return [];
        if (run !== coursesRun.current) return latestCourses.current ?? coursesRef.current ?? [];
        // Keep the list the learner already has: a failed load is not an empty account.
        setCoursesError(e instanceof BackendError && e.status === 0 ? e.message : "The server could not send your course list.");
        return coursesRef.current ?? [];
      }
    })();
    latestCourses.current = p;
    return p;
  }, []);
  useEffect(() => {
    if (token) void reloadCourses();
  }, [token, gen, reloadCourses]);

  const course = useMemo(() => {
    if (!courses?.length) return null;
    return courses.find((c) => c.id === courseId) ?? courses[0];
  }, [courses, courseId]);

  const setCourseId = useCallback((id: string | null) => {
    setCourseIdState(id);
    try {
      if (id) localStorage.setItem(COURSE_KEY, id);
      else localStorage.removeItem(COURSE_KEY);
    } catch {
      /* ignore */
    }
  }, []);

  // Keyed on the course id, not the course object: reloadCourses() returns new objects for the
  // same course, which used to refetch the roadmap and flash the loading state.
  const courseKey = course?.id ?? null;
  // Only the latest load may write: a slow reply for the previous course (after a course switch)
  // or an older reload must not overwrite the current one.
  const roadmapRun = useRef(0);
  // The course a reload belongs to must still be the selected one: a screen holding an older
  // reloadRoadmap (bound to the previous course) must neither publish that course's roadmap
  // under the new selection nor cancel the new course's load.
  const selectedRef = useRef(courseKey);
  selectedRef.current = courseKey;
  const reloadRoadmap = useCallback(async () => {
    if (selectedRef.current !== courseKey) return;
    const run = ++roadmapRun.current;
    const g = genRef.current;
    const current = () => run === roadmapRun.current && g === genRef.current && selectedRef.current === courseKey;
    if (!courseKey) {
      setRoadmap(null);
      graphFor.current = null;
      setGraph(null);
      return;
    }
    let list: Roadmap[];
    try {
      list = await call<Roadmap[]>(`/courses/${encodeURIComponent(courseKey)}/roadmaps`);
    } catch (e) {
      if (!current()) return;
      // A failed refresh is not "no roadmap": keep the one on screen (a stage result, a progress
      // update) and say so. Only a first load with nothing to keep falls back to null.
      setRoadmapError(e instanceof BackendError && e.status === 0 ? e.message : "The server could not send your roadmap.");
      setRoadmap((r) => (r === undefined ? null : r));
      return;
    }
    if (!current()) return;
    const latest = latestRoadmap(list);
    setRoadmapError(null);
    setRoadmap(latest);
    // The graph always belongs to the roadmap beside it: a different (newer) roadmap drops the
    // older roadmap's graph in the same update, so a refresh that is superseded or whose graph
    // read fails never leaves a new roadmap paired with an old graph.
    if (graphFor.current !== (latest?.id ?? null)) {
      graphFor.current = null;
      setGraph(null);
    }
    if (!latest) return;
    const next = await fetchRoadmapGraph(latest.id).catch(() => null);
    if (!current()) return;
    graphFor.current = next ? latest.id : null;
    setGraph(next);
  }, [courseKey]);
  const reloadRef = useRef(reloadRoadmap);
  reloadRef.current = reloadRoadmap;
  const reloadRoadmapIfSelected = useCallback(
    async (courseId: string, opts?: { reset?: boolean }) => {
      if (selectedRef.current !== courseId) return;
      if (opts?.reset) setRoadmap((r) => (r === null ? undefined : r));
      return reloadRef.current();
    },
    [],
  );
  useEffect(() => {
    // A new course: drop the previous course's roadmap and graph right away, so no screen (or
    // the background graph) shows them under the new course while it loads.
    setRoadmap(undefined);
    graphFor.current = null;
    setGraph(null);
    setRoadmapError(null);
    void reloadRoadmap();
  }, [reloadRoadmap]);

  const value = useMemo<AppData>(
    () => ({
      mode,
      token,
      session: gen,
      liveSession,
      setToken,
      signOut,
      sessionExpired,
      returnTo,
      returnOwner,
      user,
      k12: user?.account_level === "k12",
      vi: uiLanguage(user) === "vi",
      companionMode: user ? (user.companion_mode ?? "buddy") : null,
      setUser,
      userError,
      reloadUser,
      courses,
      coursesError,
      reloadCourses,
      course,
      setCourseId,
      roadmap,
      graph,
      reloadRoadmap,
      reloadRoadmapIfSelected,
      roadmapError,
    }),
    [mode, token, gen, liveSession, setToken, signOut, sessionExpired, returnTo, returnOwner, user, userError, reloadUser, courses, coursesError, reloadCourses, course, setCourseId, roadmap, graph, reloadRoadmap, reloadRoadmapIfSelected, roadmapError],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
