// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { installSampleTransport, SESSION_ENDED } from "../../api/backend";
import { AppDataProvider, useApp } from "../data/AppData";
import { LivingGraphProvider, useLivingGraph } from "../graph/LivingGraph";
import NightApp from "../NightApp";
import { useEndSessionWork } from "../data/endSession";
import { keepDraft, readDraft } from "../screens/entry/drafts";
import type { SyllabusDraft } from "../../api/core";
import { useState } from "react";
import nightCss from "../theme/night.css?raw";
import { renderNight } from "./renderNight";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  localStorage.clear();
  window.location.hash = "";
});

const deferred = <T,>() => {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
};
const flush = () => act(async () => void (await new Promise((r) => setTimeout(r, 20))));

function Probe() {
  const app = useApp();
  return (
    <div>
      <span data-testid="courses">{app.courses === null ? "null" : app.courses.map((c) => c.title).join(",") || "empty"}</span>
      <span data-testid="error">{app.coursesError ?? "-"}</span>
      <span data-testid="session">{app.session}</span>
      <button onClick={() => app.signOut()}>sign out</button>
      <button onClick={() => app.setToken("token-b")}>sign in b</button>
      <button onClick={() => void app.reloadCourses()}>reload courses</button>
    </div>
  );
}

it("a course reply from the previous session never lands in the next one", async () => {
  const slowA = deferred<unknown>();
  let who = "A";
  renderNight(<Probe />, {
    api: (_m, p) => {
      if (p === "/me") return { name: who, account_level: "university" };
      if (p === "/courses") return who === "A" ? slowA.promise : [{ id: "b", title: "B course" }];
      return undefined;
    },
  });
  const s0 = Number(screen.getByTestId("session").textContent);
  fireEvent.click(screen.getByText("sign out"));
  expect(Number(screen.getByTestId("session").textContent)).toBeGreaterThan(s0);
  who = "B";
  fireEvent.click(screen.getByText("sign in b"));
  await waitFor(() => expect(screen.getByTestId("courses").textContent).toBe("B course"));
  await act(async () => {
    slowA.resolve([{ id: "a", title: "A secret course" }]);
    await new Promise((r) => setTimeout(r, 20));
  });
  expect(screen.getByTestId("courses").textContent).toBe("B course");
});

it("session expiry drops the previous learner's courses and starts a new session", async () => {
  renderNight(<Probe />, {
    api: (_m, p) => (p === "/courses" ? [{ id: "a", title: "A course" }] : p === "/me" ? { name: "A" } : undefined),
  });
  await waitFor(() => expect(screen.getByTestId("courses").textContent).toBe("A course"));
  const s0 = Number(screen.getByTestId("session").textContent);
  act(() => void window.dispatchEvent(new Event(SESSION_ENDED)));
  expect(screen.getByTestId("courses").textContent).toBe("null");
  expect(Number(screen.getByTestId("session").textContent)).toBeGreaterThan(s0);
});

it("a failed course reload keeps the list and reports the error until a retry succeeds", async () => {
  let fail = false;
  renderNight(<Probe />, {
    api: (_m, p) => {
      if (p === "/courses") return fail ? Response.json({ detail: "boom" }, { status: 500 }) : [{ id: "a", title: "A course" }];
      return p === "/me" ? { name: "A" } : undefined;
    },
  });
  await waitFor(() => expect(screen.getByTestId("courses").textContent).toBe("A course"));
  fail = true;
  fireEvent.click(screen.getByText("reload courses"));
  await waitFor(() => expect(screen.getByTestId("error").textContent).not.toBe("-"));
  expect(screen.getByTestId("courses").textContent).toBe("A course");
  fail = false;
  fireEvent.click(screen.getByText("reload courses"));
  await waitFor(() => expect(screen.getByTestId("error").textContent).toBe("-"));
});

const graphFor = (title: string) => ({ nodes: [{ id: "t1", type: "topic", title, status: "not_started" }], edges: [] });

function app(api: (path: string) => unknown) {
  installSampleTransport(async (url) => {
    const path = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const out = await api(path);
    if (out instanceof Response) return out;
    return out === undefined ? Response.json({ detail: "not_found" }, { status: 404 }) : Response.json(out);
  }, true);
  if (typeof window.matchMedia !== "function")
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  return render(<NightApp />);
}

