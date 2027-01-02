// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("../../../api/materials", () => ({ nodeSources: vi.fn(async () => ({ sources: [] })) }));
vi.mock("../../../api/resources", () => ({
  fetchNodeResources: vi.fn(async () => ({ status: "searching", resources: [], gaps: [] })),
  searchNodeResources: vi.fn(async () => undefined),
}));

import { useStageSources } from "./useStageSources";

afterEach(() => {
  vi.useRealTimers();
});

/** Advance one poll at a time: React schedules the next poll's timer only after each act flushes. */
async function settle(polls: number) {
  for (let i = 0; i < polls; i++) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_000);
    });
  }
}

it("does not warn that the search stalled in the preview, whose demo data always says searching", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const { result } = renderHook(() => useStageSources("n1", true));
  await settle(4);
  expect(result.current.timedOut).toBe(false);
});

it("still warns once a live search keeps saying searching past the poll limit", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const { result } = renderHook(() => useStageSources("n1", false));
  await settle(25);
  expect(result.current.timedOut).toBe(true);
});
