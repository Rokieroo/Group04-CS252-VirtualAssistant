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
  personality: "warm" as const,
  role: "student",
  account_level: "university" as const,
  birth_year: 2004,
  companion_mode: "off" as const,
  girlfriend_access: "available" as const,
};

const baseStatus = {
  mode: "buddy" as const,
  personality: "warm" as const,
  girlfriend_access: "available" as const,
  daily_minutes_used: 3.5,
  daily_limit_minutes: 15,
  daily_limit_reached: false,
  daily_goal_met: false,
  streak_days: 3,
  triggers: [
    {
      kind: "checkin" as const,
      title: "Gentle check-in",
      message: "Looks like a couple of sessions slipped this week—want to replan?",
      cta_page: "Schedule",
    },
  ],
  unlocks: {
    unlocked_count: 2,
    total_scenes: 5,
    done_nodes: 5,
    done_milestones: 0,
    next_unlock_nodes_remaining: 5,
    scenes: [
      { id: "desk", title: "Study Desk", description: "Starting spot.", unlocked: true },
      { id: "cafe", title: "Campus Café Hangout", description: "5 topics done.", unlocked: true },
      { id: "picnic", title: "Park Picnic", description: "Next unlock.", unlocked: false },
    ],
  },
};

beforeEach(() => {
  localStorage.clear();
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

describe("MinaChat", () => {
  it("hides Girlfriend mode from a K-12 account even when the status says confirm", async () => {
    stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET"))
        return json({ ...baseUser, account_level: "k12", birth_year: 2000, companion_mode: "buddy", girlfriend_access: "confirm" });
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status")
        return json({ ...baseStatus, mode: "buddy", girlfriend_access: "confirm", girlfriend_mode_allowed: false });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByLabelText("Message")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    expect(screen.getByRole("menuitemradio", { name: "Study Buddy" })).toBeTruthy();
    expect(screen.queryByRole("menuitemradio", { name: /Girlfriend/i })).toBeNull();
    // K-12 learners read the mood choices in Vietnamese.
    expect(screen.getByRole("menuitemradio", { name: "Tâm trạng: Vui" })).toBeTruthy();
    expect(screen.queryByRole("menuitemradio", { name: /^Mood:/ })).toBeNull();
  });

  it("moves through the options menu with the arrow keys", async () => {
    stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET"))
        return json({ ...baseUser, companion_mode: "buddy" });
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode: "buddy" });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByLabelText("Message")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    const menu = screen.getByRole("menu", { name: "Chat options" });
    const items = [...menu.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]')].filter(item => !item.disabled);
    expect(items.length).toBeGreaterThan(2);
    // Opening the menu focuses its first item.
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    expect(document.activeElement).toBe(items[items.length - 1]);
    fireEvent.keyDown(menu, { key: "Home" });
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Chat options" }));
  });

  it("lets K-12 / underage users chat in Study Buddy or Mentor while hiding Girlfriend mode", async () => {
    let mode: "buddy" | "mentor" = "buddy";
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET"))
        return json({
          ...baseUser,
          account_level: "k12",
          birth_year: 2010,
          companion_mode: mode,
          girlfriend_access: "locked",
        });
      if (path === "/api/v1/me" && init.method === "PATCH") {
        mode = JSON.parse(String(init.body)).companion_mode;
        return json({
          ...baseUser,
          account_level: "k12",
          birth_year: 2010,
          companion_mode: mode,
          girlfriend_access: "locked",
        });
      }
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode, girlfriend_access: "locked" });
      if (path === "/api/v1/ai/chat" && init.method === "POST") {
        return json({ reply: "Let’s break it into one small session.", provider: "offline", fallback_reason: "not_configured" });
      }
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByLabelText("Message")).toBeTruthy();
    expect(screen.getByText("Friendly study companion · Warm")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    expect(screen.queryByRole("menuitemradio", { name: /Girlfriend/i })).toBeNull();

    fireEvent.click(screen.getByRole("menuitemradio", { name: "Mentor" }));
    expect(await screen.findByText("Calm study habits mentor · Warm")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "How should I start?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("Let’s break it into one small session.")).toBeTruthy();

    const chatCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/api/v1/ai/chat"));
    expect(JSON.parse(String(chatCall?.[1]?.body))).toEqual({
      message: "How should I start?",
      mood: "neutral",
      require_live: false,
    });
  });

  it("requires 18+ confirmation when girlfriend_access is confirm, then enables Girlfriend mode", async () => {
    let profile = { ...baseUser, girlfriend_access: "confirm" as const, companion_mode: "off" as const };
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET"))
        return json(profile);
      if (path === "/api/v1/me/confirm-adult" && init.method === "POST") {
        profile = { ...profile, girlfriend_access: "available" as any };
        return json({ ok: true });
      }
      if (path === "/api/v1/me" && init.method === "PATCH") {
        profile = { ...profile, companion_mode: "girlfriend" as any };
        return json(profile);
      }
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode: "girlfriend" });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "I’m 18 or older · Girlfriend mode" }));

    expect(await screen.findByLabelText("Message")).toBeTruthy();
    expect(fetchMock.mock.calls.map(([u, i]) => `${i?.method ?? "GET"} ${new URL(String(u)).pathname}`)).toEqual([
      "GET /api/v1/me",
      "POST /api/v1/me/confirm-adult",
      "PATCH /api/v1/me",
      "GET /api/v1/me",
      "GET /api/v1/ai/messages",
      "GET /api/v1/me",
      "GET /api/v1/ai/status",
    ]);
  });

  it("enables Girlfriend chat directly when girlfriend_access is available", async () => {
    let companionMode: "off" | "girlfriend" = "off";
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET"))
        return json({ ...baseUser, girlfriend_access: "available", companion_mode: companionMode });
      if (path === "/api/v1/me" && init.method === "PATCH") {
        companionMode = "girlfriend";
        return json({ ...baseUser, girlfriend_access: "available", companion_mode: "girlfriend" });
      }
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode: "girlfriend" });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start Girlfriend chat" }));
    expect(await screen.findByLabelText("Message")).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("/confirm-adult")),
    ).toBe(false);
  });

  it("renders triggers, unlocks, clear chat, daily limit cap, safety redaction, and draft restore", async () => {
    let safety = false;
    let failNext = false;
    let dailyReached = false;
    const onNavigate = vi.fn();
    let history = [{ id: "m1", role: "assistant" as const, content: "Welcome back!" }];
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me")
        return json({ ...baseUser, companion_mode: "girlfriend" });
      if (path === "/api/v1/ai/messages" && init.method === "DELETE") {
        history = [];
        return new Response(null, { status: 204 });
      }
      if (path === "/api/v1/ai/messages") return json(history);
      if (path === "/api/v1/ai/status")
        return json({ ...baseStatus, mode: "girlfriend", daily_limit_reached: dailyReached });
      if (path === "/api/v1/ai/chat" && init.method === "POST") {
        if (failNext) return json({ detail: "Service busy" }, 503);
        if (safety) return json({ reply: "Crisis support reply", provider: "offline", fallback_reason: null, safety_flag: true });
        return json({ reply: "Proud of you!", provider: "llm", fallback_reason: null });
      }
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} onNavigate={onNavigate} />);
    expect(await screen.findByText("Welcome back!")).toBeTruthy();
    expect(screen.getByText("Gentle check-in")).toBeTruthy();
    expect(screen.getByText(/Scenes · 2\/5 unlocked/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Open Schedule" }));
    expect(onNavigate).toHaveBeenCalledWith("Schedule");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Gentle check-in")).toBeNull();

    const input = screen.getByLabelText("Message") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "Finished graph work" } });
    // Mood lives in the options menu; Preferences moved to the app's Settings.
    expect(screen.queryByLabelText("Mood", { selector: "select" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    expect(screen.queryByRole("menuitem", { name: "Preferences" })).toBeNull();
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Mood: Happy" }));
    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("Proud of you!")).toBeTruthy();

    const chatCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/api/v1/ai/chat"));
    expect(JSON.parse(String(chatCall?.[1]?.body))).toEqual({
      message: "Finished graph work",
      mood: "happy",
      require_live: true,
    });

    // Safety flag redacts the user turn without re-fetching history
    const beforeRefreshCount = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/api/v1/ai/messages")).length;
    safety = true;
    fireEvent.change(input, { target: { value: "Synthetic crisis message" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("Crisis support reply")).toBeTruthy();
    expect(screen.getByText("[Content filtered for safety]")).toBeTruthy();
    expect(screen.queryByText("Synthetic crisis message")).toBeNull();
    expect(
      fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/api/v1/ai/messages")).length,
    ).toBe(beforeRefreshCount);

    // Failure restores draft and surfaces alert
    failNext = true;
    fireEvent.change(input, { target: { value: "Keep this draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Service busy");
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("Keep this draft");

    // Clear chat via options menu deletes mode-scoped history and updates to daily limit when triggered
    failNext = false;
    dailyReached = true;
    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    expect(screen.getByText("3.5 / 15 min today")).toBeTruthy();
    fireEvent.click(screen.getByRole("menuitem", { name: "Clear chat" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm clear" }));
    expect(await screen.findByText(/15-minute chat limit/)).toBeTruthy();
    expect(screen.queryByLabelText("Message")).toBeNull();
  });

  it("retries a restored draft against the course it was first sent for", async () => {
    let failNext = true;
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me") return json({ ...baseUser, companion_mode: "buddy" });
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json(baseStatus);
      if (path === "/api/v1/ai/chat" && init.method === "POST") {
        if (failNext) return json({ detail: "Service busy" }, 503);
        return json({ reply: "Done", provider: "llm", fallback_reason: null });
      }
    });
    const view = render(<MinaChat token="tok" onUnauthorized={vi.fn()} courseId="course-a" />);
    const input = (await screen.findByLabelText("Message")) as HTMLTextAreaElement;
    const chatCourses = () => fetchMock.mock.calls
      .filter(([u]) => String(u).endsWith("/api/v1/ai/chat"))
      .map(([, init]) => JSON.parse(String(init?.body)).course_id);

    const sendButton = () => screen.getByRole("button", { name: "Send message" }) as HTMLButtonElement;
    const sendWhenReady = async () => {
      await vi.waitFor(() => expect(sendButton().disabled).toBe(false));
      fireEvent.click(sendButton());
    };

    fireEvent.change(input, { target: { value: "Add a review week" } });
    fireEvent.click(sendButton());
    expect((await screen.findByRole("alert")).textContent).toContain("Service busy");

    // Retyping the same words is a new draft: it goes to the course now in view.
    view.rerender(<MinaChat token="tok" onUnauthorized={vi.fn()} courseId="course-b" />);
    await vi.waitFor(() => expect(sendButton().disabled).toBe(false));
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Add a review week" } });
    await sendWhenReady();
    await vi.waitFor(() => expect(chatCourses()).toEqual(["course-a", "course-b"]));

    // An untouched retry keeps the course it failed on, even after navigating.
    failNext = false;
    // A prefill that leaves the text unchanged does not retarget the draft either.
    view.rerender(
      <MinaChat token="tok" onUnauthorized={vi.fn()} courseId="course-c"
        initialMessage="Add a review week" initialMessageId={1} />,
    );
    await sendWhenReady();
    expect(await screen.findByText("Done")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "New question" } });
    await sendWhenReady();
    await vi.waitFor(() =>
      expect(chatCourses()).toEqual(["course-a", "course-b", "course-b", "course-c"]));
  });

  it("shows Retry when initial profile load fails and recovers", async () => {
    let down = true;
    stubFetch((path) => {
      if (path === "/api/v1/me")
        return down ? json({ detail: "Unavailable" }, 503) : json({ ...baseUser, companion_mode: "girlfriend" });
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode: "girlfriend" });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toContain("Unavailable");
    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByLabelText("Message")).toBeTruthy();
  });

  it("defers preference refresh during an in-flight send without duplicating turns or mixing modes", async () => {
    let resolveChat!: (res: Response) => void;
    let mode: "buddy" | "mentor" = "buddy";
    let personality: "warm" | "direct" = "warm";
    const buddyHistory = [{ id: "m1", role: "user" as const, content: "Earlier buddy question" }, { id: "m2", role: "assistant" as const, content: "Earlier buddy answer" }];
    const mentorHistory = [{ id: "m3", role: "assistant" as const, content: "Mentor history" }];

    stubFetch((path, init) => {
      if (path === "/api/v1/me") {
        return json({ ...baseUser, companion_mode: mode, personality });
      }
      if (path === "/api/v1/ai/messages") {
        return json(mode === "buddy" ? buddyHistory : mentorHistory);
      }
      if (path === "/api/v1/ai/status") {
        return json({ ...baseStatus, mode, personality });
      }
      if (path === "/api/v1/ai/chat" && init.method === "POST") {
        return new Promise<Response>((resolve) => {
          resolveChat = resolve;
        });
      }
    });

    const onUnauthorized = vi.fn();
    const view = render(<MinaChat token="tok" refreshKey={0} onUnauthorized={onUnauthorized} />);
    const input = (await screen.findByLabelText("Message")) as HTMLTextAreaElement;
    expect(input.readOnly).toBe(false);

    fireEvent.change(input, { target: { value: "Need focus help" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(input.readOnly).toBe(true);

    // Settings saves a personality + mode switch while the send is still in flight.
    personality = "direct";
    mode = "mentor";
    view.rerender(<MinaChat token="tok" refreshKey={1} onUnauthorized={onUnauthorized} />);
    await Promise.resolve();

    // Composer remains locked while outgoing awaits a reply, and mentor history is not mixed prematurely.
    expect(input.readOnly).toBe(true);
    expect(screen.queryByText("Mentor history")).toBeNull();
    expect(screen.getAllByText("Need focus help")).toHaveLength(1);

    resolveChat(json({ reply: "Buddy reply", provider: "llm", fallback_reason: null }));
    expect(await screen.findByText("Mentor history")).toBeTruthy();
    expect(screen.getByText("Calm study habits mentor · Direct")).toBeTruthy();
    expect(screen.queryByText("Buddy reply")).toBeNull();
    expect(input.readOnly).toBe(false);
  });

  it("avoids duplicate turns when refreshKey refreshes same-mode history after send", async () => {
    let resolveChat!: (res: Response) => void;
    let resolveHistory!: (res: Response) => void;
    let historyRequests = 0;
    const serverHistory: Array<{ id: string; role: "user" | "assistant"; content: string }> = [];

    stubFetch((path, init) => {
      if (path === "/api/v1/me") {
        return json({ ...baseUser, companion_mode: "buddy", personality: "warm" });
      }
      if (path === "/api/v1/ai/messages") {
        historyRequests += 1;
        if (historyRequests === 1) return json(serverHistory);
        return new Promise<Response>((resolve) => {
          resolveHistory = resolve;
        });
      }
      if (path === "/api/v1/ai/status") {
        return json({ ...baseStatus, mode: "buddy" });
      }
      if (path === "/api/v1/ai/chat" && init.method === "POST") {
        return new Promise<Response>((resolve) => {
          resolveChat = resolve;
        });
      }
    });

    const onUnauthorized = vi.fn();
    const view = render(<MinaChat token="tok" refreshKey={0} onUnauthorized={onUnauthorized} />);
    const input = (await screen.findByLabelText("Message")) as HTMLTextAreaElement;
    expect(historyRequests).toBe(1);

    fireEvent.change(input, { target: { value: "Hello Mina" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    view.rerender(<MinaChat token="tok" refreshKey={1} onUnauthorized={onUnauthorized} />);
    await Promise.resolve();
    expect(historyRequests).toBe(1);

    serverHistory.push(
      { id: "srv-1", role: "user", content: "Hello Mina" },
      { id: "srv-2", role: "assistant", content: "Hi there!" },
    );
    resolveChat(json({ reply: "Hi there!", provider: "llm", fallback_reason: null }));

    await vi.waitFor(() => expect(historyRequests).toBe(2));
    resolveHistory(json(serverHistory));
    await vi.waitFor(() => expect(input.readOnly).toBe(false));

    expect(screen.getAllByText("Hello Mina")).toHaveLength(1);
    expect(screen.getAllByText("Hi there!")).toHaveLength(1);
  });

  it("disables sending and offers Retry when a refresh after saving a mode fails, then reconciles on retry", async () => {
    let mode: "buddy" | "mentor" = "buddy";
    let failHistory = false;
    const buddyHistory = [{ id: "m1", role: "assistant" as const, content: "Old buddy message" }];
    const mentorHistory = [{ id: "m2", role: "assistant" as const, content: "Fresh mentor message" }];

    stubFetch((path) => {
      if (path === "/api/v1/me") {
        return json({ ...baseUser, companion_mode: mode, personality: "warm" });
      }
      if (path === "/api/v1/ai/messages") {
        if (failHistory) return json({ detail: "History unavailable" }, 503);
        return json(mode === "buddy" ? buddyHistory : mentorHistory);
      }
      if (path === "/api/v1/ai/status") {
        return json({ ...baseStatus, mode });
      }
    });

    const onUnauthorized = vi.fn();
    const view = render(<MinaChat token="tok" refreshKey={0} onUnauthorized={onUnauthorized} />);
    expect(await screen.findByText("Old buddy message")).toBeTruthy();
    expect(screen.getByText("Friendly study companion · Warm")).toBeTruthy();
    const composer = screen.getByLabelText("Message") as HTMLTextAreaElement;
    fireEvent.change(composer, { target: { value: "Keep this draft" } });

    mode = "mentor";
    failHistory = true;
    view.rerender(<MinaChat token="tok" refreshKey={1} onUnauthorized={onUnauthorized} />);

    expect((await screen.findByRole("alert")).textContent).toContain("History unavailable");
    expect(screen.getByLabelText("Message")).toBe(composer);
    expect(composer.value).toBe("Keep this draft");
    expect(screen.getByRole("button", { name: "Send message" }).hasAttribute("disabled")).toBe(true);
    expect(screen.queryByText("Old buddy message")).toBeNull();
    expect(screen.getByText("Friendly study companion · Warm")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Chat options" })).toBeNull();

    failHistory = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Fresh mentor message")).toBeTruthy();
    expect(screen.getByText("Calm study habits mentor · Warm")).toBeTruthy();
    expect(screen.getByLabelText("Message")).toBe(composer);
    expect(composer.value).toBe("Keep this draft");
    expect(composer.readOnly).toBe(false);
  });

  it("re-reads profile and history when mode changes during refresh", async () => {
    let mode: "buddy" | "mentor" = "buddy";
    let changedDuringHistory = false;
    const requests: string[] = [];
    stubFetch((path, init) => {
      requests.push(`${init.method ?? "GET"} ${path}`);
      if (path === "/api/v1/me") return json({ ...baseUser, companion_mode: mode });
      if (path === "/api/v1/ai/messages") {
        if (!changedDuringHistory) {
          changedDuringHistory = true;
          mode = "mentor";
        }
        return json([{ id: "mentor-1", role: "assistant", content: `${mode} transcript` }]);
      }
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByText("mentor transcript")).toBeTruthy();
    expect(screen.getByText(/Calm study habits mentor/)).toBeTruthy();
    expect(requests.filter((request) => request === "GET /api/v1/me")).toHaveLength(4);
    expect(requests.filter((request) => request === "GET /api/v1/ai/messages")).toHaveLength(2);
  });

  it("allows opening chat when status mode differs from profile mode at a date boundary", async () => {
    stubFetch((path) => {
      if (path === "/api/v1/me") {
        return json({ ...baseUser, girlfriend_access: "available", companion_mode: "girlfriend" });
      }
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, girlfriend_access: "available", mode: "buddy" });
    });

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByText(/AI virtual girlfriend \(18\+\)/)).toBeTruthy();
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).readOnly).toBe(false);
  });

  it("waits for an in-flight Clear chat from a retired mount before loading history on remount", async () => {
    let resolveDelete!: (res: Response) => void;
    let historyRequests = 0;
    let serverHistory = [{ id: "m1", role: "user" as const, content: "Old message" }];

    stubFetch((path, init) => {
      if (path === "/api/v1/me") return json({ ...baseUser, companion_mode: "buddy" });
      if (path === "/api/v1/ai/messages" && init.method === "DELETE") {
        return new Promise<Response>((resolve) => {
          resolveDelete = resolve;
        });
      }
      if (path === "/api/v1/ai/messages") {
        historyRequests += 1;
        return json(serverHistory);
      }
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode: "buddy" });
    });

    const first = render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    expect(await screen.findByText("Old message")).toBeTruthy();
    expect(historyRequests).toBe(1);

    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Clear chat" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm clear" }));
    await vi.waitFor(() => expect(resolveDelete).toBeTypeOf("function"));

    first.unmount();

    render(<MinaChat token="tok" onUnauthorized={vi.fn()} />);
    await Promise.resolve();
    expect(historyRequests).toBe(1);

    serverHistory = [];
    resolveDelete(new Response(null, { status: 204 }));

    await vi.waitFor(() => expect(historyRequests).toBe(2));
    expect((await screen.findByLabelText("Message") as HTMLTextAreaElement).readOnly).toBe(false);
    expect(screen.queryByText("Old message")).toBeNull();
  });

  it("does not restore cleared messages when refreshKey updates while Clear chat is pending", async () => {
    let resolveDelete!: (res: Response) => void;
    let personality: "warm" | "direct" = "warm";
    let historyRequests = 0;
    let serverHistory: Array<{ id: string; role: "user" | "assistant"; content: string }> = [
      { id: "m1", role: "user", content: "Old question" },
      { id: "m2", role: "assistant", content: "Old answer" },
    ];

    stubFetch((path, init) => {
      if (path === "/api/v1/me") {
        return json({ ...baseUser, companion_mode: "buddy", personality });
      }
      if (path === "/api/v1/ai/messages" && init.method === "DELETE") {
        return new Promise<Response>((resolve) => {
          resolveDelete = resolve;
        });
      }
      if (path === "/api/v1/ai/messages") {
        historyRequests += 1;
        return json(serverHistory);
      }
      if (path === "/api/v1/ai/status") {
        return json({ ...baseStatus, mode: "buddy", personality });
      }
    });

    const onUnauthorized = vi.fn();
    const view = render(<MinaChat token="tok" refreshKey={0} onUnauthorized={onUnauthorized} />);
    expect(await screen.findByText("Old question")).toBeTruthy();
    expect(historyRequests).toBe(1);

    fireEvent.click(screen.getByRole("button", { name: "Chat options" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Clear chat" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm clear" }));
    await vi.waitFor(() => expect(resolveDelete).toBeTypeOf("function"));

    // Settings saves personality while DELETE is still pending.
    personality = "direct";
    view.rerender(<MinaChat token="tok" refreshKey={1} onUnauthorized={onUnauthorized} />);
    await Promise.resolve();
    expect(historyRequests).toBe(1);

    serverHistory = [];
    resolveDelete(new Response(null, { status: 204 }));

    expect(await screen.findByText("Friendly study companion · Direct")).toBeTruthy();
    expect(historyRequests).toBe(2);
    expect(screen.queryByText("Old question")).toBeNull();
    expect(screen.queryByText("Old answer")).toBeNull();
  });

  it("renders session-only action confirmation cards, applies via existing endpoints, and notifies listeners", async () => {
    const onProfileChange = vi.fn();
    const studyEvents: Event[] = [];
    const onStudy = (event: Event) => studyEvents.push(event);
    window.addEventListener("pathly:study-changed", onStudy);

    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/me" && (!init.method || init.method === "GET")) {
        return json({ ...baseUser, companion_mode: "buddy", language: "vi" });
      }
      if (path === "/api/v1/me" && init.method === "PATCH") {
        const patch = JSON.parse(String(init.body));
        return json({ ...baseUser, companion_mode: "buddy", ...patch });
      }
      if (path === "/api/v1/me/learning-preferences" && init.method === "PATCH") {
        return json({ guide_enabled: true, weekly_reminder: false, weekly_hours: 10, max_daily_minutes: 90 });
      }
      if (path === "/api/v1/ai/messages") return json([]);
      if (path === "/api/v1/ai/status") return json({ ...baseStatus, mode: "buddy" });
      if (path === "/api/v1/ai/chat" && init.method === "POST") {
        return json({
          reply: "Mình đã chuẩn bị đề xuất bên dưới. Nhấn Áp dụng để xác nhận nhé.",
          provider: "offline",
          fallback_reason: "not_configured",
          actions: [
            {
              kind: "update_preferences",
              title: "Cập nhật tùy chọn học tập",
              changes: [
                { label: "Giới hạn học mỗi ngày", before: "120 phút", after: "90 phút" },
              ],
              payload: { max_daily_minutes: 90 },
            },
            {
              kind: "update_profile",
              title: "Cập nhật hồ sơ",
              changes: [{ label: "Ngôn ngữ", before: "Tiếng Việt", after: "Tiếng Anh" }],
              payload: { language: "en" },
            },
          ],
        });
      }
    });

    try {
      render(
        <MinaChat
          token="tok"
          onUnauthorized={vi.fn()}
          onProfileChange={onProfileChange}
        />,
      );
      const input = (await screen.findByLabelText("Message")) as HTMLTextAreaElement;
      fireEvent.change(input, { target: { value: "đổi giới hạn học mỗi ngày thành 90 phút" } });
      fireEvent.click(screen.getByRole("button", { name: "Send message" }));

      expect(await screen.findByRole("heading", { name: "Cập nhật tùy chọn học tập" })).toBeTruthy();
      expect(screen.getByRole("heading", { name: "Cập nhật hồ sơ" })).toBeTruthy();

      const applyButtons = screen.getAllByRole("button", { name: "Áp dụng" });
      fireEvent.click(applyButtons[0]);
      expect(await screen.findByText("Đã áp dụng")).toBeTruthy();

      const prefCall = fetchMock.mock.calls.find(
        ([u, i]) => String(u).endsWith("/api/v1/me/learning-preferences") && i?.method === "PATCH",
      );
      expect(JSON.parse(String(prefCall?.[1]?.body))).toEqual({ max_daily_minutes: 90 });

      fireEvent.click(applyButtons[1]);
      await vi.waitFor(() =>
        expect(onProfileChange).toHaveBeenCalledWith(
          expect.objectContaining({ language: "en" }),
        ),
      );
      expect(studyEvents.length).toBeGreaterThanOrEqual(2);
    } finally {
      window.removeEventListener("pathly:study-changed", onStudy);
    }
  });
});