it("a failed first course load shows a retry instead of the upload page", async () => {
  let fail = true;
  window.location.hash = "#courses";
  app((p) => {
    if (p === "/me") return { name: "A", account_level: "university" };
    if (p === "/courses") return fail ? Response.json({ detail: "boom" }, { status: 500 }) : [];
    return undefined;
  });
  expect(await screen.findByText("Your courses could not be loaded.")).toBeTruthy();
  await flush();
  expect(window.location.hash).not.toContain("start");
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(screen.queryByText("Your courses could not be loaded.")).toBeNull());
});

it("signing out clears the previous learner's graph from the background", async () => {
  window.location.hash = "#courses";
  app((p) => {
    if (p === "/me") return { name: "A", account_level: "university" };
    if (p === "/courses") return [{ id: "a", title: "Private course" }];
    if (p === "/courses/a/roadmaps") return [{ id: "r1", created_at: "2026-01-01T00:00:00Z", nodes: [], edges: [] }];
    if (p === "/roadmaps/r1/graph") return graphFor("Private topic");
    return undefined;
  });
  const backdrop = document.getElementById("backdrop")!;
  await waitFor(() => expect(backdrop.textContent).toContain("Private topic"));
  // Settings' sign-out goes through AppData.signOut; the session-ended event takes the same path.
  act(() => void window.dispatchEvent(new Event(SESSION_ENDED)));
  await waitFor(() => expect(backdrop.textContent).not.toContain("Private"));
});

function GraphProbe({ onDone }: { onDone: (k: string) => void }) {
  const g = useLivingGraph();
  const run = (k: string) =>
    g.genesis({ kicker: k, title: `Build ${k}`, lines: ["a", "b", "c"], steps: [() => {}], doneTitle: "done", doneLine: "done", onDone: () => onDone(k) });
  return (
    <div>
      <span data-testid="building">{String(g.building)}</span>
      <button onClick={() => run("one")}>one</button>
      <button onClick={() => run("two")}>two</button>
    </div>
  );
}

it("a second genesis waits for the first and both completions fire", async () => {
  vi.useFakeTimers();
  const done: string[] = [];
  renderNight(<GraphProbe onDone={(k) => done.push(k)} />);
  fireEvent.click(screen.getByText("one"));
  fireEvent.click(screen.getByText("two"));
  expect(screen.getByText("Build one")).toBeTruthy();
  // The first build finishes; the second takes over the overlay and keeps `building` on.
  act(() => void vi.advanceTimersByTime(5200));
  expect(done).toEqual(["one"]);
  expect(screen.getByText("Build two")).toBeTruthy();
  expect(screen.getByTestId("building").textContent).toBe("true");
  act(() => void vi.advanceTimersByTime(5200));
  expect(done).toEqual(["one", "two"]);
  expect(screen.getByTestId("building").textContent).toBe("false");
});

function AbortProbe({ onStep, onDone }: { onStep: () => void; onDone: () => void }) {
  const g = useLivingGraph();
  return (
    <div>
      <span data-testid="building">{String(g.building)}</span>
      <button
        onClick={() =>
          g.genesis({ kicker: "k", title: "Private build", lines: ["a", "b", "c"], steps: [onStep, onStep], doneTitle: "d", doneLine: "d", onDone })
        }
      >
        build
      </button>
      <button onClick={() => g.abortGenesis()}>abort</button>
    </div>
  );
}

it("aborting genesis (session ended) stops its timers, hides the overlay and runs no step or callback", async () => {
  vi.useFakeTimers();
  const onStep = vi.fn();
  const onDone = vi.fn();
  renderNight(<AbortProbe onStep={onStep} onDone={onDone} />);
  fireEvent.click(screen.getByText("build"));
  fireEvent.click(screen.getByText("build")); // a queued second build is dropped too
  expect(screen.getByText("Private build")).toBeTruthy();
  fireEvent.click(screen.getByText("abort"));
  act(() => void vi.advanceTimersByTime(20000));
  expect(onStep).not.toHaveBeenCalled();
  expect(onDone).not.toHaveBeenCalled();
  expect(screen.queryByText("Private build")).toBeNull();
  expect(screen.getByTestId("building").textContent).toBe("false");
});

