// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { call } from "../../api/backend";
import type { StoryState } from "../../api/companion";
import { MinaStory } from "./MinaStory";

vi.mock("../../api/backend", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../api/backend")>();
  return { ...actual, call: vi.fn() };
});

afterEach(() => {
  cleanup();
  vi.mocked(call).mockReset();
});

function sampleStory(overrides: Partial<StoryState> = {}): StoryState {
  return {
    route: "friendship",
    language: "en",
    affection: 3,
    max_affection: 45,
    completed_chapters: 0,
    total_chapters: 5,
    all_finished: false,
    daily_limit_reached: false,
    current_chapter_id: "desk",
    current_beat: {
      id: "desk_1",
      chapter_id: "desk",
      order: 1,
      speaker: "Mina",
      mood: "happy",
      text: "Morning! Ready to start a small study step?",
      choices: [
        { id: "a", text: "Let's start with one small topic." },
        { id: "b", text: "Desk is ready to go!" },
        { id: "c", text: "Let's skip ahead quickly." },
      ],
    },
    ending: null,
    chapters: [
      {
        id: "desk",
        scene_id: "desk",
        order: 1,
        title: "Study Desk",
        setting: "A sunlit desk.",
        unlock_hint: "Starting spot.",
        status: "available",
        beats_completed: 1,
        beats_total: 3,
        completed_beats: [],
      },
      {
        id: "cafe",
        scene_id: "cafe",
        order: 2,
        title: "Campus Café Hangout",
        setting: "A bright café.",
        unlock_hint: "Unlocked after 5 completed topics or 1 milestone.",
        status: "locked",
        beats_completed: 0,
        beats_total: 3,
        completed_beats: [],
      },
    ],
    ...overrides,
  };
}

