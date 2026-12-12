// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import type { SyllabusDraft } from "../../../api/core";
import { clearDrafts, keepDraft, readDraft } from "./drafts";

afterEach(() => vi.restoreAllMocks());

it("clearDrafts forgets drafts in storage and in memory, so the next learner can't open them", () => {
  const draft = { weeks: [], outcomes: [], assessments: [], textbooks: [], warnings: [] } as unknown as SyllabusDraft;
  keepDraft("a", draft);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("full");
  });
  keepDraft("b", draft); // storage refused: kept in memory
  vi.restoreAllMocks();
  expect(readDraft("a")).not.toBeNull();
  expect(readDraft("b")).not.toBeNull();
  clearDrafts();
  expect(readDraft("a")).toBeNull();
  expect(readDraft("b")).toBeNull();
});
