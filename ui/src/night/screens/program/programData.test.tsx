// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Course } from "../../data/AppData";
import * as programApi from "./programApi";
import { invalidateSproutCache, useProgramData } from "./programData";

const makeSprout = (title: string): programApi.Sprout => ({
  topics: [{ id: "t1", title }],
  links: [],
});

const makeCourses = (): Course[] => [
  { id: "c1", title: "Algorithms", code: "CS201", level: "undergrad" } as Course,
  { id: "c2", title: "Databases", code: "CS202", level: "undergrad" } as Course,
];

describe("useProgramData sprout cache invalidation (#708)", () => {
  afterEach(() => {
    cleanup();
    invalidateSproutCache();
  });

  beforeEach(() => {
    invalidateSproutCache();
    vi.restoreAllMocks();
    vi.spyOn(programApi, "fetchProgramMap").mockResolvedValue({
      track: "it_cs",
      up_next: null,
      term_progress_pct: 0,
      tiers: [{ tier: 1, label: "Foundation" }],
      courses: [
        { id: "c1", roadmap_id: "r1", code: "CS201", title: "Algorithms", tier: 1, status: "in_progress", progress_pct: 0, origin: "syllabus_import" },
        { id: "c2", roadmap_id: "r2", code: "CS202", title: "Databases", tier: 1, status: "available", progress_pct: 0, origin: "syllabus_import" },
      ],
      edges: [],
    });
  });

  it("does not refetch fetchSprout when courses array reference changes with same ids", async () => {
    const spy = vi.spyOn(programApi, "fetchSprout").mockImplementation(async () => makeSprout("Topic 1"));
    const { result, rerender } = renderHook(
      ({ courses }) => useProgramData(true, courses, true),
      { initialProps: { courses: makeCourses() } },
    );
    await waitFor(() => {
      expect(result.current.sprouts.c1).toBeDefined();
      expect(result.current.sprouts.c2).toBeDefined();
    });
    expect(spy).toHaveBeenCalledTimes(2);

    rerender({ courses: makeCourses() });
    await waitFor(() => expect(result.current.sprouts.c1).toBeDefined());
    expect(spy).toHaveBeenCalledTimes(2);
  });

  it("refetches only invalidated roadmap when invalidateSproutCache(roadmapId) is called", async () => {
    let r1Calls = 0;
    let r2Calls = 0;
    vi.spyOn(programApi, "fetchSprout").mockImplementation(async (id) => {
      if (id === "r1") {
        r1Calls += 1;
        return makeSprout(r1Calls > 1 ? "Updated Topic" : "Initial Topic");
      }
      r2Calls += 1;
      return makeSprout("DB Topic");
    });

    const { result } = renderHook(() => useProgramData(true, makeCourses(), true));
    await waitFor(() => {
      expect(result.current.sprouts.c1?.topics[0]?.title).toBe("Initial Topic");
      expect(result.current.sprouts.c2?.topics[0]?.title).toBe("DB Topic");
    });
    expect(r1Calls).toBe(1);
    expect(r2Calls).toBe(1);

    act(() => {
      invalidateSproutCache("r1");
    });

    await waitFor(() => {
      expect(result.current.sprouts.c1?.topics[0]?.title).toBe("Updated Topic");
    });
    expect(r1Calls).toBe(2);
    expect(r2Calls).toBe(1);
  });

  it("clears all cached sprouts when invalidated without a roadmapId (logout boundary)", async () => {
    const spy = vi.spyOn(programApi, "fetchSprout").mockImplementation(async () => makeSprout("Topic 1"));
    const { result, unmount } = renderHook(() => useProgramData(true, makeCourses(), true));
    await waitFor(() => {
      expect(result.current.sprouts.c1).toBeDefined();
      expect(result.current.sprouts.c2).toBeDefined();
    });
    expect(spy).toHaveBeenCalledTimes(2);
    unmount();

    // While cache holds entries, a fresh mount reuses them without refetching.
    const second = renderHook(() => useProgramData(true, makeCourses(), true));
    await waitFor(() => {
      expect(second.result.current.sprouts.c1).toBeDefined();
    });
    expect(spy).toHaveBeenCalledTimes(2);

    // Clearing all cached sprouts forces fresh fetches for both roadmaps.
    act(() => {
      invalidateSproutCache();
    });
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(4));
  });
});
