// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ExerciseReview } from "./ExerciseReview";
import * as exercisesApi from "../../api/exercises";
import type { ReviewExercise } from "../../api/exercises";

const quote = (overrides: Partial<ReviewExercise> = {}): ReviewExercise => ({
  id: "e1",
  type: "mcq",
  prompt: "Kết quả của biểu thức 7 // 2 trong Python là gì?",
  choices: ["3.5", "3"],
  location: "Câu 2.",
  answer: "B",
  removed: false,
  citation: {
    source_id: "s1",
    resource_id: null,
    title: "exam_midterm.pdf",
    page: 1,
    url: null,
    institution: null,
    license: "private",
  },
  ...overrides,
});

describe("ExerciseReview (#226)", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("lists each quote with its own page and opens that page", async () => {
    vi.spyOn(exercisesApi, "fetchExerciseReview").mockResolvedValue([quote()]);
    const open = vi.fn();
    render(<ExerciseReview nodeId="n1" onOpenMaterialPage={open} />);

    expect(
      await screen.findByText(/7 \/\/ 2 trong Python là gì\?/),
    ).toBeTruthy();
    expect(screen.getByText(/1 of 1 kept/)).toBeTruthy();
    expect(screen.getByText("exam_midterm.pdf · page 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open page 1" }));
    expect(open).toHaveBeenCalledWith("s1", 1);
  });

  it("removes a wrong quote and can bring it back", async () => {
    vi.spyOn(exercisesApi, "fetchExerciseReview").mockResolvedValue([quote()]);
    const save = vi
      .spyOn(exercisesApi, "reviewExercise")
      .mockImplementation(async (_node, _id, removed) => quote({ removed }));
    render(<ExerciseReview nodeId="n1" />);

    fireEvent.click(
      await screen.findByRole("button", { name: "Remove Câu 2." }),
    );
    expect(
      await screen.findByRole("button", { name: "Restore Câu 2." }),
    ).toBeTruthy();
    expect(screen.getByText(/0 of 1 kept/)).toBeTruthy();
    expect(save).toHaveBeenCalledWith("n1", "e1", true);

    fireEvent.click(screen.getByRole("button", { name: "Restore Câu 2." }));
    expect(
      await screen.findByRole("button", { name: "Remove Câu 2." }),
    ).toBeTruthy();
    expect(save).toHaveBeenLastCalledWith("n1", "e1", false);
  });

  it("shows nothing for a node whose material quotes no exercise", async () => {
    const fetched = vi
      .spyOn(exercisesApi, "fetchExerciseReview")
      .mockResolvedValue([]);
    const { container } = render(<ExerciseReview nodeId="n1" />);
    await vi.waitFor(() => expect(fetched).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});
