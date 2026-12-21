import { expect, it } from "vitest";
import type { CourseWorkspace } from "../../../api/courseWorkspace";
import { estimateCourse, masteryByWeek, stageScore, statusMix } from "./grades";

const stage = (id: string, week: number, extra: Partial<CourseWorkspace["stages"][number]> = {}) => ({
  node_id: id,
  title: id,
  week,
  resolved_week: week,
  status: "available",
  gate_locked: false,
  origin: "syllabus",
  ...extra,
});
const ws = (stages: CourseWorkspace["stages"], assessments: CourseWorkspace["assessments"]): CourseWorkspace => ({
  roadmap_id: "r1",
  course_info: { id: "c1", title: "Algorithms", code: "CS163" },
  outcomes: [],
  textbooks: [],
  assessments,
  stages,
});

it("scores a stage by its best check, else by started mastery, else not at all", () => {
  expect(stageScore(stage("a", 1, { best_test_score: 80, mastery: 0.2 }))).toBe(0.8);
  expect(stageScore(stage("b", 1, { mastery: 0.5 }))).toBe(0.5);
  expect(stageScore(stage("c", 1, { mastery: 0 }))).toBeNull();
  expect(stageScore(stage("d", 1))).toBeNull();
});

it("estimates each assessment from the weeks it covers and weights the course grade", () => {
  const e = estimateCourse(
    ws(
      [stage("w1", 1, { best_test_score: 90, status: "verified_passed" }), stage("w2", 2, { best_test_score: 50 }), stage("w3", 3)],
      [
        { id: "mid", title: "Midterm", resolved_week: 1, weight: 40 },
        { id: "fin", title: "Final", resolved_week: null, weight: 60 },
      ],
    ),
  );
  const [mid, fin] = e.assessments;
  expect(mid).toMatchObject({ estimate: 0.9, covered: 1, evidence: 1 });
  // The Final covers every week; week 3 has no evidence yet, so it averages weeks 1–2.
  expect(fin.estimate).toBeCloseTo(0.7);
  expect(fin).toMatchObject({ covered: 3, evidence: 2 });
  expect(e.grade).toBeCloseTo(0.4 * 0.9 + 0.6 * 0.7);
  expect(e.basis).toBe(1);
  expect(e).toMatchObject({ verified: 1, total: 3, checks: 2 });
  expect(e.weakest.map((w) => w.id)).toEqual(["w2"]);
});

it("rests the grade only on the weight it has evidence for, and says so", () => {
  const partial = estimateCourse(
    ws(
      [stage("w1", 1), stage("w5", 5, { best_test_score: 80 })],
      [
        { id: "q", title: "Quiz", resolved_week: 1, weight: 25 },
        { id: "p", title: "Project", resolved_week: 5, weight: 75 },
      ],
    ),
  );
  // Week 1 has no evidence yet: the quiz has no estimate and the grade rests on the project's 75%.
  expect(partial.assessments[0].estimate).toBeNull();
  expect(partial.grade).toBeCloseTo(0.8);
  expect(partial.basis).toBeCloseTo(0.75);
  const none = estimateCourse(ws([stage("w1", 1)], [{ id: "q", title: "Quiz", resolved_week: 1, weight: 100 }]));
  expect(none.grade).toBeNull();
  expect(none.basis).toBe(0);
});

it("ignores hidden stages", () => {
  const e = estimateCourse(ws([stage("a", 1, { best_test_score: 20, hidden: true }), stage("b", 1, { best_test_score: 100 })], [{ id: "x", title: "X", resolved_week: 1, weight: 100 }]));
  expect(e.grade).toBe(1);
  expect(e.total).toBe(1);
});

it("counts stages by status, known ones as done, locks hiding available work", () => {
  const mix = statusMix(
    ws(
      [
        stage("a", 1, { status: "verified_passed" }),
        stage("b", 1, { status: "self_marked" }),
        stage("c", 2, { status: "in_progress" }),
        stage("d", 2, { status: "needs_review" }),
        stage("e", 3, { gate_locked: true }),
        stage("f", 3),
        stage("g", 3, { hidden: true }),
      ],
      [],
    ),
  );
  expect(mix).toEqual({ done: 2, review: 1, progress: 1, available: 1, locked: 1 });
});

it("averages mastery per dated week in week order", () => {
  const weeks = masteryByWeek(ws([stage("a", 2, { mastery: 0.2 }), stage("b", 1, { mastery: 1 }), stage("c", 2, { mastery: 0.6 }), stage("d", 1)], []));
  expect(weeks.map((w) => w.week)).toEqual([1, 2]);
  expect(weeks[0]).toMatchObject({ mastery: 0.5, stages: 2 });
  expect(weeks[1].mastery).toBeCloseTo(0.4);
});

it("excludes milestone entries from stage counts, status mix, mastery and assessments (Bug 11)", () => {
  const withMilestones = ws(
    [
      stage("t1", 1, { best_test_score: 80, status: "verified_passed", mastery: 0.8, type: "topic" } as never),
      stage("t2", 2, { mastery: 0.4, type: "topic" } as never),
      stage("m1", 2, { status: "locked", mastery: 0, type: "milestone" } as never),
      stage("m2", 3, { status: "available", mastery: 0, type: "milestone" } as never),
    ],
    [{ id: "fin", title: "Final", resolved_week: 3, weight: 100 }],
  );
  const est = estimateCourse(withMilestones);
  expect(est.total).toBe(2);
  expect(est.verified).toBe(1);
  expect(est.assessments[0].covered).toBe(2);
  expect(est.mastery).toBeCloseTo(0.6);

  expect(statusMix(withMilestones)).toEqual({ done: 1, review: 0, progress: 0, available: 1, locked: 0 });
  const weeks = masteryByWeek(withMilestones);
  expect(weeks.map((w) => [w.week, w.stages])).toEqual([
    [1, 1],
    [2, 1],
  ]);
  expect(weeks[1].mastery).toBeCloseTo(0.4);
});

it("lists stages scoring below the 80% pass mark in weakest", () => {
  const est = estimateCourse(
    ws(
      [
        stage("s75", 1, { best_test_score: 75 }),
        stage("s80", 2, { best_test_score: 80, status: "verified_passed" }),
      ],
      [],
    ),
  );
  expect(est.weakest.map((w) => w.id)).toEqual(["s75"]);
});
