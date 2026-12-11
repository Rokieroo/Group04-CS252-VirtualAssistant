import { describe, expect, it } from "vitest";
import { loadPathlyV1Mock } from "./pathlyV1Mock";

describe("pathly-v1 mock contract (#315)", () => {
  it("loads IT/CS and K-12 workspaces with roadmap_id, edges, resolved finals, and anti-cheat citations", () => {
    const mock = loadPathlyV1Mock();
    expect(mock.contract_version).toBe("pathly-v1");
    expect(mock.gating_pass_threshold).toBe(70);

    for (const workspace of Object.values(mock.course_workspaces)) {
      expect(workspace.roadmap_id).toBeTruthy();
      expect(workspace.stages.length).toBeGreaterThan(0);
      const nodeIds = new Set(workspace.stages.map((s) => s.node_id));
      for (const edge of workspace.edges) {
        expect(nodeIds.has(edge.parent_node_id)).toBe(true);
        expect(nodeIds.has(edge.child_node_id)).toBe(true);
        expect(edge.parent_node_id).not.toBe(edge.child_node_id);
      }
    }

    // Served questions must carry citations and must NEVER leak correct_index.
    for (const q of [
      ...mock.diagnostic.questions,
      ...mock.stage_assessment_sample.questions,
    ]) {
      expect("correct_index" in q).toBe(false);
      expect(q.source_ref.length).toBeGreaterThan(0);
      expect(q.source_page).toBeGreaterThan(0);
      expect(q.quote.length).toBeGreaterThan(0);
      expect(q.location).toBe(`p.${q.source_page}`);
      expect(q.source_id).toBeTruthy();
      expect(["catalog", "user_material", "ai_formative"]).toContain(q.origin);
      expect(mock.mock_answer_key[q.id]).toBeGreaterThanOrEqual(0);
      expect(mock.mock_answer_key[q.id]).toBeLessThan(q.choices.length);
    }

    // Submit response includes best_test_score and cited per-question explanations.
    const submit = mock.stage_assessment_submit_sample;
    expect(submit.best_test_score).toBeGreaterThanOrEqual(submit.score_pct);
    expect(submit.question_results.length).toBe(mock.stage_assessment_sample.questions.length);
    for (const res of submit.question_results) {
      expect(res.explanation.length).toBeGreaterThan(0);
      expect(res.quote.length).toBeGreaterThan(0);
      expect(res.source_page).toBeGreaterThan(0);
    }

    // Unweeked finals must resolve past Week 1.
    const finals = [
      ...mock.syllabus_parse_sample.assessments,
      ...mock.course_workspaces.crs_cs163.assessments,
      ...mock.course_workspaces.crs_toan11_k12.assessments,
    ].filter((a) => a.kind === "final");
    for (const finalExam of finals) {
      expect(finalExam.resolved_week).toBeGreaterThan(1);
    }

    // Canonical course progress_pct excludes user_custom topics.
    const cs163Course = mock.program_map.courses.find((c) => c.id === "crs_cs163");
    const cs163Canonical = mock.course_workspaces.crs_cs163.stages.filter(
      (s) => s.origin === "syllabus",
    );
    const completedCanonical = cs163Canonical.filter(
      (s) => s.status === "verified_passed" || s.status === "self_marked",
    ).length;
    expect(cs163Course?.roadmap_id).toBe(mock.course_workspaces.crs_cs163.roadmap_id);
    expect(cs163Course?.progress_pct).toBe(
      Math.round((completedCanonical / cs163Canonical.length) * 100),
    );

    // Companion sample aligns with live ChatOut + CompanionStatusOut enums.
    expect(mock.companion_sample.reply.length).toBeGreaterThan(0);
    expect(["llm", "offline"]).toContain(mock.companion_sample.provider);
    expect(["hidden", "locked", "confirm", "available"]).toContain(
      mock.companion_sample.girlfriend_access,
    );
    expect(typeof mock.companion_sample.safety_flag).toBe("boolean");
  });
});