it("renders the visual-novel stage, submits choices, shows reaction, and reports unlocked achievements", async () => {
  const onUnlocked = vi.fn();
  const initial = sampleStory();
  const nextStory = sampleStory({
    affection: 6,
    current_beat: {
      id: "desk_2",
      chapter_id: "desk",
      order: 2,
      speaker: "Mina",
      mood: "neutral",
      text: "How do you reset halfway through?",
      choices: [
        { id: "a", text: "Drink water and stretch." },
      ],
    },
  });
  vi.mocked(call)
    .mockResolvedValueOnce(initial)
    .mockResolvedValueOnce({
      beat_id: "desk_1",
      choice_id: "a",
      reaction: "Love that plan!",
      mood: "happy",
      idempotent: false,
      story: nextStory,
      newly_unlocked: [
        { id: "first_chapter", title: "Chapter One", description: "Finish your first story chapter." },
      ],
    });

  render(<MinaStory onUnlocked={onUnlocked} />);

  expect(await screen.findByText("Morning! Ready to start a small study step?")).toBeTruthy();
  expect(screen.getByRole("img", { name: "Bond: 3 / 45" })).toBeTruthy();
  expect(screen.getByText("1. Study Desk")).toBeTruthy();
  expect(screen.getByText("2. Campus Café Hangout")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Let's start with one small topic." }));

  expect(await screen.findByText("Love that plan!")).toBeTruthy();
  expect(onUnlocked).toHaveBeenCalledWith([
    { id: "first_chapter", title: "Chapter One", description: "Finish your first story chapter." },
  ]);

  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  expect(await screen.findByText("How do you reset halfway through?")).toBeTruthy();
  expect(screen.getByRole("img", { name: "Bond: 6 / 45" })).toBeTruthy();
});

it("displays the ending and requires confirmation before restarting", async () => {
  const ended = sampleStory({
    all_finished: true,
    completed_chapters: 5,
    affection: 45,
    current_chapter_id: null,
    current_beat: null,
    ending: {
      id: "friendship_best",
      tier: "best",
      title: "Brightest Study Companions",
      summary: "You reached the brightest friendship ending!",
      message: "Celebrate this milestone with your real-life friends!",
      is_best: true,
    },
  });
  const restarted = sampleStory({ affection: 0 });
  vi.mocked(call)
    .mockResolvedValueOnce(ended)
    .mockResolvedValueOnce(restarted);

  render(<MinaStory />);
  expect(await screen.findByText("Brightest Study Companions")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Restart story" }));
  expect(screen.getByRole("region", { name: "Confirm restart" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("region", { name: "Confirm restart" })).toBeNull();
  expect(call).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Restart story" }));
  fireEvent.click(screen.getByRole("button", { name: "Confirm restart" }));
  await waitFor(() =>
    expect(call).toHaveBeenCalledWith(
      "/ai/companion/story/restart",
      expect.objectContaining({ method: "POST" }),
    ),
  );
  expect(await screen.findByText("Morning! Ready to start a small study step?")).toBeTruthy();
});

it("renders friendly Vietnamese and disables choices when the daily limit is reached", async () => {
  vi.mocked(call).mockResolvedValueOnce(
    sampleStory({
      language: "vi",
      daily_limit_reached: true,
    }),
  );

  render(<MinaStory k12 />);
  expect(await screen.findByText(/đủ 15 phút/)).toBeTruthy();
  const choice = screen.getByRole("button", { name: "Let's start with one small topic." }) as HTMLButtonElement;
  expect(choice.disabled).toBe(true);
});

it("moves focus to the new line and never shows a choice as picked before the pointer moves", async () => {
  const next = sampleStory();
  next.current_beat = { ...next.current_beat!, id: "desk_2", text: "What next?", mood: "tired" };
  vi.mocked(call).mockResolvedValueOnce(sampleStory()).mockResolvedValueOnce({
    beat_id: "desk_1", choice_id: "a", reaction: "Easy does it.", mood: "stressed",
    idempotent: false, story: next, newly_unlocked: [],
  });
  const { container } = render(<MinaStory />);
  const shown = () => container.querySelector(".mina-expression")!.getAttribute("data-mood");
  fireEvent.click(await screen.findByRole("button", { name: "Let's start with one small topic." }));
  const reaction = (await screen.findByText("Easy does it.")).parentElement;
  expect(document.activeElement).toBe(reaction);
  expect(shown()).toBe("stressed");

  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  expect(document.activeElement).toBe(screen.getByText("What next?").parentElement);
  expect(shown()).toBe("tired");
  expect(screen.getByRole("group", { name: "Story choices" }).dataset.hover).toBe("false");
  // The second click of a double-click on Continue must not answer.
  fireEvent.click(screen.getByRole("button", { name: "Desk is ready to go!" }), { detail: 2 });
  expect(call).toHaveBeenCalledTimes(2);
});

it.each(["friendship", "romance"] as const)("draws one Mina inside a scene of her own in every %s chapter", async (route) => {
  const pictures = new Set<string>();
  for (const scene of ["desk", "cafe", "picnic", "exam_cheer", "rooftop"]) {
    const story = sampleStory({ route });
    story.chapters[0].scene_id = scene;
    vi.mocked(call).mockResolvedValueOnce(story);
    const { container, unmount } = render(<MinaStory />);
    await screen.findByText("A sunlit desk.");
    expect(container.querySelectorAll(".mina-expression")).toHaveLength(1);
    pictures.add(container.querySelector(".mina-story-scenery")!.innerHTML);
    unmount();
  }
  expect(pictures.size).toBe(5);
});

it("keeps the unlock hint out of Mina's mouth when the open chapters are done", async () => {
  const story = sampleStory({ current_beat: null, current_chapter_id: null, completed_chapters: 1 });
  story.chapters[0] = { ...story.chapters[0], status: "finished", beats_completed: 3 };
  vi.mocked(call).mockResolvedValueOnce(story);
  const { container } = render(<MinaStory />);
  const note = await screen.findByRole("note");
  expect(note.textContent).toContain("Next chapter: Campus Café Hangout");
  expect(screen.getAllByText(/Unlocked after 5/)).toHaveLength(1);
  expect(container.querySelector(".mina-story-dialogue")!.textContent).not.toMatch(/unlock/i);
});

it("disables both choices and restart while a choice request is busy and tolerates missing newly_unlocked", async () => {
  let resolveChoice!: (val: unknown) => void;
  vi.mocked(call)
    .mockResolvedValueOnce(sampleStory())
    .mockImplementationOnce(() => new Promise((resolve) => { resolveChoice = resolve; }));

  render(<MinaStory />);
  const choiceBtn = await screen.findByRole("button", { name: "Let's start with one small topic." }) as HTMLButtonElement;
  const restartBtn = screen.getByRole("button", { name: "Restart story" }) as HTMLButtonElement;

  fireEvent.click(choiceBtn);
  expect(choiceBtn.disabled).toBe(true);
  expect(restartBtn.disabled).toBe(true);

  resolveChoice({
    beat_id: "desk_1",
    choice_id: "a",
    reaction: "Saved cleanly!",
    mood: "happy",
    idempotent: false,
    story: sampleStory({ affection: 6 }),
  });
  expect(await screen.findByText("Saved cleanly!")).toBeTruthy();
});

it("forces friendship route for K-12 even if the server returns romance", async () => {
  vi.mocked(call).mockResolvedValueOnce(sampleStory({ route: "romance", language: "vi" }));
  const { container } = render(<MinaStory k12 />);
  await screen.findByText("Morning! Ready to start a small study step?");
  expect(container.querySelector(".mina-story")?.getAttribute("data-route")).toBe("friendship");
  expect(screen.getByRole("img", { name: /Độ thân thiết:/ })).toBeTruthy();
});

it("re-opens recap when sceneRequestSeq increments without refetching and tracks clientX/clientY hover", async () => {
  const finished = sampleStory();
  finished.chapters[0] = {
    ...finished.chapters[0],
    status: "finished",
    beats_completed: 1,
    completed_beats: [
      {
        beat_id: "desk_1",
        speaker: "Mina",
        mood: "happy",
        text: "Recap line",
        choice_id: "a",
        choice_text: "My choice",
        reaction: "Great!",
      },
    ],
  };
  vi.mocked(call).mockResolvedValueOnce(finished);

  const { rerender } = render(<MinaStory initialSceneId="desk" sceneRequestSeq={1} />);
  expect(await screen.findByText("Recap line")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Close recap" }));
  expect(screen.queryByText("Recap line")).toBeNull();

  // Re-clicking the same scene increments seq and re-opens without another GET.
  rerender(<MinaStory initialSceneId="desk" sceneRequestSeq={2} />);
  expect(await screen.findByText("Recap line")).toBeTruthy();
  expect(call).toHaveBeenCalledTimes(1);

  // Resetting initialSceneId to null closes recap and enables portable pointer delta hover.
  rerender(<MinaStory initialSceneId={null} sceneRequestSeq={3} />);
  const group = await screen.findByRole("group", { name: "Story choices" });
  expect(group.dataset.hover).toBe("false");
  fireEvent.pointerMove(group, { clientX: 10, clientY: 10 });
  expect(group.dataset.hover).toBe("false");
  fireEvent.pointerMove(group, { clientX: 25, clientY: 10 });
  expect(group.dataset.hover).toBe("true");
});

it("clears the active reaction when language changes", async () => {
  vi.mocked(call)
    .mockResolvedValueOnce(sampleStory({ language: "en" }))
    .mockResolvedValueOnce({
      beat_id: "desk_1",
      choice_id: "a",
      reaction: "English reaction",
      mood: "happy",
      idempotent: false,
      story: sampleStory({ language: "en", affection: 6 }),
      newly_unlocked: [],
    })
    .mockResolvedValueOnce(sampleStory({ language: "vi", affection: 6 }));

  const { rerender } = render(<MinaStory language="en" />);
  fireEvent.click(await screen.findByRole("button", { name: "Let's start with one small topic." }));
  expect(await screen.findByText("English reaction")).toBeTruthy();

  rerender(<MinaStory language="vi" />);
  await waitFor(() => expect(screen.queryByText("English reaction")).toBeNull());
});
