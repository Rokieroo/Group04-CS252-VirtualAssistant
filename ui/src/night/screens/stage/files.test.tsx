// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { BackendError } from "../../../api/backend";
import { renderNight } from "../../test/renderNight";
import { formatUploadError, stageLabels, useLabels } from "./labels";
import { MyFiles } from "./MyFiles";
import { SourcePage } from "./SourcePage";
import { Sources } from "./Sources";
import type { StageSources } from "./useStageSources";

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});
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

it("accepts .txt, omits .md from accept, and maps unsupported file errors to sentences (no raw code)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const backend = await import("../../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-files");
    const uploads: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        const m = (init?.method ?? "GET").toUpperCase();
        if (p === "/me") return Response.json(ME);
        if (p === "/courses") return Response.json(COURSES);
        if (p.endsWith("/roadmaps")) return Response.json([]);
        if (p === "/roadmap-nodes/n1/materials" && m === "GET") return Response.json({ files: [] });
        if (p === "/courses/c1/sources" && m === "POST") {
          const file = (init?.body as FormData).get("file") as File;
          uploads.push(file.name);
          return Response.json({ file_name: file.name, pages: 1, status: "processed" }, { status: 201 });
        }
        if (p === "/courses/c1/sources" && m === "GET")
          return Response.json([{ id: "t1", file_name: "notes.txt", kind: "material", page: 1, text: "Hello" }]);
        if (p === "/roadmap-nodes/n1/materials" && m === "POST") return Response.json({ ok: true }, { status: 201 });
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    const { AppDataProvider } = await import("../../data/AppData");
    const { ToastProvider } = await import("../../ui/kit");
    const { MyFiles: LiveMyFiles } = await import("./MyFiles");
    render(
      <AppDataProvider>
        <ToastProvider>
          <LiveMyFiles nodeId="n1" />
        </ToastProvider>
      </AppDataProvider>,
    );
    const input = (await screen.findByLabelText("Choose files")) as HTMLInputElement;
    expect(input.accept).toContain(".txt");
    expect(input.accept).not.toContain(".md");

    // Wait until course loads so the picker is enabled
    await waitFor(() => expect((screen.getByRole("button", { name: "Choose files" }) as HTMLButtonElement).disabled).toBe(false));

    // .md is rejected client-side with a full sentence, never raw "not_pdf"
    fireEvent.change(input, { target: { files: [new File(["# hi"], "notes.md", { type: "text/markdown" })] } });
    const status = await screen.findByRole("status");
    await waitFor(() => expect(status.textContent).toContain("plain-text (.txt)"));
    expect(status.textContent).not.toContain("not_pdf");
    expect(uploads).toEqual([]);

    // .txt uploads cleanly
    fireEvent.change(input, { target: { files: [new File(["hello"], "notes.txt", { type: "text/plain" })] } });
    await waitFor(() => expect(uploads).toEqual(["notes.txt"]));
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Added 1 file to this stage."));
  } finally {
    vi.resetModules();
  }
});

it("warns when an uploaded photo returns scanned_pdf instead of showing plain Added 1 file with a green tick", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const backend = await import("../../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-scan");
    let attachedFiles: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        const m = (init?.method ?? "GET").toUpperCase();
        if (p === "/me") return Response.json(ME);
        if (p === "/courses") return Response.json(COURSES);
        if (p.endsWith("/roadmaps")) return Response.json([]);
        if (p === "/roadmap-nodes/n1/materials" && m === "GET") return Response.json({ files: attachedFiles });
        if (p === "/courses/c1/sources" && m === "POST") {
          attachedFiles = [{ file_name: "board.jpg", status: "attached", pages: [{ source_id: "img1", page: 1 }] }];
          return Response.json({ file_name: "board.jpg", pages: 1, status: "processed", warning: "scanned_pdf" }, { status: 201 });
        }
        if (p === "/courses/c1/sources" && m === "GET")
          return Response.json([{ id: "img1", file_name: "board.jpg", kind: "material", page: 1, text: "" }]);
        if (p === "/roadmap-nodes/n1/materials" && m === "POST") return Response.json({ ok: true }, { status: 201 });
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    const { AppDataProvider } = await import("../../data/AppData");
    const { ToastProvider } = await import("../../ui/kit");
    const { MyFiles: LiveMyFiles } = await import("./MyFiles");
    render(
      <AppDataProvider>
        <ToastProvider>
          <LiveMyFiles nodeId="n1" />
        </ToastProvider>
      </AppDataProvider>,
    );
    await waitFor(() => expect((screen.getByRole("button", { name: "Choose files" }) as HTMLButtonElement).disabled).toBe(false));
    const input = screen.getByLabelText("Choose files") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["img"], "board.jpg", { type: "image/jpeg" })] } });

    const matches = await screen.findAllByText(/Saved board\.jpg, but its text could not be read, so it will not be used for questions\./);
    expect(matches.length).toBeGreaterThan(0);
    expect(screen.queryByText("Added 1 file to this stage.")).toBeNull();
    const row = await screen.findByTestId("stage-file");
    expect(row.textContent).toContain("!");
    expect(row.textContent).not.toContain("✓");
  } finally {
    vi.resetModules();
  }
});