it("genesis switches the SVG to fit-to-view while building, advances progress monotonically, frames nodes, and restores slice afterwards", async () => {
  vi.useFakeTimers();
  const onDone = vi.fn();
  const statuses: string[] = [];
  function ProbeFit() {
    const g = useLivingGraph();
    return (
      <button
        onClick={() => {
          g.engine.clear();
          g.engine.mode = "subject";
          g.engine.node({ id: "hub", kind: "hub", label: "CS163", r: 7 });
          g.genesis({
            kicker: "CS163",
            title: "Algorithms",
            lines: ["Step 1", "Step 2", "Step 3", "Step 4", "Done"],
            steps: [
              () => {
                g.engine.node({ id: "n1", label: "Arrays" }, "hub");
                g.engine.link("hub", "n1", "spoke");
              },
              () => {
                g.engine.node({ id: "n2", label: "Trees" }, "n1");
                g.engine.link("n1", "n2");
              },
              () => {
                g.engine.node({ id: "n3", label: "Graphs" }, "n2");
                g.engine.link("n2", "n3");
              },
            ],
            after: [() => statuses.push("n1"), () => statuses.push("n2")],
            doneTitle: "Ready",
            doneLine: "Opening",
            onDone,
          });
        }}
      >
        start fit
      </button>
    );
  }
  renderNight(<ProbeFit />);
  const svg = document.querySelector("#backdrop svg")!;
  expect(svg.getAttribute("preserveAspectRatio")).toBe("xMidYMid slice");
  fireEvent.click(screen.getByText("start fit"));
  expect(svg.getAttribute("preserveAspectRatio")).toBe("xMidYMid meet");
  const bar = () => parseFloat((document.querySelector(".genesis .bar > i") as HTMLElement)?.style.width || "0");
  const samples: number[] = [bar()];
  for (let i = 0; i < 6; i++) {
    act(() => void vi.advanceTimersByTime(600));
    samples.push(bar());
  }
  for (let i = 1; i < samples.length; i++) {
    expect(samples[i]).toBeGreaterThanOrEqual(samples[i - 1]);
  }
  expect(samples.at(-1)!).toBeGreaterThan(80);
  act(() => void vi.advanceTimersByTime(4000));
  // `after` callbacks are idempotent (finish() re-runs them to guarantee final state on skip or completion).
  expect(new Set(statuses)).toEqual(new Set(["n1", "n2"]));
  expect(onDone).toHaveBeenCalledTimes(1);
  expect(svg.getAttribute("preserveAspectRatio")).toBe("xMidYMid slice");
});

it("a reloadRoadmap bound to the previous course neither publishes it nor cancels the new course's load", async () => {
  let seen: ReturnType<typeof useApp> | null = null;
  function Hold() {
    seen = useApp();
    return null;
  }
  const roadmaps: Record<string, unknown[]> = {
    "/courses/a/roadmaps": [{ id: "ra", course_id: "a", title: "A map", created_at: "2026-01-01T00:00:00Z", nodes: [], edges: [] }],
    "/courses/b/roadmaps": [{ id: "rb", course_id: "b", title: "B map", created_at: "2026-01-01T00:00:00Z", nodes: [], edges: [] }],
  };
  renderNight(<Hold />, {
    api: (_m, p) => (p === "/courses" ? [{ id: "a", title: "A" }, { id: "b", title: "B" }] : roadmaps[p] ?? (p.endsWith("/graph") ? { nodes: [], edges: [] } : undefined)),
  });
  await waitFor(() => expect(seen!.courses?.length).toBe(2));
  act(() => seen!.setCourseId("a"));
  await waitFor(() => expect(seen!.roadmap?.id).toBe("ra"));
  const stale = seen!.reloadRoadmap; // held by a screen for course A
  act(() => seen!.setCourseId("b"));
  await waitFor(() => expect(seen!.roadmap?.id).toBe("rb"));
  await act(async () => void (await stale()));
  expect(seen!.roadmap?.id).toBe("rb");
});

function DragProbe() {
  const g = useLivingGraph();
  return (
    <div>
      <button onClick={() => g.engine.sync([{ id: "n1", label: "Node", kind: "concept" }], [], "subject")}>seed</button>
      <button onClick={() => g.setExploring(true)}>explore</button>
      <button onClick={() => g.setExploring(false)}>close</button>
      <span data-testid="drag">{String(Boolean(g.engine.nodes[0]?.drag))}</span>
    </div>
  );
}

