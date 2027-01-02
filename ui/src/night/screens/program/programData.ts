import "./preview";
import type { Course } from "../../data/AppData";
import { createContext, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAsync } from "../../data/useAsync";
import { courseState, type CourseMats, type CourseState } from "./model";
import { fetchProgramMap, fetchSprout, type Sprout } from "./programApi";

// Router is keyed by learner session. Keep the programme inputs alive across overview
// screens so a remount never syncs an intermediate graph with all its topics missing.
export function useProgramData(enabled: boolean, courses?: Course[] | null, onProgram = true) {
  const courseKey = courses?.map((c) => c.id).join("|") ?? "";
  const { data: map, error, loading, reload } = useAsync(enabled ? fetchProgramMap : null, [enabled, courseKey]);
  const [mats, setMats] = useState<Record<string, CourseMats>>({});
  const [built, setBuilt] = useState<Record<string, string>>({});
  const [byRoadmap, setByRoadmap] = useState<Record<string, Sprout>>({});
  const byRoadmapRef = useRef(byRoadmap);
  byRoadmapRef.current = byRoadmap;
  const setSprout = useCallback((id: string, sprout: Sprout) => {
    setByRoadmap((prev) => ({ ...prev, [id]: sprout }));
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
      fetchSprout(id).then((sprout) => {
        if (active) setSprout(id, sprout);
      }, () => {});
    }
    return () => { active = false; };
  }, [showMap, map, loading, setSprout]);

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
