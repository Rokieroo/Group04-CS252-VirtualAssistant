// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BackendError, call, installSampleTransport, session } from "../../../api/backend";
import type { SyllabusDraft } from "../../../api/core";
import type { Course } from "../../data/AppData";
import snapshot from "../../../demo-data/course.json";
import fileNames from "../../../../../tests/fixtures/course_naming.json";
import { buildKey, forgetBuildKey, generateRoadmap } from "../../data/generate";
import { draftKey, dropDraft, keepDraft, readDraft } from "./drafts";
import {
  bindSession,
  courseNaming,
  describeProblem,
  detectKind,
  detectLevelMismatch,
  detectTextKind,
  findSameCourse,
  runCoursePipeline,
  runCurriculumPipeline,
  sameInput,
  SessionChanged,
} from "./pipeline";

const DRAFT = { id: "", course_id: "c9", weeks: [], outcomes: [], assessments: [], warnings: [] } as unknown as SyllabusDraft;

let posts: string[] = [];
beforeEach(() => {
  posts = [];
  sessionStorage.clear();
  installSampleTransport(async (url, init = {}) => {
    const path = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    if ((init.method || "GET").toUpperCase() === "POST") posts.push(path);
    if (path === "/program-map:import") return Response.json({ courses: [{ id: "c1", title: "A" }], edges: [] });
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);
});
afterEach(() => {
  vi.restoreAllMocks();
  installSampleTransport();
  session.clear();
  dropDraft("c9");
});

it.each([false, true])("does not blame the 20 MB limit for a small file that unpacks too large (#640, vi=%s)", (vi) => {
  const file = new File(["x"], "curriculum.docx");
  const problem = describeProblem(new BackendError(413, "document_too_large"), { vi, file, curriculum: true });
  expect(problem.kind).toBe("text");
  expect(problem.title + problem.detail).not.toMatch(/MB/);
});

it.each([false, true])("names 20 MB only when that is the limit that was met (#634, vi=%s)", (vi) => {
  const file = new File(["x"], "syllabus.pdf");
  const title = (code: string) => describeProblem(new BackendError(413, code), { vi, file }).title;
  expect(title("file_too_large")).toContain("20 MB");
  expect(title("refused_size")).not.toMatch(/MB/);
});

describe("curriculum import", () => {
  it("refuses text over the limit instead of sending only its start", async () => {
    const big = "CS101 Intro\n".repeat(20000); // 240,000 characters
    const err = await runCurriculumPipeline(new File([big], "curriculum.txt", { type: "text/plain" }), { level: "university" }, () => {}).catch((e) => e);
    expect(err.code).toBe("curriculum_too_long");
    expect(describeProblem(err, { curriculum: true }).title).toMatch(/200,000 characters/);
    expect(posts).toEqual([]);
  });

  it("does not count accents stored apart from their letters toward the limit (#638)", async () => {
    const split = "Đại số tuyến tính\n".repeat(10000).normalize("NFD"); // 180,000 characters once joined
    expect(split.length).toBeGreaterThan(200000);
    await runCurriculumPipeline(new File([split], "curriculum.txt", { type: "text/plain" }), { level: "university" }, () => {});
    expect(posts).toEqual(["/program-map:import"]);
  });

  it("sends nothing once the session that started it has ended", async () => {
    const guard = bindSession(() => false);
    const err = await runCurriculumPipeline("CS101 Intro\nCS102 Next", { level: "university", guard }, () => {}).catch((e) => e);
    expect(err).toBeInstanceOf(SessionChanged);
    expect(posts).toEqual([]);
  });

  it("imports under the session that started it", async () => {
    const out = await runCurriculumPipeline("CS101 Intro\nCS102 Next", { level: "university", guard: bindSession() }, () => {});
    expect(out.map.courses).toHaveLength(1);
    expect(posts).toEqual(["/program-map:import"]);
  });

  it("notices a bearer token change after the run started", () => {
    installSampleTransport(undefined, false);
    session.set("token-a");
    const guard = bindSession();
    expect(guard.ok()).toBe(true);
    session.set("token-b");
    expect(guard.ok()).toBe(false);
    expect(() => guard.check()).toThrow(SessionChanged);
  });
});

describe("kept drafts", () => {
  it("keeps the draft in memory when session storage is full", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("full", "QuotaExceededError");
    });
    keepDraft("c9", DRAFT);
    expect(sessionStorage.getItem(draftKey("c9"))).toBeNull();
    expect(readDraft("c9")?.course_id).toBe("c9");
    dropDraft("c9");
    expect(readDraft("c9")).toBeNull();
  });
});

