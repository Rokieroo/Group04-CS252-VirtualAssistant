// @vitest-environment jsdom
import { claimAccountStorage } from "../../data/endSession";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_ENDED } from "../../../api/backend";
import { AppDataProvider, safeInternalRoute, useApp } from "../../data/AppData";
import { renderNight } from "../../test/renderNight";
import SignIn from "./SignIn";
import Start from "./Start";

const originalLang = Object.getOwnPropertyDescriptor(window.navigator, "language");
function setBrowserLang(lang: string) {
  Object.defineProperty(window.navigator, "language", { value: lang, configurable: true });
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.location.hash = "";
  setBrowserLang("en-US");
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  if (originalLang) Object.defineProperty(window.navigator, "language", originalLang);
  else setBrowserLang("en-US");
});

describe("Bug 1: per-account localStorage cleanup", () => {
  const seedStorage = () => {
    // Per-account keys that must be cleared
    localStorage.setItem("pathly.night.course", "c-old");
    localStorage.setItem("pathly.night.studyTime", JSON.stringify({ weeklyHours: 20, dailyHours: 4 }));
    localStorage.setItem("pathly.night.minaMood", "stressed");
    localStorage.setItem("pathly.night.guide.hidden", "true");
    localStorage.setItem("pathly.night.program.kinds", JSON.stringify({ c1: "syllabus" }));
    localStorage.setItem("pathly.night.hiddenCourses", JSON.stringify(["c1"]));
    localStorage.setItem("pathly.mina.trigger.2026-12-20.nudge", "1");
    localStorage.setItem("pathly.mina.trigger.2026-12-19.welcome", "1");
    localStorage.setItem("pathly.preview.tutorial-enrollment.v1", JSON.stringify({ done: true }));
    // Device preferences that must be preserved
    localStorage.setItem("pathly.night.theme", "light");
    localStorage.setItem("pathly.night.accent", "teal");
    localStorage.setItem("pathly.mina.launcher", JSON.stringify({ pose: "seated", x: -40 }));
  };

  const ACCOUNT_KEYS = ["pathly.night.course", "pathly.night.studyTime", "pathly.night.minaMood", "pathly.night.guide.hidden", "pathly.night.hiddenCourses", "pathly.night.program.kinds", "pathly.mina.trigger.2026-12-20.nudge", "pathly.mina.trigger.2026-12-19.welcome", "pathly.preview.tutorial-enrollment.v1"];

  it("starts another account from the defaults and keeps device preferences", () => {
    claimAccountStorage("user-a");
    seedStorage();
    claimAccountStorage("user-b");
    for (const key of ACCOUNT_KEYS) expect(localStorage.getItem(key)).toBeNull();
    expect(localStorage.getItem("pathly.night.theme")).toBe("light");
    expect(localStorage.getItem("pathly.night.accent")).toBe("teal");
    expect(JSON.parse(localStorage.getItem("pathly.mina.launcher")!)).toEqual({ pose: "seated", x: -40 });
  });

  it("keeps the same learner's settings when they sign in again, e.g. after an expired session", () => {
    claimAccountStorage("user-a");
    seedStorage();
    claimAccountStorage("user-a");
    for (const key of ACCOUNT_KEYS) expect(localStorage.getItem(key)).not.toBeNull();
  });
});

describe("Bug 2: session expiry notice and return route", () => {
  it("validates only internal #hash routes in safeInternalRoute", () => {
    expect(safeInternalRoute("#stage/n1")).toEqual({ id: "stage", arg: "n1" });
    expect(safeInternalRoute("#settings")).toEqual({ id: "settings", arg: undefined });
    expect(safeInternalRoute("#signin")).toBeNull();
    expect(safeInternalRoute("https://evil.example/#stage/n1")).toBeNull();
    expect(safeInternalRoute("#//evil.example/foo")).toBeNull();
    expect(safeInternalRoute("#javascript:alert(1)")).toBeNull();
    expect(safeInternalRoute("")).toBeNull();
  });

  it("shows expiry notice on 401 expiry, not on normal sign-out, and returns to the page after the same user signs back in", async () => {
    window.location.hash = "#stage/n42";
    function Harness() {
      const app = useApp();
      return (
        <>
          <output data-testid="uid">{app.user?.id ?? "none"}</output>
          <button type="button" onClick={() => app.signOut()}>
            normal sign out
          </button>
          <SignIn />
        </>
      );
    }
    const { unmount } = renderNight(<Harness />, {
      route: "signin",
      api: (_m, p) => {
        if (p === "/auth/login") return { access_token: "fresh-tok", user: { id: "u1" } };
        if (p === "/me") return { id: "u1", name: "A", account_level: "university" };
        if (p === "/courses") return [];
        return undefined;
      },
    });
    expect(screen.queryByText("Your session ended. Sign in again to continue.")).toBeNull();
    await waitFor(() => expect(screen.getByTestId("uid").textContent).toBe("u1"));

    // Session expiry (401) captures #stage/n42 and its owner (u1), and shows the notice.
    act(() => void window.dispatchEvent(new Event(SESSION_ENDED)));
    expect(await screen.findByText("Your session ended. Sign in again to continue.")).toBeTruthy();

    // Signing back in as the same user returns to #stage/n42.
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "longenough1" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(window.location.hash).toBe("#stage/n42"));

    // Normal sign-out must NOT show the expiry banner.
    fireEvent.click(screen.getByRole("button", { name: "normal sign out" }));
    expect(screen.queryByText("Your session ended. Sign in again to continue.")).toBeNull();
    unmount();
  });

  it("lands User B on #courses instead of User A's expired #stage/n42 route (#18)", async () => {
    window.location.hash = "#stage/n42";
    function Harness() {
      const app = useApp();
      return (
        <>
          <output data-testid="uid">{app.user?.id ?? "none"}</output>
          <SignIn />
        </>
      );
    }
    renderNight(<Harness />, {
      route: "signin",
      api: (_m, p) => {
        if (p === "/auth/login") return { access_token: "user-b-tok", user: { id: "user-b" } };
        if (p === "/me") return { id: "user-a", name: "A", account_level: "university" };
        if (p === "/courses") return [];
        return undefined;
      },
    });
    await waitFor(() => expect(screen.getByTestId("uid").textContent).toBe("user-a"));

    // User A expires on #stage/n42.
    act(() => void window.dispatchEvent(new Event(SESSION_ENDED)));
    expect(await screen.findByText("Your session ended. Sign in again to continue.")).toBeTruthy();

    // User B signs in and must NOT be redirected to User A's #stage/n42.
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "b@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "longenough1" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(window.location.hash).toBe("#courses"));
  });
});

