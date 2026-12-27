// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Mina, findNearestClearX, hasStoredLauncher, hitPath, menuOpensBelow, protectedZone, resetLauncherMemory, viewportBounds } from "./Mina";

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

  it("renders Vietnamese labels when vi={true}", () => {
    render(<Mina onOpen={vi.fn()} vi={true} />);
    const launcher = screen.getByRole("button", { name: "Tùy chọn Mina" });
    fireEvent.click(launcher);
    expect(screen.getByRole("button", { name: "Mở trò chuyện" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Dừng lại" })).toBeTruthy();
  });

  it("handles blocked localStorage under reduced motion without crashing (#709)", () => {
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    expect(hasStoredLauncher()).toBe(false);
    expect(() => render(<Mina onOpen={vi.fn()} />)).not.toThrow();
    expect(screen.getByRole("button", { name: "Mina’s options" })).toBeTruthy();
    expect(getItemSpy).toHaveBeenCalled();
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

describe("Mina drag bounds", () => {
  const button = { offsetWidth: 100, offsetHeight: 140 };
  const viewport = { width: 1000, height: 800 };

  it("lets her reach all four window edges, also beyond the rail", () => {
    // Rail from x=200 to x=800, 760px down the window.
    const bounds = viewportBounds({ left: 200, top: 760, width: 600 }, button, viewport);
    // Her center can go from 50px (left edge) to 950px (right edge).
    expect(bounds.minX).toBeCloseTo(-25);
    expect(bounds.maxX).toBeCloseTo(125);
    // Feet at the bottom edge, head at the top edge.
    expect(bounds.minLift).toBe(-40);
    expect(bounds.maxLift).toBe(620);
  });

  it("keeps the upper bounds at least the lower ones when the window is too small", () => {
    const bounds = viewportBounds({ left: 0, top: 100, width: 80 }, button, { width: 60, height: 120 });
    expect(bounds.maxX).toBe(bounds.minX);
    expect(bounds.maxLift).toBe(bounds.minLift);
  });

  it("puts her in the middle of a rail with no width", () => {
    const bounds = viewportBounds({ left: 0, top: 760, width: 0 }, button, viewport);
    expect(bounds.minX).toBe(50);
    expect(bounds.maxX).toBe(50);
  });

  it("opens the menu below only when there is more room below than above", () => {
    expect(menuOpensBelow(300, 50)).toBe(false);
    expect(menuOpensBelow(100, 400)).toBe(true);
    // A short window: little room above, even less below.
    expect(menuOpensBelow(100, 60)).toBe(false);
  });

  it("keeps a saved spot outside the rail after a remount", () => {
    localStorage.setItem("pathly.mina.launcher", JSON.stringify({ pose: "seated", x: -25 }));
    const first = render(<Mina onOpen={vi.fn()} />);
    expect(first.container.querySelector(".mina-path")!.getAttribute("data-pose")).toBe("seated");
    first.unmount();
    expect(JSON.parse(localStorage.getItem("pathly.mina.launcher")!).x).toBe(-25);
    // A fresh visit reads the spot from storage, not from memory.
    resetLauncherMemory();
    const again = render(<Mina onOpen={vi.fn()} />);
    again.unmount();
    expect(JSON.parse(localStorage.getItem("pathly.mina.launcher")!)).toEqual({ pose: "seated", x: -25 });
  });
});

describe("Mina control avoidance, modals, and lift reset", () => {
  it("finds the nearest clear horizontal center or returns null when blocked across the width", () => {
    expect(findNearestClearX(200, 100, 50, 950, [{ left: 400, right: 500 }])).toBe(200);
    // Overlapping [400, 500] at center 430 -> left side (348) is closer than right side (552).
    expect(findNearestClearX(430, 100, 50, 950, [{ left: 400, right: 500 }])).toBe(348);
    // Overlapping [400, 500] at center 480 -> right side (552) is closer than left side (348).
    expect(findNearestClearX(480, 100, 50, 950, [{ left: 400, right: 500 }])).toBe(552);
    // Entire width covered -> no clear spot.
    expect(findNearestClearX(200, 100, 50, 350, [{ left: 0, right: 400 }])).toBeNull();
  });

  it("protects a narrow control whole but only the middle of a full-width row", () => {
    expect(protectedZone({ left: 400, right: 500 }, 100)).toEqual({ left: 400, right: 500 });
    expect(protectedZone({ left: 100, right: 900 }, 100)).toEqual({ left: 478, right: 522 });
    // A page made only of full-width rows still has spots where Mina can be clicked.
    const rows = [{ left: 0, right: 1000 }];
    expect(findNearestClearX(500, 100, 50, 950, rows)).toBeNull();
    expect(findNearestClearX(500, 100, 50, 950, rows.map((r) => protectedZone(r, 100)))).toBe(426);
  });

  it("keeps the part of Mina that covers no control clickable", () => {
    const mina = { left: 100, right: 200, top: 300, bottom: 400 };
    // A control across her head: only the area below it stays hers.
    expect(hitPath(mina, [{ left: 50, right: 250, top: 290, bottom: 330 }])).toBe('path("M0 30H100V100H0Z")');
    // A control over one side leaves the other side, and overlapping controls are cut once.
    const side = { left: 90, right: 140, top: 350, bottom: 380 };
    expect(hitPath(mina, [side, { ...side, right: 150 }])).toBe('path("M0 0H100V50H0ZM50 50H100V80H50ZM0 80H100V100H0Z")');
    // Fully covered: every click goes to the control.
    expect(hitPath(mina, [{ left: 0, right: 500, top: 0, bottom: 900 }])).toBe('path("M0 0Z")');
  });

  it("makes walking Mina click-through over a control and shifts seated Mina sideways to a clear spot", () => {
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    const rect = (left: number, top: number, width: number, height: number) =>
      ({ left, top, right: left + width, bottom: top + height, width, height, x: left, y: top, toJSON: () => {} }) as DOMRect;

    const view = document.createElement("main");
    view.id = "view";
    const target = document.createElement("button");
    target.textContent = "True";
    view.appendChild(target);
    document.body.appendChild(view);

    vi.spyOn(view, "getBoundingClientRect").mockReturnValue(rect(0, 0, 1000, 800));
    vi.spyOn(target, "getBoundingClientRect").mockReturnValue(rect(400, 650, 120, 44));

    const { container, unmount } = render(<Mina onOpen={vi.fn()} />);
    const rail = container.querySelector(".mina-path") as HTMLElement;
    const launcher = screen.getByRole("button", { name: "Mina’s options" });
    vi.spyOn(rail, "getBoundingClientRect").mockReturnValue(rect(100, 760, 800, 0));
    vi.spyOn(launcher, "getBoundingClientRect").mockReturnValue(rect(410, 620, 100, 140));

    // Trigger interval check while walking -> click-through avoiding.
    vi.useFakeTimers();
    try {
      // Stop walking -> remount effect runs immediately for seated pose, moves sideways clear of [400, 520].
      fireEvent.click(launcher);
      expect(rail.dataset.avoiding).toBe("false");
      fireEvent.click(screen.getByRole("button", { name: "Stop walking" }));
      const movedX = parseFloat(rail.style.getPropertyValue("--mina-position"));
      expect(Number.isFinite(movedX)).toBe(true);
      expect(rail.dataset.avoiding).toBe("false");

      rail.style.setProperty("--mina-lift", "240px");
      // Resume walking while still overlapping -> click-through (data-avoiding="true").
      fireEvent.click(launcher);
      fireEvent.click(screen.getByRole("button", { name: "Resume walking" }));
      expect(rail.dataset.avoiding).toBe("true");
      // She keeps walking at the height she was dropped at.
      expect(rail.style.getPropertyValue("--mina-lift")).toBe("240px");

      // Opening a modal sets data-behind-modal="true" on next tick.
      const modal = document.createElement("div");
      modal.className = "modal";
      document.body.appendChild(modal);
      vi.advanceTimersByTime(260);
      expect(rail.dataset.behindModal).toBe("true");
      modal.remove();
    } finally {
      vi.useRealTimers();
      unmount();
      view.remove();
    }
  });

  it("lets go of a control that scrolls under her while she walks, without waiting for the next poll (#683)", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    localStorage.setItem("pathly.mina.launcher", JSON.stringify({ pose: "walking", x: 50 }));
    const rect = (left: number, top: number, width: number, height: number) =>
      ({ left, top, right: left + width, bottom: top + height, width, height, x: left, y: top, toJSON: () => {} }) as DOMRect;
    const view = document.createElement("main");
    view.id = "view";
    const target = document.createElement("button");
    view.appendChild(target);
    document.body.appendChild(view);
    vi.spyOn(view, "getBoundingClientRect").mockReturnValue(rect(0, 0, 1000, 800));
    const place = vi.spyOn(target, "getBoundingClientRect").mockReturnValue(rect(400, 100, 120, 44));
    const { container, unmount } = render(<Mina onOpen={vi.fn()} />);
    try {
      const rail = container.querySelector(".mina-path") as HTMLElement;
      vi.spyOn(rail, "getBoundingClientRect").mockReturnValue(rect(100, 760, 800, 0));
      vi.spyOn(screen.getByRole("button", { name: "Mina’s options" }), "getBoundingClientRect").mockReturnValue(rect(410, 620, 100, 140));
      vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
        cb(0);
        return 1;
      });
      vi.stubGlobal("cancelAnimationFrame", vi.fn());
      place.mockReturnValue(rect(400, 650, 120, 44));
      view.dispatchEvent(new Event("scroll"));
      expect(rail.dataset.avoiding).toBe("true");
    } finally {
      unmount();
      view.remove();
    }
  });

  it("does not poll via setInterval while seated and re-checks on #view DOM mutations (#24)", async () => {
    localStorage.setItem("pathly.mina.launcher", JSON.stringify({ pose: "seated", x: 50 }));
    const rect = (left: number, top: number, width: number, height: number) =>
      ({ left, top, right: left + width, bottom: top + height, width, height, x: left, y: top, toJSON: () => {} }) as DOMRect;
    const view = document.createElement("main");
    view.id = "view";
    document.body.appendChild(view);
    vi.spyOn(view, "getBoundingClientRect").mockReturnValue(rect(0, 0, 1000, 800));
    const intervalSpy = vi.spyOn(window, "setInterval");
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      cb(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());

    const { container, unmount } = render(<Mina onOpen={vi.fn()} />);
    try {
      const rail = container.querySelector(".mina-path") as HTMLElement;
      const launcher = screen.getByRole("button", { name: "Mina’s options" });
      vi.spyOn(rail, "getBoundingClientRect").mockReturnValue(rect(100, 760, 800, 0));
      vi.spyOn(launcher, "getBoundingClientRect").mockReturnValue(rect(410, 620, 100, 140));
      expect(intervalSpy).not.toHaveBeenCalled();

      const blocker = document.createElement("button");
      blocker.textContent = "Action";
      vi.spyOn(blocker, "getBoundingClientRect").mockReturnValue(rect(400, 650, 120, 44));
      view.appendChild(blocker);
      await Promise.resolve();
      const movedX = parseFloat(rail.style.getPropertyValue("--mina-position"));
      expect(Number.isFinite(movedX)).toBe(true);
      expect(rail.dataset.avoiding).toBe("false");
    } finally {
      unmount();
      view.remove();
    }
  });

  it("updates data-behind-modal while seated when a modal outside #view is added or removed", async () => {
    localStorage.setItem("pathly.mina.launcher", JSON.stringify({ pose: "seated", x: 50 }));
    const view = document.createElement("main");
    view.id = "view";
    document.body.appendChild(view);
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) =>
      window.setTimeout(() => cb(0), 0),
    );
    vi.stubGlobal("cancelAnimationFrame", (id: number) => window.clearTimeout(id));

    const { container, unmount } = render(<Mina onOpen={vi.fn()} />);
    const modal = document.createElement("div");
    modal.className = "modal";
    try {
      const rail = container.querySelector(".mina-path") as HTMLElement;
      expect(rail.dataset.behindModal).toBe("false");

      document.body.appendChild(modal);
      await waitFor(() => expect(rail.dataset.behindModal).toBe("true"));

      modal.remove();
      await waitFor(() => expect(rail.dataset.behindModal).toBe("false"));
    } finally {
      modal.remove();
      unmount();
      view.remove();
    }
  });

  it("skips redundant clip-path writes when the overlap geometry has not changed (#709)", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    localStorage.setItem("pathly.mina.launcher", JSON.stringify({ pose: "walking", x: 50 }));
    const rect = (left: number, top: number, width: number, height: number) =>
      ({ left, top, right: left + width, bottom: top + height, width, height, x: left, y: top, toJSON: () => {} }) as DOMRect;
    const view = document.createElement("main");
    view.id = "view";
    const target = document.createElement("button");
    view.appendChild(target);
    document.body.appendChild(view);
    vi.spyOn(view, "getBoundingClientRect").mockReturnValue(rect(0, 0, 1000, 800));
    vi.spyOn(target, "getBoundingClientRect").mockReturnValue(rect(400, 650, 120, 44));
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      cb(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());

    const { container, unmount } = render(<Mina onOpen={vi.fn()} />);
    try {
      const rail = container.querySelector(".mina-path") as HTMLElement;
      const hitEl = container.querySelector(".mina-hit") as HTMLElement;
      vi.spyOn(rail, "getBoundingClientRect").mockReturnValue(rect(100, 760, 800, 0));
      vi.spyOn(screen.getByRole("button", { name: "Mina’s options" }), "getBoundingClientRect").mockReturnValue(rect(410, 620, 100, 140));
      const setPropSpy = vi.spyOn(hitEl.style, "setProperty");

      view.dispatchEvent(new Event("scroll"));
      view.dispatchEvent(new Event("scroll"));
      const clipWrites = setPropSpy.mock.calls.filter(([prop]) => prop === "clip-path");
      expect(clipWrites).toHaveLength(1);
    } finally {
      unmount();
      view.remove();
    }
  });
});