it("closing Explore mid-drag ends the drag and releases the pointer", async () => {
  let engine!: ReturnType<typeof useLivingGraph>["engine"];
  function Grab() {
    engine = useLivingGraph().engine;
    return null;
  }
  // Without the Shell, which closes Explore when the screen does not allow it.
  installSampleTransport(async () => Response.json({ detail: "not_found" }, { status: 404 }), true);
  render(
    <AppDataProvider>
      <LivingGraphProvider>
        <DragProbe />
        <Grab />
      </LivingGraphProvider>
    </AppDataProvider>,
  );
  fireEvent.click(screen.getByText("seed"));
  await waitFor(() => expect(engine.nodes.length).toBe(1));
  fireEvent.click(screen.getByText("explore"));
  await waitFor(() => expect(document.body.classList.contains("exploring")).toBe(true));
  const bd = document.getElementById("backdrop")! as HTMLElement & Record<string, unknown>;
  let captured = false;
  bd.setPointerCapture = () => void (captured = true);
  bd.hasPointerCapture = () => captured;
  bd.releasePointerCapture = () => void (captured = false);
  const node = engine.nodes[0];
  vi.spyOn(engine, "fromClient").mockReturnValue({ x: 10, y: 10 });
  vi.spyOn(engine, "nearest").mockReturnValue(node);
  bd.dispatchEvent(Object.assign(new MouseEvent("pointerdown", { bubbles: true, clientX: 10, clientY: 10 }), { pointerId: 7 }));
  expect(node.drag).toBeTruthy();
  expect(captured).toBe(true);
  fireEvent.click(screen.getByText("close"));
  expect(node.drag).toBeUndefined();
  expect(node.pin).toBeFalsy();
  expect(captured).toBe(false);
});

it("tall modal content scrolls inside the viewport", () => {
  const rule = nightCss.match(/\.modal-card\{[^}]*\}/)?.[0] ?? "";
  expect(rule).toMatch(/max-height:calc\(100vh - 40px\)/);
  expect(rule).toMatch(/overflow-y:auto/);
});

it("liveSession still sees a session change after the screen that read it has unmounted", async () => {
  let held: (() => number) | null = null;
  function Reader() {
    held = useApp().liveSession;
    return null;
  }
  function Host() {
    const [show, setShow] = useState(true);
    return (
      <>
        {show && <Reader />}
        <Probe />
        <button onClick={() => setShow(false)}>leave</button>
      </>
    );
  }
  renderNight(<Host />, { api: (_m, p) => (p === "/me" ? { name: "A" } : p === "/courses" ? [] : undefined) });
  const started = held!();
  fireEvent.click(screen.getByText("leave"));
  fireEvent.click(screen.getByText("sign in b"));
  expect(held!()).toBeGreaterThan(started);
});

it("a new token without a sign-out ends the previous learner's build and drafts", async () => {
  const draft = { weeks: [], outcomes: [], assessments: [], warnings: [] } as unknown as SyllabusDraft;
  let building = () => false;
  function Ends() {
    useEndSessionWork();
    const app = useApp();
    const g = useLivingGraph();
    building = () => g.building;
    const build = () =>
      g.genesis({ kicker: "k", title: "A build", lines: ["a"], steps: [() => {}, () => {}], doneTitle: "d", doneLine: "d", onDone: () => {} });
    return (
      <>
        <button onClick={build}>build</button>
        <button onClick={() => app.setToken("token-c")}>swap</button>
      </>
    );
  }
  render(
    <AppDataProvider>
      <LivingGraphProvider>
        <Ends />
        <Probe />
      </LivingGraphProvider>
    </AppDataProvider>,
  );
  fireEvent.click(screen.getByText("sign in b"));
  await flush();
  keepDraft("course-a", draft);
  fireEvent.click(screen.getByText("build"));
  expect(building()).toBe(true);
  // Another learner's token replaces this one directly, with no signed-out state in between.
  fireEvent.click(screen.getByText("swap"));
  await flush();
  expect(readDraft("course-a")).toBeNull();
  expect(building()).toBe(false);
});

