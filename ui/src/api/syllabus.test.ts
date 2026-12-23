import { afterEach, describe, expect, it, vi } from "vitest";
import { BackendError } from "./backend";
import {
  calendarWeekBound,
  confirmationPayload,
  restoreSavedSyllabus,
  confirmSyllabus,
  isExamOnlyWeek,
  isExamTitle,
  normalizeDate,
  repeatsByDesign,
  syllabusError,
  uploadSyllabus,
  validateDraft,
  type Preview,
} from "./syllabus";
import type { SyllabusDraft } from "./core";
vi.mock("./courses", () => ({
  courseId: vi.fn(async () => "owned-course"),
  currentCourse: { name: "Course" },
}));
const draft: SyllabusDraft = {
  id: "",
  course_id: "owned-course",
  file_name: "CSC10014.pdf",
  pages: 2,
  raw_text: "original source",
  status: "draft",
  course: {
    term_start: { value: "2026-09-01" },
    term_end: { value: "2026-12-31" },
  },
  outcomes: [{ code: "CLO1", description: "Learn", source_page: 1 }],
  weeks: [
    { week: 1, topics: ["Framing"], readings: ["Chapter 1"], source_page: 1 },
    { week: 2, topics: ["Review"], source_page: 2 },
  ],
  assessments: [{ name: "Exam", weight: 90, due_week: 2, source_page: 2 }],
  textbooks: [
    { title: "Book", author: "Author", required: true, source_page: 2 },
  ],
  warnings: [
    {
      code: "weights_sum",
      message: "Old API warning",
      blocking: true,
      path: "assessments",
    },
  ],
  source_pages: { 1: "page one", 2: "page two" },
};
const valid = () => ({
  ...structuredClone(draft),
  assessments: [{ ...draft.assessments[0], weight: 100 }],
});
const preview: Preview = {
  pages: 2,
  status: "draft",
  source_pages: { 1: "page one", 2: "page two" },
  warnings: draft.warnings,
  parsed: {
    course: draft.course!,
    outcomes: [{ code: "CLO1", text: "Learn", source_page: 1 }],
    weeks: draft.weeks,
    assessments: [
      { title: "Exam", weight: 90, due: "21/12/2026", source_page: 2 },
    ],
    textbooks: [
      { title: "Book", authors: "Author", required: true, source_page: 2 },
    ],
  },
};
const reply = (body: unknown, status = 200) => ({
  ok: status < 400,
  status,
  json: async () => body,
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});
describe("#56 real syllabus adapter", () => {
  it("uploads a syllabus and keeps the page evidence the parse returns", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(
        reply({ file_name: "CSC10014.pdf", status: "processed" }, 201),
      )
      .mockResolvedValueOnce(reply(preview));
    vi.stubGlobal("fetch", fetch);
    const actual = await uploadSyllabus(new File(["pdf"], "CSC10014.pdf"));
    expect(fetch.mock.calls.map((c) => c[0])).toEqual([
      expect.stringContaining("/courses/owned-course/sources"),
      expect.stringContaining("/syllabus:parse"),
    ]);
    expect((fetch.mock.calls[0][1].body as FormData).get("kind")).toBe(
      "syllabus",
    );
    expect(actual.source_pages).toEqual({ 1: "page one", 2: "page two" });
    expect(actual.assessments[0].due_date).toBe("2026-12-21");
    expect(actual.textbooks[0].author).toBe("Author");
    expect(actual.id).toBe("");
    expect(actual.warnings).toEqual(draft.warnings);
  });
  it("asks before a syllabus upload that would lose work, and stops on a no (#626)", async () => {
    const fetch = vi.fn().mockResolvedValue(
      Response.json({ detail: { code: "upload_loses_work", answers: 1 } }, { status: 409 }),
    );
    const confirm = vi.fn(() => false);
    vi.stubGlobal("fetch", fetch);
    vi.stubGlobal("window", { confirm });
    vi.stubGlobal("document", { documentElement: { lang: "en" } });
    await expect(
      uploadSyllabus(new File(["pdf"], "CSC10014.pdf")),
    ).rejects.toThrow("Kept the old version of CSC10014.pdf.");
    expect(confirm).toHaveBeenCalledOnce();
    expect(fetch).toHaveBeenCalledOnce();
  });
  it("parses pasted text directly without creating a persisted syllabus", async () => {
    const fetch = vi.fn().mockResolvedValue(reply(preview));
    vi.stubGlobal("fetch", fetch);
    const actual = await uploadSyllabus("CSC10014 syllabus");
    expect(fetch).toHaveBeenCalledOnce();
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      text: "CSC10014 syllabus",
    });
    expect(actual.source_pages).toEqual(preview.source_pages);
  });
  it("asks for a draft syllabus when the learner pastes goals instead (#114)", async () => {
    const fetch = vi.fn().mockResolvedValue(reply(preview));
    vi.stubGlobal("fetch", fetch);
    await uploadSyllabus("Recursion\nSorting", { goals: true });
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      text: "Recursion\nSorting",
      kind: "goals",
    });
  });
  it("asks the backend for the model only when the learner chooses Parse with AI (#258)", async () => {
    const fetch = vi.fn().mockResolvedValue(reply(preview));
    vi.stubGlobal("fetch", fetch);
    await uploadSyllabus("MIT 18.06 syllabus", { ai: true });
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      text: "MIT 18.06 syllabus",
      use_llm: true,
    });
  });
  it("re-parses a stored file with the model without uploading it again (#258)", async () => {
    const fetch = vi.fn().mockResolvedValue(reply(preview));
    vi.stubGlobal("fetch", fetch);
    const actual = await uploadSyllabus(new File(["pdf"], "18.06.pdf"), {
      ai: true,
      storedAs: "18.06.pdf",
    });
    expect(fetch).toHaveBeenCalledOnce();
    expect(fetch.mock.calls[0][0]).toEqual(
      expect.stringContaining("/syllabus:parse"),
    );
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      file_name: "18.06.pdf",
      use_llm: true,
    });
    expect(actual.file_name).toBe("18.06.pdf");
  });

  it("requests Gemini parsing when enabled", async () => {
    vi.stubEnv("VITE_SYLLABUS_USE_LLM", "true");
    const fetch = vi.fn().mockResolvedValue(reply(preview));
    vi.stubGlobal("fetch", fetch);
    await uploadSyllabus("CSC10014 syllabus");
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      text: "CSC10014 syllabus",
      use_llm: true,
    });
  });
  it("saves the corrected complete draft, including fields without database columns", async () => {
    const fetch = vi.fn().mockResolvedValue(reply({ id: "saved" }));
    vi.stubGlobal("fetch", fetch);
    const d = valid();
    const saved = await confirmSyllabus(d);
    expect(fetch.mock.calls[0][1].method).toBe("POST");
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual(
      confirmationPayload(d),
    );
    expect(confirmationPayload(d).parsed).toMatchObject({
      weeks: d.weeks,
      source_pages: d.source_pages,
      textbooks: [{ authors: "Author", required: true }],
      original_text: "original source",
    });
    expect(saved.status).toBe("confirmed");
    expect(saved.id).toBe("saved");
  });
  it("blocks invalid confirmation without HTTP and updates the same saved draft", async () => {
    const fetch = vi.fn().mockResolvedValue(reply({ id: "saved" }));
    vi.stubGlobal("fetch", fetch);
    await expect(confirmSyllabus(draft)).rejects.toMatchObject({
      code: "has_blocking_warnings",
    });
    expect(fetch).not.toHaveBeenCalled();
    await confirmSyllabus({ ...valid(), id: "saved" });
    expect(fetch.mock.calls[0][0]).toMatch(/syllabus\/saved$/);
    expect(fetch.mock.calls[0][1].method).toBe("PUT");
  });
  it("rejects oversized or unsupported input without HTTP", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    await expect(
      uploadSyllabus(new File(["text"], "bad.png")),
    ).rejects.toMatchObject({ status: 415 });
    await expect(uploadSyllabus("x".repeat(120001))).rejects.toMatchObject({
      status: 422,
    });
    expect(fetch).not.toHaveBeenCalled();
  });
});
describe("#56 warning resolution", () => {
  it("replaces an API weight warning after inline correction", () => {
    expect(
      validateDraft(draft).filter((w) => w.code === "weights_sum"),
    ).toHaveLength(1);
    expect(validateDraft(valid()).filter((w) => w.blocking)).toEqual([]);
  });
  it("keeps unknown blocking warnings and requires explicit review of source problems", () => {
    const d = {
      ...valid(),
      warnings: [
        {
          code: "missing_source",
          message: "Check original",
          blocking: true,
          path: "outcomes.0",
        },
      ],
    };
    expect(validateDraft(d).some((w) => w.blocking)).toBe(true);
    expect(
      validateDraft({
        ...d,
        reviewed_warnings: ["missing_source:outcomes.0"],
      }).some((w) => w.blocking),
    ).toBe(false);
    expect(
      validateDraft({
        ...d,
        warnings: [
          { code: "new_server_check", message: "Unknown", blocking: true },
        ],
        reviewed_warnings: ["new_server_check:"],
      }).some((w) => w.blocking),
    ).toBe(true);
  });
  it("clears offline_unreadable once the learner manually enters syllabus content", () => {
    const empty = {
      ...valid(),
      weeks: [],
      outcomes: [],
      assessments: [],
      warnings: [
        {
          code: "offline_unreadable",
          message: "No weeks, outcomes or assessments could be read without the AI parser; parse with AI or enter them.",
          blocking: true,
          path: "weeks",
        },
      ],
    };
    expect(validateDraft(empty).map((w) => w.code)).toContain("offline_unreadable");
    expect(validateDraft(empty).some((w) => w.blocking)).toBe(true);

    // Entering an outcome clears offline_unreadable, while weeks_empty still blocks until a week is added.
    const outcomeOnly = {
      ...empty,
      outcomes: [{ code: "CLO1", description: "Solve linear systems" }],
    };
    expect(validateDraft(outcomeOnly).map((w) => w.code)).not.toContain("offline_unreadable");
    expect(validateDraft(outcomeOnly).map((w) => w.code)).toContain("weeks_empty");

    // Entering a valid study week unblocks confirmation completely.
    const withWeek = {
      ...empty,
      weeks: [{ week: 1, topics: ["Vectors and matrices"] }],
    };
    expect(validateDraft(withWeek).some((w) => w.blocking)).toBe(false);

    // Hiding a duplicate original topic clears duplicate_topic so read-only syllabus topics don't deadlock confirmation.
    const hiddenDup = {
      ...valid(),
      weeks: [
        { week: 1, topics: ["Sorting"], topic_details: [{ origin: "syllabus" as const }] },
        { week: 2, topics: ["Sorting"], topic_details: [{ origin: "syllabus" as const, hidden: true }] },
      ],
    };
    expect(validateDraft(hiddenDup).map((w) => w.code)).not.toContain("duplicate_topic");
  });
  it("rechecks week ordering, duplicate topics, estimated weeks and assessment dates", () => {
    expect(
      validateDraft({
        ...valid(),
        weeks: [
          { week: 2, topics: ["A"] },
          { week: 1, topics: ["A"] },
        ],
        assessments: [{ name: "Exam", weight: 100, due_week: 3 }],
      }).map((w) => w.code),
    ).toEqual(
      expect.arrayContaining([
        "week_order",
        "duplicate_topic",
        "due_outside_weeks",
      ]),
    );
    // Estimated weeks and an undated component are notices: they never stop Confirm (#328, #556).
    const undated = validateDraft({
      ...valid(),
      weeks: [{ week: 1, topics: ["A"], estimated: true }],
      course: {},
      assessments: [{ name: "Attendance", weight: 100, due_week: null }],
    });
    expect(undated.map((w) => w.code)).toEqual(expect.arrayContaining(["unverified_estimate", "missing_due"]));
    expect(undated.filter((w) => w.blocking)).toEqual([]);
    expect(
      validateDraft({
        ...valid(),
        assessments: [
          { name: "Exam", weight: 100, due_week: null, due_date: "2027-01-01" },
        ],
      }).map((w) => w.code),
    ).toContain("date_outside_term");
  });
  it("normalizes only valid unambiguous dates", () => {
    expect(normalizeDate("21/12/2026")).toBe("2026-12-21");
    expect(normalizeDate(" 21/12/2026 ")).toBe("2026-12-21");
    expect(normalizeDate("31/02/2026")).toBe("");
    expect(normalizeDate("99/99/2026")).toBe("");
    expect(normalizeDate("2026-13-45")).toBe("");
  });
  it("validates manually typed term_start/term_end and compares DD/MM/YYYY dates accurately (#565)", () => {
    const badStart = validateDraft({
      ...valid(),
      course: {
        term_start: { value: "31/02/2026" },
        term_end: { value: "2026-12-31" },
      },
    });
    expect(badStart.map((w) => w.code)).toContain("invalid_term_date");
    expect(badStart.map((w) => w.code)).not.toContain("term_order");
    expect(badStart.find((w) => w.code === "invalid_term_date")).toMatchObject({
      path: "course.term_start",
      blocking: true,
    });

    const badEnd = validateDraft({
      ...valid(),
      course: {
        term_start: { value: "2026-09-01" },
        term_end: { value: "2026-13-45" },
      },
    });
    expect(badEnd.find((w) => w.code === "invalid_term_date")).toMatchObject({
      path: "course.term_end",
      blocking: true,
    });

    const dmyValid = validateDraft({
      ...valid(),
      course: {
        term_start: { value: "01/09/2026" },
        term_end: { value: "31/12/2026" },
      },
      assessments: [
        { name: "Exam", weight: 100, due_week: null, due_date: "15/10/2026" },
      ],
    });
    expect(dmyValid.filter((w) => w.blocking)).toEqual([]);

    const dmyOutside = validateDraft({
      ...valid(),
      course: {
        term_start: { value: "01/09/2026" },
        term_end: { value: "31/12/2026" },
      },
      assessments: [
        { name: "Exam", weight: 100, due_week: null, due_date: "05/01/2027" },
      ],
    });
    expect(dmyOutside.map((w) => w.code)).toContain("date_outside_term");

    const dmyReversed = validateDraft({
      ...valid(),
      course: {
        term_start: { value: "31/12/2026" },
        term_end: { value: "01/09/2026" },
      },
    });
    expect(dmyReversed.map((w) => w.code)).toContain("term_order");

    const payload = confirmationPayload({
      ...valid(),
      course: {
        term_start: { value: "01/09/2026" },
        term_end: { value: "31/12/2026" },
      },
      assessments: [
        { name: "Exam", weight: 100, due_week: null, due_date: "15/10/2026" },
      ],
    });
    expect(payload.parsed.course.term_start.value).toBe("2026-09-01");
    expect(payload.parsed.course.term_end.value).toBe("2026-12-31");
    expect(payload.parsed.assessments[0].due_date).toBe("2026-10-15");
    expect(payload.assessments[0].due_date).toBe("2026-10-15");
  });
  it.each([400, 413, 415, 422, 401, 503, 0])(
    "provides a readable Vietnamese message for HTTP %s",
    (status) => {
      expect(
        syllabusError(new BackendError(status, "internal_code")),
      ).not.toContain("internal_code");
      expect(
        syllabusError(new BackendError(status, "internal_code")).length,
      ).toBeGreaterThan(20);
    },
  );
});

