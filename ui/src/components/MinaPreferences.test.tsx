// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json, stubFetch } from "../test/fetchStub";
import { MinaPreferences } from "./MinaPreferences";

const props = { token: "fixture-token", onUnauthorized: vi.fn() };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("MinaPreferences", () => {
  it("saves the selected personality to the account and reloads it on reopen", async () => {
    let personality = "warm";
    stubFetch((path, request) => {
      expect(path).toBe("/api/v1/me");
      if (request.method === "PATCH") {
        const changes = JSON.parse(String(request.body));
        expect(changes).toEqual({ personality: "playful" });
        personality = changes.personality;
      }
      return json({ personality, companion_mode: "buddy", girlfriend_access: "hidden" });
    });

    const { unmount } = render(<MinaPreferences {...props} />);
    const select = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Personality" });
    expect(select.value).toBe("warm");
    fireEvent.change(select, { target: { value: "playful" } });
    expect(await screen.findByText("Saved for your account.")).toBeTruthy();

    unmount();
    render(<MinaPreferences {...props} />);
    expect((await screen.findByRole<HTMLSelectElement>("combobox")).value).toBe("playful");
  });

  it("restores the saved personality when a change fails", async () => {
    stubFetch((_path, request) =>
      request.method === "PATCH"
        ? json({ detail: "Unavailable" }, 503)
        : json({ personality: "warm", companion_mode: "buddy", girlfriend_access: "hidden" }),
    );
    render(<MinaPreferences {...props} />);

    const select = await screen.findByRole<HTMLSelectElement>("combobox");
    fireEvent.change(select, { target: { value: "direct" } });
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn’t save");
    expect(select.value).toBe("warm");
    expect(select.disabled).toBe(false);
  });

  it("toggles Mina off/on and switches mode while notifying parent", async () => {
    let companionMode = "buddy";
    const onProfileChange = vi.fn();
    stubFetch((path, request) => {
      if (path === "/api/v1/me" && request.method === "PATCH") {
        companionMode = JSON.parse(String(request.body)).companion_mode;
      }
      if (path === "/api/v1/me/confirm-adult" && request.method === "POST") {
        return new Response(null, { status: 204 });
      }
      return json({
        personality: "warm",
        companion_mode: companionMode,
        account_level: "university", birth_year: 2000,
        girlfriend_access: "confirm",
      });
    });

    render(<MinaPreferences {...props} onProfileChange={onProfileChange} />);
    const toggle = await screen.findByRole("button", { name: "Turn off Mina" });
    fireEvent.click(toggle);
    expect(await screen.findByRole("button", { name: "Turn on Mina" })).toBeTruthy();
    expect(onProfileChange).toHaveBeenCalledWith(expect.objectContaining({ companion_mode: "off" }));

    fireEvent.click(screen.getByRole("button", { name: "Girlfriend (18+)" }));
    expect(await screen.findByRole("button", { name: "Turn off Mina" })).toBeTruthy();
    expect(onProfileChange).toHaveBeenCalledWith(expect.objectContaining({ companion_mode: "girlfriend" }));
  });
});