it("restores live session tokens across tabs via localStorage and exposes topbar Sign out (#441)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const backend = await import("../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-multi-tab");
    expect(sessionStorage.getItem("pathly.session")).toBe("tok-multi-tab");
    expect(localStorage.getItem("pathly.session")).toBe("tok-multi-tab");
    // Simulate Ctrl+Shift+Click opening a new tab where sessionStorage starts empty.
    sessionStorage.clear();
    expect(backend.session.get()).toBe("tok-multi-tab");
    expect(sessionStorage.getItem("pathly.session")).toBe("tok-multi-tab");

    const { AppDataProvider: LiveProvider, useApp: useLiveApp } = await import("../data/AppData");
    const { LivingGraphProvider: LiveGraph } = await import("../graph/LivingGraph");
    const { Shell: LiveShell } = await import("../shell/Shell");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        if (p === "/me") return Response.json({ name: "Minh Anh", account_level: "k12" });
        if (p === "/courses") return Response.json([]);
        if (p === "/auth/logout") return new Response(null, { status: 204 });
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    function Status() {
      const app = useLiveApp();
      return <span data-testid="tok">{app.token ?? "none"}</span>;
    }
    render(
      <LiveProvider>
        <LiveGraph>
          <LiveShell route="library" roadmapHref="#courses" exploreAllowed={false}>
            <Status />
          </LiveShell>
        </LiveGraph>
      </LiveProvider>,
    );
    await waitFor(() => expect(document.documentElement.lang).toBe("vi"));
    const signOutBtn = await screen.findByRole("button", { name: "Đăng xuất" });
    // Sign out asks first (#506 SUG-01): Cancel keeps the session, confirming ends it.
    fireEvent.click(signOutBtn);
    fireEvent.click(within(screen.getByRole("dialog", { name: "Đăng xuất khỏi Pathly?" })).getByRole("button", { name: "Huỷ" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByTestId("tok").textContent).toBe("tok-multi-tab");
    fireEvent.click(signOutBtn);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Đăng xuất" }));
    await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("none"));
    expect(localStorage.getItem("pathly.session")).toBeNull();
  } finally {
    sessionStorage.clear();
    localStorage.clear();
    document.documentElement.lang = "en";
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.resetModules();
  }
});

it("a tab woken from sleep uses the shared sign-in, not its stale copy, and keeps the other tab signed in (#529)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const backend = await import("../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-old");
    const seen: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const auth = new Headers(init?.headers).get("Authorization") ?? "";
        seen.push(auth);
        // The old session expired while this tab slept.
        if (auth === "Bearer tok-old") return Response.json({ detail: "unauthorized" }, { status: 401 });
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        if (p === "/me") return Response.json({ name: "A", account_level: "university" });
        if (p === "/courses") return Response.json([]);
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    const { AppDataProvider: LiveProvider, useApp: useLiveApp } = await import("../data/AppData");
    function Status() {
      const app = useLiveApp();
      return <span data-testid="tok">{`${app.token ?? "none"}|${app.user?.name ?? ""}`}</span>;
    }
    // Asleep: another tab signs in again; this tab's storage event never arrives.
    localStorage.setItem("pathly.session", "tok-new");
    expect(sessionStorage.getItem("pathly.session")).toBe("tok-old");
    render(
      <LiveProvider>
        <Status />
      </LiveProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("tok-new|A"));
    expect(seen).not.toContain("Bearer tok-old");
    expect(localStorage.getItem("pathly.session")).toBe("tok-new");

    // Frozen while mounted: showing the tab again picks up a sign-in it missed without writing back to localStorage.
    localStorage.setItem("pathly.session", "tok-newer");
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const removeItem = vi.spyOn(Storage.prototype, "removeItem");
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("tok-newer|A"));
    expect(localStorage.getItem("pathly.session")).toBe("tok-newer");
    expect(setItem.mock.instances).not.toContain(localStorage);

    // An in-flight request carrying tok-old returning 401 after another tab wrote tok-new leaves tok-new intact.
    const late401 = deferred<Response>();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => late401.promise),
    );
    backend.session.set("tok-old");
    const inFlight = backend.call("/courses").catch(() => undefined);
    localStorage.setItem("pathly.session", "tok-new");
    late401.resolve(Response.json({ detail: "unauthorized" }, { status: 401 }));
    await inFlight;
    expect(localStorage.getItem("pathly.session")).toBe("tok-new");
    expect(backend.session.get()).toBe("tok-new");

    // Signed out in another tab while sleeping: showing the tab drops to signed-out instead of using sessionStorage.
    sessionStorage.setItem("pathly.session", "tok-old");
    localStorage.removeItem("pathly.session");
    removeItem.mockClear();
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("none|"));
    expect(sessionStorage.getItem("pathly.session")).toBeNull();
    expect(removeItem.mock.instances).not.toContain(localStorage);

    // A delayed storage event cannot resurrect a signed-out session.
    await act(async () => {
      window.dispatchEvent(new StorageEvent("storage", { key: "pathly.session", newValue: "tok-stale" }));
    });
    expect(screen.getByTestId("tok").textContent).toBe("none|");
    expect(localStorage.getItem("pathly.session")).toBeNull();
  } finally {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.resetModules();
  }
});

