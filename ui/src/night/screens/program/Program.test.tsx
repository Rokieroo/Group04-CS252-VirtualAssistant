// @vitest-environment jsdom
import { useState } from "react";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { SESSION_ENDED } from "../../../api/backend";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useLivingGraph } from "../../graph/LivingGraph";
import type { GraphEngine } from "../../graph/engine";
import { renderNight } from "../../test/renderNight";
import { blockers, courseState, dropKind, groupByTier, guessKind, matsFromSources } from "./model";
import Program from "./Program";
import type { ProgramMap } from "./programApi";

afterEach(cleanup);
beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  window.location.hash = "#program";
});

const MAP: ProgramMap = {
  track: "it_cs",
  up_next: null,
  term_progress_pct: 40,
  tiers: [
    { tier: 1, label: "Foundation" },
    { tier: 2, label: "Core" },
    { tier: 3, label: "Advanced" },
  ],
  courses: [
    { id: "crs_d", roadmap_id: null, code: "D401", title: "Databases", tier: 3, status: "locked", progress_pct: 0, origin: "curriculum_seed" },
    { id: "crs_a", roadmap_id: "rm_a", code: "A101", title: "Intro to Programming", tier: 1, status: "in_progress", progress_pct: 60, origin: "syllabus_import" },
    { id: "crs_b", roadmap_id: null, code: "B201", title: "Data Structures", tier: 2, status: "available", progress_pct: 0, origin: "syllabus_import" },
    { id: "crs_c", roadmap_id: null, code: "C202", title: "Discrete Maths", tier: 2, status: "available", progress_pct: 0, origin: "curriculum_seed" },
  ],
  edges: [
    { parent_course_id: "crs_a", child_course_id: "crs_d", origin: "curriculum_seed", reason: "Queries need loops and functions." },
  ],
};

const SOURCES: Record<string, unknown[]> = {
  crs_a: [{ id: "s1", file_name: "A101_syllabus.pdf", page: 1, kind: "syllabus" }],
  crs_b: [{ id: "s2", file_name: "B201_outline.pdf", page: 1, kind: "syllabus" }],
  crs_c: [],
  crs_d: [],
};

const PARSE = {
  parsed: { course: {}, outcomes: [], weeks: [{ week: 1, topics: ["Sets"], source_page: 1 }], assessments: [], textbooks: [] },
  warnings: [],
  pages: 1,
  file_name: "C202_syllabus.pdf",
  status: "draft",
  source_pages: { 1: "Sets" },
};

function api(calls: string[], user = { name: "Minh Anh", account_level: "university" }) {
  return (method: string, path: string) => {
    calls.push(`${method} ${path}`);
    if (path === "/me") return user;
    if (path === "/courses") return [];
    if (path === "/program-map") return MAP;
    const src = path.match(/^\/courses\/([^/]+)\/sources$/);
    if (src && method === "GET") return SOURCES[src[1]] ?? [];
    if (src && method === "POST") return Response.json({ file_name: path.includes("crs_c") ? "C202_file.pdf" : "x.pdf", pages: 1, status: "processed" }, { status: 201 });
    if (/syllabus:parse$/.test(path)) return PARSE;
    if (path === "/roadmaps/rm_a/graph")
      return { nodes: [{ id: "n1", type: "topic", title: "Loops", status: "available" }], edges: [] };
    return undefined;
  };
}

let engineRef: GraphEngine | null = null;
function Probe() {
  engineRef = useLivingGraph().engine;
  return null;
}

const ID: Record<string, string> = { A101: "crs_a", B201: "crs_b", C202: "crs_c", D401: "crs_d" };
const card = (code: string) => {
  const el = document.querySelector<HTMLElement>(`article[data-course="${ID[code]}"]`);
  if (!el) throw new Error(`no card ${code}`);
  return el;
};