describe("course pipeline", () => {
  const rec = snapshot.responses as Record<string, unknown>;
  const SYLLABUS = Object.entries(rec).find(([k]) => /^GET \/courses\/[^/]+\/syllabus$/.test(k))![1] as { raw_text: string };
  const ROADMAP = Object.entries(rec).find(([k]) => /^GET \/roadmaps\/[^/]+$/.test(k))![1] as { id: string };

  it("keeps a committed roadmap when its edges cannot be read, and does not save (delete) edges", async () => {
    const calls: string[] = [];
    installSampleTransport(async (url, init = {}) => {
      const path = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      const method = (init.method || "GET").toUpperCase();
      calls.push(`${method} ${path}`);
      if (method === "POST" && path === "/courses") return Response.json({ id: "c9", title: "CS163", code: "CS163", level: "university" });
      if (path === "/courses/c9/syllabus:parse")
        return Response.json({ parsed: JSON.parse(SYLLABUS.raw_text), warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } });
      if (path === "/courses/c9/syllabus") return Response.json({ id: "s9" }, { status: 201 });
      if (path === "/courses/c9/roadmap:generate") return Response.json({ ...ROADMAP, course_id: "c9" }, { status: 201 });
      if (path === `/roadmaps/${ROADMAP.id}/edges`) return Response.json({ detail: "busy" }, { status: 503 });
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);
    const out = await runCoursePipeline("Week 1 — Arrays\nWeek 2 — Lists", { level: "university" }, () => {});
    expect(out.status).toBe("built");
    if (out.status !== "built") return;
    expect(out.roadmap.id).toBe(ROADMAP.id);
    expect(out.roadmap.edges).toEqual([]);
    expect(calls.filter((c) => c.startsWith("DELETE"))).toEqual([]);
    expect(calls.filter((c) => c === "POST /courses/c9/roadmap:generate")).toHaveLength(1);
  });
});

describe("resuming an import", () => {
  it("matches the same text or the same bytes, not a same-named different file", async () => {
    const a = new File(["Week 1"], "syllabus.txt", { type: "text/plain" });
    expect(await sameInput(a, a)).toBe(true);
    expect(await sameInput(a, new File(["Week 1"], "syllabus.txt", { type: "text/plain" }))).toBe(true);
    expect(await sameInput(a, new File(["Week 2"], "syllabus.txt", { type: "text/plain" }))).toBe(false);
    expect(await sameInput("goal", "goal")).toBe(true);
    expect(await sameInput("goal", a)).toBe(false);
  });
});

describe("idempotent roadmap generation and header merging", () => {
  afterEach(() => {
    forgetBuildKey("c9", "s9");
  });

  it("merges custom headers case-insensitively without duplicating Content-Type or Authorization", async () => {
    let seenHeaders: Record<string, string> | undefined;
    installSampleTransport(async (_url, init = {}) => {
      seenHeaders = init.headers as Record<string, string>;
      return Response.json({ ok: true });
    }, true);
    await call("/ping", {
      method: "POST",
      headers: { "Content-Type": "text/plain", Authorization: "Bearer spoof", "Idempotency-Key": "k1" },
      body: "hello",
    });
    expect(seenHeaders).toBeDefined();
    const keys = Object.keys(seenHeaders!).map((k) => k.toLowerCase());
    expect(keys.filter((k) => k === "content-type")).toHaveLength(1);
    expect(keys.filter((k) => k === "authorization")).toHaveLength(1);
    expect(seenHeaders!.Authorization).toBe("Bearer sample-session");
    expect(seenHeaders!["content-type"]).toBe("text/plain");
    expect(seenHeaders!["idempotency-key"]).toBe("k1");
  });

  it("keeps the idempotency key on 408 timeout and survives blocked sessionStorage.getItem", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    const sentKeys: string[] = [];
    installSampleTransport(async (_url, init = {}) => {
      const h = new Headers(init.headers);
      sentKeys.push(h.get("Idempotency-Key") ?? "");
      return Response.json({ detail: "timeout" }, { status: 408 });
    }, true);
    await expect(generateRoadmap("s9", "c9")).rejects.toThrow();
    await expect(generateRoadmap("s9", "c9")).rejects.toThrow();
    expect(sentKeys).toHaveLength(2);
    expect(sentKeys[0]).toBeTruthy();
    expect(sentKeys[1]).toBe(sentKeys[0]);
    expect(buildKey("c9", "s9")).toBe(sentKeys[0]);
  });
});

