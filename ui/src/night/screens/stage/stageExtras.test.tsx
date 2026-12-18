// @vitest-environment jsdom
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderNight } from "../../test/renderNight";
import { stageTone } from "../roadmap/model";
import { MyFiles } from "./MyFiles";
import { Practice } from "./Practice";
import { SourcePage } from "./SourcePage";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

const ME = { id: "u1", name: "Minh", timezone: "UTC", account_level: "university" };
const COURSES = [{ id: "c1", title: "Algorithms", code: "CS163" }];

it("aligns stageTone for self_marked and gate-locked in_progress stages", () => {
  expect(stageTone("self_marked", null, false)).toBe("known");
  expect(stageTone("in_progress", null, true)).toBe("locked");
  expect(stageTone("in_progress", null, false)).toBe("progress");
  expect(stageTone("verified_passed", null, true)).toBe("done");
});

it("SourcePage displays stored file pages, highlights quote, and paginates", async () => {
  renderNight(
    <SourcePage
      courseId="c1"
      source={{ sourceId: "s1", page: 1, label: "Slides · p.1", quote: "divide and conquer" }}
      onClose={() => {}}
    />,
    {
      route: "stage",
      api: (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return COURSES;
        if (p === "/courses/c1/sources")
          return [
            { id: "s1", file_name: "Slides.pdf", kind: "material", page: 1, text: "Merge sort uses divide and conquer to sort." },
            { id: "s2", file_name: "Slides.pdf", kind: "material", page: 2, text: "Merging two halves takes linear time." },
          ];
        return undefined;
      },
    },
  );
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText("divide and conquer").tagName).toBe("MARK");
  fireEvent.click(within(dialog).getByRole("button", { name: /Next/ }));
  expect(await within(dialog).findByText("Merging two halves takes linear time.")).toBeTruthy();
  expect(within(dialog).getByText("2 / 2")).toBeTruthy();
});

it("SourcePage shows a missing alert when the file page is absent and falls back to the quote", async () => {
  renderNight(
    <SourcePage
      courseId="c1"
      source={{ sourceId: "missing", page: 3, label: "Missing.pdf · p.3", quote: "fallback quote" }}
      onClose={() => {}}
    />,
    {
      route: "stage",
      api: (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return COURSES;
        if (p === "/courses/c1/sources") return [];
        return undefined;
      },
    },
  );
  expect(await screen.findByText("This source page could not be found.")).toBeTruthy();
  expect(screen.getByText(/fallback quote/)).toBeTruthy();
});

it("SourcePage renders catalog quote directly when sourceId is absent", async () => {
  renderNight(
    <SourcePage source={{ sourceId: null, page: null, label: "MIT OCW · Lec 2", quote: "Recurrence relation." }} onClose={() => {}} />,
    {
      route: "stage",
      api: (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return COURSES;
        return undefined;
      },
    },
  );
  expect(await screen.findByText(/Recurrence relation\./)).toBeTruthy();
});

it("MyFiles shows attached and suggested files and lets learners attach or remove them", async () => {
  const puts: { path: string; body: unknown }[] = [];
  const onCount = vi.fn();
  renderNight(<MyFiles nodeId="n1" onCount={onCount} />, {
    route: "stage",
    api: (m, p, b) => {
      if (p === "/me") return ME;
      if (p === "/courses") return COURSES;
      if (m === "GET" && p === "/roadmap-nodes/n1/materials")
        return {
          node_id: "n1",
          files: [
            { file_name: "Attached.pdf", status: "attached", pages: [{ source_id: "a1", page: 1, confidence: 1, method: "manual" }] },
            { file_name: "Suggested.pdf", status: "suggested", pages: [{ source_id: "s1", page: 2, confidence: 0.7, method: "auto" }] },
          ],
        };
      if (m === "PUT" && p.startsWith("/roadmap-nodes/n1/materials/")) {
        puts.push({ path: p, body: b });
        return {};
      }
      return undefined;
    },
  });
  expect(await screen.findByText("Attached.pdf")).toBeTruthy();
  expect(screen.getByText(/Does Suggested\.pdf belong to this stage\?/)).toBeTruthy();
  expect(onCount).toHaveBeenCalledWith(2);

  fireEvent.click(screen.getByRole("button", { name: "Attach" }));
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  await vi.waitFor(() => {
    expect(puts).toContainEqual({ path: "/roadmap-nodes/n1/materials/s1", body: { attached: true } });
    expect(puts).toContainEqual({ path: "/roadmap-nodes/n1/materials/a1", body: { attached: false } });
  });
});

it("MyFiles shows a retryable alert when loading materials fails", async () => {
  let ok = false;
  renderNight(<MyFiles nodeId="n1" />, {
    route: "stage",
    api: (_m, p) => {
      if (p === "/me") return ME;
      if (p === "/courses") return COURSES;
      if (p === "/roadmap-nodes/n1/materials") {
        if (!ok) return Response.json({ detail: "boom" }, { status: 500 });
        return { node_id: "n1", files: [] };
      }
      return undefined;
    },
  });
  expect(await screen.findByRole("alert")).toBeTruthy();
  ok = true;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("No files for this stage yet.")).toBeTruthy();
});

it("Practice displays saved check history and exercise attempt verdicts", async () => {
  renderNight(<Practice nodeId="n1" locked={false} onResult={() => {}} onOpenSource={() => {}} onShowSources={() => {}} />, {
    route: "stage",
    api: (_m, p) => {
      if (p === "/me") return ME;
      if (p === "/courses") return COURSES;
      if (p === "/roadmap-nodes/n1/exercises")
        return {
          node_id: "n1",
          count: 1,
          exercises: [
            {
              id: "ex1",
              type: "short",
              prompt: "State merge sort complexity.",
              choices: [],
              citation: { source_id: "p1", resource_id: null, title: "Slides.pdf", page: 2, url: null, institution: null, license: "private" },
            },
          ],
        };
      if (p === "/roadmap-nodes/n1/exercises/pointers") return [];
      if (p === "/roadmap-nodes/n1/exercises/attempts")
        return {
          node_id: "n1",
          attempts: [{ id: "ea1", exercise_id: "ex1", response: "O(n log n)", correct: true, created_at: "2026-12-17T10:00:00Z" }],
        };
      if (p === "/roadmap-nodes/n1/assessment/attempts")
        return {
          node_id: "n1",
          attempts: [
            {
              attempt_id: "att1",
              submitted_at: "2026-12-17T11:00:00Z",
              score_pct: 80,
              best_test_score: 80,
              passed: true,
              threshold_pct: 70,
              new_status: "verified_passed",
              weak_topics: [],
            },
          ],
        };
      return undefined;
    },
  });
  expect(await screen.findByText("Check history")).toBeTruthy();
  expect(screen.getByText("80%")).toBeTruthy();
  expect(screen.getByText("Mastered")).toBeTruthy();
  expect(await screen.findByText(/1 attempt · Correct\./)).toBeTruthy();
  expect(screen.getByText(/Last: O\(n log n\)/)).toBeTruthy();
});
