// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Mina } from "./Mina";

beforeEach(() => {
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

describe("Mina (#295)", () => {
  it("renders portrait mode without a launcher button when onOpen is omitted", () => {
    const { container } = render(<Mina />);
    expect(container.querySelector(".mina-portrait")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Mina’s options" })).toBeNull();
  });

  it("opens launcher options, invokes onOpen, toggles pose, and dismisses on Escape or outside click", () => {
    const onOpen = vi.fn();
    const { container } = render(<Mina onOpen={onOpen} />);
    const launcher = screen.getByRole("button", { name: "Mina’s options" });
    const rail = container.querySelector(".mina-path")!;

    expect(rail.getAttribute("data-pose")).toBe("walking");

    // Open menu
    fireEvent.click(launcher);
    expect(screen.getByRole("group", { name: "Mina’s options" })).toBeTruthy();

    // Stop walking -> switches pose to seated
    fireEvent.click(screen.getByRole("button", { name: "Stop walking" }));
    expect(rail.getAttribute("data-pose")).toBe("seated");
    expect(screen.queryByRole("group", { name: "Mina’s options" })).toBeNull();

    // Re-open -> Resume walking -> Escape dismissal -> outside pointerdown dismissal -> Open chat
    fireEvent.click(launcher);
    fireEvent.click(screen.getByRole("button", { name: "Resume walking" }));
    expect(rail.getAttribute("data-pose")).toBe("walking");

    fireEvent.click(launcher);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("group", { name: "Mina’s options" })).toBeNull();

    fireEvent.click(launcher);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("group", { name: "Mina’s options" })).toBeNull();

    fireEvent.click(launcher);
    fireEvent.click(screen.getByRole("button", { name: "Open chat" }));
    expect(onOpen).toHaveBeenCalledOnce();
  });
});
