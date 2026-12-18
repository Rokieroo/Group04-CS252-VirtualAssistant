// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { call, installSampleTransport } from "../../../api/backend";
import type { Roadmap } from "../../../api/types";
import { installPreview } from "../../data/preview";
// The programme preview serves roadmap generation and graph reads, as once Program has loaded.
import "../program/preview";
import "./preview";

beforeEach(async () => {
  sessionStorage.clear();
  await installPreview();
});
afterEach(() => {
  installSampleTransport();
  sessionStorage.clear();
});

describe("entry preview", () => {
  it("lists imported curriculum courses after the recorded ones in an ordinary preview", async () => {
    const before = await call<{ id: string }[]>("/courses");
    expect(before.length).toBeGreaterThan(0);
    await call("/program-map:import", { method: "POST", body: JSON.stringify({ raw_text: "x", level: "university" }) });
    const after = await call<{ id: string }[]>("/courses");
    expect(after.slice(0, before.length).map((c) => c.id)).toEqual(before.map((c) => c.id));
    expect(after.map((c) => c.id)).toContain("crs_cs161");
  });

  it("reads a course's current roadmap after the programme preview generated a new one", async () => {
    const generated = await call<Roadmap>("/courses/crs_cs205/roadmap:generate", { method: "POST", body: JSON.stringify({ syllabus_id: "syl_crs_cs205" }) });
    const list = await call<Roadmap[]>("/courses/crs_cs205/roadmaps");
    expect(list.map((r) => r.id)).toEqual([generated.id]);
    const graph = await call<{ nodes: { id: string }[] }>(`/roadmaps/${generated.id}/graph`);
    expect(list[0].nodes.map((n) => n.id)).toEqual(graph.nodes.map((n) => n.id));
  });
});
