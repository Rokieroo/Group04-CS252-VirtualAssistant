import { describe, expect, it } from "vitest";
import { assessmentWeek, resolveRoadmapWeeks } from "./assessmentWeek";

describe("assessment placement", () => {
  it("places an undated assessment after the last topic, including sparse weeks", () => {
    expect(assessmentWeek({}, [12, 2])).toBe(13);
    expect(assessmentWeek({}, [])).toBeNull();
  });

  it("respects explicit assessment weeks and supplied resolutions", () => {
    for (const week of [1, 8]) expect(assessmentWeek({due_week: week}, [12])).toBe(week);
    expect(assessmentWeek({due_date: "2026-12-18", resolved_week: 13}, [4])).toBe(13);
    expect(assessmentWeek({resolved_week: null}, [12])).toBeNull();
  });

  it("resolves a date against term start and leaves it unscheduled without an anchor", () => {
    const final = {due_date: "2026-12-18"};
    expect(assessmentWeek(final, [], "2026-09-25")).toBe(13);
    expect(assessmentWeek(final, [4])).toBeNull();
  });

  it("uses authoritative graph weeks over legacy positions", () => {
    expect(resolveRoadmapWeeks([
      {type: "topic", week: 12}, {type: "milestone", week: null},
      {type: "milestone", week: 1, resolved_week: 13},
      {type: "milestone", week: 1}, {type: "milestone", week: 1, resolved_week: null},
    ]).map(n => n.week)).toEqual([12, 13, 13, 1, null]);
  });
});
