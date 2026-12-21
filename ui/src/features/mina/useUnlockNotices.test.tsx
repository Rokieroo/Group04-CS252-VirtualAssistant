// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { UNLOCK_NOTICE_MS, useUnlockNotices } from "./useUnlockNotices";

const badge = (id: string) => ({ id, title: id, description: "" });
beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("leaves by itself, and a later unlock shows only the new badge", () => {
  const { result } = renderHook(() => useUnlockNotices());
  act(() => result.current.show([badge("a")]));
  act(() => { vi.advanceTimersByTime(UNLOCK_NOTICE_MS - 1); });
  act(() => result.current.show([badge("b")]));
  expect(result.current.items.map((i) => i.id)).toEqual(["b"]);
  act(() => { vi.advanceTimersByTime(UNLOCK_NOTICE_MS - 1); });
  expect(result.current.items).toHaveLength(1);
  act(() => { vi.advanceTimersByTime(1); });
  expect(result.current.items).toEqual([]);
});

it("waits while the pointer or focus is on it", () => {
  const { result } = renderHook(() => useUnlockNotices());
  act(() => result.current.show([badge("a")]));
  act(() => result.current.hold.onMouseEnter());
  act(() => { vi.advanceTimersByTime(UNLOCK_NOTICE_MS * 3); });
  expect(result.current.items).toHaveLength(1);
  act(() => result.current.hold.onMouseLeave());
  act(() => { vi.advanceTimersByTime(UNLOCK_NOTICE_MS); });
  expect(result.current.items).toEqual([]);
});