it("keeps a tab-only sign-in on wake when localStorage is full (#638)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const setItem = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
      if (this === localStorage) throw new DOMException("Full", "QuotaExceededError");
      setItem.call(this, key, value);
    });
    vi.stubGlobal("fetch", vi.fn(async () => Response.json([])));
    const { session } = await import("../../api/backend");
    session.set("tab-only");
    expect(localStorage.getItem("pathly.session")).toBeNull();
    const { AppDataProvider: LiveProvider, useApp: useLiveApp } = await import("../data/AppData");
    function Status() {
      return <span data-testid="token">{useLiveApp().token}</span>;
    }
    render(<LiveProvider><Status /></LiveProvider>);
    expect(screen.getByTestId("token").textContent).toBe("tab-only");
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    expect(screen.getByTestId("token").textContent).toBe("tab-only");
    expect(sessionStorage.getItem("pathly.session")).toBe("tab-only");
  } finally {
    vi.restoreAllMocks();
    sessionStorage.clear();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.resetModules();
  }
});

it("a reloaded tab still honors a sign-out it missed (#638)", async () => {
  vi.resetModules();
  try {
    const before = await import("../../api/backend");
    before.session.set("shared-token");
    // The browser discards this tab; another tab signs out; then this tab is loaded again.
    localStorage.removeItem("pathly.session");
    vi.resetModules();
    const { session } = await import("../../api/backend");
    expect(session.readShared(() => null)).toBeFalsy();
    expect(session.get()).toBe("");
  } finally {
    sessionStorage.clear();
    localStorage.clear();
    vi.resetModules();
  }
});

it("a sign-in that cannot be shared does not fall back to the previous account (#638)", async () => {
  vi.resetModules();
  try {
    const { session } = await import("../../api/backend");
    localStorage.setItem("pathly.session", "previous-account");
    const setItem = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
      if (this === localStorage) throw new DOMException("Full", "QuotaExceededError");
      setItem.call(this, key, value);
    });
    session.set("new-account");
    expect(session.get()).toBe("new-account");
    expect(session.readShared(() => null)).toBe("new-account");
  } finally {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
    vi.resetModules();
  }
});

it("falls back to sessionStorage on a fresh tab when localStorage throws (#529)", async () => {
  vi.resetModules();
  try {
    sessionStorage.setItem("pathly.session", "tok-only-session");
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(function (this: Storage, key: string) {
      if (this === localStorage) throw new Error("blocked");
      return key === "pathly.session" ? "tok-only-session" : null;
    });
    const backend = await import("../../api/backend");
    backend.installSampleTransport(undefined, false);
    expect(backend.session.get()).toBe("tok-only-session");
  } finally {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
    vi.resetModules();
  }
});

