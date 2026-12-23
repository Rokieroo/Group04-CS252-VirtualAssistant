import { describe, expect, it, vi } from "vitest";
import { liveCoreService, type SyllabusDraft } from "./core";
import { checkSyllabusInput, syllabusError, validateDraft } from "./syllabus";

const draft: SyllabusDraft = {
  id: "sy_1",
  course_id: "csc10014",
  file_name: "CSC10014.pdf",
  pages: 6,
  raw_text: "CSC10014",
  status: "draft",
  outcomes: [{ code: "CLO1", description: "Learn" }],
  weeks: [{ week: 15, topics: ["Problem framing"] }],
  assessments: [
    { name: "Midterm", weight: 30, due_week: 8 },
    { name: "Final", weight: 60, due_week: 15 },
  ],
  textbooks: [],
  warnings: [],
};
describe("core syllabus and roadmap", () => {
  it("clears the blocking weight warning after correction", () => {
    expect(
      validateDraft(draft).find((w) => w.code === "weights_sum")?.blocking,
    ).toBe(true);
    expect(
      validateDraft({
        ...draft,
        assessments: [
          { ...draft.assessments[0] },
          { ...draft.assessments[1], weight: 70 },
        ],
      }).filter((w) => w.blocking),
    ).toEqual([]);
  });
  it("validates files before any request", () => {
    const message = (input: File | string) => {
      try {
        checkSyllabusInput(input);
        return null;
      } catch (error) {
        return syllabusError(error);
      }
    };
    expect(message(new File(["x"], "syllabus.png"))).toMatch(/PDF/);
    const big = new File(["x"], "syllabus.pdf");
    Object.defineProperty(big, "size", { value: 21 * 1024 * 1024 });
    expect(message(big)).toMatch(/20 MB/);
    expect(message(" ")).toMatch(/120,000/);
    expect(message(new File(["x"], "syllabus.docx"))).toBeNull();
    expect(message(new File(["x"], "syllabus.txt"))).toBeNull();
  });
  it("submits the corrected syllabus fields in the confirmation payload", async () => {
    const fetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        id: "sy_1",
        course_id: "csc10014",
        raw_text: "CSC10014",
        learning_outcomes: [],
        assessments: [],
      }),
    });
    vi.stubGlobal("fetch", fetch);
    try {
      await liveCoreService.confirm({
        ...draft,
        assessments: [
          { ...draft.assessments[0] },
          { ...draft.assessments[1], weight: 70 },
        ],
      });
      expect(fetch).toHaveBeenCalledOnce();
      const request = fetch.mock.calls[0][1] as RequestInit;
      expect(JSON.parse(String(request.body))).toMatchObject({
        assessments: [{ weight: 30 }, { weight: 70 }],
        learning_outcomes: [{ code: "CLO1" }],
      });
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
