// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { installSampleTransport } from "../../../api/backend";
import NightApp from "../../NightApp";
import { renderNight } from "../../test/renderNight";
import Mina from "./mina/Mina";
import Settings from "./Settings";

// Quick changes to Mina's mode and personality, in Settings and in her panel (#682).

type Me = Record<string, unknown>;
const adult: Me = { id: "u1", name: "Minh Anh", email: "minh@example.edu", account_level: "university", birth_year: 2000, personality: "warm", role: "student", companion_mode: "buddy", timezone: "UTC", girlfriend_access: "hidden" };

beforeEach(() => {
  Element.prototype.scrollIntoView ??= () => {};
});
afterEach(() => {
  cleanup();
  installSampleTransport();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  localStorage.clear();
  sessionStorage.clear();
  window.location.hash = "";
});

const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 20))));

/** A server whose PATCH /me waits until the test answers it. */
function slowServer(start: Me = {}) {
  let me: Me = { ...adult, ...start };
  const sent: Me[] = [];
  const waiting: ((status: number) => void)[] = [];
  const calls: string[] = [];
  return {
    sent,
    calls,
    me: () => me,
    /** Answer the oldest PATCH still waiting. */
    answer: (status = 200) => act(async () => {
      await vi.waitFor(() => expect(waiting.length).toBeGreaterThan(0));
      waiting.shift()!(status);
      await new Promise((r) => setTimeout(r, 0));
    }),
    api: (m: string, p: string, body: unknown): unknown => {
      calls.push(`${m} ${p}`);
      if (p === "/me" && m === "PATCH") {
        sent.push(body as Me);
        return new Promise((resolve) => waiting.push((status) => {
          if (status !== 200) return resolve(Response.json({ detail: "The server is busy" }, { status }));
          me = { ...me, ...(body as Me) };
          // Like the backend: PATCH /me answers without girlfriend_access.
          const { girlfriend_access: _omit, ...answer } = me;
          resolve(answer);
        }));
      }
      if (p === "/me") return me;
      if (p === "/me/confirm-adult") {
        me = { ...me, girlfriend_access: "available" };
        return new Response(null, { status: 204 });
      }
      if (p === "/courses" || p === "/ai/messages") return [];
      if (p === "/ai/status") return { mode: me.companion_mode, personality: me.personality, girlfriend_access: me.girlfriend_access, daily_minutes_used: 0, daily_limit_minutes: 15, daily_limit_reached: false, triggers: [] };
      if (p === "/me/learning-preferences") return { guide_enabled: true, weekly_reminder: true };
      return undefined;
    },
  };
}

const modes = () => within(screen.getByRole("radiogroup", { name: "Mina's mode" }));
const tones = () => within(screen.getByRole("radiogroup", { name: "Mina's personality" }));
const pick = (group: ReturnType<typeof within>, name: string | RegExp) => fireEvent.click(group.getByRole("radio", { name }));
const chosen = (group: ReturnType<typeof within>) =>
  group.getAllByRole("radio").filter((r: HTMLElement) => r.getAttribute("aria-checked") === "true").map((r: HTMLElement) => r.textContent);
async function openSettings(server: ReturnType<typeof slowServer>) {
  renderNight(<Settings />, { route: "settings", api: server.api });
  await screen.findByText("minh@example.edu");
}

it("saves the last mode and personality however quickly they are clicked, one request at a time", async () => {
  const server = slowServer();
  await openSettings(server);
  pick(modes(), "Mentor");
  pick(tones(), "Direct");
  pick(modes(), "Study buddy");
  pick(tones(), "Playful");
  // Shown at once, before the server answered anything.
  expect(chosen(modes())).toEqual(["Study buddy"]);
  expect(chosen(tones())).toEqual(["Playful"]);
  await settle();
  expect(server.sent).toHaveLength(1);
  while (server.me().companion_mode !== "buddy" || server.me().personality !== "playful" || server.sent.length < 2) await server.answer();
  await settle();
  // An older answer never put an older choice back.
  expect(chosen(modes())).toEqual(["Study buddy"]);
  expect(chosen(tones())).toEqual(["Playful"]);
  expect(server.me()).toMatchObject({ companion_mode: "buddy", personality: "playful" });
  // A choice replaced before its turn is not sent at all.
  expect(server.sent).not.toContainEqual({ personality: "direct" });
});

