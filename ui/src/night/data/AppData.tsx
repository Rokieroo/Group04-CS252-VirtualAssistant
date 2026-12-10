import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { CompanionMode, User } from "../../api";
import { backendEnabled, call, session, SESSION_ENDED } from "../../api/backend";
import { fetchRoadmapGraph, type RoadmapGraphResponse } from "../../api/graph";
import type { Roadmap } from "../../api/types";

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
  setToken: (t: string | null) => void;
  signOut: () => void;
  user: User | null;
  k12: boolean;
  companionMode: CompanionMode | null;
  setUser: (u: User) => void;
  courses: Course[] | null;
  reloadCourses: () => Promise<Course[]>;
  course: Course | null;
  setCourseId: (id: string | null) => void;
  /** Latest roadmap of `course` (null when it has none yet; undefined while loading). */
  roadmap: Roadmap | null | undefined;
  graph: RoadmapGraphResponse | null;
  reloadRoadmap: () => Promise<void>;
}

const Ctx = createContext<AppData | null>(null);
export function useApp() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useApp outside <AppDataProvider>");
  return v;
}

const COURSE_KEY = "pathly.night.course";
const readCourse = () => {
  const q = new URLSearchParams(location.search).get("course");
  if (q) return q;
  try {
    return localStorage.getItem(COURSE_KEY);
  } catch {
    return null;
  }
};

export function AppDataProvider({ children }: { children: ReactNode }) {
  const mode: AppData["mode"] = backendEnabled ? "live" : "preview";
  const [token, setTokenState] = useState<string | null>(() => session.get() || null);
  const [user, setUser] = useState<User | null>(null);
  const [courses, setCourses] = useState<Course[] | null>(null);
  const [courseId, setCourseIdState] = useState<string | null>(readCourse);
  const [roadmap, setRoadmap] = useState<Roadmap | null | undefined>(undefined);
  const [graph, setGraph] = useState<RoadmapGraphResponse | null>(null);

  const setToken = useCallback((t: string | null) => {
    if (t) session.set(t);
    setTokenState(t);
  }, []);

  const signOut = useCallback(() => {
    if (token && mode === "live") void call("/auth/logout", { method: "POST" }).catch(() => {});
    session.clear();
    setTokenState(null);
    setUser(null);
    setCourses(null);
    setRoadmap(undefined);
    setGraph(null);
  }, [token, mode]);

  useEffect(() => {
    const end = () => {
      setTokenState(null);
      setUser(null);
    };
    window.addEventListener(SESSION_ENDED, end);
    return () => window.removeEventListener(SESSION_ENDED, end);
  }, []);

  useEffect(() => {
    if (!token) return;
    let on = true;
    call<User>("/me").then(
      (u) => on && setUser(u),
      () => {},
    );
    return () => {
      on = false;
    };
  }, [token]);

  const reloadCourses = useCallback(async () => {
    const list = await call<Course[]>("/courses").catch(() => [] as Course[]);
    setCourses(list);
    return list;
  }, []);
  useEffect(() => {
    if (token) void reloadCourses();
  }, [token, reloadCourses]);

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
  const reloadRoadmap = useCallback(async () => {
    const run = ++roadmapRun.current;
    if (!courseKey) {
      setRoadmap(null);
      setGraph(null);
      return;
    }
    const list = await call<Roadmap[]>(`/courses/${encodeURIComponent(courseKey)}/roadmaps`).catch(() => [] as Roadmap[]);
    if (run !== roadmapRun.current) return;
    const latest = [...list].sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
    setRoadmap(latest);
    const next = latest ? await fetchRoadmapGraph(latest.id).catch(() => null) : null;
    if (run !== roadmapRun.current) return;
    setGraph(next);
  }, [courseKey]);
  useEffect(() => {
    // A new course: drop the previous course's roadmap and graph right away, so no screen (or
    // the background graph) shows them under the new course while it loads.
    setRoadmap(undefined);
    setGraph(null);
    void reloadRoadmap();
  }, [reloadRoadmap]);

  const value = useMemo<AppData>(
    () => ({
      mode,
      token,
      setToken,
      signOut,
      user,
      k12: user?.account_level === "k12",
      companionMode: user ? (user.companion_mode ?? "buddy") : null,
      setUser,
      courses,
      reloadCourses,
      course,
      setCourseId,
      roadmap,
      graph,
      reloadRoadmap,
    }),
    [mode, token, setToken, signOut, user, courses, reloadCourses, course, setCourseId, roadmap, graph, reloadRoadmap],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
