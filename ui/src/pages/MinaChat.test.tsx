// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MinaChat } from "./MinaChat";
import { json, stubFetch } from "../test/fetchStub";

const baseUser = {
  id: "u1",
  name: "An",
  email: "an@example.test",
  timezone: "Asia/Ho_Chi_Minh",
  personality: "warm",
  role: "student",
  account_level: "university" as const,
  birth_year: 2004,
  companion_mode: "off" as const,
  girlfriend_access: "available" as const,
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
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

describe("MinaChat (#295)", () => {
  it("blocks K-12 / underage users when girlfriend_access is locked", async () => {
    stubFetch((path) => {
      if (path === "/api/v1/me")
        return json({
          ...baseUser,
          account_level: "k12",
          birth_year: 2010,
          girlfriend_access: "locked",
        });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByText("Mina’s chat is unavailable")).toBeTruthy();
    expect(
      screen.getByText(/available to eligible adult university accounts/),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Start chat/ })).toBeNull();
    expect(screen.queryByLabelText("Message")).toBeNull();
  });

  it("requires 18+ confirmation when girlfriend_access is confirm, then enables chat", async () => {
    let profile = { ...baseUser, girlfriend_access: "confirm" as const, companion_mode: "off" as const };
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET"))
        return json(profile);
      if (path === "/api/v1/me/confirm-adult" && init.method === "POST") {
        profile = { ...profile, girlfriend_access: "confirm" as const };
        return json({ ok: true });
      }
      if (path === "/api/v1/me" && init.method === "PATCH") {
        profile = { ...profile, girlfriend_access: "confirm" as const, companion_mode: "girlfriend" as any };
        return json(profile);
      }
      if (path === "/api/v1/ai/messages") return json([]);
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(
      await screen.findByText("Confirm that you’re 18 or older to start chatting."),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "I’m 18 or older · Start chat" }));

    expect(await screen.findByLabelText("Message")).toBeTruthy();
    expect(fetchMock.mock.calls.map(([u, i]) => `${i?.method ?? "GET"} ${new URL(String(u)).pathname}`)).toEqual([
      "GET /api/v1/me",
      "POST /api/v1/me/confirm-adult",
      "PATCH /api/v1/me",
      "GET /api/v1/me",
      "GET /api/v1/ai/messages",
    ]);
  });

  it("enables chat directly when girlfriend_access is available", async () => {
    let companionMode: "off" | "girlfriend" = "off";
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET"))
        return json({ ...baseUser, girlfriend_access: "available", companion_mode: companionMode });
      if (path === "/api/v1/me" && init.method === "PATCH") {
        companionMode = "girlfriend";
        return json({ ...baseUser, girlfriend_access: "available", companion_mode: "girlfriend" });
      }
      if (path === "/api/v1/ai/messages") return json([]);
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start chat" }));
    expect(await screen.findByLabelText("Message")).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("/confirm-adult")),
    ).toBe(false);
  });

  it("loads history, sends chat messages, handles safety_flag refresh, and restores draft on error", async () => {
    let safety = false;
    let failNext = false;
    const history = [{ id: "m1", role: "assistant" as const, content: "Welcome back!" }];
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me")
        return json({ ...baseUser, companion_mode: "girlfriend" });
      if (path === "/api/v1/ai/messages") return json(history);
      if (path === "/api/v1/ai/chat" && init.method === "POST") {
        if (failNext) return json({ detail: "Service busy" }, 503);
        if (safety) return json({ reply: "", provider: "offline", fallback_reason: null, safety_flag: true });
        return json({ reply: "Proud of you!", provider: "llm", fallback_reason: null });
      }
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByText("Welcome back!")).toBeTruthy();

    const input = screen.getByLabelText("Message") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "Finished graph work" } });
    fireEvent.change(screen.getByLabelText("Mood"), { target: { value: "happy" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("Proud of you!")).toBeTruthy();

    const chatCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/api/v1/ai/chat"));
    expect(JSON.parse(String(chatCall?.[1]?.body))).toEqual({
      message: "Finished graph work",
      mood: "happy",
      require_live: true,
    });

    // Safety flag refreshes history instead of appending reply
    const beforeRefreshCount = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/api/v1/ai/messages")).length;
    safety = true;
    fireEvent.change(input, { target: { value: "Check safety" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await vi.waitFor(() => {
      const after = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/api/v1/ai/messages")).length;
      expect(after).toBe(beforeRefreshCount + 1);
    });

    // Failure restores draft and surfaces alert
    failNext = true;
    fireEvent.change(input, { target: { value: "Keep this draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Service busy");
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("Keep this draft");
  });

  it("shows Retry when initial profile load fails and recovers", async () => {
    let down = true;
    stubFetch((path) => {
      if (path === "/api/v1/me")
        return down ? json({ detail: "Unavailable" }, 503) : json({ ...baseUser, companion_mode: "girlfriend" });
      if (path === "/api/v1/ai/messages") return json([]);
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toContain("Unavailable");
    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByLabelText("Message")).toBeTruthy();
  });
});