describe("model", () => {
  it("groups courses by tier, lowest tier first", () => {
    const g = groupByTier(MAP);
    expect(g.map((t) => [t.tier, t.label, t.courses.map((c) => c.code)])).toEqual([
      [1, "Foundation", ["A101"]],
      [2, "Core", ["B201", "C202"]],
      [3, "Advanced", ["D401"]],
    ]);
    expect(groupByTier({ tiers: [], courses: MAP.courses }, true)[0].label).toBe("Nền tảng");
    expect(groupByTier(MAP, true).map((t) => t.label)).toEqual(["Nền tảng", "Cốt lõi", "Chuyên sâu"]);
    expect(groupByTier({ ...MAP, tiers: [{ tier: 1, label: "Toán 11" }] }, true)[0].label).toBe("Toán 11");
  });

  it("derives needs / ready / built and who blocks a locked course", () => {
    expect(courseState(MAP.courses[1])).toBe("built");
    expect(courseState(MAP.courses[2], matsFromSources(SOURCES.crs_b as never))).toBe("ready");
    expect(courseState(MAP.courses[3], matsFromSources([]))).toBe("needs");
    expect(blockers(MAP.courses[0], MAP).map((c) => c.code)).toEqual(["A101"]);
  });

  it("routes a dropped file without a hint to the syllabus only when the course can take one", () => {
    expect(dropKind("CS202_syllabus.pdf", true)).toBe("syllabus");
    expect(dropKind("CS202_slides.pdf")).toBe("slides");
    expect(dropKind("CS202.pdf")).toBe("syllabus");
    // A course that already has its syllabus keeps it; images can never be a syllabus.
    expect(dropKind("CS202_notes.pdf", true)).toBe("other");
    expect(dropKind("CS202_board.png")).toBe("other");
    expect(dropKind("CS202_Đề cương.docx", true)).toBe("syllabus");
  });

  it("classifies Chapter PDFs as slides, accented Vietnamese textbooks as book, and honors API material_kind (#531)", () => {
    expect(guessKind("Chapter 1.pdf")).toBe("slides");
    expect(guessKind("Chapter3.pdf")).toBe("slides");
    expect(guessKind("[1] Giáo trình vtp1-2023-Sep-Date9.pdf")).toBe("book");
    expect(guessKind("Đề thi giữa kỳ.pdf")).toBe("exams");
    expect(guessKind("CS202_midterm.pdf")).toBe("exams");
    expect(guessKind("Toan11_SGK.pdf")).toBe("book");
    expect(guessKind("example.pdf")).toBeNull();

    const mats = matsFromSources([
      { id: "1", file_name: "Chapter 2.pdf", page: 1, kind: "material" },
      { id: "2", file_name: "[1] Giáo trình vtp1-2023-Sep-Date9.pdf", page: 1, kind: "material" },
      { id: "3", file_name: "Course syllabus_APCS_MTH251_HK1.2526.docx", page: 1, kind: "material" },
      { id: "4", file_name: "CustomNotes.pdf", page: 1, kind: "material", material_kind: "past_exam" },
    ]);
    expect(mats.files).toEqual([
      { name: "Chapter 2.pdf", kind: "slides" },
      { name: "[1] Giáo trình vtp1-2023-Sep-Date9.pdf", kind: "book" },
      { name: "Course syllabus_APCS_MTH251_HK1.2526.docx", kind: null },
      { name: "CustomNotes.pdf", kind: "exams" },
    ]);
    expect(mats.syllabusMaterial).toBe("Course syllabus_APCS_MTH251_HK1.2526.docx");
  });
});

