// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { renderNight } from "../../test/renderNight";
import { MyFiles } from "./MyFiles";
import { SourcePage } from "./SourcePage";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

const ME = { id: "u1", name: "A", timezone: "UTC", account_level: "university" };
const COURSES = [{ id: "c1", title: "Data Structures", code: "CS163" }];
const PAGES = [
  { id: "p2", file_name: "Week06.pdf", kind: "material", page: 2, text: "The load factor is n/m." },
  { id: "p1", file_name: "Week06.pdf", kind: "material", page: 1, text: "Hashing, part one." },
  { id: "q1", file_name: "Other.pdf", kind: "material", page: 1, text: "Not this file." },
];
type Call = { method: string; path: string; body: unknown };
const api =
  (calls: Call[], extra: (m: string, p: string) => unknown = () => undefined) =>
  (method: string, path: string, body: unknown) => {
    calls.push({ method, path, body });
    const out = extra(method, path);
    if (out !== undefined) return out;
    if (path === "/me") return ME;
    if (path === "/courses") return COURSES;
    if (path.endsWith("/roadmaps")) return [];
    if (path === "/courses/c1/sources") return PAGES;
    return undefined;
  };

it("opens a cited page of the learner's file, marks the quote and pages through that file only", async () => {
  const read: string[] = [];
  renderNight(<SourcePage courseId="c1" source={{ sourceId: "p2", page: 2, label: "Week 6 slides", quote: "load factor" }} onClose={() => {}} onRead={(id) => read.push(id)} />, {
    route: "stage",
    api: api([]),
  });
  const dialog = await screen.findByRole("dialog", { name: "Week06.pdf · p.2" });
  expect(within(dialog).getByText("load factor").tagName).toBe("MARK");
  expect(within(dialog).getByText("2 / 2")).toBeTruthy();
  fireEvent.click(within(dialog).getByRole("button", { name: /Back/ }));
  expect(await within(dialog).findByText("Hashing, part one.")).toBeTruthy();
  expect(within(dialog).queryByText(/Not this file/)).toBeNull();
  // Every page actually shown is reported once, in order (the Library records each open).
  await waitFor(() => expect(read).toEqual(["p2", "p1"]));
});

it("says a cited page is gone and still shows its quote", async () => {
  renderNight(<SourcePage courseId="c1" source={{ sourceId: "gone", label: "Week 9 slides", quote: "B-trees split" }} onClose={() => {}} />, { route: "stage", api: api([]) });
  expect(await screen.findByText("This source page could not be found.")).toBeTruthy();
  expect(screen.getByText("“B-trees split”")).toBeTruthy();
});

it("shows missing-page alert when the requested page number is absent instead of falling back to page 1", async () => {
  const read: string[] = [];
  renderNight(<SourcePage courseId="c1" source={{ sourceId: "p1", page: 99, label: "Week 6 slides · p.99" }} onClose={() => {}} onRead={(id) => read.push(id)} />, {
    route: "stage",
    api: api([]),
  });
  expect(await screen.findByText("This source page could not be found.")).toBeTruthy();
  expect(screen.queryByText("Hashing, part one.")).toBeNull();
  expect(screen.queryByText("1 / 2")).toBeNull();
  expect(read).toEqual([]);
});

it("shows an empty-text note when the displayed source page has only whitespace", async () => {
  renderNight(<SourcePage courseId="c1" source={{ sourceId: "blank", page: 1, label: "Scan · p.1" }} onClose={() => {}} />, {
    route: "stage",
    api: api([], (_m, p) => (p === "/courses/c1/sources" ? [{ id: "blank", file_name: "Scan.pdf", kind: "material", page: 1, text: "   \n " }] : undefined)),
  });
  expect(await screen.findByText("No extracted text on this page yet.")).toBeTruthy();
  expect(document.querySelector(".st-page")).toBeNull();
});

it("shows a catalog quote without reading the learner's files", async () => {
  const calls: Call[] = [];
  renderNight(<SourcePage source={{ label: "CLRS ch. 11", quote: "Open addressing" }} onClose={() => {}} />, { route: "stage", api: api(calls) });
  expect(await screen.findByText("“Open addressing”")).toBeTruthy();
  expect(calls.some((c) => c.path.endsWith("/sources"))).toBe(false);
});

it("lists a stage's files, attaches a suggested one and removes an attached one", async () => {
  const calls: Call[] = [];
  let files = [
    { file_name: "Week06.pdf", status: "attached", pages: [{ source_id: "p1", page: 1 }, { source_id: "p2", page: 2 }] },
    { file_name: "Lab3.pdf", status: "suggested", pages: [{ source_id: "l1", page: 4 }] },
  ];
  const counts: number[] = [];
  renderNight(<MyFiles nodeId="n1" onCount={(n) => counts.push(n)} />, {
    route: "stage",
    api: api(calls, (m, p) => {
      if (p === "/roadmap-nodes/n1/materials") return { files };
      if (m === "PUT" && p.startsWith("/roadmap-nodes/n1/materials/")) return new Response(null, { status: 204 });
      return undefined;
    }),
  });
  expect(await screen.findByText("Does Lab3.pdf belong to this stage?")).toBeTruthy();
  expect(screen.getByTestId("stage-file").textContent).toContain("Week06.pdf · p.1–2");
  // The badge counts attached and suggested files alike (#531).
  expect(counts).toContain(2);

  files = [{ ...files[0] }, { ...files[1], status: "attached" }];
  fireEvent.click(screen.getByRole("button", { name: "Attach" }));
  await waitFor(() => expect(screen.getAllByTestId("stage-file")).toHaveLength(2));
  expect(calls.filter((c) => c.method === "PUT").map((c) => [c.path, c.body])).toEqual([["/roadmap-nodes/n1/materials/l1", { attached: true }]]);

  files = [files[1]];
  fireEvent.click(screen.getAllByRole("button", { name: "Remove" })[0]);
  await waitFor(() => expect(screen.getAllByTestId("stage-file")).toHaveLength(1));
  expect(calls.filter((c) => c.method === "PUT").slice(1).map((c) => c.path)).toEqual(["/roadmap-nodes/n1/materials/p1", "/roadmap-nodes/n1/materials/p2"]);
});

it("offers a retry when a stage's files cannot be read", async () => {
  let fail = true;
  renderNight(<MyFiles nodeId="n1" />, {
    route: "stage",
    api: api([], (_m, p) => (p === "/roadmap-nodes/n1/materials" ? (fail ? new Response(JSON.stringify({ detail: "boom" }), { status: 500 }) : { files: [] }) : undefined)),
  });
  const retry = await screen.findByRole("button", { name: "Retry" });
  fail = false;
  fireEvent.click(retry);
  expect(await screen.findByText("No files for this stage yet.")).toBeTruthy();
});
