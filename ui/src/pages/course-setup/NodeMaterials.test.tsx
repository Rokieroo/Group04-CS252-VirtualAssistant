// @vitest-environment jsdom
import {
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NodeMaterials } from "./NodeMaterials";
import * as exercisesApi from "../../api/exercises";
import * as materialsApi from "../../api/materials";
import * as resourcesApi from "../../api/resources";

const fullBreakdown = {
  relevance: 0.95,
  authority: 1.0,
  level_fit: 0.85,
  pedagogy: 0.8,
  freshness: 0.8,
  accessibility: 0.9,
  community: 0.8,
};

describe("S6 NodeMaterials Component (Issue #58, Spec 8.6, 8.7)", () => {
  beforeEach(() => {
    vi.spyOn(materialsApi, "nodeMaterials").mockResolvedValue([]);
    vi.spyOn(exercisesApi, "fetchExercisePointers").mockResolvedValue([]);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("displays exact spec text 'No suitable sources found yet' when status is insufficient", async () => {
    vi.spyOn(resourcesApi, "fetchNodeResources").mockResolvedValue({
      status: "insufficient",
      resources: [],
      gaps: ["No sources scored above 0.65 threshold"],
    });

    render(<NodeMaterials nodeId="node-1" />);

    expect(await screen.findByText("No suitable sources found yet")).toBeTruthy();
    expect(screen.getByText(/quality threshold \(≥ 0.65\)/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Search again" })).toBeTruthy();
  });

  it("renders verified catalog resource with real domain and safe external link", async () => {
    vi.spyOn(resourcesApi, "fetchNodeResources").mockResolvedValue({
      status: "ready",
      resources: [
        {
          id: "r101",
          rank: 1,
          title: "Introduction to Algorithms - MIT OCW",
          url: "https://ocw.mit.edu/courses/6-006",
          domain: "ocw.mit.edu",
          format: "video",
          language: "en",
          duration_min: 45,
          is_free: true,
          score: 0.91,
          breakdown: fullBreakdown,
          reason: "Matches CLO 1.2 decomposition",
          evidence_quote: "Algorithms break complex processes into steps",
          pinned: false,
        },
      ],
      gaps: [],
    });

    render(<NodeMaterials nodeId="node-1" />);

    const link = await screen.findByRole("link", {
      name: /Introduction to Algorithms - MIT OCW/i,
    });
    expect(link).toBeTruthy();
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText("ocw.mit.edu")).toBeTruthy();
    expect(screen.getByText("✓ Verified")).toBeTruthy();
    expect(screen.getByText(/★ 91%/)).toBeTruthy();
  });

  it("filters resources by format when format tabs are clicked", async () => {
    vi.spyOn(resourcesApi, "fetchNodeResources").mockResolvedValue({
      status: "ready",
      resources: [
        {
          id: "r1",
          rank: 1,
          title: "Video Lecture 1",
          url: "https://youtube.com/v1",
          domain: "youtube.com",
          format: "video",
          language: "en",
          duration_min: 20,
          is_free: true,
          score: 0.85,
          breakdown: fullBreakdown,
          reason: "",
          evidence_quote: "",
          pinned: false,
        },
        {
          id: "r2",
          rank: 2,
          title: "Article Reading 1",
          url: "https://mit.edu/a1",
          domain: "mit.edu",
          format: "article",
          language: "en",
          duration_min: 15,
          is_free: true,
          score: 0.8,
          breakdown: fullBreakdown,
          reason: "",
          evidence_quote: "",
          pinned: false,
        },
      ],
      gaps: [],
    });

    render(<NodeMaterials nodeId="node-1" />);

    await screen.findByText(/Video Lecture 1/);
    expect(screen.getByText(/Article Reading 1/)).toBeTruthy();

    // Click Video filter
    fireEvent.click(screen.getByRole("button", { name: /Video/ }));
    expect(screen.getByText(/Video Lecture 1/)).toBeTruthy();
    expect(screen.queryByText(/Article Reading 1/)).toBeNull();

    // Click Article filter
    fireEvent.click(screen.getByRole("button", { name: "Article / Reading" }));
    expect(screen.queryByText(/Video Lecture 1/)).toBeNull();
    expect(screen.getByText(/Article Reading 1/)).toBeTruthy();
  });

  it("handles one-tap feedback and replaces unhelpful resource in-place", async () => {
    const feedbackSpy = vi
      .spyOn(resourcesApi, "sendResourceFeedback")
      .mockResolvedValue({
        status: "ok",
        replacement: {
          id: "r_replacement",
          rank: 1,
          title: "Replacement Resource from Stanford",
          url: "https://stanford.edu/cs106",
          domain: "stanford.edu",
          format: "video",
          language: "en",
          duration_min: 30,
          is_free: true,
          score: 0.87,
          breakdown: fullBreakdown,
          reason: "Higher relevance alternative",
          evidence_quote: "Stanford alternative quote",
          pinned: false,
        },
      });

    vi.spyOn(resourcesApi, "fetchNodeResources").mockResolvedValue({
      status: "ready",
      resources: [
        {
          id: "r1",
          rank: 1,
          title: "Old Resource to Reject",
          url: "https://bad.org/1",
          domain: "bad.org",
          format: "video",
          language: "en",
          duration_min: 10,
          is_free: true,
          score: 0.7,
          breakdown: fullBreakdown,
          reason: "Initial candidate",
          evidence_quote: "",
          pinned: false,
        },
      ],
      gaps: [],
    });

    render(<NodeMaterials nodeId="node-1" />);

    await screen.findByText(/Old Resource to Reject/);

    // Tap thumbs down
    fireEvent.click(screen.getByRole("button", { name: /Not relevant/ }));

    await waitFor(() => {
      expect(feedbackSpy).toHaveBeenCalledWith("r1", {
        node_id: "node-1",
        helpful: false,
      });
    });

    // In-place replacement
    expect(
      await screen.findByText(/Replacement Resource from Stanford/),
    ).toBeTruthy();
    expect(screen.queryByText(/Old Resource to Reject/)).toBeNull();
  });

  it("triggers searchNodeResources when 'Search again' is clicked", async () => {
    const searchSpy = vi
      .spyOn(resourcesApi, "searchNodeResources")
      .mockResolvedValue({
        run_id: "run-abc",
      });

    vi.spyOn(resourcesApi, "fetchNodeResources").mockResolvedValue({
      status: "ready",
      resources: [],
      gaps: [],
    });

    render(<NodeMaterials nodeId="node-1" />);

    const searchBtns = await screen.findAllByRole("button", {
      name: /Search again/,
    });
    fireEvent.click(searchBtns[0]);

    expect(searchSpy).toHaveBeenCalledWith("node-1");
  });
  it("keeps a valid source visible with an insufficient warning and allows recovery after an error", async () => {
    vi.spyOn(resourcesApi, "fetchNodeResources")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue({
        status: "insufficient",
        resources: [
          {
            id: "valid",
            rank: 1,
            title: "One verified source",
            url: "https://mit.edu/course",
            domain: "mit.edu",
            format: "article",
            language: "en",
            duration_min: 10,
            is_free: true,
            score: 0.8,
            breakdown: fullBreakdown,
            reason: "relevant",
            evidence_quote: "Source excerpt",
            pinned: false,
          },
        ],
        gaps: [],
      });
    render(<NodeMaterials nodeId="node-1" />);
    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "offline",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry learning sources" }));
    expect(
      await screen.findByRole("link", { name: /One verified source/ }),
    ).toBeTruthy();
    expect(screen.getByText("No suitable sources found yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Video" }));
    expect(screen.getByText("No sources match this filter.")).toBeTruthy();
  });
});