it("wake-up sync reads localStorage even when sessionStorage throws (#529)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const getItem = Storage.prototype.getItem;
    const setItem = Storage.prototype.setItem;
    const removeItem = Storage.prototype.removeItem;
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(function (this: Storage, key: string) {
      if (this === sessionStorage) throw new Error("blocked");
      return getItem.call(this, key);
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key: string, value: string) {
      if (this === sessionStorage) throw new Error("blocked");
      return setItem.call(this, key, value);
    });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(function (this: Storage, key: string) {
      if (this === sessionStorage) throw new Error("blocked");
      return removeItem.call(this, key);
    });
    const backend = await import("../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-old");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        if (p === "/me") return Response.json({ name: "A", account_level: "university" });
        if (p === "/courses") return Response.json([]);
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    const { AppDataProvider: LiveProvider, useApp: useLiveApp } = await import("../data/AppData");
    function Status() {
      const app = useLiveApp();
      return <span data-testid="tok">{`${app.token ?? "none"}|${app.user?.name ?? ""}`}</span>;
    }
    render(
      <LiveProvider>
        <Status />
      </LiveProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("tok-old|A"));
    localStorage.setItem("pathly.session", "tok-new");
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("tok-new|A"));
    expect(backend.session.get()).toBe("tok-new");
    localStorage.removeItem("pathly.session");
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    await waitFor(() => expect(screen.getByTestId("tok").textContent).toBe("none|"));
    expect(backend.session.get()).toBe("");
  } finally {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.resetModules();
  }
});

it("classic Workspace 401 for a stale token leaves a newer shared sign-in intact (#529)", async () => {
  vi.resetModules();
  try {
    const backend = await import("../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-old");
    localStorage.setItem("pathly.session", "tok-new");
    const fetchMock = vi.fn(async () => Response.json({ detail: "unauthorized" }, { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);
    const { default: Workspace } = await import("../../Workspace");
    const onUnauthorized = vi.fn();
    render(<Workspace token="tok-old" onUnauthorized={onUnauthorized} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole("alert")?.textContent).toMatch(/unauthorized/i));
    expect(localStorage.getItem("pathly.session")).toBe("tok-new");
    expect(onUnauthorized).not.toHaveBeenCalled();
  } finally {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.resetModules();
  }
});

it("the Roadmap tab opens the programme overview, even with a single course (#505)", async () => {
  window.location.hash = "#courses";
  const two = [
    { id: "a", title: "NMLT", code: "CSC10001" },
    { id: "b", title: "KTLT", code: "CSC10002" },
  ];
  let list = two.slice(0, 1);
  const { unmount } = app((p) => (p === "/me" ? { name: "A", account_level: "university" } : p === "/courses" ? list : undefined));
  const tab = () => document.querySelector('a[data-nav="roadmap"]')?.getAttribute("href");
  await waitFor(() => expect(tab()).toBe("#program"));
  unmount();
  list = two;
  app((p) => (p === "/me" ? { name: "A", account_level: "university" } : p === "/courses" ? list : undefined));
  await waitFor(() => expect(tab()).toBe("#program"));
});

it("an account switch in another tab remounts Mina and resets MinaProvider, dropping the last learner's chat (#505)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const backend = await import("../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-a");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        if (p === "/me") return Response.json({ name: "A", account_level: "university", companion_mode: "buddy" });
        if (p === "/courses") return Response.json([]);
        if (p === "/ai/messages") return Response.json([]);
        if (p === "/ai/status") return Response.json({ daily_limit_minutes: 60, daily_minutes_used: 0, daily_limit_reached: false });
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    if (typeof window.matchMedia !== "function")
      window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
    const { default: LiveNightApp } = await import("../NightApp");
    window.location.hash = "#settings";
    render(<LiveNightApp />);
    const mina = await waitFor(() => {
      const el = document.querySelector(".mina") as HTMLElement | null;
      expect(el).not.toBeNull();
      return el!;
    });
    const launcher = await waitFor(() => {
      const btn = document.querySelector<HTMLButtonElement>("button.mina-launcher");
      expect(btn).not.toBeNull();
      return btn!;
    });
    fireEvent.click(launcher);
    fireEvent.click(await screen.findByRole("button", { name: /Open chat/i }));
    await waitFor(() => expect(mina.hidden).toBe(false));
    // Another tab signs in as someone else: the token changes without passing through null.
    await act(async () => {
      localStorage.setItem("pathly.session", "tok-b");
      window.dispatchEvent(new StorageEvent("storage", { key: "pathly.session", newValue: "tok-b" }));
    });
    await waitFor(() => expect(document.querySelector(".mina")).not.toBeNull());
    const nextMina = document.querySelector(".mina") as HTMLElement;
    expect(nextMina).not.toBe(mina);
    expect(nextMina.hidden).toBe(true);
  } finally {
    sessionStorage.clear();
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.resetModules();
  }
});
