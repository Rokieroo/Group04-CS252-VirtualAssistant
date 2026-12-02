// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SourcesPage } from "./SourcesPage";
import { json, pending, stubFetch } from "../test/fetchStub";
import type { LibraryItem } from "../api/personalLibrary";

const LIBRARY = "/api/v1/me/library";
// Synthetic API contract fixture.
const saved: LibraryItem = {
  node_id: "n1",
  node_title: "Loops",
  course_id: "c1",
  course_title: "Intro to programming",
  roadmap_id: "rm",
  source_key: "s1",
  title: "Loop notes",
  state: "pinned",
  note: "",
};

describe("SourcesPage personal library states (#165, UC-15)", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows the empty state without a backend", () => {
    const fetch = stubFetch(() => undefined);
    render(<SourcesPage go={() => {}} />);
    expect(screen.getByRole("heading", { name: "No saved sources yet" })).toBeTruthy();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("shows a loading status while the library loads", () => {
    stubFetch(() => pending());
    render(<SourcesPage go={() => {}} live />);
    expect(screen.getByRole("status").textContent).toBe("Loading sources…");
  });

  it("reports a load failure and recovers on retry", async () => {
    let down = true;
    stubFetch((path) =>
      path === LIBRARY
        ? down
          ? json({ detail: "Temporarily unavailable" }, 503)
          : json([saved])
        : undefined,
    );
    render(<SourcesPage go={() => {}} live />);
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Temporarily unavailable",
    );
    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "Loop notes" })).toBeTruthy();
  });

  it("tells an empty library apart from a search with no match", async () => {
    let items: LibraryItem[] = [];
    stubFetch((path) => (path === LIBRARY ? json(items) : undefined));
    const { unmount } = render(<SourcesPage go={() => {}} live />);
    expect(await screen.findByText(/^No saved sources yet\./)).toBeTruthy();
    unmount();

    items = [saved];
    render(<SourcesPage go={() => {}} live />);
    await screen.findByRole("heading", { name: "Loop notes" });
    fireEvent.change(screen.getByLabelText("Search by course"), {
      target: { value: "chemistry" },
    });
    expect(screen.getByText("No matching sources.")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Loop notes" })).toBeNull();
  });

  it("preserves sample mode in saved-source stage links", async () => {
    history.replaceState(null, "", "?sample=1#sources");
    stubFetch((path) => (path === LIBRARY ? json([saved]) : undefined));
    render(<SourcesPage go={() => {}} live />);
    const link = await screen.findByRole("link", { name: "Loops" });
    expect(link.getAttribute("href")).toContain("sample=1");
    expect(link.getAttribute("href")).toContain("course=c1");
    expect(link.getAttribute("href")).toContain("kg_roadmap=rm");
    expect(link.getAttribute("href")).toContain("kg_node=n1");
    history.replaceState(null, "", "/");
  });
});
