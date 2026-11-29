// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ExercisePointers } from "./ExercisePointers";
import * as exercisesApi from "../../api/exercises";
import type { ExercisePointer } from "../../api/exercises";

const pointer = (overrides: Partial<ExercisePointer> = {}): ExercisePointer => ({
  id: "p1",
  provider: "OpenStax",
  title: "Introduction to Computer Science",
  url: "https://openstax.org/books/introduction-computer-science/pages/2-review-questions",
  section: "chapter 2",
  exercises: "the Review Questions",
  license: "CC-BY-NC-SA-4.0",
  license_name: "Creative Commons Attribution-NonCommercial-ShareAlike 4.0",
  license_url: "https://creativecommons.org/licenses/by-nc-sa/4.0/",
  no_ai_ingest: true,
  review: null,
  ...overrides,
});

describe("ExercisePointers (#227)", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("says where the exercises are, with the license, and links to the source", async () => {
    vi.spyOn(exercisesApi, "fetchExercisePointers").mockResolvedValue([pointer()]);
    render(<ExercisePointers nodeId="n1" />);

    expect(
      await screen.findByText(/Do the Review Questions at the end of chapter 2/),
    ).toBeTruthy();
    const open = screen.getByRole("link", { name: "Open in OpenStax" });
    expect(open.getAttribute("href")).toBe(pointer().url);
    expect(open.getAttribute("rel")).toBe("noopener noreferrer");
    expect(
      screen.getByRole("link", { name: /NonCommercial-ShareAlike 4.0/ }),
    ).toBeTruthy();
  });

  it("records the learner's own confidence and shows when to review again", async () => {
    vi.spyOn(exercisesApi, "fetchExercisePointers").mockResolvedValue([pointer()]);
    const save = vi.spyOn(exercisesApi, "reviewExercisePointer").mockResolvedValue(
      pointer({
        review: {
          rating: 3,
          reviewed_at: "2030-01-07T00:00:00Z",
          due_at: "2030-01-12T00:00:00Z",
        },
      }),
    );
    render(<ExercisePointers nodeId="n1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Confident" }));
    expect(await screen.findByText(/Last rated confident/)).toBeTruthy();
    expect(save).toHaveBeenCalledWith("n1", "p1", 3);
  });

  it("shows nothing for a node without pointers", async () => {
    const load = vi.spyOn(exercisesApi, "fetchExercisePointers").mockResolvedValue([]);
    const { container } = render(<ExercisePointers nodeId="n1" />);
    await vi.waitFor(() => expect(load).toHaveBeenCalled());
    expect(container.innerHTML).toBe("");
  });
});