describe("update existing course preserves progress (bug 1)", () => {
  const rec = snapshot.responses as Record<string, unknown>;
  const SYLLABUS = Object.entries(rec).find(([k]) => /^GET \/courses\/[^/]+\/syllabus$/.test(k))![1] as { raw_text: string };
  const ROADMAP = Object.entries(rec).find(([k]) => /^GET \/roadmaps\/[^/]+$/.test(k))![1] as { id: string; nodes: { id: string; type: string }[] };
  const existing = { id: "c1", title: "Data Structures", code: "CS163", level: "university" };

  it("applies syllabus changes to the newest roadmap instead of generating a new one", async () => {
    const calls: string[] = [];
    let appliedBody: unknown = null;
    installSampleTransport(async (url, init = {}) => {
      const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      const m = (init.method || "GET").toUpperCase();
      calls.push(`${m} ${p}`);
      if (p === "/courses/c1/syllabus:parse")
        return Response.json({ parsed: JSON.parse(SYLLABUS.raw_text), warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } });
      if (p === "/courses/c1/syllabus") return Response.json({ id: "s2" }, { status: 201 });
      if (p === "/courses/c1/roadmaps")
        return Response.json([
          { ...ROADMAP, id: "r-old", course_id: "c1", created_at: "2026-01-01T00:00:00Z" },
          { ...ROADMAP, id: "r-new", course_id: "c1", created_at: "2026-02-01T00:00:00Z" },
        ]);
      if (p === "/roadmaps/r-new/syllabus-changes")
        return Response.json({
          roadmap_id: "r-new",
          changes: [
            { key: "k1", action: "add", kind: "topic", title: "Tries", week: 5, node_id: null, before_title: null, before_week: null },
            { key: "k2", action: "update", kind: "topic", title: "Graphs", week: 6, node_id: "n2", before_title: "Graphs", before_week: 5 },
          ],
          schedule: { moved: [], added: [], dropped: [] },
          can_undo: false,
        });
      if (p === "/roadmaps/r-new/syllabus-changes:apply") {
        appliedBody = JSON.parse(String(init.body));
        return Response.json({ ...ROADMAP, id: "r-new", course_id: "c1" });
      }
      if (p === "/roadmaps/r-new/edges") return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const out = await runCoursePipeline("Week 1 — Arrays", { level: "university", existing }, () => {});
    expect(out.status).toBe("built");
    if (out.status !== "built") return;
    expect(out.progressKept).toBe(true);
    expect(out.roadmap.id).toBe("r-new");
    expect(appliedBody).toEqual({ accept: ["k1", "k2"] });
    expect(calls).not.toContain("POST /courses/c1/roadmap:generate");
    expect(calls).not.toContain("POST /courses");
  });

  it("opens the existing roadmap without calling :apply when there are no syllabus changes", async () => {
    const calls: string[] = [];
    installSampleTransport(async (url, init = {}) => {
      const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      const m = (init.method || "GET").toUpperCase();
      calls.push(`${m} ${p}`);
      if (p === "/courses/c1/syllabus:parse")
        return Response.json({ parsed: JSON.parse(SYLLABUS.raw_text), warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } });
      if (p === "/courses/c1/syllabus") return Response.json({ id: "s2" }, { status: 201 });
      if (p === "/courses/c1/roadmaps") return Response.json([{ ...ROADMAP, id: "r1", course_id: "c1" }]);
      if (p === "/roadmaps/r1/syllabus-changes")
        return Response.json({ roadmap_id: "r1", changes: [], schedule: { moved: [], added: [], dropped: [] }, can_undo: false });
      if (p === "/roadmaps/r1/edges") return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const out = await runCoursePipeline("Week 1 — Arrays", { level: "university", existing }, () => {});
    expect(out.status).toBe("built");
    if (out.status !== "built") return;
    expect(out.progressKept).toBe(true);
    expect(out.roadmap.id).toBe("r1");
    expect(calls).not.toContain("POST /roadmaps/r1/syllabus-changes:apply");
    expect(calls).not.toContain("POST /courses/c1/roadmap:generate");
  });

  it("still generates a roadmap when the existing course has none yet", async () => {
    const calls: string[] = [];
    installSampleTransport(async (url, init = {}) => {
      const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      const m = (init.method || "GET").toUpperCase();
      calls.push(`${m} ${p}`);
      if (p === "/courses/c1/syllabus:parse")
        return Response.json({ parsed: JSON.parse(SYLLABUS.raw_text), warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } });
      if (p === "/courses/c1/syllabus") return Response.json({ id: "s2" }, { status: 201 });
      if (p === "/courses/c1/roadmaps") return Response.json([]);
      if (p === "/courses/c1/roadmap:generate") return Response.json({ ...ROADMAP, id: "r-gen", course_id: "c1" }, { status: 201 });
      if (p === "/roadmaps/r-gen/edges") return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const out = await runCoursePipeline("Week 1 — Arrays", { level: "university", existing }, () => {});
    expect(out.status).toBe("built");
    if (out.status !== "built") return;
    expect(out.progressKept).toBeUndefined();
    expect(calls).toContain("POST /courses/c1/roadmap:generate");
  });
});

describe("cleanup of rejected uploads (bug 2)", () => {
  it.each([
    ["400 on source upload", 400, "invalid_file", "sources"],
    ["415 on source upload", 415, "unsupported_type", "sources"],
    ["422 on parse of a scan with no text", 422, "scanned_pdf", "parse"],
    ["422 not_a_syllabus on parse", 422, "not_a_syllabus", "parse"],
  ])("deletes a newly created course on definitive refusal (%s)", async (_label, status, detail, stage) => {
    const calls: string[] = [];
    installSampleTransport(async (url, init = {}) => {
      const u = new URL(url, "http://x");
      const p = (u.pathname.split("/api/v1")[1] ?? "") + u.search;
      const m = (init.method || "GET").toUpperCase();
      calls.push(`${m} ${p}`);
      if (m === "POST" && p === "/courses") return Response.json({ id: "c-bad", title: "bad", level: "university" });
      if (stage === "sources" && p === "/courses/c-bad/sources") {
        return Response.json({ detail }, { status });
      }
      if (p === "/courses/c-bad/sources") return Response.json({ file_name: "bad.txt", pages: 1, warning: detail === "scanned_pdf" ? detail : null });
      if (stage === "parse" && p === "/courses/c-bad/syllabus:parse") return Response.json({ detail: "not_a_syllabus" }, { status });
      if (m === "DELETE" && p === "/courses/c-bad?confirm=true") return new Response(null, { status: 204 });
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const err = await runCoursePipeline(new File(["x"], "bad.pdf", { type: "application/pdf" }), { level: "university" }, () => {}).catch((e) => e);
    expect(err).toBeInstanceOf(BackendError);
    expect(err.code).toBe(detail);
    expect(calls).toContain("DELETE /courses/c-bad?confirm=true");
  });

  it("keeps the original error when DELETE cleanup fails", async () => {
    installSampleTransport(async (url, init = {}) => {
      const u = new URL(url, "http://x");
      const p = (u.pathname.split("/api/v1")[1] ?? "") + u.search;
      const m = (init.method || "GET").toUpperCase();
      if (m === "POST" && p === "/courses") return Response.json({ id: "c-bad", title: "bad", level: "university" });
      if (p === "/courses/c-bad/sources") return Response.json({ file_name: "bad.txt", pages: 1 });
      if (p === "/courses/c-bad/syllabus:parse") return Response.json({ detail: "syllabus_too_long" }, { status: 422 });
      if (m === "DELETE") return Response.json({ detail: "boom" }, { status: 500 });
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const err = await runCoursePipeline(new File(["x"], "bad.txt", { type: "text/plain" }), { level: "university" }, () => {}).catch((e) => e);
    expect(err).toBeInstanceOf(BackendError);
    expect(err.code).toBe("syllabus_too_long");
  });

  it.each([401, 408, 429, 503])("keeps a newly created course on retryable HTTP %s", async (status) => {
    const calls: string[] = [];
    installSampleTransport(async (url, init = {}) => {
      const u = new URL(url, "http://x");
      const p = (u.pathname.split("/api/v1")[1] ?? "") + u.search;
      const m = (init.method || "GET").toUpperCase();
      calls.push(`${m} ${p}`);
      if (m === "POST" && p === "/courses") return Response.json({ id: "c-tmp", title: "tmp", level: "university" });
      if (p === "/courses/c-tmp/sources") return Response.json({ detail: "retry" }, { status });
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    await expect(runCoursePipeline(new File(["x"], "ok.txt", { type: "text/plain" }), { level: "university" }, () => {})).rejects.toThrow();
    expect(calls.some((c) => c.startsWith("DELETE"))).toBe(false);
  });

  it("never deletes a pre-existing course on definitive refusal", async () => {
    const calls: string[] = [];
    installSampleTransport(async (url, init = {}) => {
      const u = new URL(url, "http://x");
      const p = (u.pathname.split("/api/v1")[1] ?? "") + u.search;
      const m = (init.method || "GET").toUpperCase();
      calls.push(`${m} ${p}`);
      if (p === "/courses/c-old/sources") return Response.json({ file_name: "bad.txt", pages: 1 });
      if (p === "/courses/c-old/syllabus:parse") return Response.json({ detail: "not_a_syllabus" }, { status: 422 });
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const existing = { id: "c-old", title: "Existing", code: "CS101", level: "university" };
    await expect(runCoursePipeline(new File(["x"], "bad.txt", { type: "text/plain" }), { level: "university", existing }, () => {})).rejects.toThrow();
    expect(calls.some((c) => c.startsWith("DELETE"))).toBe(false);
  });
});

describe("5-digit course codes and syllabus_too_long (bugs 3 & 4)", () => {
  it("detects A04 5-digit curriculum as curriculum and keeps A01–A03 and 2-de-cuong-kho/*.txt as subject", async () => {
    // As in css.test.ts: paths relative to this file, not to where vitest was started. Node's own
    // URL, because jsdom's resolves a relative file: URL to http:.
    type Fs = { readFileSync(file: URL): Uint8Array; readdirSync(dir: URL): string[] };
    const node = (globalThis as unknown as { process: { getBuiltinModule(id: string): unknown } }).process;
    const fs = node.getBuiltinModule("node:fs") as Fs;
    const { URL: FileURL } = node.getBuiltinModule("node:url") as { URL: typeof URL };
    const qaRoot = new FileURL("../../../../../tests/fixtures/lecturer_qa/", import.meta.url);
    const readBytes = (rel: string): Uint8Array<ArrayBuffer> => {
      const u = fs.readFileSync(new FileURL(rel, qaRoot));
      const out = new Uint8Array(new ArrayBuffer(u.byteLength));
      out.set(u);
      return out;
    };
    const readTxt = (rel: string) => {
      const bytes = readBytes(rel);
      return bytes[0] === 0xff && bytes[1] === 0xfe
        ? new TextDecoder("utf-16le").decode(bytes.subarray(2))
        : new TextDecoder("utf-8").decode(bytes);
    };

    const a04 = readTxt("1-de-cuong-hop-le/A04_khung_chuong_trinh_KHMT.txt");
    expect(detectTextKind(a04)).toBe("curriculum");
    // Neutral file name proves detection comes from the 5-digit course codes, not the file name.
    expect(await detectKind(new File([a04], "document.txt", { type: "text/plain" }), "auto")).toBe("curriculum");

    // A01 (PDF), A02 (DOCX), A03 (TXT) must stay "subject".
    const a01 = readBytes("1-de-cuong-hop-le/A01_CSC14003_tri_tue_nhan_tao.pdf");
    const a02 = readBytes("1-de-cuong-hop-le/A02_CS333_operating_systems.docx");
    const a03 = readTxt("1-de-cuong-hop-le/A03_CS333_operating_systems.txt");
    expect(await detectKind(new File([a01], "A01_CSC14003_tri_tue_nhan_tao.pdf", { type: "application/pdf" }), "auto")).toBe("subject");
    expect(await detectKind(new File([a02], "A02_CS333_operating_systems.docx"), "auto")).toBe("subject");
    expect(detectTextKind(a03)).toBe("subject");
    expect(await detectKind(new File([a03], "A03_CS333_operating_systems.txt", { type: "text/plain" }), "auto")).toBe("subject");

    const hardFiles = fs.readdirSync(new FileURL("2-de-cuong-kho/", qaRoot)).filter((f) => f.endsWith(".txt"));
    expect(hardFiles.length).toBeGreaterThanOrEqual(7);
    for (const name of hardFiles) {
      const text = readTxt(`2-de-cuong-kho/${encodeURIComponent(name)}`);
      expect(detectTextKind(text), name).toBe("subject");
      expect(await detectKind(new File([text], name, { type: "text/plain" }), "auto"), name).toBe("subject");
    }

    expect(detectLevelMismatch("k12", new File(["x"], "CSC10001_syllabus.txt", { type: "text/plain" }))).toBe("k12_uploaded_uni");
    expect(detectLevelMismatch("k12", "CSC10001 Nhập môn lập trình")).toBe("k12_uploaded_uni");
  });

  it("sends every labelled syllabus to the right importer, whatever its file is called (#691)", async () => {
    type Fs = { readFileSync(file: URL, encoding: "utf8"): string; readdirSync(dir: URL): string[] };
    const node = (globalThis as unknown as { process: { getBuiltinModule(id: string): unknown } }).process;
    const fs = node.getBuiltinModule("node:fs") as Fs;
    const { URL: FileURL } = node.getBuiltinModule("node:url") as { URL: typeof URL };
    const dir = new FileURL("../../../../../eval/syllabus/", import.meta.url);
    const names = fs.readdirSync(dir).filter((f) => f.endsWith(".txt"));
    expect(names.length).toBeGreaterThanOrEqual(33);
    for (const name of names) {
      const gold = JSON.parse(fs.readFileSync(new FileURL(name.replace(".txt", ".gold.json"), dir), "utf8")) as { input_type: string };
      const text = fs.readFileSync(new FileURL(name, dir), "utf8");
      // 30 is a school curriculum, which has no course codes: the learner is asked.
      const want = gold.input_type !== "program_curriculum" ? "subject" : name.startsWith("30_") ? null : "curriculum";
      for (const called of [name, "document.txt"])
        expect(await detectKind(new File([text], called, { type: "text/plain" }), "auto"), `${name} as ${called}`).toBe(want);
    }
  });

  it("reads one course from its own plan, not from course codes or a word in the file name (#691)", async () => {
    const codes = "Tiên quyết: CS101, CS102, CS103, CS104, CS105, CS106 (18 tín chỉ)\n";
    expect(detectTextKind(codes)).toBe("curriculum");
    for (const plan of ["Tuần 1: Mảng\nTuần 2: Cây", "Buổi 1: Mảng\nBuổi 2: Cây", "Chương I. Mảng\nChương II. Cây", "Giữa kỳ: 40%\nCuối kỳ: 60%"]) {
      expect(detectTextKind(codes + plan, "chuong_trinh_dao_tao.pdf"), plan).toBe("subject");
      expect(detectTextKind((codes + plan).normalize("NFD")), plan).toBe("subject");
    }
    // A programme handbook may carry its grading rules or a sample plan: its many courses decide.
    const handbook = `Chương trình đào tạo\n${Array.from({ length: 24 }, (_, i) => `CS${101 + i}`).join("\n")}\nGiữa kỳ: 40%\nCuối kỳ: 60%`;
    expect(detectTextKind(handbook)).toBe("curriculum");
    expect(detectTextKind(`${codes}Phần 1. Mục tiêu\nPhần 2. Các môn học`)).toBe("curriculum");
    const unread = (name: string) => detectKind(new File(["%PDF broken"], name, { type: "application/pdf" }), "auto");
    expect(await unread("chuong_trinh_mon_toan.pdf")).toBe("subject");
    expect(await unread("systems_programming.pdf")).toBe("subject");
    expect(await unread("chuong_trinh_dao_tao.pdf")).toBeNull(); // the name alone is no proof
    expect(await detectKind(new File([""], "khung.pdf"), "curriculum")).toBe("curriculum");
  });

  it("reads the typed pages of a mostly scanned PDF and counts the ones it could not (#691)", async () => {
    installSampleTransport(async (url) => {
      const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      if (p === "/courses") return Response.json({ id: "c9", title: "mixed", level: "university" });
      if (p === "/courses/c9/sources") return Response.json({ file_name: "mixed.pdf", pages: 6, warning: "scanned_pdf", unreadable_pages: [2, 3, 4, 5, 6] });
      if (p === "/courses/c9/syllabus:parse")
        return Response.json({ parsed: { course: {}, outcomes: [], weeks: [], assessments: [], textbooks: [] }, warnings: [], pages: 6, status: "draft", source_pages: { 1: "x" } });
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);
    const out = await runCoursePipeline(new File(["x"], "mixed.pdf", { type: "application/pdf" }), { level: "university" }, () => {});
    expect(out).toMatchObject({ status: "review", unread: 5 });
  });

  it("maps syllabus_too_long to a clear limit message in English and Vietnamese", () => {
    const err = new BackendError(422, "syllabus_too_long");
    const en = describeProblem(err, { vi: false });
    expect(en.kind).toBe("text");
    expect(en.title).toMatch(/120,000 characters/);
    expect(en.title).not.toMatch(/doesn’t look like a syllabus/i);
    expect(en.detail).toMatch(/syllabus pages/i);

    const vi = describeProblem(err, { vi: true });
    expect(vi.kind).toBe("text");
    expect(vi.title).toMatch(/120\.000 ký tự/);
    expect(vi.detail).toMatch(/trang đề cương/i);
  });
});

describe("syncing parsed course title and code (bug 7)", () => {
  it.each(fileNames)("names a course after the file $file, as the server expects", ({ file, title }) => {
    expect(courseNaming(new File(["x"], file)).title).toBe(title);
  });

  const parsed = {
    course: { title: { value: "Operating Systems", source_page: 1 }, code: { value: "CS333", source_page: 1 } },
    outcomes: [],
    weeks: [{ week: 1, topics: ["Processes"], source_page: 1 }],
    assessments: [{ title: "Final", weight: 100, due_week: 1, source_page: 1 }],
    textbooks: [],
  };

  it("patches title (and omits unchanged code) after parsing a newly created course", async () => {
    const patches: unknown[] = [];
    installSampleTransport(async (url, init = {}) => {
      const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      const m = (init.method || "GET").toUpperCase();
      if (m === "POST" && p === "/courses")
        return Response.json({ id: "c7", title: "A03 CS333 operating systems", code: "CS333", level: "university" });
      if (p === "/courses/c7/sources") return Response.json({ file_name: "A03_CS333_operating_systems.txt", pages: 1 });
      if (p === "/courses/c7/syllabus:parse")
        return Response.json({ parsed, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } });
      if (m === "PATCH" && p === "/courses/c7") {
        const body = JSON.parse(String(init.body));
        patches.push(body);
        return Response.json({ id: "c7", title: body.title ?? "A03 CS333 operating systems", code: body.code ?? "CS333", level: "university" });
      }
      if (p === "/courses/c7/syllabus") return Response.json({ id: "s7" }, { status: 201 });
      if (p === "/courses/c7/roadmap:generate") return Response.json({ id: "r7", course_id: "c7", nodes: [] }, { status: 201 });
      if (p === "/roadmaps/r7/edges") return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const out = await runCoursePipeline(new File(["x"], "A03_CS333_operating_systems.txt", { type: "text/plain" }), { level: "university" }, () => {});
    expect(out.status).toBe("built");
    expect(patches).toEqual([{ title: "Operating Systems" }]);
    expect(out.course.title).toBe("Operating Systems");
  });

  it.each([
    ["still named after its file", "syllabus", [{ title: "Operating Systems", code: "CS333" }]],
    ["the learner named", "My OS class", []],
  ])("on a retry, a course %s is handled right", async (_, title, expected) => {
    const patches: unknown[] = [];
    installSampleTransport(async (url, init = {}) => {
      const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      const m = (init.method || "GET").toUpperCase();
      if (p === "/courses/c9/sources") return Response.json({ file_name: "syllabus.txt", pages: 1 });
      if (p === "/courses/c9/syllabus:parse")
        return Response.json({ parsed, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } });
      if (m === "PATCH" && p === "/courses/c9") {
        const body = JSON.parse(String(init.body));
        patches.push(body);
        return Response.json({ id: "c9", level: "university", ...body });
      }
      if (p === "/courses/c9/syllabus") return Response.json({ id: "s9" }, { status: 201 });
      if (p === "/courses/c9/roadmaps") return Response.json([]);
      if (p === "/courses/c9/roadmap:generate") return Response.json({ id: "r9", course_id: "c9", nodes: [] }, { status: 201 });
      if (p === "/roadmaps/r9/edges") return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const existing = { id: "c9", title, code: null, level: "university" } as Course;
    const out = await runCoursePipeline(new File(["x"], "syllabus.txt", { type: "text/plain" }), { level: "university", existing }, () => {});
    expect(out.status).toBe("built");
    expect(patches).toEqual(expected);
    expect(out.course.title).toBe(expected.length ? "Operating Systems" : title);
  });

  it("patches both title and code when code was missing, and survives a failed PATCH", async () => {
    const patches: unknown[] = [];
    installSampleTransport(async (url, init = {}) => {
      const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
      const m = (init.method || "GET").toUpperCase();
      if (m === "POST" && p === "/courses")
        return Response.json({ id: "c8", title: "syllabus", code: null, level: "university" });
      if (p === "/courses/c8/sources") return Response.json({ file_name: "syllabus.txt", pages: 1 });
      if (p === "/courses/c8/syllabus:parse")
        return Response.json({ parsed, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } });
      if (m === "PATCH" && p === "/courses/c8") {
        patches.push(JSON.parse(String(init.body)));
        return Response.json({ detail: "not_allowed" }, { status: 500 });
      }
      if (p === "/courses/c8/syllabus") return Response.json({ id: "s8" }, { status: 201 });
      if (p === "/courses/c8/roadmap:generate") return Response.json({ id: "r8", course_id: "c8", nodes: [] }, { status: 201 });
      if (p === "/roadmaps/r8/edges") return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    }, true);

    const out = await runCoursePipeline(new File(["x"], "syllabus.txt", { type: "text/plain" }), { level: "university" }, () => {});
    expect(out.status).toBe("built");
    expect(patches).toEqual([{ title: "Operating Systems", code: "CS333" }]);
  });
});

it.each([
  [{ code: "CS-250", title: "Discrete Maths" }, true],
  [{ code: "cs250" }, true],
  [{ title: " discrete structures i " }, true],
  [{ code: "CS 251", title: "Discrete Structures II" }, false],
  [{ code: "", title: "" }, false],
])("matches a course by its code or its title: %o -> %s (#694)", (header, same) => {
  const courses = [{ id: "c0", title: "", code: null }, { id: "c1", title: "Discrete Structures I", code: "CS 250" }] as Course[];
  expect(findSameCourse(courses, header)?.id).toBe(same ? "c1" : undefined);
});

it("flags cleanupFailed when DELETE fails on duplicate syllabus rejection (#708)", async () => {
  installSampleTransport(async (url, init = {}) => {
    const p = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const m = (init.method || "GET").toUpperCase();
    if (m === "POST" && p === "/courses") return Response.json({ id: "c-tmp", title: "Syllabus", code: null, level: "university" });
    if (m === "GET" && p === "/courses") return Response.json([{ id: "c1", title: "Operating Systems", code: "CS333", level: "university" }, { id: "c-tmp", title: "Syllabus", code: null, level: "university" }]);
    if (p === "/courses/c-tmp/syllabus:parse")
      return Response.json({
        parsed: {
          course: { title: { value: "Operating Systems", source_page: 1 }, code: { value: "CS333", source_page: 1 } },
          weeks: [],
          outcomes: [],
          assessments: [],
          textbooks: [],
        },
        warnings: [],
        pages: 1,
        status: "draft",
        source_pages: { 1: "x" },
      });
    if (m === "DELETE" && p === "/courses/c-tmp") return Response.json({ detail: "boom" }, { status: 500 });
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);

  const out = await runCoursePipeline("Week 1 — Processes\nWeek 2 — Threads", { level: "university" }, () => {});
  expect(out).toEqual({ status: "duplicate", course: { id: "c1", title: "Operating Systems", code: "CS333", level: "university" }, cleanupFailed: true });
});
