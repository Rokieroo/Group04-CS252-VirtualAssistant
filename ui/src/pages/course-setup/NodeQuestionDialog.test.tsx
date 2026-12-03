// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NodeQuestionDialog } from "./NodeQuestionDialog";
import { json, stubFetch } from "../../test/fetchStub";

beforeEach(() => {
  sessionStorage.setItem("pathly.session", "tok");
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true;
  });
  HTMLDialogElement.prototype.close = vi.fn();
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("NodeQuestionDialog (#163, #280)", () => {
  it("validates blank input, enforces 1000-char maxLength, and submits found answers with cited pages", async () => {
    const onOpenPage = vi.fn();
    const fetchMock = stubFetch((path, init) => {
      if (path === "/api/v1/roadmap-nodes/node-1/ask" && init.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ question: "What is recursion?" });
        return json({
          found: true,
          answer: "A function calling itself.",
          citations: [
            {
              source_id: "src-1",
              file_name: "Week1.pdf",
              page: 3,
              quote: "Recursion defines a base case and recursive step.",
            },
          ],
          sources: [],
        });
      }
    });

    render(
      <NodeQuestionDialog
        node={{ id: "node-1", title: "Recursion" }}
        onOpenPage={onOpenPage}
        onClose={vi.fn()}
      />,
    );

    const textarea = screen.getByLabelText("Your question") as HTMLTextAreaElement;
    const submit = screen.getByRole("button", { name: "Ask question" });
    expect(textarea.maxLength).toBe(1000);
    expect(submit).toHaveProperty("disabled", true);

    fireEvent.change(textarea, { target: { value: "   \n  " } });
    expect(submit).toHaveProperty("disabled", true);

    fireEvent.change(textarea, { target: { value: "  What is recursion?  " } });
    expect(submit).toHaveProperty("disabled", false);
    fireEvent.click(submit);

    expect(await screen.findByText("A function calling itself.")).toBeTruthy();
    expect(
      screen.getByText(/Recursion defines a base case and recursive step\./),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Week1.pdf · p. 3" }));
    expect(onOpenPage).toHaveBeenCalledWith("src-1", 3);
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("shows suggested reading only for safe https/http URLs when evidence is missing and allows retry after error", async () => {
    let fail = true;
    stubFetch(() => {
      if (fail) return json({ detail: "Temporary outage" }, 503);
      return json({
        found: false,
        answer: "No evidence found in attached pages.",
        citations: [],
        sources: [
          { id: "r1", title: "Trusted Guide", url: "https://example.org/guide" },
          { id: "r2", title: "Unsafe Link", url: "javascript:alert(1)" },
        ],
      });
    });

    render(
      <NodeQuestionDialog
        node={{ id: "node-1", title: "Recursion" }}
        onClose={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByLabelText("Your question"), {
      target: { value: "Where are tail calls?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask question" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Temporary outage");

    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Ask question" }));
    expect(await screen.findByText("No evidence found in attached pages.")).toBeTruthy();

    const safeLink = screen.getByRole("link", { name: "Trusted Guide" });
    expect(safeLink.getAttribute("href")).toBe("https://example.org/guide");
    expect(safeLink.getAttribute("target")).toBe("_blank");
    expect(safeLink.getAttribute("rel")).toBe("noreferrer");

    expect(screen.queryByRole("link", { name: "Unsafe Link" })).toBeNull();
    expect(screen.getByText("Unsafe Link")).toBeTruthy();
  });

  it("ignores late responses when switching nodes mid-request", async () => {
    let resolveSlow!: (res: Response) => void;
    stubFetch((path) => {
      if (path.endsWith("/node-a/ask"))
        return new Promise<Response>((resolve) => {
          resolveSlow = resolve;
        });
      return json({
        found: true,
        answer: "Node B answer",
        citations: [],
        sources: [],
      });
    });

    const { rerender } = render(
      <NodeQuestionDialog
        key="node-a"
        node={{ id: "node-a", title: "Node A" }}
        onClose={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByLabelText("Your question"), {
      target: { value: "Question for A" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask question" }));
    expect(screen.getByText("Looking for evidence…")).toBeTruthy();

    rerender(
      <NodeQuestionDialog
        key="node-b"
        node={{ id: "node-b", title: "Node B" }}
        onClose={vi.fn()}
      />,
    );

    const stale = json({
      found: true,
      answer: "Late stale Node A answer",
      citations: [],
      sources: [],
    });
    resolveSlow(stale);
    // Wait until the stale body is read and every continuation has run.
    await vi.waitFor(() => expect(stale.bodyUsed).toBe(true));
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(screen.queryByText("Late stale Node A answer")).toBeNull();
    expect(screen.getByRole("heading", { name: "Ask about Node B" })).toBeTruthy();
  });
});
