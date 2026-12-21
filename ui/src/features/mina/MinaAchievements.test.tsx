// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { call } from "../../api/backend";
import type { AchievementsPayload } from "../../api/companion";
import { MinaAchievements } from "./MinaAchievements";

vi.mock("../../api/backend", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/backend")>();
  return { ...actual, call: vi.fn() };
});

afterEach(() => {
  cleanup();
  vi.mocked(call).mockReset();
});

const SAMPLE_PAYLOAD: AchievementsPayload = {
  language: "en",
  unlocked_count: 1,
  total_count: 2,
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
    {
      id: "fifty_messages",
      category: "chat",
      title: "Regular Check-in",
      description: "Send 50 messages to Mina.",
      current: 12,
      target: 50,
      unlocked: false,
      unlocked_at: null,
    },
  ],
};

it("renders badge grid with progress meters and notifies newly unlocked items", async () => {
  const onUnlocked = vi.fn();
  vi.mocked(call).mockResolvedValueOnce(SAMPLE_PAYLOAD);

  render(<MinaAchievements onUnlocked={onUnlocked} />);

  expect(await screen.findByText("First Hello")).toBeTruthy();
  expect(screen.getByText("1/2 unlocked")).toBeTruthy();
  expect(screen.getByText("New")).toBeTruthy();
  expect(screen.getByText("12/50")).toBeTruthy();
  const bar = screen.getByRole("progressbar", { name: "Regular Check-in" });
  expect(bar.getAttribute("aria-valuenow")).toBe("12");
  expect(bar.getAttribute("aria-valuemax")).toBe("50");
  expect(onUnlocked).toHaveBeenCalledWith([
    {
      id: "first_message",
      title: "First Hello",
      description: "Send your first message to Mina.",
    },
  ]);
});

it("shows Vietnamese labels for k12 and lets users retry after an error", async () => {
  vi.mocked(call)
    .mockRejectedValueOnce(new Error("Offline"))
    .mockResolvedValueOnce({
      ...SAMPLE_PAYLOAD,
      language: "vi",
      newly_unlocked: [],
      items: [
        {
          ...SAMPLE_PAYLOAD.items[0],
          title: "Lời chào đầu tiên",
          description: "Gửi tin nhắn đầu tiên cho Mina.",
        },
      ],
      total_count: 1,
    });

  render(<MinaAchievements k12 />);
  expect(await screen.findByRole("alert")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
  expect(await screen.findByText("Lời chào đầu tiên")).toBeTruthy();
  expect(screen.getByText("1/1 đã mở")).toBeTruthy();
});

it("does not refetch when parent passes a new inline onUnlocked callback and clamps aria-valuenow", async () => {
  const payload: AchievementsPayload = {
    language: "en",
    unlocked_count: 1,
    total_count: 2,
    newly_unlocked: [],
    items: [
      {
        id: "over_target",
        category: "study",
        title: "Over Achiever",
        description: "Complete 3 sessions.",
        current: 5,
        target: 3,
        unlocked: true,
        unlocked_at: "2030-01-07T00:00:00Z",
      },
      {
        id: "zero_target",
        category: "chat",
        title: "Zero Target",
        description: "Edge case.",
        current: 2,
        target: 0,
        unlocked: false,
        unlocked_at: null,
      },
    ],
  };
  vi.mocked(call).mockResolvedValue(payload);

  const { rerender } = render(<MinaAchievements onUnlocked={() => {}} />);
  expect(await screen.findByText("Over Achiever")).toBeTruthy();
  rerender(<MinaAchievements onUnlocked={() => {}} />);
  rerender(<MinaAchievements onUnlocked={() => {}} />);
  expect(call).toHaveBeenCalledTimes(1);

  const overBar = screen.getByRole("progressbar", { name: "Over Achiever" });
  expect(overBar.getAttribute("aria-valuenow")).toBe("3");
  const zeroBar = screen.getByRole("progressbar", { name: "Zero Target" });
  expect(zeroBar.getAttribute("aria-valuenow")).toBe("0");
});
