// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { SyllabusDraft, Warning } from "../../api/core";
import { SyllabusReview } from "./SyllabusReview";
import { useState } from "react";
import { confirmationPayload, restoreSavedSyllabus, validateDraft } from "../../api/syllabus";

afterEach(cleanup);

// What the offline parser returns for 24_apcs_ph212_general_physics_2.txt (#290).
const estimated: SyllabusDraft = {
  id: "",
  course_id: "course",
  file_name: "Pasted content",
  pages: 1,
  raw_text: "PH212",
  status: "draft",
  course: {},
  outcomes: [],
  weeks: Array.from({ length: 10 }, (_, i) => ({
    week: i + 1,
    topics: [`Chapter ${i + 1}`],
    estimated: true,
    source_page: 1,
  })),
  assessments: [],
  textbooks: [],
  warnings: Array.from({ length: 10 }, (_, i) => ({
    code: "estimated_week",
    message: "Week number was estimated; please verify.",
    blocking: false,
    path: `weeks.${i}`,
  })),
  source_pages: { 1: "PH212" },
};

function Live({ initial, k12 }: { initial: SyllabusDraft; k12?: boolean }) {
  const [current, setCurrent] = useState(initial);
  const warnings = validateDraft(current);
  return (
    <SyllabusReview
      k12={k12}
      draft={current}
      update={(change) => setCurrent((d) => ({ ...d, ...change, status: "draft" }))}
      warnings={warnings}
      blocked={warnings.some((w) => w.blocking)}
      busy={false}
      mock={false}
      confirm={() => {}}
      generate={() => {}}
      onBack={() => {}}
      sourceChip={() => null}
    />
  );
}

it("says why Confirm is disabled and how to fix it, then enables it (#290)", async () => {
  render(<Live initial={estimated} />);
  const confirm = screen.getByRole("button", { name: "Confirm syllabus" });
  // Estimated weeks alone are a notice (#328); dates in the wrong order still block.
  expect(confirm).toHaveProperty("disabled", false);
  await userEvent.type(screen.getByLabelText("Start date"), "2026-12-07");
  await userEvent.type(screen.getByLabelText("End date"), "2026-11-30");
  expect(confirm).toHaveProperty("disabled", true);
  expect(confirm.getAttribute("aria-describedby")).toBeTruthy();
  const reason = document.getElementById(confirm.getAttribute("aria-describedby")!)!;
  expect(reason.textContent).toMatch(/Start date must be before end date/);
  await userEvent.clear(screen.getByLabelText("Start date"));
  await userEvent.type(screen.getByLabelText("Start date"), "2026-09-07");
  expect(confirm).toHaveProperty("disabled", false);
});

it("adds assessment and textbook rows to a draft that has none (#290)", async () => {
  render(<Live initial={estimated} />);
  await userEvent.click(screen.getByRole("tab", { name: "Assessments" }));
  await userEvent.click(screen.getByRole("button", { name: "+ Add assessment" }));
  expect(screen.getAllByLabelText("Assessment name")).toHaveLength(1);
  await userEvent.click(screen.getByRole("tab", { name: "Textbooks" }));
  await userEvent.click(screen.getByRole("button", { name: "+ Add textbook" }));
  expect(screen.getAllByLabelText("Textbook title")).toHaveLength(1);
});

it("shows a repeated warning once with the weeks it covers (#290)", () => {
  render(<Live initial={estimated} />);
  const alert = screen.getByRole("alert");
  expect(alert.textContent!.match(/Week number was estimated/g)).toHaveLength(1);
  expect(alert.textContent).toMatch(/weeks 1–10/);
});

it("names a grouped warning's rows by their week numbers, not their positions (#290)", () => {
  const weeks = [1, 2, 8, 15].map((week) => ({ week, topics: week > 2 ? [""] : ["Topic"] }));
  render(<Live initial={{ ...estimated, weeks, warnings: [] }} />);
  expect(screen.getByRole("alert").textContent).toMatch(/weeks 8, 15: Each week needs at least one topic/);
});

it("labels Bloom levels and assessment types with a capital letter (#290)", async () => {
  render(
    <Live
      initial={{
        ...estimated,
        outcomes: [{ code: "CLO1", description: "Explain", bloom_level: "apply" }],
      }}
    />,
  );
  expect(screen.getByRole("option", { name: "Apply" })).toBeTruthy();
  await userEvent.click(screen.getByRole("tab", { name: "Assessments" }));
  await userEvent.click(screen.getByRole("button", { name: "+ Add assessment" }));
  expect(screen.getByRole("option", { name: "Midterm" })).toBeTruthy();
});

const unreadable: Warning = {
  code: "offline_unreadable",
  message: "No weeks, outcomes or assessments could be read without the AI parser; parse with AI or enter them.",
  blocking: true,
  path: "weeks",
};
const draft: SyllabusDraft = {
  id: "",
  course_id: "course",
  file_name: "Pasted content",
  pages: 1,
  raw_text: "MIT 18.06SC syllabus",
  status: "draft",
  course: {},
  outcomes: [],
  weeks: [],
  assessments: [],
  textbooks: [],
  warnings: [unreadable],
  source_pages: { 1: "MIT 18.06SC syllabus" },
};

