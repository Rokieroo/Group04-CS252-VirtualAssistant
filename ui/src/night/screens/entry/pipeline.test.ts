// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installSampleTransport, session } from "../../../api/backend";
import type { SyllabusDraft } from "../../../api/core";
import { draftKey, dropDraft, keepDraft, readDraft } from "./drafts";
import { bindSession, describeProblem, runCurriculumPipeline, SessionChanged } from "./pipeline";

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
