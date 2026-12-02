// @vitest-environment jsdom
import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TodayPage } from "./TodayPage";
import * as reviewsApi from "../api/reviews";
import type { RoadmapNode } from "../api/types";

describe("TodayPage component (Issue #159, UC-11, Spec 8)", () => {
  const sampleNodes: RoadmapNode[] = [
    {
      id: "node-topic-1",
      roadmap_id: "rm-1",
      title: "Binary Search Trees",
      type: "topic",
      kind: "topic",
      week: 2,
      duration_minutes: 45,
      est_minutes: 45,
      due_at: "2026-11-12T10:00:00Z",
      covers: [],
    },
    {
      id: "node-milestone-1",
      roadmap_id: "rm-1",
      title: "Midterm Exam",
      type: "milestone",
      kind: "milestone",
      week: 4,
      duration_minutes: 90,
      est_minutes: 90,
      due_at: "2026-11-20T10:00:00Z",
      covers: ["node-topic-1"],
    },
  ];

  beforeEach(() => {
    vi.spyOn(reviewsApi, "fetchDueReviews").mockResolvedValue([
      {
        item_id: "item-1",
        user_id: "user-1",
        node_id: "node-topic-1",
        due_at: "2026-11-12T08:00:00Z",
        stability: 2.5,
        difficulty: 2.1,
        state: 1,
        step: 1,
        last_review: "2026-11-11T08:00:00Z",
        prompt: "What is the worst-case lookup time in an unbalanced BST?",
        choices: ["O(1)", "O(log n)", "O(n)"],
        type: "mcq",
        source_id: "src-1",
      },
    ]);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders today screen with date, metrics, due topics, reviews, and milestones", async () => {
    const goSpy = vi.fn();
    const openNodeSpy = vi.fn();

    render(
      <TodayPage
        go={goSpy}
        onOpenNodeOnGraph={openNodeSpy}
        roadmapId="rm-1"
        nodes={sampleNodes}
      />,
    );

    // Title & date
    expect(await screen.findByRole("heading", { name: "Today" })).toBeTruthy();

    // Metrics summary
    expect(screen.getByText("Stages to study")).toBeTruthy();
    expect(screen.getByText("FSRS reviews")).toBeTruthy();
    expect(screen.getByText("Milestones")).toBeTruthy();

    // Due topic
    expect(screen.getByText("Binary Search Trees")).toBeTruthy();
    expect(screen.getByText("Week 2")).toBeTruthy();

    // Due FSRS review
    expect(screen.getByText(/worst-case lookup time/)).toBeTruthy();

    // Upcoming Milestone
    expect(screen.getByText(/Midterm Exam/)).toBeTruthy();

    // Test clicking "Open on Graph →" opens the node on the graph
    const openTopicBtn = screen.getByRole("button", {
      name: /Open stage Binary Search Trees on Knowledge Graph/i,
    });
    fireEvent.click(openTopicBtn);
    expect(openNodeSpy).toHaveBeenCalledWith("node-topic-1", "rm-1");
  });

  it("renders graceful empty state when there are no due topics or reviews", async () => {
    vi.spyOn(reviewsApi, "fetchDueReviews").mockResolvedValue([]);

    render(
      <TodayPage
        go={vi.fn()}
        roadmapId="rm-1"
        nodes={[]}
      />,
    );

    expect(
      await screen.findByText(/You have no overdue learning stages today/),
    ).toBeTruthy();
    expect(
      screen.getByText(/You have completed all FSRS review cards due today/),
    ).toBeTruthy();
    expect(
      screen.getByText(/No upcoming exams or milestones/),
    ).toBeTruthy();
  });

  it("handles review load failure gracefully without crashing the UI", async () => {
    vi.spyOn(reviewsApi, "fetchDueReviews").mockRejectedValue(new Error("Network failed"));

    render(
      <TodayPage
        go={vi.fn()}
        roadmapId="rm-1"
        nodes={sampleNodes}
      />,
    );

    // Header and topics still render fine
    expect(await screen.findByRole("heading", { name: "Today" })).toBeTruthy();
    expect(screen.getByText("Binary Search Trees")).toBeTruthy();
  });

  it("ignores late review responses that resolve after unmount", async () => {
    let resolvePending: (cards: Awaited<ReturnType<typeof reviewsApi.fetchDueReviews>>) => void =
      () => {};
    vi.spyOn(reviewsApi, "fetchDueReviews").mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvePending = resolve;
        }),
    );

    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const { unmount } = render(
      <TodayPage go={vi.fn()} roadmapId="rm-1" nodes={sampleNodes} />,
    );

    unmount();
    resolvePending([]);
    await Promise.resolve();

    expect(errorSpy).not.toHaveBeenCalled();
  });

  it("retains remaining cards and retries GET without repeating POST when post-rating refresh fails", async () => {
    const cards = [
      {
        item_id: "item-1",
        user_id: "user-1",
        node_id: "node-topic-1",
        due_at: "2026-11-12T08:00:00Z",
        stability: 2.5,
        difficulty: 2.1,
        state: 1,
        step: 1,
        last_review: "2026-11-11T08:00:00Z",
        prompt: "Card A prompt",
        choices: null,
        type: "short",
        source_id: "src-1",
      },
      {
        item_id: "item-2",
        user_id: "user-1",
        node_id: "node-topic-1",
        due_at: "2026-11-12T09:00:00Z",
        stability: 3.0,
        difficulty: 2.0,
        state: 1,
        step: 1,
        last_review: "2026-11-11T09:00:00Z",
        prompt: "Card B prompt",
        choices: null,
        type: "short",
        source_id: "src-1",
      },
    ];
    const fetchSpy = vi
      .spyOn(reviewsApi, "fetchDueReviews")
      .mockResolvedValueOnce(cards)
      .mockRejectedValueOnce(new Error("Refresh failed"))
      .mockResolvedValueOnce([cards[1]]);
    const submitSpy = vi.spyOn(reviewsApi, "submitReview").mockResolvedValue({
      item_id: "item-1",
      user_id: "user-1",
      node_id: "node-topic-1",
      rating: 3,
      due_at: "2026-11-15T08:00:00Z",
      stability: 4.0,
      difficulty: 2.0,
      state: 2,
      step: 0,
      last_review: "2026-11-12T08:00:00Z",
      elapsed_days: 1,
      scheduled_days: 3,
      retrievability: 0.9,
    });

    render(<TodayPage go={vi.fn()} roadmapId="rm-1" nodes={sampleNodes} />);
    expect(await screen.findByText("Card A prompt")).toBeTruthy();
    expect(screen.getByText("Card B prompt")).toBeTruthy();

    fireEvent.click(screen.getAllByRole("button", { name: "Good" })[0]);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Could not refresh due reviews");
    expect(screen.getByText("Card B prompt")).toBeTruthy();
    expect(
      screen.queryByText(/You have completed all FSRS review cards due today/),
    ).toBeNull();
    expect(submitSpy).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.getByText("Card B prompt")).toBeTruthy();
    expect(submitSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalledTimes(3);
  });

  it("reconciles transport failures via GET and keeps the card locked until refresh succeeds", async () => {
    const { BackendError } = await import("../api/backend");
    const fetchSpy = vi
      .spyOn(reviewsApi, "fetchDueReviews")
      .mockResolvedValueOnce([
        {
          item_id: "item-1",
          user_id: "user-1",
          node_id: "node-topic-1",
          due_at: "2026-11-12T08:00:00Z",
          stability: 2.5,
          difficulty: 2.1,
          state: 1,
          step: 1,
          last_review: "2026-11-11T08:00:00Z",
          prompt: "Uncertain card",
          choices: null,
          type: "short",
          source_id: "src-1",
        },
      ])
      .mockRejectedValueOnce(new BackendError(0, "network"))
      .mockResolvedValueOnce([]);
    const submitSpy = vi
      .spyOn(reviewsApi, "submitReview")
      .mockRejectedValueOnce(new BackendError(0, "network"));

    render(<TodayPage go={vi.fn()} roadmapId="rm-1" nodes={sampleNodes} />);
    expect(await screen.findByText("Uncertain card")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Good" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("could not be confirmed");
    expect(
      (screen.getByRole("button", { name: "Good" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(submitSpy).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(
        screen.getByText(/You have completed all FSRS review cards due today/),
      ).toBeTruthy(),
    );
    expect(submitSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalledTimes(3);
  });

  it("keeps rating buttons enabled for retry after a confirmed 4xx server rejection", async () => {
    const { BackendError } = await import("../api/backend");
    const submitSpy = vi
      .spyOn(reviewsApi, "submitReview")
      .mockRejectedValueOnce(new BackendError(422, "invalid_rating"));

    render(<TodayPage go={vi.fn()} roadmapId="rm-1" nodes={sampleNodes} />);
    expect(await screen.findByText(/worst-case lookup time/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Good" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Could not save your review");
    expect(
      (screen.getByRole("button", { name: "Good" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
    expect(submitSpy).toHaveBeenCalledTimes(1);
  });
});
