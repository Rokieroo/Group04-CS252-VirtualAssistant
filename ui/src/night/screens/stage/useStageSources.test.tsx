// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("../../../api/materials", () => ({ nodeSources: vi.fn(async () => ({ node_id: "n1", items: [] })) }));
vi.mock("../../../api/resources", () => ({
  fetchNodeResources: vi.fn(async () => ({ node_id: "n1", status: "searching", items: [] })),
  searchNodeResources: vi.fn(async () => undefined),
}));

import { useStageSources } from "./useStageSources";

afterEach(() => {
  vi.useRealTimers();
});

async function settle(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

it("does not warn that the search stalled in the preview, whose demo data always says searching", async () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useStageSources("n1", true));
  await settle(10_000);
  expect(result.current.timedOut).toBe(false);
});

it("still warns once a live search keeps saying searching past the poll limit", async () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useStageSources("n1", false));
  await settle(3_000 * 25);
  expect(result.current.timedOut).toBe(true);
});
