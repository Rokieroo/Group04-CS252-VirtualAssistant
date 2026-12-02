// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CitedHelp } from "./CitedHelp";
import type { ExerciseItem } from "../../api/exercises";
import { json, stubFetch } from "../../test/fetchStub";

const makeExercise = (id = "ex-1"): ExerciseItem => ({
  id,
  type: "short",
  prompt: "Explain recursion.",
  choices: [],
  citation: {
    source_id: "src-1",
    resource_id: null,
    title: "Notes.pdf",
    page: 2,
    url: null,
    institution: null,
    license: "private",
  },
});

beforeEach(() => sessionStorage.setItem("pathly.session", "tok"));

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("CitedHelp (#163, #280)", () => {
  it("walks hint levels 1 -> 2 -> 3, retries attempt_first refusals without showing solution, and finds answer in material", async () => {
    const levels: number[] = [];
    let attemptBlocked = true;
    stubFetch((path, init) => {
      if (path.endsWith("/hints") && init.method === "POST") {
        const { level } = JSON.parse(String(init.body));
        levels.push(level);
        if (level === 3 && attemptBlocked) {
          attemptBlocked = false;
          return json({
            exercise_id: "ex-1",
            level: 3,
            refused: true,
            reason: "attempt_first",
            content: "Submit an attempt before unlocking the solution.",
            citation: makeExercise().citation,
          });
        }
        return json({
          exercise_id: "ex-1",
          level,
          refused: false,
          reason: null,
          content: [`Concept cue`, `Check base case`, `Full solution`][level - 1],
          citation: makeExercise().citation,
        });
      }
      if (path.endsWith("/ask") && init.method === "POST") {
        return json({
          answer: "Base case stops recursion.",
          citations: [{ file_name: "Notes.pdf", page: 2 }],
        });
      }
    });

    render(<CitedHelp nodeId="node-1" item={makeExercise()} />);

    fireEvent.click(screen.getByRole("button", { name: "Show hint" }));
    expect((await screen.findByRole("status", { name: "Exercise help" })).textContent).toContain(
      "Concept cue · Notes.pdf, p. 2",
    );

    fireEvent.click(screen.getByRole("button", { name: "Show hint level 2" }));
    expect((await screen.findByRole("status", { name: "Exercise help" })).textContent).toContain(
      "Check base case · Notes.pdf, p. 2",
    );

    // First level 3 refused with attempt_first: stays enabled at level 3
    const level3 = screen.getByRole("button", { name: "Show hint level 3" });
    fireEvent.click(level3);
    expect((await screen.findByRole("status", { name: "Exercise help" })).textContent).toBe(
      "Submit an attempt before unlocking the solution.",
    );
    expect(level3).toHaveProperty("disabled", false);

    // Retry level 3 succeeds and disables further hints
    fireEvent.click(level3);
    expect((await screen.findByRole("status", { name: "Exercise help" })).textContent).toContain(
      "Full solution · Notes.pdf, p. 2",
    );
    expect(level3).toHaveProperty("disabled", true);
    expect(levels).toEqual([1, 2, 3, 3]);

    // Find answer in material works independently
    fireEvent.click(screen.getByRole("button", { name: "Find answer in material" }));
    expect((await screen.findByRole("status", { name: "Exercise help" })).textContent).toBe(
      "Base case stops recursion. · Notes.pdf, p. 2",
    );
  });

  it("stops permanently when a graded milestone refuses level 3 and surfaces request errors", async () => {
    let fail = false;
    stubFetch((path) => {
      if (fail) return json({ detail: "Help unavailable" }, 503);
      if (path.endsWith("/hints")) {
        return json({
          exercise_id: "ex-1",
          level: 1,
          refused: true,
          reason: "graded",
          content: "Hints for graded milestones do not reveal solutions.",
          citation: makeExercise().citation,
        });
      }
    });

    render(<CitedHelp nodeId="node-1" item={makeExercise()} />);

    const hintBtn = screen.getByRole("button", { name: "Show hint" });
    fireEvent.click(hintBtn);
    expect((await screen.findByRole("status", { name: "Exercise help" })).textContent).toBe(
      "Hints for graded milestones do not reveal solutions.",
    );
    expect(hintBtn).toHaveProperty("disabled", true);

    fail = true;
    fireEvent.click(screen.getByRole("button", { name: "Find answer in material" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Help unavailable");
  });

  it("resets hint progression and drops late responses when switching exercises", async () => {
    let resolveSlow!: (res: Response) => void;
    stubFetch((path) => {
      if (path.includes("/ex-1/hints"))
        return new Promise<Response>((resolve) => {
          resolveSlow = resolve;
        });
      return json({
        exercise_id: "ex-2",
        level: 1,
        refused: false,
        reason: null,
        content: "Hint for exercise 2",
        citation: makeExercise("ex-2").citation,
      });
    });

    const { rerender } = render(<CitedHelp nodeId="node-1" item={makeExercise("ex-1")} />);

    fireEvent.click(screen.getByRole("button", { name: "Show hint" }));
    rerender(<CitedHelp nodeId="node-1" item={makeExercise("ex-2")} />);

    resolveSlow(
      json({
        exercise_id: "ex-1",
        level: 1,
        refused: false,
        reason: null,
        content: "Stale hint from exercise 1",
        citation: makeExercise("ex-1").citation,
      }),
    );
    await Promise.resolve();
    await Promise.resolve();

    expect(screen.queryByText(/Stale hint from exercise 1/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show hint" }));
    expect((await screen.findByRole("status", { name: "Exercise help" })).textContent).toContain(
      "Hint for exercise 2",
    );
  });
});
