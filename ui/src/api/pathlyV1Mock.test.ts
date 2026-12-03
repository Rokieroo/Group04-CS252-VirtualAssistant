import { describe, expect, it } from "vitest";
import { loadPathlyV1Mock } from "./pathlyV1Mock";

describe("pathly-v1 mock contract (#315)", () => {
  it("loads both IT/CS and K-12 workspaces with resolved final weeks and cited questions", () => {
    const mock = loadPathlyV1Mock();
    expect(mock.contract_version).toBe("pathly-v1");
    expect(mock.gating_pass_threshold).toBe(70);
    expect(mock.course_workspaces.crs_cs163.stages.length).toBeGreaterThan(0);
    expect(mock.course_workspaces.crs_toan11_k12.stages.length).toBeGreaterThan(0);

    for (const q of [
      ...mock.diagnostic.questions,
      ...mock.stage_assessment_sample.questions,
    ]) {
      expect(q.source_page).toBeGreaterThan(0);
      expect(q.quote.length).toBeGreaterThan(0);
      expect(["catalog", "user_material", "ai_formative"]).toContain(q.origin);
    }

    const finals = [
      ...mock.syllabus_parse_sample.assessments,
      ...mock.course_workspaces.crs_cs163.assessments,
      ...mock.course_workspaces.crs_toan11_k12.assessments,
    ].filter((a) => a.kind === "final");
    for (const finalExam of finals) {
      expect(finalExam.resolved_week).toBeGreaterThan(1);
    }
  });
});
