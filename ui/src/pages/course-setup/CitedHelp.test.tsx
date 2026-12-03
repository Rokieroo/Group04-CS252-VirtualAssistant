// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CitedHelp } from "./CitedHelp";
import type { ExerciseItem } from "../../api/exercises";
import { json, stubFetch } from "../../test/fetchStub";

const makeExercise = (id = "ex-1", prompt: string | null = "Explain recursion."): ExerciseItem => ({
  id,
  type: "short",
  prompt,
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

const hint = (level: number, content: string, reason: string | null = null) =>
  json({
    exercise_id: "ex-1",
    level,
    refused: reason !== null,
    reason,
    content,
    citation: makeExercise().citation,
  });

const help = () => screen.findByRole("status", { name: "Exercise help" });

beforeEach(() => sessionStorage.setItem("pathly.session", "tok"));

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("CitedHelp (#163, #280)", () => {
  it("walks hint levels 1 -> 2 -> 3, unlocking the solution only after an attempt", async () => {
    const levels: number[] = [];
    const attempts: unknown[] = [];
    stubFetch((path, init) => {
      if (path === "/api/v1/roadmap-nodes/node-1/exercises/ex-1/hints") {
        const { level } = JSON.parse(String(init.body));
        levels.push(level);
        if (level === 3 && !attempts.length)
          return hint(1, "Attempt an answer first.", "attempt_first");
        return hint(level, ["Concept cue", "Check base case", "Full solution"][level - 1]);
      }
      if (path === "/api/v1/roadmap-nodes/node-1/exercises/ex-1/attempts") {
        attempts.push(JSON.parse(String(init.body)));
        return json({ correct: false, source_answer: "SECRET KEY" }, 201);
      }
      if (path === "/api/v1/roadmap-nodes/node-1/ask") {
        return json({
          answer: "Base case stops recursion.",
          citations: [{ file_name: "Notes.pdf", page: 2 }, { file_name: null, page: null }],
        });
      }
    });

    render(<CitedHelp nodeId="node-1" item={makeExercise()} />);

    fireEvent.click(screen.getByRole("button", { name: "Show hint" }));
    expect((await help()).textContent).toBe("Concept cue · Notes.pdf, p. 2");
    fireEvent.click(screen.getByRole("button", { name: "Show hint level 2" }));
    expect((await help()).textContent).toBe("Check base case · Notes.pdf, p. 2");

    const level3 = screen.getByRole("button", { name: "Show hint level 3" });
    fireEvent.click(level3);
    expect((await help()).textContent).toBe("Attempt an answer first.");
    expect(level3).toHaveProperty("disabled", false);

    const submit = screen.getByRole("button", { name: "Submit answer" });
    expect(submit).toHaveProperty("disabled", true);
    fireEvent.change(screen.getByLabelText("Your answer"), { target: { value: "  it calls itself " } });
    fireEvent.click(submit);
    expect((await help()).textContent).toBe("Not correct yet.");
    expect(attempts).toEqual([{ response: "it calls itself" }]);
    expect(screen.queryByText(/SECRET KEY/)).toBeNull();

    fireEvent.click(level3);
    expect((await help()).textContent).toBe("Full solution · Notes.pdf, p. 2");
    expect(level3).toHaveProperty("disabled", true);
    expect(levels).toEqual([1, 2, 3, 3]);

    fireEvent.click(screen.getByRole("button", { name: "Find answer in material" }));
    expect((await help()).textContent).toBe("Base case stops recursion. · Notes.pdf, p. 2 · Source");
  });

  it("stops when a graded milestone refuses level 3 and surfaces request errors", async () => {
    let fail = false;
    stubFetch((path, init) => {
      if (fail) return json({ detail: "Help unavailable" }, 503);
      if (path.endsWith("/hints")) {
        const { level } = JSON.parse(String(init.body));
        return level === 3 ? hint(1, "Graded: no solutions.", "graded") : hint(level, "Cue");
      }
    });

    render(<CitedHelp nodeId="node-1" item={makeExercise()} />);

    fireEvent.click(screen.getByRole("button", { name: "Show hint" }));
    fireEvent.click(await screen.findByRole("button", { name: "Show hint level 2" }));
    const level3 = await screen.findByRole("button", { name: "Show hint level 3" });
    fireEvent.click(level3);
    expect((await help()).textContent).toBe("Graded: no solutions.");
    expect(level3).toHaveProperty("disabled", true);

    fail = true;
    fireEvent.click(screen.getByRole("button", { name: "Find answer in material" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Help unavailable");
  });

  it("offers hints but no material search for a link-only exercise without a prompt", () => {
    render(<CitedHelp nodeId="node-1" item={makeExercise("ex-1", null)} />);
    expect(screen.queryByRole("button", { name: "Find answer in material" })).toBeNull();
    expect(screen.getByRole("button", { name: "Show hint" })).toBeTruthy();
  });

  it("drops a late reply once the caller re-keys it for another exercise", async () => {
    let resolveSlow!: (res: Response) => void;
    stubFetch((path) => {
      if (path.includes("/ex-1/hints"))
        return new Promise<Response>((resolve) => {
          resolveSlow = resolve;
        });
      return hint(1, "Hint for exercise 2");
    });

    const { rerender } = render(<CitedHelp key="ex-1" nodeId="node-1" item={makeExercise("ex-1")} />);
    fireEvent.click(screen.getByRole("button", { name: "Show hint" }));
    rerender(<CitedHelp key="ex-2" nodeId="node-1" item={makeExercise("ex-2")} />);

    const stale = hint(1, "Stale hint from exercise 1");
    resolveSlow(stale);
    // Wait until the stale body is read and every continuation has run.
    await vi.waitFor(() => expect(stale.bodyUsed).toBe(true));
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));

    expect(screen.queryByText(/Stale hint/)).toBeNull();
    expect(screen.getByRole("button", { name: "Show hint" })).toHaveProperty("disabled", false);
    fireEvent.click(screen.getByRole("button", { name: "Show hint" }));
    expect((await help()).textContent).toBe("Hint for exercise 2 · Notes.pdf, p. 2");
  });
});