it("puts only the setting that failed back, with a message", async () => {
  const server = slowServer();
  await openSettings(server);
  pick(modes(), "Mentor");
  pick(tones(), "Direct");
  await server.answer();
  await server.answer(503);
  expect(await screen.findByText("The server is busy")).toBeTruthy();
  expect(chosen(modes())).toEqual(["Mentor"]);
  expect(chosen(tones())).toEqual(["Warm"]);
  // A failure is not tried again on the next reload.
  await waitFor(() => expect(sessionStorage.getItem("pathly.night.minaChoices")).toBeNull(), { timeout: 3000 });
});

it("a failed choice falls back to the newest one that was saved, not to the oldest", async () => {
  const server = slowServer();
  await openSettings(server);
  pick(tones(), "Direct");
  await settle();
  pick(tones(), "Playful");
  await server.answer();
  await server.answer(503);
  expect(await screen.findByText("The server is busy")).toBeTruthy();
  expect(chosen(tones())).toEqual(["Direct"]);
});

it("a language saved in between does not bring an older mode back", async () => {
  const server = slowServer();
  await openSettings(server);
  fireEvent.click(within(screen.getByRole("radiogroup", { name: "Language" })).getByRole("radio", { name: "Tiếng Việt" }));
  await settle();
  pick(modes(), "Mentor");
  await server.answer();
  const mode = within(await screen.findByRole("radiogroup", { name: "Chế độ của Mina" }));
  expect(chosen(mode)).toEqual(["Người hướng dẫn"]);
  await server.answer();
  expect(chosen(mode)).toEqual(["Người hướng dẫn"]);
});

it("turning Mina off and on quickly brings the chosen mode back", async () => {
  const server = slowServer();
  await openSettings(server);
  const onOff = screen.getByRole("switch", { name: "Mina on" });
  pick(modes(), "Mentor");
  fireEvent.click(onOff);
  expect(onOff.getAttribute("aria-checked")).toBe("false");
  fireEvent.click(onOff);
  expect(chosen(modes())).toEqual(["Mentor"]);
  await server.answer();
  await settle();
  expect(server.sent).toEqual([{ companion_mode: "mentor" }]);
  expect(chosen(modes())).toEqual(["Mentor"]);
});

it("asks for the 18+ confirmation first, and keeps a mode chosen right after it", async () => {
  const server = slowServer({ girlfriend_access: "confirm" });
  await openSettings(server);
  pick(modes(), /Girlfriend/);
  const dialog = await screen.findByRole("dialog", { name: "Are you 18 or older?" });
  await settle();
  expect(server.calls).not.toContain("POST /me/confirm-adult");
  expect(server.sent).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "I am 18 or older" }));
  expect(chosen(modes())).toEqual(["Girlfriend"]);
  await settle();
  expect(server.calls.indexOf("POST /me/confirm-adult")).toBeLessThan(server.calls.indexOf("PATCH /me"));
  pick(modes(), "Mentor");
  await server.answer();
  await server.answer();
  expect(server.me().companion_mode).toBe("mentor");
  expect(chosen(modes())).toEqual(["Mentor"]);
});

it("a refused 18+ confirmation is asked again, also after another choice", async () => {
  const server = slowServer({ girlfriend_access: "confirm" });
  const refuse = (m: string, p: string, body: unknown) =>
    p === "/me/confirm-adult" ? Response.json({ detail: "Not eligible" }, { status: 403 }) : server.api(m, p, body);
  renderNight(<Settings />, { route: "settings", api: refuse });
  await screen.findByText("minh@example.edu");
  pick(modes(), /Girlfriend/);
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "I am 18 or older" }));
  pick(modes(), "Mentor");
  await server.answer();
  await settle();
  pick(modes(), /Girlfriend/);
  expect(await screen.findByRole("dialog", { name: "Are you 18 or older?" })).toBeTruthy();
  expect(server.sent).toEqual([{ companion_mode: "mentor" }]);
});

it("Mina's panel follows the same rule: shown at once, last choice wins, put back when it fails", async () => {
  const server = slowServer();
  renderNight(<Mina />, { api: server.api });
  fireEvent.click(await screen.findByRole("button", { name: "Mina’s options" }));
  fireEvent.click(await screen.findByRole("button", { name: "Open chat" }));
  const choose = async (name: RegExp) => {
    fireEvent.click(await screen.findByRole("button", { name: "Chat options" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name }));
  };
  const checked = (name: RegExp) => screen.getByRole("menuitemradio", { name, hidden: true }).getAttribute("aria-checked");
  await choose(/Mentor/);
  expect(checked(/Mentor/)).toBe("true");
  await settle();
  await choose(/Study buddy/);
  expect(checked(/Study buddy/)).toBe("true");
  await server.answer();
  expect(checked(/Study buddy/)).toBe("true");
  await server.answer();
  await settle();
  expect(server.me().companion_mode).toBe("buddy");
  await choose(/Mentor/);
  await server.answer(503);
  expect(await screen.findByText("The server is busy")).toBeTruthy();
  expect(checked(/Study buddy/)).toBe("true");
});

