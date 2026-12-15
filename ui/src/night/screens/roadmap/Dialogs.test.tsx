// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import * as placementApi from "../../../api/placement";
import type { PlacementState } from "../../../api/placement";
import { PlacementModal } from "./Dialogs";
import { labelsFor } from "./labels";

const nothingToAsk: PlacementState = {
  id: "p1",
  roadmap_id: "r1",
  status: "finished",
  asked: 0,
  max_questions: 10,
  question: null,
  known: [],
  unknown: [],
  skipped: ["n1", "n2"],
  total_minutes: 120,
  known_minutes: 0,
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it.each([
  [false, "No questions to ask yet"],
  [true, "Chưa có câu hỏi để kiểm tra"],
])("explains a placement with no question instead of calling it done (k12=%s)", async (k12, title) => {
  vi.spyOn(placementApi, "startPlacement").mockResolvedValue(nothingToAsk);
  const L = labelsFor(k12);
  const onFinished = vi.fn();
  render(<PlacementModal roadmapId="r1" L={L} onClose={() => {}} onFinished={onFinished} />);

  expect(await screen.findByText(title)).toBeTruthy();
  expect(screen.queryByText(L.plDone)).toBeNull();
  expect(onFinished).not.toHaveBeenCalled();
});
