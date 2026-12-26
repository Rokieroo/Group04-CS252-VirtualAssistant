// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { installSampleTransport } from "../../../api/backend";
import { labels } from "./model";
import { buildRoadmap, keepDraft } from "./programApi";
import type { SyllabusDraft } from "../../../api/core";

const DRAFT = {
  id: "",
  course_id: "crs_c",
  course: {},
  file_name: "C202_new.pdf",
  weeks: [{ week: 1, topics: ["Sets"], source_page: 1 }],
  outcomes: [],
  textbooks: [],
  assessments: [],
  warnings: [],
  status: "draft",
} as unknown as SyllabusDraft;

let calls: { call: string; body: unknown }[] = [];
beforeEach(() => {
  calls = [];
  sessionStorage.clear();
  installSampleTransport(async (url, init = {}) => {
    const path = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const method = (init.method || "GET").toUpperCase();
    calls.push({ call: `${method} ${path}`, body: typeof init.body === "string" ? JSON.parse(init.body) : null });
    if (method === "POST" && path === "/courses/crs_c/syllabus") return Response.json({ id: "syl_new" }, { status: 201 });
    if (path === "/courses/crs_c/syllabus") return Response.json({ id: "syl_old" });
    if (path === "/courses/crs_c/roadmap:generate") return Response.json({ id: "rm_c", course_id: "crs_c", nodes: [] }, { status: 201 });
    if (path === "/roadmaps/rm_c/edges") return Response.json([]);
    return Response.json({ detail: "not_found" }, { status: 404 });
  }, true);
});
afterEach(() => installSampleTransport());

describe("buildRoadmap", () => {
  it("builds from a pending replacement kept before leaving the page, not the older confirmed syllabus", async () => {
    keepDraft("crs_c", DRAFT);
    const res = await buildRoadmap("crs_c");
    expect(res.ok).toBe(true);
    const names = calls.map((c) => c.call);
    expect(names).toContain("POST /courses/crs_c/syllabus");
    expect(names).not.toContain("GET /courses/crs_c/syllabus");
    expect(calls.find((c) => c.call === "POST /courses/crs_c/roadmap:generate")?.body).toMatchObject({ syllabus_id: "syl_new" });
    expect(sessionStorage.getItem("pathly.syllabusDraft.crs_c")).toBeNull();
  });

  it("falls back to the confirmed syllabus when nothing is pending", async () => {
    await buildRoadmap("crs_c");
    expect(calls.find((c) => c.call === "POST /courses/crs_c/roadmap:generate")?.body).toMatchObject({ syllabus_id: "syl_old" });
  });
});

describe("program labels for K-12 (#700)", () => {
  it("uses K-12 Vietnamese copy instead of CS202 syllabus examples", () => {
    const k12 = labels(true, true);
    expect(k12.legend.needs).toBe("Cần tài liệu");
    expect(k12.dropHint).toContain("TOAN11_ontap.pdf");
    expect(k12.dropHint).not.toContain("CS202_decuong.pdf");
    const uni = labels(true, false);
    expect(uni.legend.needs).toBe("Cần đề cương");
    expect(uni.dropHint).toContain("CS202_decuong.pdf");
  });
});
