// @vitest-environment jsdom
import {
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NodePanel, type ExtendedNode } from "./NodePanel";
import * as materialsApi from "../api/materials";
import * as exercisesApi from "../api/exercises";
import * as resourcesApi from "../api/resources";
import type { Edge } from "../api/core";
import type { RoadmapNode } from "../api/types";

describe("NodePanel Component (Issue #109, Spec 8.6, 9.2, #94)", () => {
  const sampleNode: ExtendedNode = {
    id: "node-2",
    roadmap_id: "rm-1",
    title: "Binary Search Trees",
    type: "topic",
    kind: "topic",
    week: 3,
    est_minutes: 45,
    duration_minutes: 45,
    due_at: null,
    covers: [],
    status: "available",
    outcome_ids: ["CLO 1.2", "CLO 2.1"],
    syllabus_page: 15,
  };

  const allNodes: RoadmapNode[] = [
    {
      id: "node-1",
      roadmap_id: "rm-1",
      title: "Array and Linked List",
      type: "topic",
      kind: "topic",
      week: 1,
      duration_minutes: 30,
      est_minutes: 30,
      due_at: null,
      covers: [],
    },
    sampleNode,
    {
      id: "node-3",
      roadmap_id: "rm-1",
      title: "Balanced Trees (AVL)",
      type: "topic",
      kind: "topic",
      week: 4,
      duration_minutes: 60,
      est_minutes: 60,
      due_at: null,
      covers: [],
    },
  ];

  const edges: Edge[] = [
    {
      parent_id: "node-1",
      child_id: "node-2",
      kind: "strict",
      confidence: 1.0,
      origin: "week_order",
    },
    {
      parent_id: "node-2",
      child_id: "node-3",
      kind: "strict",
      confidence: 1.0,
      origin: "llm",
    },
  ];

  beforeEach(() => {
    vi.spyOn(materialsApi, "nodeSources").mockResolvedValue({
      node_id: "node-2",
      status: "ready",
      user_material_count: 1,
      sources: [
        {
          kind: "user_material",
          id: "mat-1",
          title: "Lecture 3 Slides - Trees.pdf",
          url: null,
          pages: [12, 13, 14],
          provider: "User upload",
          format: "pdf",
          reason: "Gắn bởi giảng viên môn học",
        },
        {
          kind: "catalog",
          verification_status: "verified",
          id: "cat-1",
          title: "MIT OCW 6.006 Trees Lecture",
          url: "https://ocw.mit.edu/courses/6-006/trees",
          pages: [],
          provider: "MIT OCW",
          institution: "Massachusetts Institute of Technology",
          license: "CC-BY-4.0",
          duration_min: 45,
          score: 0.91,
          format: "video",
          reason: "Covers BST insertion and deletion",
        },
      ],
    });

    vi.spyOn(exercisesApi, "fetchNodeExercises").mockResolvedValue({
      node_id: "node-2",
      count: 2,
      exercises: [
        {
          id: "ex-1",
          type: "mcq",
          prompt: "What is the worst-case search time in an unbalanced BST?",
          choices: ["O(1)", "O(log n)", "O(n)", "O(n^2)"],
          citation: {
            source_id: null,
            resource_id: "cat-1",
            title: "MIT 6.006 BST Notes",
            page: 4,
            url: "https://ocw.mit.edu/6-006",
            institution: "MIT OCW",
            license: "CC-BY-4.0",
          },
        },
      ],
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  const panel = (
    <NodePanel
      roadmapId="rm-1"
      node={sampleNode}
      allNodes={allNodes}
      edges={edges}
      isOpen={true}
      onClose={vi.fn()}
    />
  );

  it("badges catalog sources as verified but not web results", async () => {
    vi.spyOn(materialsApi, "nodeSources").mockResolvedValue({
      node_id: "node-2",
      status: "ready",
      user_material_count: 0,
      sources: [
        {
          kind: "catalog",
          verification_status: "verified",
          id: "c1",
          title: "Catalog page",
          url: "https://ocw.mit.edu/a",
          pages: [],
          provider: "mit_ocw",
          format: "article",
          reason: "",
        },
        {
          kind: "web",
          id: "w1",
          title: "Web page",
          url: "https://example.com/b",
          pages: [],
          provider: "web",
          format: "article",
          reason: "",
        },
      ],
    });
    render(panel);
    await screen.findByText(/Web page/);
    expect(
      screen.getAllByRole("button", { name: /verified source criteria/i }),
    ).toHaveLength(1);
  });

  it("preserves ranked source metadata and disables unavailable gateways", async () => {
    render(panel);
    await screen.findByText(/Massachusetts Institute of Technology/);
    expect(screen.getByText(/CC-BY-4.0/)).toBeTruthy();
    expect(screen.getByText(/★ 91%/)).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: /Stage page/ })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(
      screen
        .getByRole("button", { name: /Ask AI/ })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(
      screen
        .getByRole("button", { name: /Practice this stage/ })
        .hasAttribute("disabled"),
    ).toBe(true);
  });

  it("reports a failed source load instead of an empty list", async () => {
    vi.spyOn(materialsApi, "nodeSources").mockRejectedValue(
      new Error("network down"),
    );
    render(panel);
    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "network down",
    );
    vi.mocked(materialsApi.nodeSources).mockResolvedValue({
      node_id: "node-2",
      status: "insufficient",
      user_material_count: 0,
      sources: [],
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Retry stage details" }),
    );
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(await screen.findByText("No suitable sources found yet")).toBeTruthy();
  });

  it("moves focus into the dialog and back to the opener on close", async () => {
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    opener.focus();
    const { unmount } = render(panel);
    expect(document.activeElement).toBe(screen.getByRole("dialog"));
    unmount();
    expect(document.activeElement).toBe(opener);
    opener.remove();
  });

  it("renders node header with week, duration, CLO chips, and syllabus page button", async () => {
    const pageSpy = vi.fn();
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
        onOpenSyllabusPage={pageSpy}
      />,
    );

    expect(await screen.findByText(/Binary Search Trees/)).toBeTruthy();
    expect(screen.getByText("Week 3")).toBeTruthy();
    expect(
      within(screen.getByRole("banner")).getByText(/45 min/),
    ).toBeTruthy();
    expect(screen.getByText(/CLO 1.2/)).toBeTruthy();
    expect(screen.getByText(/CLO 2.1/)).toBeTruthy();

    const syllabusChip = screen.getByRole("button", {
      name: /Syllabus page: 15/i,
    });
    fireEvent.click(syllabusChip);
    expect(pageSpy).toHaveBeenCalledWith(15);
  });

  it("updates URL hash to #roadmaps/{id}/graph/{node} for shareability", async () => {
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(window.location.hash).toBe("#roadmaps/rm-1/graph/node-2");
    });
  });

  it("closes panel on Escape key or close button", async () => {
    const closeSpy = vi.fn();
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={closeSpy}
      />,
    );

    // Escape key
    fireEvent.keyDown(window, { key: "Escape" });
    expect(closeSpy).toHaveBeenCalled();

    // Close button
    fireEvent.click(
      screen.getByRole("button", { name: /Close stage details panel/i }),
    );
    expect(closeSpy).toHaveBeenCalledTimes(2);
  });

  it("shows prerequisites and unlocks, allowing one-click navigation", async () => {
    const selectSpy = vi.fn();
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
        onSelectNode={selectSpy}
      />,
    );

    const prereqBtn = await screen.findByRole("button", {
      name: /← Array and Linked List/i,
    });
    fireEvent.click(prereqBtn);
    expect(selectSpy).toHaveBeenCalledWith("node-1");

    const unlockBtn = screen.getByRole("button", {
      name: /→ Balanced Trees \(AVL\)/i,
    });
    fireEvent.click(unlockBtn);
    expect(selectSpy).toHaveBeenCalledWith("node-3");
  });

  it("highlights learning path when 'Path to here' is clicked", async () => {
    const pathSpy = vi.fn();
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
        onHighlightPath={pathSpy}
      />,
    );

    const pathBtn = await screen.findByRole("button", {
      name: /Path to here/i,
    });
    fireEvent.click(pathBtn);

    expect(pathSpy).toHaveBeenCalledWith(
      expect.arrayContaining(["node-2", "node-1"]),
    );
  });

  it("prioritizes user materials over catalog sources and provides page action", async () => {
    const matPageSpy = vi.fn();
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
        onOpenMaterialPage={matPageSpy}
      />,
    );

    // User material
    expect(
      await screen.findByText(/Lecture 3 Slides - Trees.pdf/),
    ).toBeTruthy();
    const pageBtn = screen.getByRole("button", { name: /Page 12/i });
    fireEvent.click(pageBtn);
    expect(matPageSpy).toHaveBeenCalledWith("mat-1", 12);

    // Catalog source with domain and safe link
    const link = screen.getByRole("link", {
      name: /MIT OCW 6.006 Trees Lecture/i,
    });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText("ocw.mit.edu")).toBeTruthy();
  });

  it("displays exact spec text 'No suitable sources found yet' when status is insufficient", async () => {
    vi.spyOn(materialsApi, "nodeSources").mockResolvedValue({
      node_id: "node-2",
      status: "insufficient",
      user_material_count: 0,
      sources: [],
    });

    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
      />,
    );

    expect(await screen.findByText("No suitable sources found yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Search again" })).toBeTruthy();
  });

  it("offers no quiz for a node with no quoted exercise, only its verified reading (#226)", async () => {
    vi.spyOn(exercisesApi, "fetchNodeExercises").mockResolvedValue({
      node_id: "node-2",
      count: 0,
      exercises: [],
    });
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
        onOpenPractice={vi.fn()}
      />,
    );

    expect(
      await screen.findByText(/No cited practice exercises found/),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: /Practice this stage/i }),
    ).toBeNull();
    expect((await screen.findAllByText(/Trees Lecture/)).length).toBeGreaterThan(0);
  });

  it("displays exercises preview with citation chips and practice gateway", async () => {
    const practiceSpy = vi.fn();
    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
        onOpenPractice={practiceSpy}
      />,
    );

    expect(await screen.findByText(/worst-case search time/)).toBeTruthy();
    expect(screen.getByText(/MIT OCW · Page 4/)).toBeTruthy();

    const practiceBtn = screen.getByRole("button", {
      name: /Practice this stage/i,
    });
    fireEvent.click(practiceBtn);
    expect(practiceSpy).toHaveBeenCalledWith("node-2", ["ex-1"]);
  });

  it("provides gateways to S6 Stage Page, S10 Ask AI, and S7 Schedule", async () => {
    const stageSpy = vi.fn();
    const askSpy = vi.fn();
    const schedSpy = vi.fn();

    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
        onOpenFullStage={stageSpy}
        onAskQuestion={askSpy}
        onScheduleNode={schedSpy}
      />,
    );

    fireEvent.click(
      await screen.findByRole("button", { name: /Stage page \(S6\)/i }),
    );
    expect(stageSpy).toHaveBeenCalledWith("node-2");

    fireEvent.click(
      screen.getByRole("button", { name: /Ask AI \(S10\)/i }),
    );
    expect(askSpy).toHaveBeenCalledWith("node-2");

    fireEvent.click(
      screen.getByRole("button", { name: /Add to schedule \(S7\)/i }),
    );
    expect(schedSpy).toHaveBeenCalledWith("node-2");
  });

  it("divides recommendations into three distinct groups and supports pin and dismiss (Issue #159)", async () => {
    vi.spyOn(materialsApi, "nodeSources").mockResolvedValue({
      node_id: "node-2",
      status: "ready",
      user_material_count: 1,
      sources: [
        {
          kind: "user_material",
          id: "mat-1",
          title: "Personal Tree Notes.pdf",
          url: null,
          pages: [1, 2],
          provider: "User upload",
          format: "pdf",
          reason: "Ghi chú cá nhân",
        },
        {
          kind: "catalog",
          verification_status: "verified",
          id: "cat-1",
          title: "MIT OCW BST Lecture",
          url: "https://ocw.mit.edu/trees",
          pages: [],
          provider: "MIT OCW",
          institution: "MIT",
          license: "CC-BY-4.0",
          duration_min: 45,
          score: 0.95,
          format: "video",
          reason: "Bài giảng chính quy",
        },
        {
          kind: "external",
          verification_status: "verified", // Should be ignored because kind is external!
          id: "ext-1",
          title: "Wikipedia Binary Search Tree",
          url: "https://en.wikipedia.org/wiki/Binary_search_tree",
          pages: [],
          provider: "Wikipedia",
          format: "article",
          duration_min: 15,
          license: "CC-BY-SA-3.0",
          reason: "Tham khảo mở từ web",
        },
      ],
    });

    render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
      />,
    );

    // Group 1: User materials
    expect(await screen.findByText(/Your materials/)).toBeTruthy();
    expect(screen.getByText(/Personal Tree Notes.pdf/)).toBeTruthy();

    // Group 2: Verified catalog
    expect(screen.getByText(/Verified catalog sources/)).toBeTruthy();
    expect(screen.getByText(/MIT OCW BST Lecture/)).toBeTruthy();

    // Group 3: External unverified recommendations
    expect(screen.getByText(/External source suggestions/)).toBeTruthy();
    expect(screen.getByText(/Wikipedia Binary Search Tree/)).toBeTruthy();

    // Verify external source NEVER has '✓ Verified'
    const wikiArticle = screen.getByText(/Wikipedia Binary Search Tree/).closest("article");
    expect(wikiArticle).toBeTruthy();
    expect(within(wikiArticle!).queryByText(/✓ Verified/)).toBeNull();
    expect(within(wikiArticle!).getByText(/🌐 External source/)).toBeTruthy();

    // Test Pinning on catalog source
    const pinBtns = screen.getAllByRole("button", { name: /Pin/ });
    expect(pinBtns.length).toBeGreaterThan(0);
    fireEvent.click(pinBtns[0]);
    // Should toggle to pinned
    expect(screen.getByText(/📌 Pinned/)).toBeTruthy();

    // Test Dismissing ("Not relevant" / "Not helpful")
    const notHelpfulBtns = screen.getAllByRole("button", { name: /Not relevant|Not helpful/ });
    fireEvent.click(notHelpfulBtns[notHelpfulBtns.length - 1]); // dismiss Wikipedia
    await waitFor(() => {
      expect(screen.queryByText(/Wikipedia Binary Search Tree/)).toBeNull();
    });
  });

  it("opens safely from closed state and isolates retry errors per node", async () => {
    const emptySources = {
      node_id: "node-2",
      status: "insufficient" as const,
      user_material_count: 0,
      sources: [],
    };
    const nextNodeSources = {
      node_id: "node-3",
      status: "ready" as const,
      user_material_count: 0,
      sources: [],
    };

    vi.spyOn(materialsApi, "nodeSources").mockImplementation(async (nodeId) =>
      nodeId === "node-3" ? nextNodeSources : emptySources,
    );

    let rejectRetry: (err: Error) => void = () => {};
    vi.spyOn(resourcesApi, "searchNodeResources").mockImplementation(
      () =>
        new Promise((_, reject) => {
          rejectRetry = reject;
        }),
    );

    const { rerender } = render(
      <NodePanel
        roadmapId="rm-1"
        node={null}
        allNodes={allNodes}
        edges={edges}
        isOpen={false}
        onClose={vi.fn()}
      />,
    );

    expect(screen.queryByRole("dialog")).toBeNull();

    rerender(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
      />,
    );

    const retryBtn = await screen.findByRole("button", { name: /Search again/i });
    fireEvent.click(retryBtn);

    const nextNode: ExtendedNode = {
      ...sampleNode,
      id: "node-3",
      title: "Balanced Trees (AVL)",
    };
    rerender(
      <NodePanel
        roadmapId="rm-1"
        node={nextNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
      />,
    );

    await screen.findByText(/Balanced Trees \(AVL\)/);
    rejectRetry(new Error("Stale retry error"));

    await waitFor(() => {
      expect(screen.queryByText("Stale retry error")).toBeNull();
    });
  });

  it("clears pending dismiss timers on unmount without firing after unmount", async () => {
    const { unmount } = render(
      <NodePanel
        roadmapId="rm-1"
        node={sampleNode}
        allNodes={allNodes}
        edges={edges}
        isOpen={true}
        onClose={vi.fn()}
      />,
    );

    await screen.findByText(/MIT OCW 6.006 Trees Lecture/);

    vi.useFakeTimers();
    const clearSpy = vi.spyOn(globalThis, "clearTimeout");
    try {
      const notHelpfulBtns = screen.getAllByRole("button", {
        name: /Not relevant|Not helpful/i,
      });
      fireEvent.click(notHelpfulBtns[0]);
      const clearsBeforeUnmount = clearSpy.mock.calls.length;
      unmount();

      expect(clearSpy.mock.calls.length).toBeGreaterThan(clearsBeforeUnmount);
      vi.advanceTimersByTime(300);
    } finally {
      vi.useRealTimers();
    }
  });
});