it("restores reviewed syllabus metadata without parsing or losing source evidence", () => {
  const d = valid();
  const parsed = confirmationPayload(d).parsed;
  const restored = restoreSavedSyllabus({
    id: "saved",
    syllabus_id: "saved",
    course_id: "another-course",
    created_at: "2026-11-11T00:00:00Z",
    raw_text: JSON.stringify(parsed),
    learning_outcomes: d.outcomes.map((o) => ({
      ...o,
      id: "outcome-id",
      syllabus_id: "saved",
      bloom_level: "understand",
    })),
    assessments: d.assessments.map((a) => ({
      ...a,
      id: "assessment-id",
      syllabus_id: "saved",
    })),
  });
  expect(restored).toMatchObject({
    id: "saved",
    course_id: "another-course",
    status: "confirmed",
    file_name: d.file_name,
    raw_text: d.raw_text,
    source_pages: d.source_pages,
    weeks: d.weeks,
    textbooks: d.textbooks,
  });
  expect(restored.outcomes[0].source_page).toBe(1);
  expect(restored.assessments[0].source_page).toBe(2);
  expect(validateDraft(restored).some((w) => w.blocking)).toBe(false);
});
it("keeps a legacy plain-text syllabus editable without inventing review fields", () => {
  const result = restoreSavedSyllabus({
    id: "old",
    syllabus_id: "old",
    course_id: "course",
    created_at: "",
    raw_text: "Plain syllabus",
    learning_outcomes: [],
    assessments: [],
  });
  expect(result.raw_text).toBe("Plain syllabus");
  expect(result.weeks).toEqual([]);
  expect(result.source_pages).toEqual({});
  expect(validateDraft(result).some((w) => w.blocking)).toBe(true);
});