it("a message sent right after a mode change waits for the new mode", async () => {
  const server = slowServer();
  renderNight(<Mina />, { api: (m, p, b) => {
    const known = server.api(m, p, b);
    return p === "/ai/chat" ? { reply: "Sure!", provider: "llm", fallback_reason: null, safety_flag: false } : known;
  } });
  fireEvent.click(await screen.findByRole("button", { name: "Mina’s options" }));
  fireEvent.click(await screen.findByRole("button", { name: "Open chat" }));
  fireEvent.click(await screen.findByRole("button", { name: "Chat options" }));
  fireEvent.click(await screen.findByRole("menuitemradio", { name: /Mentor/ }));
  fireEvent.change(screen.getByRole("textbox", { name: "Message Mina" }), { target: { value: "Hello" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await settle();
  expect(server.calls).not.toContain("POST /ai/chat");
  await server.answer();
  expect(await screen.findByText("Sure!")).toBeTruthy();
  expect(server.calls.indexOf("PATCH /me")).toBeLessThan(server.calls.indexOf("POST /ai/chat"));
});

const minimalMatchMedia = () => {
  window.matchMedia ??= ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
};

const reopenWith = async (kept: object, server: ReturnType<typeof slowServer>) => {
  sessionStorage.setItem("pathly.night.minaChoices", JSON.stringify(kept));
  window.location.hash = "#settings";
  minimalMatchMedia();
  installSampleTransport(async (url, init = {}) => {
    const out = await server.api((init.method || "GET").toUpperCase(), new URL(url, "http://x").pathname.split("/api/v1")[1], init.body ? JSON.parse(String(init.body)) : null);
    return out instanceof Response ? out : out === undefined ? Response.json({ detail: "not_found" }, { status: 404 }) : Response.json(out);
  }, true);
  render(<NightApp />);
  await screen.findByText("minh@example.edu");
};

it("sends a choice again that a reload cut off, for the same learner only", async () => {
  const server = slowServer({ companion_mode: "off" });
  await reopenWith({ personality: { user: "u1", value: "direct" }, companion_mode: { user: "someone-else", value: "mentor" } }, server);
  await server.answer();
  await settle();
  expect(server.sent).toEqual([{ personality: "direct" }]);
  expect(server.me().companion_mode).toBe("off");
  expect(sessionStorage.getItem("pathly.night.minaChoices")).toBeNull();
});

it("never turns Girlfriend mode on after a reload without the server's 18+ confirmation", async () => {
  const server = slowServer({ girlfriend_access: "confirm" });
  await reopenWith({ companion_mode: { user: "u1", value: "girlfriend" } }, server);
  await settle();
  expect(server.sent).toEqual([]);
  expect(chosen(modes())).toEqual(["Study buddy"]);
});

it("never saves a waiting choice to the account that signs in next", async () => {
  const patches: string[] = [];
  let release = () => {};
  const people: Record<string, Me> = { "token-a": adult, "token-b": { ...adult, id: "u2", email: "lan@example.edu" } };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const token = (init.headers as Record<string, string>).Authorization.slice("Bearer ".length);
    const path = new URL(url).pathname.split("/api/v1")[1];
    if (path === "/me" && init.method === "PATCH") {
      patches.push(`${token} ${init.body}`);
      await new Promise<void>((r) => (release = r));
    }
    if (path === "/me") return Response.json(people[token]);
    if (path === "/me/learning-preferences") return Response.json({ guide_enabled: true, weekly_reminder: true });
    return Response.json([]);
  });
  minimalMatchMedia();
  window.location.hash = "#settings";
  localStorage.setItem("pathly.session", "token-a");
  // A live app: only there does another tab's sign-in reach this one.
  vi.resetModules();
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  const { default: LiveApp } = await import("../../NightApp");
  render(<LiveApp />);
  await screen.findByText("minh@example.edu");
  pick(modes(), "Mentor");
  pick(tones(), "Direct");
  await settle();
  // Another tab signs in as someone else while both saves are on their way.
  localStorage.setItem("pathly.session", "token-b");
  act(() => void window.dispatchEvent(new StorageEvent("storage", { key: "pathly.session", newValue: "token-b" })));
  await screen.findByText("lan@example.edu");
  await act(async () => release());
  await settle();
  expect(patches).toEqual(['token-a {"companion_mode":"mentor"}']);
  expect(chosen(modes())).toEqual(["Study buddy"]);
  expect(chosen(tones())).toEqual(["Warm"]);
});
