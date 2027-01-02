import "./preview";
import type { Course } from "../../data/AppData";
import { createContext, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAsync } from "../../data/useAsync";
import { courseState, type CourseMats, type CourseState } from "./model";
import { fetchProgramMap, fetchSprout, type Sprout } from "./programApi";

const sproutCache = new Map<string, Sprout>();
const idVersions = new Map<string, number>();
let sproutCacheVersion = 0;
const sproutListeners = new Set<(roadmapId?: string) => void>();

/**
 * Drop cached program sprouts after a syllabus rebuild, node edit, stage check,
 * or logout, and notify mounted `useProgramData` views to refetch only invalidated IDs.
 */
export function invalidateSproutCache(roadmapId?: string | number): void {
  const key = roadmapId !== undefined ? String(roadmapId) : undefined;
  sproutCacheVersion += 1;
  if (key !== undefined) {
    sproutCache.delete(key);
    idVersions.set(key, sproutCacheVersion);
  } else {
    sproutCache.clear();
    idVersions.clear();
  }
  for (const listener of sproutListeners) listener(key);
}

// Router is keyed by learner session. Keep the programme inputs alive across overview
// screens so a remount never syncs an intermediate graph with all its topics missing.
export function useProgramData(enabled: boolean, courses?: Course[] | null, onProgram = true) {
  const courseKey = courses?.map((c) => c.id).join("|") ?? "";
  const { data: map, error, loading, reload } = useAsync(enabled ? fetchProgramMap : null, [enabled, courseKey]);
  const [mats, setMats] = useState<Record<string, CourseMats>>({});
  const [built, setBuilt] = useState<Record<string, string>>({});
  const [byRoadmap, setByRoadmap] = useState<Record<string, Sprout>>({});
  const [cacheTick, setCacheTick] = useState(0);
  const byRoadmapRef = useRef(byRoadmap);
  byRoadmapRef.current = byRoadmap;
  const setSprout = useCallback((id: string, sprout: Sprout) => {
    sproutCache.set(id, sprout);
    setByRoadmap((prev) => ({ ...prev, [id]: sprout }));
  }, []);

  useEffect(() => {
    const onInvalidate = (key?: string) => {
      setByRoadmap((prev) => {
        if (key === undefined) return {};
        if (!(key in prev)) return prev;
        const next = { ...prev };
        delete next[key];
        return next;
      });
      setCacheTick(sproutCacheVersion);
    };
    sproutListeners.add(onInvalidate);
    return () => { sproutListeners.delete(onInvalidate); };
  }, []);

  const matches = useMemo(() => {
    const ids = new Set(courses?.map((c) => c.id));
    return map?.courses.some((c) => ids.has(c.id)) ?? false;
  }, [map, courses]);

  const showMap = enabled && (onProgram || matches);
  useEffect(() => {
    if (!showMap || !map || loading) return;
    let active = true;
    for (const { roadmap_id: id } of map.courses) {
      if (!id || byRoadmapRef.current[id]) continue;
      const cached = sproutCache.get(id);
      if (cached) {
        setByRoadmap((prev) => (prev[id] ? prev : { ...prev, [id]: cached }));
        continue;
      }
      const startGlobal = sproutCacheVersion;
      const startId = idVersions.get(id) ?? 0;
      fetchSprout(id).then((sprout) => {
        // Ignore replies invalidated while in flight.
        if (!active || (idVersions.get(id) ?? 0) !== startId || (startGlobal !== sproutCacheVersion && !idVersions.has(id))) {
          return;
        }
        setSprout(id, sprout);
      }, () => {});
    }
    return () => { active = false; };
  }, [showMap, map, loading, setSprout, cacheTick]);

  const { states, sprouts } = useMemo(() => {
    const states: Record<string, CourseState> = {};
    const sprouts: Record<string, Sprout> = {};
    for (const c of map?.courses ?? []) {
      const id = c.roadmap_id ?? built[c.id] ?? null;
      states[c.id] = courseState({ roadmap_id: id }, mats[c.id]);
      if (id && byRoadmap[id]) sprouts[c.id] = byRoadmap[id];
    }
    return { states, sprouts };
  }, [map, mats, built, byRoadmap]);
  return { map, matches, error, loading, reload, states, sprouts, setSprout, mats, setMats, setBuilt };
}

export const ProgramDataContext = createContext<ReturnType<typeof useProgramData> | null>(null);