it("keeps a structured topic's hidden flag and source page", async () => {
  const topic = { title: "Hidden topic", origin: "syllabus", hidden: true, source_page: 2 };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply({ ...preview, parsed: {
    ...preview.parsed, weeks: [{ week: 1, topics: [topic, "Visible topic"] }],
  }})));
  const draft = await uploadSyllabus("Parsed text");
  expect(draft.weeks[0].topic_details?.[0]).toMatchObject({ hidden: true, source_page: 2 });
});

it("keeps a parallel topic_details hidden flag for an object topic", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply({ ...preview, parsed: {
    ...preview.parsed,
    weeks: [{ week: 1, topics: [{ title: "Trees", origin: "syllabus" }], topic_details: [{ hidden: true, source_page: 3 }] }],
  }})));
  const draft = await uploadSyllabus("Parsed text");
  expect(draft.weeks[0].topic_details?.[0]).toMatchObject({ origin: "syllabus", hidden: true, source_page: 3 });
});

it("allows confirming valid syllabi with grounded uncoded outcomes (#406)", async () => {
  const uncodedPreview: Preview = {
    ...preview,
    warnings: [],
    parsed: {
      ...preview.parsed,
      outcomes: [{ code: "", text: "Dao động điều hòa", source_page: 1 }],
      assessments: [{ title: "Exam", weight: 100, due: "21/12/2026", source_page: 2 }],
    },
  };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(reply(uncodedPreview))
    .mockResolvedValueOnce(reply({ id: "saved-uncoded" }));
  vi.stubGlobal("fetch", fetch);

  const uploaded = await uploadSyllabus("Pasted text");
  expect(uploaded.outcomes).toEqual([
    { code: "", text: "Dao động điều hòa", description: "Dao động điều hòa", source_page: 1 },
  ]);
  expect(validateDraft(uploaded).some((w) => w.blocking)).toBe(false);

  const confirmed = await confirmSyllabus(uploaded);
  expect(confirmed.status).toBe("confirmed");
  expect(fetch.mock.calls[1][0]).toMatch(/\/courses\/owned-course\/syllabus$/);

  expect(
    validateDraft({
      ...uploaded,
      outcomes: [{ code: "", description: "   ", source_page: 1 }],
    }).map((w) => w.code),
  ).toContain("outcome_empty");
});

