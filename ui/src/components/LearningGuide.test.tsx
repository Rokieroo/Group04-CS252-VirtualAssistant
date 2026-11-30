// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LearningGuide } from "./LearningGuide";
import { json, pending, stubFetch } from "../test/fetchStub";

const PREFS = "/api/v1/me/learning-preferences";
const prefs = { guide_enabled: true, weekly_reminder: true };

describe("LearningGuide onboarding states (#165)", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows a loading status until preferences arrive", () => {
    stubFetch(() => pending());
    render(<LearningGuide step={2} />);
    expect(screen.getByRole("status").textContent).toBe("Loading guide…");
  });

  it("reports a load failure with the server's reason and recovers on retry", async () => {
    let down = true;
    stubFetch((path) =>
      path === PREFS
        ? down
          ? json({ detail: "Temporarily unavailable" }, 503)
          : json(prefs)
        : undefined,
    );
    render(<LearningGuide step={2} />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Could not load the guide.");
    expect(alert.textContent).toContain("Temporarily unavailable");
    expect(alert.textContent).not.toContain("Error:");
    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry loading guide" }));
    expect(await screen.findByText("Step 2/5")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the guide on screen when dismissing fails", async () => {
    stubFetch((path, init) =>
      path !== PREFS
        ? undefined
        : init.method === "PATCH"
          ? json({ detail: "Could not save preferences" }, 500)
          : json(prefs),
    );
    render(<LearningGuide step={3} />);
    fireEvent.click(await screen.findByRole("button", { name: "Dismiss guide" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not save preferences",
    );
    expect(screen.getByText("Step 3/5")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Dismiss guide" })).toBeTruthy();
  });
});
