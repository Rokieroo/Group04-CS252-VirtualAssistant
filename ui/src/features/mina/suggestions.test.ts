import { describe, expect, it } from "vitest";
import type { CourseInsightsOut } from "../../api/pathlyV1Mock";
import { reviewPrompt } from "./suggestions";

describe("reviewPrompt", () => {
  it("offers review only for the matching course below the pass threshold", () => {
    const result = { course_id: "a", last_test_score_pct: 0 } as CourseInsightsOut;
    expect(reviewPrompt(result, "a")).toContain("0%");
    expect(reviewPrompt(result, "a", true)).toContain("0%");
    expect(reviewPrompt(result, "a", true)).toContain("Mình đạt");
    expect(reviewPrompt(result, "b")).toBe("");
    expect(reviewPrompt({ ...result, last_test_score_pct: 80 }, "a")).toBe("");
    expect(reviewPrompt({ ...result, last_test_score_pct: null }, "a")).toBe("");
  });
});