describe("rows a schedule repeats on purpose", () => {
  it("lets review and exam rows recur without a duplicate_topic block", () => {
    const draft = {
      ...valid(),
      weeks: [
        { week: 1, topics: ["Bits and Bytes"] },
        { week: 2, topics: ["Review", "Ôn tập giữa kỳ"] },
        { week: 3, topics: ["Midterm Exam"] },
        { week: 4, topics: ["Review", "Ôn tập giữa kỳ", "Midterm Exam (SQL)"] },
      ],
    };
    expect(validateDraft(draft).map((w) => w.code)).not.toContain("duplicate_topic");
    expect(repeatsByDesign("Review of pointers")).toBe(false);
    expect(repeatsByDesign("Recurrence Relations and Midterm Exam")).toBe(false);
    // FIT@HCMUS CSC10014 holds "Case study" in weeks 4, 7 and 9 (#556).
    expect(repeatsByDesign("Case study")).toBe(true);
    expect(repeatsByDesign("Case study: library management system")).toBe(false);
  });

  it("lets a chapter heading head each of its weeks", () => {
    const draft = {
      ...valid(),
      weeks: [
        { week: 1, topics: ["Chương 1. Hàm số nhiều biến số", "1.1. Các khái niệm cơ bản"] },
        { week: 2, topics: ["Chương 1. Hàm số nhiều biến số", "1.2. Đạo hàm riêng"] },
        { week: 3, topics: ["Chủ đề 11A", "4. Bên trong máy tính"] },
        { week: 4, topics: ["Chủ đề 11A", "5. Kết nối máy tính"] },
      ],
    };
    expect(validateDraft(draft).map((w) => w.code)).not.toContain("duplicate_topic");
    expect(repeatsByDesign("Chuyên đề 11.1. Trường hấp dẫn")).toBe(true);
    expect(repeatsByDesign("Part Introduction")).toBe(false);
    // A lesson is still one week's topic (spec 9.2).
    expect(
      validateDraft({
        ...draft,
        weeks: [
          { week: 1, topics: ["1.1. Các khái niệm cơ bản"] },
          { week: 2, topics: ["1.1. Các khái niệm cơ bản"] },
        ],
      }).map((w) => w.code),
    ).toContain("duplicate_topic");
  });

  it("does not bound a final by a dated exam row among chapter weeks", () => {
    expect(isExamTitle("Thi giữa kỳ (Midterm Examination)")).toBe(true);
    expect(isExamTitle("Ma trận")).toBe(false);
    const codes = (exam: string) =>
      validateDraft({
        ...valid(),
        weeks: [
          { week: 1, topics: ["Chương 1. Sai số"], estimated: true },
          { week: 9, topics: [exam], estimated: false },
        ],
        course: { term_start: { value: "2026-09-07" }, term_end: { value: "2027-01-15" } },
        assessments: [{ name: "Thi cuối kỳ", weight: 100, due_week: 17 }],
      }).map((w) => w.code);
    expect(codes("Thi giữa kỳ (Midterm Examination)")).not.toContain("due_outside_weeks");
    expect(codes("Ôn tập và luyện đề")).toContain("due_outside_weeks");
  });

  it("keeps a final or midterm week inside a calendar schedule's upper bound", () => {
    const draft = {
      ...valid(),
      weeks: [
        { week: 1, topics: ["Foundations"] },
        { week: 2, topics: ["Retrieval"] },
        { week: 3, topics: ["Graphs"] },
        { week: 4, topics: ["Midterm"] },
      ],
      assessments: [{ name: "Midterm", weight: 100, due_week: 4 }],
    };
    expect(isExamOnlyWeek([])).toBe(false);
    expect(calendarWeekBound(draft.weeks)).toBe(4);
    expect(validateDraft(draft).map((w) => w.code)).not.toContain("due_outside_weeks");
    expect(
      validateDraft({
        ...draft,
        assessments: [{ name: "Final", weight: 100, due_week: 5 }],
      }).map((w) => w.code),
    ).toContain("due_outside_weeks");
  });
});

