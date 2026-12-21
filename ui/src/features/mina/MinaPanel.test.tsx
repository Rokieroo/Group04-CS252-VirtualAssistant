// @vitest-environment jsdom
import { act, waitFor, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MinaPanel } from "./MinaPanel";
import { MinaFrame } from "./frame";
import { useContext } from "react";
import { createPortal } from "react-dom";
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
  expect(reviewPrompt({ ...result, last_test_score_pct: 80 }, "a")).toBe("");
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
  expect(screen.getByRole("complementary", { name: "Mina · Schedule" })).toBeTruthy();
  expect(screen.getByDisplayValue("review")).toBeTruthy();
});

it("focuses close only on opening and avoids immediate requests during navigation", () => {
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
  expect(call).not.toHaveBeenCalled();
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

it("re-inserts a repeated Ask Mina prompt only for a new request id", () => {
  const thread = (requestId: number) => (
    <CompanionThread initialMessage="Help me review" initialMessageId={requestId}
      name="Mina" description="Study Buddy" messages={[]} canSend={true} pending={false} onSend={vi.fn()} />
  );
  const view = render(thread(1));
  const input = screen.getByLabelText("Message") as HTMLTextAreaElement;
  expect(input.value).toBe("Help me review");
  fireEvent.change(input, { target: { value: "" } });
  view.rerender(thread(1));
  expect(input.value).toBe("");
  view.rerender(thread(2));
  expect(input.value).toBe("Help me review");
});

it("refreshes while minimized, dismisses a suggestion and ignores a late course response", async () => {
  const { notifyStudyChange } = await import("./events");
  let finish!: (value: unknown) => void;
  vi.mocked(call).mockClear()
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce({ course_id: "b", last_test_score_pct: 50 })
    .mockResolvedValueOnce({ course_id: "b", last_test_score_pct: 30 });
  const panel = (courseId: string, open = false) =>
    <MinaPanel label="Library" courseId={courseId} context={open ? {} : null}
      onSuggest={vi.fn()} onOpen={vi.fn()} onClose={vi.fn()} hidden={false} k12>
      <textarea />
    </MinaPanel>;
  const view = render(panel("a"));
  await waitFor(() => expect(call).toHaveBeenCalledWith("/courses/a/insights"));
  view.rerender(panel("b"));
  await screen.findByRole("img", { name: "Có gợi ý học tập" });
  await act(async () => finish({ course_id: "a", last_test_score_pct: 10 }));
  view.rerender(panel("b", true));
  expect(screen.getByText(/Mình đạt 50%/)).toBeTruthy();
  fireEvent.click(screen.getByLabelText("Bỏ qua gợi ý"));
  expect(screen.queryByText(/Mình đạt/)).toBeNull();
  view.rerender(panel("b"));
  notifyStudyChange();
  notifyStudyChange();
  await screen.findByRole("img", { name: "Có gợi ý học tập" });
  view.rerender(panel("b", true));
  expect(screen.getByText(/Mình đạt 30%/)).toBeTruthy();
  expect(call).toHaveBeenCalledTimes(3);
});

it("mounts one walking launcher with movement controls and chat in the options menu", () => {
  localStorage.removeItem("pathly.mina.launcher");
  const onOpen = vi.fn();
  const view = render(<MinaPanel context={null} label="Roadmap" hidden={false}
    onOpen={onOpen} onClose={vi.fn()}>{null}</MinaPanel>);
  const button = screen.getByRole("button", { name: "Mina’s options" });
  const rail = view.container.querySelector(".mina-path");
  expect(rail?.getAttribute("data-pose")).toBe("walking");
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Stop walking"));
  expect(rail?.getAttribute("data-pose")).toBe("seated");
  fireEvent.keyDown(button, { key: "ArrowDown" });
  fireEvent.click(screen.getByText("Resume walking"));
  expect(rail?.getAttribute("data-pose")).toBe("walking");
  expect(onOpen).not.toHaveBeenCalled();
  fireEvent.click(button);
  expect(onOpen).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Open chat" }));
  expect(onOpen).toHaveBeenCalledTimes(1);
  localStorage.removeItem("pathly.mina.launcher");
});

it("expands into the #chat page with the same conversation and drops the small-panel chrome", () => {
  const onExpand = vi.fn();
  const onCollapse = vi.fn();
  const panel = (docked: boolean) =>
    <MinaPanel context={{}} label="Roadmap" hidden={false} docked={docked}
      onOpen={vi.fn()} onClose={vi.fn()} onExpand={onExpand} onCollapse={onCollapse}>
      <textarea aria-label="Draft" />
    </MinaPanel>;
  const view = render(panel(false));
  expect(screen.queryByText("Roadmap")).toBeNull();
  fireEvent.change(screen.getByLabelText("Draft"), { target: { value: "keep me" } });
  fireEvent.click(screen.getByRole("button", { name: "Full screen" }));
  expect(onExpand).toHaveBeenCalledOnce();

  view.rerender(panel(true));
  const aside = document.getElementById("mina-panel")!;
  expect(aside.dataset.docked).toBe("true");
  expect(screen.getByDisplayValue("keep me")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Minimize Mina" })).toBeNull();
  // Escape on the page never hides it.
  fireEvent.keyDown(screen.getByLabelText("Draft"), { key: "Escape" });
  expect(aside.hidden).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Back to the small chat" }));
  expect(onCollapse).toHaveBeenCalledOnce();
});

it("lets the chat move its options into the small panel's title bar", () => {
  function Probe() {
    const frame = useContext(MinaFrame);
    return frame.compact && frame.actions
      ? createPortal(<button type="button">Chat options</button>, frame.actions) : null;
  }
  render(
    <MinaPanel context={{}} label="Roadmap" hidden={false} onOpen={vi.fn()} onClose={vi.fn()} onExpand={vi.fn()}>
      <Probe />
    </MinaPanel>,
  );
  const header = document.querySelector("#mina-panel > header")!;
  expect(header.contains(screen.getByRole("button", { name: "Chat options" }))).toBe(true);
});

it("opens Story and Achievements inside the panel while preserving chat draft and showing unlock notices", async () => {
  vi.mocked(call).mockReset().mockResolvedValueOnce({
    language: "en",
    unlocked_count: 1,
    total_count: 8,
    newly_unlocked: ["first_message"],
    items: [
      {
        id: "first_message",
        category: "chat",
        title: "First Hello",
        description: "Send your first message to Mina.",
        current: 1,
        target: 1,
        unlocked: true,
        unlocked_at: "2030-01-07T00:00:00Z",
      },
    ],
  });

  const onClose = vi.fn();
  const panel = (docked: boolean) => (
    <MinaPanel context={{}} label="Roadmap" hidden={false} docked={docked} onOpen={vi.fn()} onClose={onClose}>
      <textarea aria-label="Draft" />
    </MinaPanel>
  );
  const { rerender } = render(panel(false));
  expect(screen.queryByRole("button", { name: "Mina’s achievements" })).toBeNull();
  rerender(panel(true));

  const draft = screen.getByLabelText("Draft") as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: "keep this chat draft" } });

  fireEvent.click(screen.getByRole("button", { name: "Mina’s achievements" }));
  expect(await screen.findByRole("heading", { name: "First Hello" })).toBeTruthy();
  // Non-blocking achievement unlock notice appears inside the panel
  expect(screen.getByRole("status").textContent).toContain("First Hello");

  // Escape closes the subview back to chat without minimizing the panel
  fireEvent.keyDown(document.getElementById("mina-panel")!, { key: "Escape" });
  expect(onClose).not.toHaveBeenCalled();
  expect((screen.getByLabelText("Draft") as HTMLTextAreaElement).value).toBe("keep this chat draft");

  // Dismissing the non-blocking notice clears it
  fireEvent.click(screen.getByRole("button", { name: "Dismiss achievement notice" }));
  expect(screen.queryByText(/Achievement unlocked:/)).toBeNull();
});

it("passes explicit Vietnamese language to labels and avoids the heart glyph for K-12", () => {
  const { rerender } = render(
    <MinaPanel context={{}} label="Roadmap" hidden={false} docked language="vi" onOpen={vi.fn()} onClose={vi.fn()}>
      <textarea aria-label="Draft" />
    </MinaPanel>,
  );
  expect(screen.getByRole("button", { name: "Câu chuyện của Mina" }).textContent).toContain("♡");

  rerender(
    <MinaPanel context={{}} label="Roadmap" hidden={false} docked k12 language="vi" onOpen={vi.fn()} onClose={vi.fn()}>
      <textarea aria-label="Draft" />
    </MinaPanel>,
  );
  expect(screen.getByRole("button", { name: "Câu chuyện của Mina" }).textContent).not.toContain("♡");
});
