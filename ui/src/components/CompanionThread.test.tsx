// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CompanionThread } from "./CompanionThread";

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("CompanionThread (#295)", () => {
  it("shows paused, active, and custom empty states", () => {
    const { rerender } = render(
      <CompanionThread
        name="Mina"
        description="AI virtual girlfriend"
        messages={[]}
        canSend={false}
        pending={false}
        onSend={vi.fn()}
      />,
    );
    expect(screen.getByText("Chat is paused")).toBeTruthy();
    expect(screen.queryByLabelText("Message")).toBeNull();

    rerender(
      <CompanionThread
        name="Mina"
        description="AI virtual girlfriend"
        messages={[]}
        canSend={true}
        pending={false}
        onSend={vi.fn()}
      />,
    );
    expect(screen.getByText("What's on your mind?")).toBeTruthy();
    expect(screen.getByLabelText("Message")).toBeTruthy();

    rerender(
      <CompanionThread
        name="Mina"
        description="AI virtual girlfriend"
        messages={[]}
        canSend={false}
        pending={false}
        onSend={vi.fn()}
        emptyState={<div>Age gate notice</div>}
      />,
    );
    expect(screen.getByText("Age gate notice")).toBeTruthy();
  });

  it("renders messages with sender labels and typing indicator", () => {
    render(
      <CompanionThread
        name="Mina"
        description="Study companion"
        messages={[
          { id: "1", role: "user", content: "Hi Mina" },
          { id: "2", role: "assistant", content: "Hello!" },
        ]}
        canSend={true}
        pending={true}
        typing={true}
        onSend={vi.fn()}
      />,
    );

    expect(screen.getByText("You")).toBeTruthy();
    expect(screen.getByText("Hi Mina")).toBeTruthy();
    expect(screen.getByText("Hello!")).toBeTruthy();
    expect(screen.getByRole("status", { name: "Mina is typing" })).toBeTruthy();
  });

  it("submits trimmed message + mood, supports reset/restore, and submits on Enter", () => {
    const onSend = vi.fn((_msg, _mood, reset, restore) => {
      reset();
      expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("");
      restore();
    });

    render(
      <CompanionThread
        name="Mina"
        description="Study companion"
        messages={[]}
        canSend={true}
        pending={false}
        onSend={onSend}
      />,
    );

    const textarea = screen.getByLabelText("Message") as HTMLTextAreaElement;
    const mood = screen.getByLabelText("Mood") as HTMLSelectElement;

    // Whitespace-only input does not submit
    fireEvent.change(textarea, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).not.toHaveBeenCalled();

    // Shift+Enter does not submit; plain Enter submits
    fireEvent.change(textarea, { target: { value: "  Passed my quiz!  " } });
    fireEvent.change(mood, { target: { value: "happy" } });
    fireEvent.keyDown(textarea, { key: "Enter", shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();

    fireEvent.keyDown(textarea, { key: "Enter" });
    expect(onSend).toHaveBeenCalledOnce();
    expect(onSend.mock.calls[0][0]).toBe("Passed my quiz!");
    expect(onSend.mock.calls[0][1]).toBe("happy");
    // restore() put draft and mood back
    expect(textarea.value).toBe("  Passed my quiz!  ");
    expect(mood.value).toBe("happy");
  });
});