describe("Bug 3: SignIn Vietnamese localization & accessible error placement", () => {
  it("renders SignIn in Vietnamese when navigator.language starts with vi, including validation, failure and expiry messages", async () => {
    setBrowserLang("vi-VN");
    renderNight(<SignIn />, {
      route: "signin",
      api: (_m, p) => (p === "/auth/login" ? Response.json({ detail: "Invalid email or password" }, { status: 401 }) : undefined),
    });

    expect(screen.getByRole("tab", { name: "Đăng nhập" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Tạo tài khoản" })).toBeTruthy();
    expect(screen.getByText("Đã xong")).toBeTruthy();
    expect(screen.getByText("Đang khoá")).toBeTruthy();

    act(() => void window.dispatchEvent(new Event(SESSION_ENDED)));
    expect(await screen.findByText("Phiên đăng nhập đã hết hạn. Đăng nhập lại để tiếp tục.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Đăng nhập" }));
    expect(await screen.findByText("Nhập địa chỉ email hợp lệ.")).toBeTruthy();
    expect(screen.getByText("Mật khẩu phải có ít nhất 8 ký tự.")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Mật khẩu"), { target: { value: "longenough1" } });
    fireEvent.click(screen.getByRole("button", { name: "Đăng nhập" }));
    expect(await screen.findByText("Email hoặc mật khẩu không đúng.")).toBeTruthy();
  });

  it("keeps validation error text outside the <label> and wired with aria-describedby", async () => {
    renderNight(<SignIn />, { route: "signin" });
    fireEvent.click(screen.getByRole("tab", { name: "Create account" }));
    expect(screen.getByText("Middle & high school (Vietnam K-12)")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Sign in" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "not-an-email" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    const err = await screen.findByText("Enter a valid email address.");
    const emailInput = screen.getByLabelText("Email");
    expect(emailInput.closest("label")?.contains(err)).toBe(false);
    expect(emailInput.getAttribute("aria-describedby")).toBe(err.id);
    expect(emailInput.getAttribute("aria-invalid")).toBe("true");
  });
});

describe("Bug 4: #start provides SignOutButton", () => {
  it("renders SignOutButton on Start and allows signing out in live mode", async () => {
    vi.stubEnv("VITE_BACKEND_MODE", "api");
    vi.resetModules();
    try {
      const backend = await import("../../../api/backend");
      backend.installSampleTransport(undefined, false);
      backend.session.set("tok-start");
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
          if (p === "/me") return Response.json({ name: "A", account_level: "university" });
          if (p === "/courses") return Response.json([]);
          if (p === "/auth/logout") return new Response(null, { status: 204 });
          return Response.json({ detail: "not_found" }, { status: 404 });
        }),
      );
      const { AppDataProvider: LiveProvider, useApp: useLiveApp } = await import("../../data/AppData");
      const { LivingGraphProvider } = await import("../../graph/LivingGraph");
      const { ToastProvider } = await import("../../ui/kit");
      const { default: LiveStart } = await import("./Start");
      function TokenProbe() {
        return <output data-testid="tok">{useLiveApp().token ?? "none"}</output>;
      }
      render(
        <LiveProvider>
          <LivingGraphProvider>
            <ToastProvider>
              <LiveStart />
              <TokenProbe />
            </ToastProvider>
          </LivingGraphProvider>
        </LiveProvider>,
      );
      const btn = await screen.findByRole("button", { name: "Sign out" });
      fireEvent.click(btn);
      fireEvent.click(within(screen.getByRole("dialog", { name: "Sign out of Pathly?" })).getByRole("button", { name: "Sign out" }));
      await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("none"));
    } finally {
      vi.resetModules();
    }
  });
});