it("keeps the old version of a file when the learner says no to losing work on it (#626)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const backend = await import("../../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-kept");
    const posts: string[] = [];
    vi.stubGlobal("confirm", vi.fn(() => false));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        if (init?.method === "POST") posts.push(p);
        if (p === "/courses/c1/sources")
          return Response.json({ detail: { code: "upload_loses_work", answers: 1, stages: [] } }, { status: 409 });
        const answers: Record<string, unknown> = { "/me": ME, "/courses": COURSES, "/courses/c1/roadmaps": [], "/roadmap-nodes/n1/materials": { files: [] } };
        return p in answers ? Response.json(answers[p]) : Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    const { AppDataProvider } = await import("../../data/AppData");
    const { ToastProvider } = await import("../../ui/kit");
    const { MyFiles: LiveMyFiles } = await import("./MyFiles");
    render(
      <AppDataProvider>
        <ToastProvider>
          <LiveMyFiles nodeId="n1" />
        </ToastProvider>
      </AppDataProvider>,
    );
    await waitFor(() => expect((screen.getByRole("button", { name: "Choose files" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.change(screen.getByLabelText("Choose files"), { target: { files: [new File(["x"], "exam.txt", { type: "text/plain" })] } });
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Kept the old version of exam.txt."));
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("Replacing it loses: 1 saved answer."));
    expect(posts).toEqual(["/courses/c1/sources"]); // not sent again, nothing attached
  } finally {
    vi.resetModules();
  }
});

it("does not blame our 20 MB limit when the host refuses a smaller file (#634)", () => {
  const refused = new BackendError(413, "Request failed (413)");
  expect(formatUploadError(refused, "deck.pptx", stageLabels(false))).toBe("This server does not accept a file this large. Compress it or split it.");
  expect(formatUploadError(new BackendError(413, "file_too_large"), "deck.pptx", stageLabels(false))).toContain("20 MB");
});

it("sends Source Report to POST /roadmap-nodes/{node_id}/sources:feedback with reason and only shows toast on success", async () => {
  const calls: Call[] = [];
  let failReport = true;
  const replaced: string[] = [];
  const stageSources: StageSources = {
    loading: false,
    error: null,
    timedOut: false,
    items: [
      {
        key: "s:src-1",
        id: "src-1",
        sourceKey: "src-1",
        group: "verified",
        title: "Sorting guide",
        url: "https://example.edu/sort",
        domain: "example.edu",
        format: "article",
        fmt: "Article",
        minutes: 10,
        lang: "EN",
        score: 88,
        reason: "Covers merge sort",
        quote: "",
        institution: "MIT",
        license: "CC-BY",
        pages: [],
        sourceId: null,
        pinned: false,
      },
    ],
    ownCount: 0,
    searching: false,
    insufficient: false,
    takenDown: false,
    reload: () => {},
    searchAgain: async () => {},
    replace: (key) => replaced.push(key),
    setPinned: () => {},
  };

  renderNight(<Sources nodeId="n1" data={stageSources} onOpenSource={() => {}} onAddFiles={() => {}} />, {
    route: "stage",
    api: api(calls, (m, p) => {
      if (m === "POST" && p === "/roadmap-nodes/n1/sources:feedback") {
        return failReport ? Response.json({ detail: "server_down" }, { status: 500 }) : Response.json({ status: "ok", hidden: true });
      }
      return undefined;
    }),
  });

  // First click fails: must NOT show the "re-check" toast and must NOT hide the source.
  const reportBtn = await screen.findByRole("button", { name: "Report" });
  fireEvent.click(reportBtn);
  await waitFor(() => expect(calls.filter((c) => c.path === "/roadmap-nodes/n1/sources:feedback")).toHaveLength(1));
  expect(screen.queryByText("Thanks. We’ll re-check this source.")).toBeNull();
  expect(replaced).toEqual([]);

  // Second click succeeds: sends reason "report", shows toast, and hides the source.
  failReport = false;
  fireEvent.click(reportBtn);
  await waitFor(() => expect(screen.getByText("Thanks. We’ll re-check this source.")).toBeTruthy());
  expect(calls.filter((c) => c.path === "/roadmap-nodes/n1/sources:feedback")[1].body).toEqual({
    source_key: "src-1",
    helpful: false,
    reason: "report",
  });
  await waitFor(() => expect(replaced).toEqual(["s:src-1"]));
});

it("exports accurate practiceLine and AI checkLine labels in English and Vietnamese", async () => {
  function Probe() {
    const L = useLabels();
    return (
      <div>
        <p data-testid="p">{L.practiceLine}</p>
        <p data-testid="c">{L.checkLine}</p>
      </div>
    );
  }
  renderNight(<Probe />, { api: api([]) });
  expect(await screen.findByTestId("p")).toBeTruthy();
  expect(screen.getByTestId("p").textContent).toBe("Every item is copied from a cited source.");
  expect(screen.getByTestId("p").textContent).not.toContain("never writes");
  expect(screen.getByTestId("c").textContent).toBe("Questions are written by AI for this stage. Each one cites the page it is based on.");
  cleanup();

  renderNight(<Probe />, {
    api: api([], (_m, p) => (p === "/me" ? { ...ME, account_level: "k12" } : undefined)),
  });
  await waitFor(() => expect(screen.getByTestId("p").textContent).toBe("Mọi câu đều chép từ nguồn có trích dẫn."));
  expect(screen.getByTestId("c").textContent).toContain("AI");
});

it("warns with exact unreadable page/slide numbers for PPTX and DOCX uploads (#634)", async () => {
  vi.stubEnv("VITE_BACKEND_MODE", "api");
  vi.resetModules();
  try {
    const backend = await import("../../../api/backend");
    backend.installSampleTransport(undefined, false);
    backend.session.set("tok-pptx");
    let attachedFiles: unknown[] = [];
    let unread = [2, 4];
    let unchanged = false;
    let attached = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        const p = new URL(String(url), "http://x").pathname.split("/api/v1")[1] ?? "";
        const m = (init?.method ?? "GET").toUpperCase();
        if (p === "/me") return Response.json(ME);
        if (p === "/courses") return Response.json(COURSES);
        if (p.endsWith("/roadmaps")) return Response.json([]);
        if (p === "/roadmap-nodes/n1/materials" && m === "GET") return Response.json({ files: attachedFiles });
        if (p === "/courses/c1/sources" && m === "POST") {
          attachedFiles = [
            { file_name: "slides.pptx", status: "attached", pages: [{ source_id: "s1", page: 1 }] },
          ];
          return Response.json(
            {
              file_name: "slides.pptx",
              pages: 4,
              status: "processed",
              warning: unread.length ? "unreadable_pages" : null,
              unreadable_pages: unread,
              unchanged,
            },
            { status: 201 },
          );
        }
        if (p === "/courses/c1/sources" && m === "GET") {
          return Response.json([{ id: "s1", file_name: "slides.pptx", kind: "material", page: 1, text: "Slide 1" }]);
        }
        if (p === "/roadmap-nodes/n1/materials" && m === "POST") {
          attached++;
          return Response.json({ ok: true }, { status: 201 });
        }
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );
    const { AppDataProvider } = await import("../../data/AppData");
    const { ToastProvider } = await import("../../ui/kit");
    const { MyFiles: LiveMyFiles } = await import("./MyFiles");
    render(
      <AppDataProvider>
        <ToastProvider>
          <LiveMyFiles nodeId="n1" />
        </ToastProvider>
      </AppDataProvider>,
    );
    await waitFor(() => expect((screen.getByRole("button", { name: "Choose files" }) as HTMLButtonElement).disabled).toBe(false));
    const input = screen.getByLabelText("Choose files") as HTMLInputElement;
    const file = new File([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], "slides.pptx", {
      type: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    });
    fireEvent.change(input, { target: { files: [file] } });
    const warn = await screen.findByTestId("unreadable-warning");
    // Two of four slides: the other two are still used, so the file is not called unreadable.
    expect(warn.textContent).toContain(
      "Saved, but these pages have no readable text and will not be used for questions: slides.pptx (p.2, 4).",
    );
    // A version that can be read replaces it: the warning goes.
    unread = [];
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(screen.queryByTestId("unreadable-warning")).toBeNull());
    // The same file once more: its pages on this stage are left as they are.
    unchanged = true;
    const before = attached;
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Nothing new in slides.pptx"));
    expect(attached).toBe(before);
  } finally {
    vi.resetModules();
  }
});