function review(warnings: Warning[], onParseWithAi?: () => void) {
  render(
    <SyllabusReview
      draft={draft}
      update={() => {}}
      warnings={warnings}
      blocked
      busy={false}
      mock={false}
      confirm={() => {}}
      generate={() => {}}
      onBack={() => {}}
      sourceChip={() => null}
      onParseWithAi={onParseWithAi}
    />,
  );
}

it("offers Parse with AI when the offline parser read nothing (#258)", async () => {
  const parse = vi.fn();
  review([unreadable], parse);
  await userEvent.setup().click(screen.getByRole("button", { name: "Parse with AI" }));
  expect(parse).toHaveBeenCalledOnce();
});

it("does not offer Parse with AI for other warnings or without a handler", () => {
  review([{ ...unreadable, code: "weeks_empty" }], vi.fn());
  expect(screen.queryByRole("button", { name: "Parse with AI" })).toBeNull();
  cleanup();
  review([unreadable]);
  expect(screen.queryByRole("button", { name: "Parse with AI" })).toBeNull();
});

it("enables Confirm syllabus after manually adding a week and topic to an offline_unreadable draft", async () => {
  render(<Live initial={draft} />);
  const confirm = screen.getByRole("button", { name: "Confirm syllabus" });
  expect(confirm).toHaveProperty("disabled", true);
  await userEvent.click(screen.getByRole("tab", { name: "Weeks & topics" }));
  await userEvent.click(screen.getByRole("button", { name: "+ Add week" }));
  await userEvent.type(screen.getByLabelText("Topic 1"), "Vectors and linear combinations");
  expect(confirm).toHaveProperty("disabled", false);
});

it("keeps punctuation in one topic and protects the containing week", async () => {
  render(<Live initial={{ ...estimated, weeks: [{ week: 1, topics: ["Trees"], topic_details: [{ origin: "syllabus" }] }] }} />);
  await userEvent.click(screen.getByRole("tab", { name: "Weeks & topics" }));
  const title = screen.getByLabelText("Topic 1");
  await userEvent.type(title, ", heaps, and priority queues");
  expect(title).toHaveProperty("value", "Trees, heaps, and priority queues");
  expect(screen.queryByLabelText("Topic 2")).toBeNull();
  expect(screen.getByRole("button", { name: "Delete" })).toHaveProperty("disabled", true);
  await userEvent.click(screen.getByRole("button", { name: "Add topic" }));
  await userEvent.type(screen.getByLabelText("Topic 2"), "Trees");
  await userEvent.click(screen.getByRole("button", { name: "Remove topic 2" }));
  expect(title).toHaveProperty("value", "Trees, heaps, and priority queues");
});

it("round-trips topic names, origins and hidden flags in confirmed syllabus metadata", () => {
  const week = { week: 1, topics: ["Trees, heaps", "Trees, heaps"], topic_details: [
    { origin: "syllabus" as const, source_page: 3, hidden: true }, { origin: "user_custom" as const },
  ] };
  const { parsed } = confirmationPayload({ ...estimated, weeks: [week] });
  const saved = restoreSavedSyllabus({ id: "s", syllabus_id: "s", course_id: "c", created_at: "",
    raw_text: JSON.stringify(parsed), learning_outcomes: [], assessments: [] });
  expect(saved.weeks).toEqual([week]);
});

it("uses school labels and protects original topics in the weekly editor", async () => {
  render(<Live k12 initial={{ ...estimated, weeks: [{
    week: 1, topics: ["A, B"], topic_details: [{ origin: "syllabus" }],
  }] }} />);
  await userEvent.click(screen.getByRole("tab", { name: "Tuần và chủ đề" }));
  expect(screen.getByText("Syllabus gốc")).toBeTruthy();
  expect(screen.queryByText("Xóa chủ đề 1")).toBeNull();
  await userEvent.click(screen.getByText("Thêm chủ đề"));
  expect(screen.getByText("Tự thêm")).toBeTruthy();
  await userEvent.click(screen.getByText("Xóa chủ đề 2"));
  expect(screen.getByDisplayValue("A, B")).toBeTruthy();
});

it("blocks invalid manually typed term dates and accepts DD/MM/YYYY with accessible DateField controls (#565)", async () => {
  const user = userEvent.setup();
  render(<Live initial={estimated} />);
  const confirm = screen.getByRole("button", { name: "Confirm syllabus" }) as HTMLButtonElement;
  const start = screen.getByLabelText("Start date") as HTMLInputElement;
  const end = screen.getByLabelText("End date") as HTMLInputElement;

  expect(start.closest("label")).toBeNull();
  const pickerBtn = screen.getByRole("button", { name: "Pick date for Start date" });
  expect(pickerBtn.closest("label")).toBeNull();
  expect(pickerBtn.getAttribute("aria-hidden")).toBeNull();

  await user.type(start, "31/02/2026");
  await user.type(end, "30/11/2026");
  await user.tab();
  expect(start.value).toBe("31/02/2026");
  expect(end.value).toBe("2026-11-30");
  expect(confirm.disabled).toBe(true);
  expect(screen.getByRole("alert").textContent).toMatch(/Invalid start date/);

  await user.clear(start);
  await user.type(start, "07/09/2026");
  await user.tab();
  expect(start.value).toBe("2026-09-07");
  expect(confirm.disabled).toBe(false);
});
