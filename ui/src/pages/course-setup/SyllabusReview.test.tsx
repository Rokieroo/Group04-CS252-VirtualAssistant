// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { SyllabusDraft, Warning } from "../../api/core";
import { SyllabusReview } from "./SyllabusReview";

afterEach(cleanup);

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
