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

  it("keeps the pointers after a failed save and shows what the server kept", async () => {
    const saved = pointer({
      review: { rating: 2, reviewed_at: "2030-01-07T00:00:00Z", due_at: "2030-01-08T00:00:00Z" },
    });
    const load = vi
      .spyOn(exercisesApi, "fetchExercisePointers")
      .mockResolvedValueOnce([pointer()])
      .mockResolvedValue([saved]);
    vi.spyOn(exercisesApi, "reviewExercisePointer").mockRejectedValue(new Error("Network error"));
    render(<ExercisePointers nodeId="n1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Shaky" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(await screen.findByText(/Last rated shaky/)).toBeTruthy(); // reloaded after the failure
    expect(screen.getByRole("link", { name: "Open in OpenStax" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    await vi.waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(load).toHaveBeenCalledTimes(3);
  });

  it("keeps a saved rating when a reload from before the save answers late", async () => {
    let finishReload: (list: ExercisePointer[]) => void = () => {};
    vi.spyOn(exercisesApi, "fetchExercisePointers")
      .mockResolvedValueOnce([pointer()]) // first load
      .mockResolvedValueOnce([pointer()]) // refresh after the failed save
      .mockReturnValueOnce(new Promise((resolve) => (finishReload = resolve))); // Reload
    vi.spyOn(exercisesApi, "reviewExercisePointer")
      .mockRejectedValueOnce(new Error("Network error"))
      .mockResolvedValue(
        pointer({
          review: { rating: 4, reviewed_at: "2030-01-07T00:00:00Z", due_at: "2030-01-20T00:00:00Z" },
        }),
      );
    render(<ExercisePointers nodeId="n1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Shaky" }));
    fireEvent.click(await screen.findByRole("button", { name: "Reload" }));
    fireEvent.click(screen.getByRole("button", { name: "Easy" }));
    expect(await screen.findByText(/Last rated easy/)).toBeTruthy();

    finishReload([pointer()]); // still says "not rated": it began before the save
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByText(/Last rated easy/)).toBeTruthy();
  });

  it("shows the next node's pointers when a save for the previous node finishes late", async () => {
    let finishSave: (saved: ExercisePointer) => void = () => {};
    let finishNext: (list: ExercisePointer[]) => void = () => {};
    vi.spyOn(exercisesApi, "fetchExercisePointers")
      .mockResolvedValueOnce([pointer()])
      .mockReturnValueOnce(new Promise((resolve) => (finishNext = resolve)));
    vi.spyOn(exercisesApi, "reviewExercisePointer").mockReturnValue(
      new Promise((resolve) => (finishSave = resolve)),
    );
    const { rerender } = render(<ExercisePointers nodeId="n1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Easy" }));
    rerender(<ExercisePointers nodeId="n2" />);
    finishSave(pointer({ review: { rating: 4, reviewed_at: "2030-01-07T00:00:00Z", due_at: "2030-01-20T00:00:00Z" } }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    finishNext([pointer({ id: "p2", section: "chapter 9" })]);

    expect(await screen.findByText(/at the end of chapter 9/)).toBeTruthy();
    expect(screen.queryByText(/Last rated/)).toBeNull();
  });

  it("drops a save from an earlier visit when the learner comes back to the node", async () => {
    let finishSave: (saved: ExercisePointer) => void = () => {};
    let finishReturn: (list: ExercisePointer[]) => void = () => {};
    vi.spyOn(exercisesApi, "fetchExercisePointers")
      .mockResolvedValueOnce([pointer()]) // n1
      .mockResolvedValueOnce([pointer({ id: "p2", section: "chapter 9" })]) // n2
      .mockReturnValueOnce(new Promise((resolve) => (finishReturn = resolve))); // n1 again
    vi.spyOn(exercisesApi, "reviewExercisePointer").mockReturnValue(
      new Promise((resolve) => (finishSave = resolve)),
    );
    const { rerender } = render(<ExercisePointers nodeId="n1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Easy" }));
    rerender(<ExercisePointers nodeId="n2" />);
    expect(await screen.findByText(/at the end of chapter 9/)).toBeTruthy();
    rerender(<ExercisePointers nodeId="n1" />);
    finishSave(pointer({ review: { rating: 4, reviewed_at: "2030-01-07T00:00:00Z", due_at: "2030-01-20T00:00:00Z" } }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    finishReturn([pointer({ review: { rating: 4, reviewed_at: "2030-01-07T00:00:00Z", due_at: "2030-01-20T00:00:00Z" } })]);

    expect(await screen.findByText(/Last rated easy/)).toBeTruthy(); // the fresh load, not an empty panel
  });

  it("offers a reload when the pointers fail to load", async () => {
    vi.spyOn(exercisesApi, "fetchExercisePointers")
      .mockRejectedValueOnce(new Error("unreachable"))
      .mockResolvedValue([pointer()]);
    render(<ExercisePointers nodeId="n1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Reload" }));
    expect(await screen.findByRole("link", { name: "Open in OpenStax" })).toBeTruthy();
  });

  it("shows nothing for a node without pointers", async () => {
    const load = vi.spyOn(exercisesApi, "fetchExercisePointers").mockResolvedValue([]);
    const { container } = render(<ExercisePointers nodeId="n1" />);
    await vi.waitFor(() => expect(load).toHaveBeenCalled());
    expect(container.innerHTML).toBe("");
  });
});
