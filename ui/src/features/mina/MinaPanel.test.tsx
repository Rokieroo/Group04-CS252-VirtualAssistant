// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MinaPanel } from "./MinaPanel";
import { reviewPrompt } from "./suggestions";
import type { CourseInsightsOut } from "../../api/pathlyV1Mock";
import { minaAccess } from "./access";
import type { User } from "../../api";

vi.mock("../../api/backend", () => ({ call: vi.fn().mockResolvedValue({ items: [] }) }));
afterEach(cleanup);

it("offers review only for the matching course below the pass threshold", () => {
  const result = { course_id: "a", last_test_score_pct: 0 } as CourseInsightsOut;
  expect(reviewPrompt(result, "a")).toContain("0%");
  expect(reviewPrompt(result, "b")).toBe("");
  expect(reviewPrompt({ ...result, last_test_score_pct: 70 }, "a")).toBe("");
  expect(reviewPrompt({ ...result, last_test_score_pct: null }, "a")).toBe("");
});

it.each([
  ["k12", 1999, true],
  ["university", null, true],
  ["university", new Date().getFullYear() - 17, true],
  ["university", 1999, false],
] as const)("blocks stale adult access for %s / %s / %s", (account_level, birth_year, girlfriend_mode_allowed) => {
  expect(minaAccess({ account_level, birth_year, girlfriend_mode_allowed, girlfriend_access: "available" } as User)).toBe("hidden");
});

it("keeps one conversation and draft through tab changes and minimizing", () => {
  const panel = (label: string, open: boolean) =>
    <MinaPanel context={open ? {} : null} label={label} hidden={false} onOpen={vi.fn()} onClose={vi.fn()}>
      <textarea aria-label="Draft" />
    </MinaPanel>;
  const view = render(panel("Roadmap", true));
  fireEvent.change(screen.getByLabelText("Draft"), { target: { value: "review" } });
  view.rerender(panel("Library", false));
  expect(screen.queryByRole("textbox")).toBeNull();
  view.rerender(panel("Schedule", true));
  expect(screen.getByText("Schedule")).toBeTruthy();
  expect(screen.getByDisplayValue("review")).toBeTruthy();
});
