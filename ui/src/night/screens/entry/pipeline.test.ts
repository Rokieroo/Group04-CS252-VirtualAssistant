// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installSampleTransport, session } from "../../../api/backend";
import type { SyllabusDraft } from "../../../api/core";
import snapshot from "../../../demo-data/course.json";
import { draftKey, dropDraft, keepDraft, readDraft } from "./drafts";
import { bindSession, describeProblem, runCoursePipeline, runCurriculumPipeline, sameInput, SessionChanged } from "./pipeline";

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

describe("curriculum import", () => {
  it("refuses text over the limit instead of sending only its start", async () => {
    const big = "CS101 Intro\n".repeat(20000); // 240,000 characters
    const err = await runCurriculumPipeline(new File([big], "curriculum.txt", { type: "text/plain" }), { level: "university" }, () => {}).catch((e) => e);
    expect(err.code).toBe("curriculum_too_long");
    expect(describeProblem(err, { curriculum: true }).title).toMatch(/200,000 characters/);
    expect(posts).toEqual([]);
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
  const SYLLABUS = rec["GET /courses/00000000-0000-0000-0000-00000000013a/syllabus"] as { raw_text: string };
  const ROADMAP = rec["GET /roadmaps/00000000-0000-0000-0000-000000000143"] as { id: string };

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
