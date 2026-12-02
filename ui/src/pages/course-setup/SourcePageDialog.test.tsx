// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SourcePageDialog } from "./SourcePageDialog";
import { json, pending, stubFetch } from "../../test/fetchStub";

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

describe("SourcePageDialog (#295)", () => {
  it("shows loading state while fetching the source page", () => {
    stubFetch(() => pending());
    render(
      <SourcePageDialog courseId="c1" sourceId="s1" page={2} onClose={vi.fn()} />,
    );
    expect(screen.getByRole("status").textContent).toBe("Loading source page…");
    expect(screen.getByRole("heading", { name: "Source page · p. 2" })).toBeTruthy();
  });

  it("renders matched source page text and falls back when page text is empty", async () => {
    stubFetch((path) => {
      if (path === "/api/v1/courses/c1/sources")
        return json([
          { id: "s1", file_name: "Lecture.pdf", page: 1, text: "Intro" },
          { id: "s2", file_name: "Lecture.pdf", page: 2, text: "" },
        ]);
    });

    const { rerender } = render(
      <SourcePageDialog courseId="c1" sourceId="s1" page={1} onClose={vi.fn()} />,
    );
    expect(await screen.findByRole("heading", { name: "Lecture.pdf · p. 1" })).toBeTruthy();
    expect(screen.getByText("Intro")).toBeTruthy();

    rerender(
      <SourcePageDialog courseId="c1" sourceId="s1" page={2} onClose={vi.fn()} />,
    );
    expect(
      await screen.findByText("No extracted text is available for this page yet."),
    ).toBeTruthy();
  });

  it("shows not-found message when source page does not match", async () => {
    stubFetch(() => json([]));
    render(
      <SourcePageDialog courseId="c1" sourceId="missing" page={3} onClose={vi.fn()} />,
    );
    expect((await screen.findByRole("alert")).textContent).toBe(
      "This source page could not be found.",
    );
  });

  it("shows error on failure and recovers on retry", async () => {
    let fail = true;
    stubFetch(() =>
      fail
        ? json({ detail: "Source store offline" }, 503)
        : json([{ id: "s1", file_name: "Notes.txt", page: 1, text: "Recovered page" }]),
    );

    render(
      <SourcePageDialog courseId="c1" sourceId="s1" page={1} onClose={vi.fn()} />,
    );
    expect((await screen.findByRole("alert")).textContent).toContain("Source store offline");

    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry source page" }));
    expect(await screen.findByText("Recovered page")).toBeTruthy();
  });
});
