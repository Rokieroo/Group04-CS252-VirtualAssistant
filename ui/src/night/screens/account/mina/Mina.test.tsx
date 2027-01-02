// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Mina, resetLauncherMemory } from "../../../../components/Mina";
import { parts } from "../../plan/when";
import { dismissTrigger, triggerDismissed } from "./Mina";

describe("Mina WP-07 hardening proposal (Minh review required)", () => {
  afterEach(() => {
    cleanup();
    resetLauncherMemory();
    localStorage.clear();
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("pauses 250ms overlap checks when document is hidden and resumes on visible", () => {
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    localStorage.setItem("pathly.mina.launcher", JSON.stringify({ pose: "walking", x: 50 }));
    const setIntervalSpy = vi.spyOn(window, "setInterval");
    const clearIntervalSpy = vi.spyOn(window, "clearInterval");
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      cb(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());

    const { unmount } = render(<Mina onOpen={vi.fn()} />);
    expect(setIntervalSpy).toHaveBeenCalledTimes(1);

    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(clearIntervalSpy).toHaveBeenCalled();

    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(setIntervalSpy).toHaveBeenCalledTimes(2);
    unmount();
  });

  it("renders Mina sprite safely when localStorage throws SecurityError on all methods", () => {
    const blocked = () => {
      throw new DOMException("blocked", "SecurityError");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(blocked);

    const { unmount } = render(<Mina onOpen={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Mina’s options" })).toBeTruthy();
    expect(() => dismissTrigger("streak", "Asia/Ho_Chi_Minh", "user-a")).not.toThrow();
    expect(triggerDismissed("streak", "Asia/Ho_Chi_Minh", "user-a")).toBe(false);
    unmount();
  });

  it("dismissTrigger cleans stale keys for current user without deleting another user's keys", () => {
    const todayA = parts(Date.now(), "Asia/Ho_Chi_Minh").key;
    const staleKeyA = "pathly.mina.trigger.user-a.2020-01-01.streak";
    const activeKeyB = "pathly.mina.trigger.user-b.2020-01-02.streak";
    localStorage.setItem(staleKeyA, "1");
    localStorage.setItem(activeKeyB, "1");

    dismissTrigger("streak", "Asia/Ho_Chi_Minh", "user-a");

    expect(localStorage.getItem(staleKeyA)).toBeNull();
    expect(localStorage.getItem(`pathly.mina.trigger.user-a.${todayA}.streak`)).toBe("1");
    expect(localStorage.getItem(activeKeyB)).toBe("1");
    expect(triggerDismissed("streak", "Asia/Ho_Chi_Minh", "user-a")).toBe(true);
    expect(triggerDismissed("streak", "Asia/Ho_Chi_Minh", "user-b")).toBe(false);
  });
});
