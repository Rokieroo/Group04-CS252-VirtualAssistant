// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MinaPanel } from "./MinaPanel";
import { reviewPrompt } from "./suggestions";
import type { CourseInsightsOut } from "../../api/pathlyV1Mock";
import { minaAccess } from "./access";
import type { User } from "../../api";
import { CompanionThread } from "../../components/CompanionThread";
import { call } from "../../api/backend";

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

it("focuses close button only on closed-to-open transition and defers suggestions until open", () => {
  vi.mocked(call).mockClear();
  const view = render(
    <MinaPanel context={null} label="Library" hidden={false} onOpen={vi.fn()} onClose={vi.fn()}>
      <textarea aria-label="Draft" />
    </MinaPanel>,
  );
  expect(call).not.toHaveBeenCalled();

  view.rerender(
    <MinaPanel context={{}} label="Library" hidden={false} onOpen={vi.fn()} onClose={vi.fn()}>
      <textarea aria-label="Draft" />
    </MinaPanel>,
  );
  expect(call).toHaveBeenCalledWith("/today");
  const closeBtn = screen.getByRole("button", { name: "Minimize Mina" });
  expect(document.activeElement).toBe(closeBtn);

  const draft = screen.getByLabelText("Draft");
  draft.focus();
  expect(document.activeElement).toBe(draft);

  view.rerender(
    <MinaPanel context={{}} label="Schedule" hidden={false} onOpen={vi.fn()} onClose={vi.fn()}>
      <textarea aria-label="Draft" />
    </MinaPanel>,
  );
  expect(document.activeElement).toBe(draft);
});

it("inserts initialMessage once pending clears without replaying or overwriting over-limit drafts", () => {
  const view = render(
    <CompanionThread
      initialMessage="Help me review"
      name="Mina"
      description="Study Buddy"
      messages={[]}
      canSend={true}
      pending={true}
      onSend={vi.fn()}
    />,
  );
  const input = screen.getByLabelText("Message") as HTMLTextAreaElement;
  expect(input.value).toBe("");

  view.rerender(
    <CompanionThread
      initialMessage="Help me review"
      name="Mina"
      description="Study Buddy"
      messages={[]}
      canSend={true}
      pending={false}
      onSend={vi.fn()}
    />,
  );
  expect(input.value).toBe("Help me review");

  fireEvent.change(input, { target: { value: "x".repeat(3995) } });
  view.rerender(
    <CompanionThread
      initialMessage="Help me review"
      name="Mina"
      description="Study Buddy"
      messages={[]}
      canSend={true}
      pending={true}
      onSend={vi.fn()}
    />,
  );
  view.rerender(
    <CompanionThread
      initialMessage="Help me review"
      name="Mina"
      description="Study Buddy"
      messages={[]}
      canSend={true}
      pending={false}
      onSend={vi.fn()}
    />,
  );
  expect(input.value).toBe("x".repeat(3995));

  view.rerender(
    <CompanionThread
      initialMessage="Another suggestion"
      name="Mina"
      description="Study Buddy"
      messages={[]}
      canSend={true}
      pending={false}
      onSend={vi.fn()}
    />,
  );
  expect(input.value).toBe("x".repeat(3995));
  expect(screen.getByRole("status").textContent).toContain("Another suggestion");
});
