// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { json, stubFetch } from "../test/fetchStub";
import { authenticate } from "./account";
import { call, session, SESSION_ENDED } from "./backend";

afterEach(() => vi.unstubAllGlobals());

it("keeps an in-memory session when sessionStorage throws and sends timezone on registration", async () => {
  vi.stubGlobal("sessionStorage", {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
    removeItem: () => {
      throw new Error("blocked");
    },
  });
  session.set("mem-tok");
  expect(session.get()).toBe("mem-tok");
  session.clear();
  expect(session.get()).toBe("");

  const fetchMock = stubFetch(() => json({ access_token: "reg-tok" }));
  await authenticate(
    {
      email: "learner@example.com",
      password: "Password1",
      birthYear: "2004",
      level: "university",
      parentalConsent: false,
    },
    "register",
  );
  const body = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
  expect(typeof body.timezone).toBe("string");
  expect(body.timezone.length).toBeGreaterThan(0);
  expect(session.get()).toBe("reg-tok");
  session.clear();
});

function mapStorage(failWrites: boolean) {
  const items = new Map<string, string>([["pathly.session", "old-tok"]]);
  vi.stubGlobal("sessionStorage", {
    getItem: (k: string) => items.get(k) ?? null,
    setItem: (k: string, v: string) => {
      if (failWrites) throw new Error("quota");
      items.set(k, v);
    },
    removeItem: (k: string) => { items.delete(k); },
  });
}

it("prefers the token just set when the storage write fails but reads still work", () => {
  mapStorage(true);
  session.set("new-tok");
  expect(session.get()).toBe("new-tok");
  session.clear(); // the removal succeeds, so storage is the source again
  expect(session.get()).toBe("");
});

it("registers on the server default zone when the browser's zone is unknown to the server", async () => {
  mapStorage(false);
  const fetchMock = stubFetch((_path, init) => {
    const body = JSON.parse(String(init.body));
    return "timezone" in body
      ? json({ detail: [{ msg: "Value error, Use an IANA timezone, e.g. Asia/Ho_Chi_Minh" }] }, 422)
      : json({ access_token: "reg-tok" });
  });
  await authenticate(
    { email: "learner@example.com", password: "Password1", birthYear: "2004", level: "university", parentalConsent: false },
    "register",
  );
  expect(fetchMock).toHaveBeenCalledTimes(2);
  expect(session.get()).toBe("reg-tok");
  session.clear();
});

it("ends only the session whose token was rejected", async () => {
  mapStorage(false);
  const ended = vi.fn();
  window.addEventListener(SESSION_ENDED, ended);
  let reply401: () => void = () => {};
  stubFetch(() => new Promise<Response>((resolve) => { reply401 = () => resolve(json({ detail: "expired" }, 401)); }));
  session.set("first-tok");
  const stale = call("/today").catch(() => undefined);
  session.set("second-tok"); // signed in again before the old request answered
  await Promise.resolve();
  reply401();
  await stale;
  expect(session.get()).toBe("second-tok");
  expect(ended).not.toHaveBeenCalled();

  stubFetch(() => json({ detail: "expired" }, 401));
  await call("/today").catch(() => undefined);
  expect(session.get()).toBe("");
  expect(ended).toHaveBeenCalledTimes(1);
  window.removeEventListener(SESSION_ENDED, ended);
});
