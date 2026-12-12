// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Mina, resetLauncherMemory } from "./Mina";

beforeEach(() => {
  localStorage.clear();
  resetLauncherMemory();
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Mina", () => {
  it("renders portrait mode with mood and typing attributes when onOpen is omitted", () => {
    const { container } = render(<Mina typing={true} mood="happy" />);
    const portrait = container.querySelector(".mina-portrait");
    expect(portrait).toBeTruthy();
    expect(portrait?.getAttribute("data-typing")).toBe("true");
    expect(portrait?.getAttribute("data-mood")).toBe("happy");
    expect(screen.queryByRole("button", { name: "Mina’s options" })).toBeNull();
  });

  it("opens launcher options, persists pose in localStorage, invokes onOpen, and dismisses cleanly", () => {
    const onOpen = vi.fn();
    const { container, unmount } = render(<Mina onOpen={onOpen} />);
    const launcher = screen.getByRole("button", { name: "Mina’s options" });
    const rail = container.querySelector(".mina-path")!;

    expect(rail.getAttribute("data-pose")).toBe("walking");

    // Open menu -> Stop walking -> switches pose to seated and persists it
    fireEvent.click(launcher);
    expect(screen.getByRole("group", { name: "Mina’s options" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop walking" }));
    expect(rail.getAttribute("data-pose")).toBe("seated");
    expect(screen.queryByRole("group", { name: "Mina’s options" })).toBeNull();

    // Remounting restores seated pose from localStorage
    unmount();
    const remounted = render(<Mina onOpen={onOpen} />);
    const restoredRail = remounted.container.querySelector(".mina-path")!;
    expect(restoredRail.getAttribute("data-pose")).toBe("seated");

    // Resume walking -> Escape dismissal -> outside pointerdown dismissal -> Open chat
    const restoredLauncher = screen.getByRole("button", { name: "Mina’s options" });
    fireEvent.click(restoredLauncher);
    fireEvent.click(screen.getByRole("button", { name: "Resume walking" }));
    expect(restoredRail.getAttribute("data-pose")).toBe("walking");

    fireEvent.click(restoredLauncher);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("group", { name: "Mina’s options" })).toBeNull();

    fireEvent.click(restoredLauncher);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("group", { name: "Mina’s options" })).toBeNull();

    fireEvent.click(restoredLauncher);
    fireEvent.click(screen.getByRole("button", { name: "Open chat" }));
    expect(onOpen).toHaveBeenCalledOnce();
  });
});

describe("Mina launcher position", () => {
  it("comes back where it was when the chat closes", () => {
    const first = render(<Mina onOpen={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Mina’s options" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop walking" }));
    const saved = JSON.parse(localStorage.getItem("pathly.mina.launcher")!);
    // Opening the chat unmounts the launcher; closing it mounts a new one.
    first.unmount();
    expect(JSON.parse(localStorage.getItem("pathly.mina.launcher")!)).toEqual(saved);
    const again = render(<Mina onOpen={vi.fn()} />);
    expect(again.container.querySelector(".mina-path")!.getAttribute("data-pose")).toBe("seated");
  });
});
