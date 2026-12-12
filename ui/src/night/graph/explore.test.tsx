// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { installSampleTransport } from "../../api/backend";
import { AppDataProvider } from "../data/AppData";
import { Shell } from "../shell/Shell";
import { LivingGraphProvider, useLivingGraph } from "./LivingGraph";

/** Seeds a small graph and registers how explore mode describes its nodes. */
function Seed({ opened }: { opened: string[] }) {
  const g = useLivingGraph();
  useEffect(() => {
    g.engine.sync(
      [
        { id: "hub", kind: "hub", label: "CS163" },
        { id: "a", label: "Arrays", status: "done" },
        { id: "b", label: "Trees", status: "available" },
      ],
      [
        { source: "hub", target: "a", cls: "spoke" },
        { source: "a", target: "b" },
      ],
      "subject",
    );
    g.setDescribe((n) =>
      n.kind === "hub"
        ? null
        : { kicker: "Week 1 · concept", title: n.label, status: { label: "Available", tone: "available" }, actions: [{ label: "Open stage", run: () => opened.push(n.id) }] },
    );
  }, [g]);
  return <input aria-label="Page filter" defaultValue="" />;
}

function renderExplore(opened: string[] = []) {
  installSampleTransport(async () => Response.json({ detail: "not_found" }, { status: 404 }), true);
  return render(
    <AppDataProvider>
      <LivingGraphProvider>
        <Shell route="library" roadmapHref="#roadmap" exploreAllowed>
          <Seed opened={opened} />
        </Shell>
      </LivingGraphProvider>
    </AppDataProvider>,
  );
}

const exploring = () => document.body.classList.contains("exploring");
const key = (k: string, target: EventTarget = window) => act(() => void target.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true })));

beforeEach(() => {
  if (typeof window.matchMedia !== "function")
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  if (typeof CSS === "undefined" || !CSS.escape) (globalThis as { CSS?: unknown }).CSS = { escape: (s: string) => s.replace(/"/g, '\\"') };
});
afterEach(() => {
  cleanup();
  document.body.className = "";
});

it("the topbar button and G turn explore mode on and off; Esc and Done leave it", async () => {
  renderExplore();
  const toggle = await screen.findByRole("button", { name: /Knowledge map/ });
  fireEvent.click(toggle);
  expect(exploring()).toBe(true);
  expect(document.body.classList.contains("building")).toBe(true); // the graph lights up
  expect(screen.getByRole("status").textContent).toMatch(/Drag to arrange · click a node to open it/);
  expect(document.getElementById("app")!.hasAttribute("inert")).toBe(true); // the page is out of reach
  key("g");
  expect(exploring()).toBe(false);
  expect(document.getElementById("app")!.hasAttribute("inert")).toBe(false);
  key("G");
  expect(exploring()).toBe(true);
  key("Escape");
  expect(exploring()).toBe(false);
  key("g");
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  expect(exploring()).toBe(false);
  expect(screen.queryByRole("status")).toBeNull();
});

it("G does nothing while typing, and the page keeps what was typed", async () => {
  renderExplore();
  await screen.findByRole("button", { name: /Knowledge map/ });
  const input = screen.getByLabelText("Page filter") as HTMLInputElement;
  fireEvent.change(input, { target: { value: "graphs" } });
  key("g", input);
  expect(exploring()).toBe(false);
  key("g");
  expect(exploring()).toBe(true);
  key("Escape");
  expect(screen.getByLabelText<HTMLInputElement>("Page filter").value).toBe("graphs");
});

it("Tab reaches every node, Enter opens its card, Esc returns to the node", async () => {
  const opened: string[] = [];
  renderExplore(opened);
  fireEvent.click(await screen.findByRole("button", { name: /Knowledge map/ }));
  const nodes = within(screen.getByRole("group", { name: "Graph nodes" }));
  expect(nodes.map((b) => b.getAttribute("aria-label"))).toEqual(["CS163", "Arrays, Available, Week 1 · concept", "Trees, Available, Week 1 · concept"]);
  const trees = nodes[2];
  act(() => trees.focus());
  fireEvent.click(trees); // Enter on a button
  const card = await screen.findByRole("dialog", { name: "Trees" });
  await waitFor(() => expect(document.activeElement?.textContent).toBe("Open stage"));
  expect(card.textContent).toContain("Week 1 · concept");
  key("Escape");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(trees);
  expect(exploring()).toBe(true);
  fireEvent.click(trees);
  fireEvent.click(await screen.findByRole("button", { name: "Open stage" }));
  // The action runs once explore mode has released focus (next task).
  await waitFor(() => expect(opened).toEqual(["b"]));
  expect(exploring()).toBe(false); // an action leaves explore mode
});

it("Done takes focus when explore mode opens, but not from a node or card the learner already reached", async () => {
  renderExplore();
  const toggle = await screen.findByRole("button", { name: /Knowledge map/ });
  fireEvent.click(toggle);
  await waitFor(() => expect(document.activeElement?.textContent).toBe("Done"));
  key("Escape");
  fireEvent.click(toggle);
  const trees = within(screen.getByRole("group", { name: "Graph nodes" }))[2];
  act(() => trees.focus()); // before Done's focus would land
  await act(() => new Promise((r) => setTimeout(r, 80)));
  expect(document.activeElement).toBe(trees);
  fireEvent.click(trees); // Enter on the node still opens its card
  expect(await screen.findByRole("dialog", { name: "Trees" })).toBeTruthy();
  await act(() => new Promise((r) => setTimeout(r, 80)));
  expect(document.activeElement?.textContent).toBe("Open stage");
});

function within(group: HTMLElement) {
  return [...group.querySelectorAll<HTMLButtonElement>("button")];
}