describe("Program screen", () => {
  it("shows tiers, card states, progress, locks and edge reasons", async () => {
    renderNight(<Program />, { route: "program", api: api([]) });
    expect(await screen.findByRole("heading", { name: /Tier 1 · Foundation/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Tier 2 · Core/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Tier 3 · Advanced/ })).toBeTruthy();
    expect(screen.getByText("40%")).toBeTruthy();

    await waitFor(() => expect(within(card("B201")).getByText("Syllabus added")).toBeTruthy());
    expect(within(card("A101")).getByText("Mapped")).toBeTruthy();
    expect(within(card("A101")).getByText("60% done")).toBeTruthy();
    expect(within(card("C202")).getByText("Needs materials")).toBeTruthy();
    expect(within(card("D401")).getByText(/Locked · take A101 first/)).toBeTruthy();
    expect(screen.getByLabelText("A101: Queries need loops and functions.")).toBeTruthy();
  });

  it("marks an AI-drafted course as an unverified draft (#588)", async () => {
    const plain = api([]);
    const map = { ...MAP, courses: MAP.courses.map((c) => (c.id === "crs_c" ? { ...c, origin: "ai_draft" } : c)) };
    renderNight(<Program />, { route: "program", api: (m, p) => (p === "/program-map" ? map : plain(m, p)) });
    await screen.findByRole("heading", { name: /Tier 2 · Core/ });
    expect(within(card("C202")).getByText(/AI draft, unverified/)).toBeTruthy();
    expect(within(card("B201")).queryByText(/AI draft/)).toBeNull();
  });

  it("opens a mapped course on its roadmap", async () => {
    renderNight(<Program />, { route: "program", api: api([]) });
    await screen.findByRole("heading", { name: /Tier 1/ });
    fireEvent.click(within(card("A101")).getByRole("button", { name: "Open roadmap · A101" }));
    await waitFor(() => expect(window.location.hash).toBe("#roadmap"));
  });

  it("adds a syllabus and slides inline, turning the course ready", async () => {
    const calls: string[] = [];
    renderNight(<Program />, { route: "program", api: api(calls) });
    await screen.findByRole("heading", { name: /Tier 2 · Core/ });
    await waitFor(() => expect(within(card("C202")).getByText("Needs materials")).toBeTruthy());

    const syllabus = new File(["x"], "C202_syllabus.pdf", { type: "application/pdf" });
    fireEvent.change(await screen.findByTestId("file-crs_c-syllabus"), { target: { files: [syllabus] } });
    await waitFor(() => expect(within(card("C202")).getByText("Syllabus added")).toBeTruthy());
    expect(calls).toContain("POST /courses/crs_c/sources");
    expect(calls).toContain("POST /courses/crs_c/syllabus:parse");
    expect(within(card("C202")).getByRole("button", { name: "Build roadmap · C202" })).toBeTruthy();

    const slides = new File(["x"], "week1.pptx");
    fireEvent.change(screen.getByTestId("file-crs_c-slides"), { target: { files: [slides] } });
    await waitFor(() => expect(within(card("C202")).getByText("C202_file.pdf")).toBeTruthy());
    expect(calls.filter((c) => c === "POST /courses/crs_c/sources")).toHaveLength(2);
  });

  it("focuses the course node on the background graph on hover and keyboard focus", async () => {
    renderNight(
      <>
        <Program />
        <Probe />
      </>,
      { route: "program", api: api([]) },
    );
    await screen.findByRole("heading", { name: /Tier 1/ });
    fireEvent.mouseEnter(card("B201"));
    expect(engineRef?.focusId).toBe("c:crs_b");
    fireEvent.mouseLeave(card("B201"));
    expect(engineRef?.focusId).toBeNull();
    fireEvent.focus(within(card("A101")).getByRole("button", { name: /Open roadmap/ }));
    expect(engineRef?.focusId).toBe("c:crs_a");
  });

  it("uses Vietnamese labels for K-12 learners", async () => {
    renderNight(<Program />, { route: "program", api: api([], { name: "Lan", account_level: "k12" }) });
    // The track's English tier names are shown in Vietnamese too.
    expect(await screen.findByRole("heading", { name: /Tầng 1 · Nền tảng/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Tầng 3 · Chuyên sâu/ })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "Lộ trình của bạn" })).toBeTruthy();
  });

  it("keeps a draft with blocking warnings for the review page and opens it for that course", async () => {
    const calls: string[] = [];
    const base = api(calls);
    renderNight(<Program />, {
      route: "program",
      api: (m, p) => (/syllabus:parse$/.test(p) ? { ...PARSE, parsed: { ...PARSE.parsed, weeks: [] }, file_name: "B201_outline.pdf" } : base(m, p)),
    });
    await screen.findByRole("heading", { name: /Tier 2 · Core/ });
    const build = await within(card("B201")).findByRole("button", { name: "Build roadmap · B201" });
    fireEvent.click(build);
    await waitFor(() => expect(window.location.hash).toBe("#syllabus/crs_b"));
    const kept = JSON.parse(sessionStorage.getItem("pathly.syllabusDraft.crs_b") ?? "null");
    expect(kept?.file_name).toBe("B201_outline.pdf");
    expect(calls).not.toContain("POST /courses/crs_b/syllabus");
  });

  it("builds from a syllabus uploaded now, not an older confirmed one, and keeps Build disabled while mapping", async () => {
    const calls: string[] = [];
    const generateBodies: unknown[] = [];
    const base = api(calls);
    renderNight(<Program />, {
      route: "program",
      api: (m, p, body) => {
        if (p.startsWith("/courses/crs_c/syllabus") || p.includes("rm_c") || p.includes("roadmap:generate")) calls.push(`${m} ${p}`);
        if (m === "POST" && p === "/courses/crs_c/syllabus") return Response.json({ id: "syl_new" }, { status: 201 });
        if (p === "/courses/crs_c/syllabus") return { id: "syl_old" };
        if (p === "/courses/crs_c/roadmap:generate") {
          generateBodies.push(body);
          return Response.json({ id: "rm_c", course_id: "crs_c", nodes: [] }, { status: 201 });
        }
        if (p === "/roadmaps/rm_c/edges") return [];
        return base(m, p);
      },
    });
    await screen.findByRole("heading", { name: /Tier 2 · Core/ });
    await waitFor(() => expect(within(card("C202")).getByText("Needs materials")).toBeTruthy());
    fireEvent.change(await screen.findByTestId("file-crs_c-syllabus"), { target: { files: [new File(["x"], "C202_syllabus.pdf")] } });
    await waitFor(() => expect(within(card("C202")).getByText("Syllabus added")).toBeTruthy());
    // "Review syllabus" opens #syllabus/<id>, which reads the draft from this tab.
    expect(sessionStorage.getItem("pathly.syllabusDraft.crs_c")).not.toBeNull();
    fireEvent.click(within(card("C202")).getByRole("button", { name: "Build roadmap · C202" }));
    await waitFor(() => expect(calls).toContain("POST /courses/crs_c/roadmap:generate"));
    expect(calls).toContain("POST /courses/crs_c/syllabus");
    expect(calls).not.toContain("GET /courses/crs_c/syllabus");
    // Generation uses the syllabus confirmed just now, never the older one.
    expect(generateBodies).toEqual([expect.objectContaining({ syllabus_id: "syl_new" })]);
    await screen.findByRole("button", { name: "Skip animation" });
    // The roadmap is committed: Build is gone for good (no second generate), Open roadmap replaces it.
    expect(within(card("C202")).queryByRole("button", { name: /^Build(ing)? .*C202/ })).toBeNull();
    expect(within(card("C202")).getByRole("button", { name: "Open roadmap · C202" })).toBeTruthy();
  });

  it("a Build whose reply was lost checks the server before offering Build again", async () => {
    const calls: string[] = [];
    let listOk = false;
    let committed = false;
    const base = api(calls);
    renderNight(<Program />, {
      route: "program",
      api: (m, p) => {
        if (p.startsWith("/courses/crs_c/") && p !== "/courses/crs_c/sources") calls.push(`${m} ${p}`);
        if (m === "POST" && p === "/courses/crs_c/syllabus") return Response.json({ id: "syl_new" }, { status: 201 });
        if (p === "/courses/crs_c/roadmap:generate") {
          // The server commits the roadmap, but the reply never arrives.
          committed = true;
          return Response.json({ detail: "gateway_timeout" }, { status: 504 });
        }
        if (p === "/courses/crs_c/roadmaps")
          return listOk ? (committed ? [{ id: "rm_c", created_at: "2026-12-11T00:00:00Z" }] : []) : Response.json({ detail: "down" }, { status: 503 });
        return base(m, p);
      },
    });
    await screen.findByRole("heading", { name: /Tier 2 · Core/ });
    await waitFor(() => expect(within(card("C202")).getByText("Needs materials")).toBeTruthy());
    fireEvent.change(await screen.findByTestId("file-crs_c-syllabus"), { target: { files: [new File(["x"], "C202_syllabus.pdf")] } });
    await waitFor(() => expect(within(card("C202")).getByText("Syllabus added")).toBeTruthy());
    fireEvent.click(within(card("C202")).getByRole("button", { name: "Build roadmap · C202" }));
    // The list can't be read either: Build stays, but it checks first and says so.
    await waitFor(() => expect(within(card("C202")).getByRole("alert").textContent).toMatch(/checks again first/));
    expect(calls.filter((c) => c === "POST /courses/crs_c/roadmap:generate")).toHaveLength(1);
    listOk = true;
    fireEvent.click(within(card("C202")).getByRole("button", { name: "Build roadmap · C202" }));
    // The check finds the committed roadmap: no second generate, the card opens it instead.
    await waitFor(() => expect(within(card("C202")).getByRole("button", { name: "Open roadmap · C202" })).toBeTruthy());
    expect(calls.filter((c) => c === "POST /courses/crs_c/roadmap:generate")).toHaveLength(1);
  });

  it("a syllabus upload or Build that finishes after sign-out keeps no draft and opens nothing", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let parses = 0;
    const base = api([]);
    renderNight(<Program />, {
      route: "program",
      api: async (m, p) => {
        if (/syllabus:parse$/.test(p)) {
          parses++;
          await gate;
          // Blocking warnings, so a Build would keep the draft and open the review page.
          return { ...PARSE, parsed: { ...PARSE.parsed, weeks: [] } };
        }
        return base(m, p);
      },
    });
    await screen.findByRole("heading", { name: /Tier 2 · Core/ });
    await waitFor(() => expect(within(card("C202")).getByText("Needs materials")).toBeTruthy());
    fireEvent.change(await screen.findByTestId("file-crs_c-syllabus"), { target: { files: [new File(["x"], "C202_syllabus.pdf")] } });
    fireEvent.click(await within(card("B201")).findByRole("button", { name: "Build roadmap · B201" }));
    await waitFor(() => expect(parses).toBe(2));
    act(() => void window.dispatchEvent(new Event(SESSION_ENDED)));
    await act(async () => {
      release();
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(sessionStorage.getItem("pathly.syllabusDraft.crs_c")).toBeNull();
    expect(sessionStorage.getItem("pathly.syllabusDraft.crs_b")).toBeNull();
    expect(window.location.hash).toBe("#program");
  });

  it("shows a syllabus uploaded as material in the Syllabus row on a built course and sends material_kind on upload (#531)", async () => {
    const uploads: { kind: unknown; material_kind: unknown }[] = [];
    const base = api([]);
    renderNight(<Program />, {
      route: "program",
      api: (m, p, b) => {
        if (m === "GET" && p === "/courses/crs_a/sources") {
          return [{ id: "m1", file_name: "Course syllabus_APCS_MTH251_HK1.2526.docx", page: 1, kind: "material" }];
        }
        if (m === "POST" && p === "/courses/crs_a/sources" && b instanceof FormData) {
          uploads.push({ kind: b.get("kind"), material_kind: b.get("material_kind") });
          return Response.json({ file_name: "Chapter 1.pdf", pages: 2, status: "processed", material_kind: "slides", warning: "unreadable_pages", unreadable_pages: [2] }, { status: 201 });
        }
        return base(m, p);
      },
    });
    await waitFor(() => expect(within(card("A101")).getByText("Course syllabus_APCS_MTH251_HK1.2526.docx")).toBeTruthy());
    expect(within(card("A101")).queryByText("Other files")).toBeNull();

    const slides = new File(["x"], "Chapter 1.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByTestId("file-crs_a-slides"), { target: { files: [slides] } });
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(uploads[0]).toEqual({ kind: null, material_kind: "slides" });
    await waitFor(() => expect(within(card("A101")).getByText("Chapter 1.pdf")).toBeTruthy());
    expect((await within(card("A101")).findByRole("alert")).textContent).toContain("Chapter 1.pdf (p.2)"); // #634
  });

  it("accepts .txt in the bulk dropzone and maps unsupported .md uploads to a readable error (Bug 6)", async () => {
    const calls: string[] = [];
    const base = api(calls);
    renderNight(<Program />, {
      route: "program",
      api: (m, p) => {
        if (m === "POST" && p === "/courses/crs_a/sources")
          return Response.json({ file_name: "A101_notes.txt", pages: 1, status: "processed" }, { status: 201 });
        return base(m, p);
      },
    });
    await screen.findByRole("heading", { name: /Tier 1/ });
    const bulk = screen.getByTestId("program-files") as HTMLInputElement;
    expect(bulk.accept).toContain(".txt");
    expect(bulk.accept).not.toContain(".md");

    fireEvent.change(bulk, { target: { files: [new File(["hello"], "A101_notes.txt", { type: "text/plain" })] } });
    await waitFor(() => expect(within(card("A101")).getByText("A101_notes.txt")).toBeTruthy());

    fireEvent.change(bulk, { target: { files: [new File(["# md"], "A101_readme.md", { type: "text/markdown" })] } });
    const alert = await within(card("A101")).findByRole("alert");
    expect(alert.textContent).toContain(".txt");
    expect(alert.textContent).not.toContain("not_pdf");
  });

  it("does not start the genesis overlay or hijack the screen when #program unmounts mid-build", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let courseLoads = 0;
    let hide!: () => void;
    function Host() {
      const [on, setOn] = useState(true);
      hide = () => setOn(false);
      return on ? <Program /> : null;
    }
    const base = api([]);
    renderNight(<Host />, {
      route: "program",
      api: (m, p) => {
        if (m === "GET" && p === "/courses") {
          courseLoads++;
          return [];
        }
        if (m === "POST" && p === "/courses/crs_c/syllabus") return Response.json({ id: "syl_new" }, { status: 201 });
        if (m === "POST" && p === "/courses/crs_c/roadmap:generate")
          return gate.then(() =>
            Response.json({ id: "rm_c", course_id: "crs_c", nodes: [{ id: "t1", type: "topic", title: "Sets", week: 1 }] }, { status: 201 }),
          );
        if (p === "/roadmaps/rm_c/edges") return [];
        return base(m, p);
      },
    });
    await screen.findByRole("heading", { name: /Tier 2 · Core/ });
    await waitFor(() => expect(within(card("C202")).getByText("Needs materials")).toBeTruthy());
    fireEvent.change(await screen.findByTestId("file-crs_c-syllabus"), { target: { files: [new File(["x"], "C202_syllabus.pdf")] } });
    await waitFor(() => expect(within(card("C202")).getByText("Syllabus added")).toBeTruthy());
    fireEvent.click(within(card("C202")).getByRole("button", { name: "Build roadmap · C202" }));

    const before = courseLoads;
    window.location.hash = "#library";
    act(() => hide());
    act(() => release());
    await waitFor(() => expect(courseLoads).toBeGreaterThan(before));
    expect(document.body.classList.contains("building")).toBe(false);
    expect(screen.queryByRole("button", { name: "Skip animation" })).toBeNull();
    expect(window.location.hash).toBe("#library");
  });
});