describe("assessment weight edge cases and syllabus_too_long (bugs 4 & 6)", () => {
  it("reports out-of-range weights without claiming total weight is 100% expected 100% ± 1", () => {
    const warnings = validateDraft({
      ...valid(),
      assessments: [
        { name: "HW", weight: -10, due_week: 1 },
        { name: "Final", weight: 110, due_week: 2 },
        { name: "Bonus", weight: 0, due_week: 2 },
      ],
    });
    expect(warnings.map((w) => w.code)).toContain("weight_range");
    expect(warnings.map((w) => w.code)).not.toContain("weights_sum");
    expect(warnings.find((w) => w.code === "weight_range")?.blocking).toBe(true);
  });

  it("does not block when all assessments have empty/null weights, but requires 100% when some have weights", async () => {
    const fetch = vi.fn().mockResolvedValue(
      reply({
        ...preview,
        warnings: [],
        parsed: {
          ...preview.parsed,
          assessments: [
            { title: "Midterm", weight: null, due_week: 1, source_page: 2 },
            { title: "Final", due_week: 2, source_page: 2 },
          ],
        },
      }),
    );
    vi.stubGlobal("fetch", fetch);
    const parsed = await uploadSyllabus("Unweighted syllabus");
    expect(parsed.assessments.map((a) => a.weight)).toEqual([undefined, undefined]);
    const unweightedWarnings = validateDraft(parsed);
    expect(unweightedWarnings.filter((w) => w.blocking)).toEqual([]);
    expect(unweightedWarnings.find((w) => w.code === "missing_weights")?.blocking).toBe(false);

    const partial = validateDraft({
      ...parsed,
      assessments: [
        { name: "Midterm", weight: 40, due_week: 1 },
        { name: "Final", weight: undefined, due_week: 2 },
      ],
    });
    expect(partial.find((w) => w.code === "weights_sum")?.blocking).toBe(true);
  });

  it("maps syllabus_too_long in syllabusError", () => {
    expect(syllabusError(new BackendError(422, "syllabus_too_long"))).toMatch(/120,000 characters/);
  });

  it("preserves explicit 0% weight across reload while still restoring backend-coerced null weights as undefined (#26)", () => {
    const withZeroAndNull: SyllabusDraft = {
      ...valid(),
      assessments: [
        { name: "Main Exam", weight: 100, due_week: 2 },
        { name: "Practice Quiz", weight: 0, due_week: 1 },
        { name: "Ungraded Survey", weight: undefined, due_week: 1 },
      ],
    };
    const payload = confirmationPayload(withZeroAndNull);
    const restored = restoreSavedSyllabus({
      id: "saved-0",
      syllabus_id: "saved-0",
      course_id: "owned-course",
      created_at: "2026-11-11T00:00:00Z",
      raw_text: JSON.stringify(payload.parsed),
      learning_outcomes: [],
      assessments: [
        { id: "a1", syllabus_id: "saved-0", name: "Main Exam", weight: 100, due_week: 2 },
        { id: "a2", syllabus_id: "saved-0", name: "Practice Quiz", weight: 0, due_week: 1 },
        // Current backend stores null as 0.0 in the non-null SQL column.
        { id: "a3", syllabus_id: "saved-0", name: "Ungraded Survey", weight: 0, due_week: 1 },
      ],
    });
    expect(restored.assessments.map((a) => a.weight)).toEqual([100, 0, undefined]);
    expect(validateDraft(restored).filter((w) => w.blocking)).toEqual([]);
  });
});

it("round-trips topic names, origins and hidden flags in confirmed syllabus metadata", () => {
  const week = { week: 1, topics: ["Trees, heaps", "Trees, heaps"], topic_details: [
    { origin: "syllabus" as const, source_page: 3, hidden: true }, { origin: "user_custom" as const },
  ] };
  const { parsed } = confirmationPayload({ ...draft, weeks: [week] });
  const saved = restoreSavedSyllabus({ id: "s", syllabus_id: "s", course_id: "c", created_at: "",
    raw_text: JSON.stringify(parsed), learning_outcomes: [], assessments: [] });
  expect(saved.weeks).toEqual([week]);
});
