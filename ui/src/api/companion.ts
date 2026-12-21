/** Wire types and shared helpers for Mina's story and achievements endpoints. */

export type StoryChoiceOption = {
  id: string;
  text: string;
};

export type StoryBeat = {
  id: string;
  chapter_id: string;
  order: number;
  speaker: string;
  mood: string;
  text: string;
  choices: StoryChoiceOption[];
};

export type CompletedBeat = {
  beat_id: string;
  speaker: string;
  mood: string;
  text: string;
  choice_id: string;
  choice_text: string;
  reaction: string;
};

export type StoryChapter = {
  id: string;
  scene_id: string;
  order: number;
  title: string;
  setting: string;
  unlock_hint: string;
  status: "locked" | "available" | "finished";
  beats_completed: number;
  beats_total: number;
  completed_beats: CompletedBeat[];
};

export type StoryEnding = {
  id: string;
  tier: "warm" | "close" | "best";
  title: string;
  summary: string;
  message: string;
  is_best: boolean;
};

export type StoryState = {
  route: "friendship" | "romance";
  language: "en" | "vi";
  affection: number;
  max_affection: number;
  completed_chapters: number;
  total_chapters: number;
  all_finished: boolean;
  daily_limit_reached: boolean;
  chapters: StoryChapter[];
  current_chapter_id: string | null;
  current_beat: StoryBeat | null;
  ending: StoryEnding | null;
};

export type AchievementNotice = {
  id: string;
  title: string;
  description: string;
};

export type StoryChoiceResult = {
  beat_id: string;
  choice_id: string;
  reaction: string;
  mood: string;
  idempotent: boolean;
  story: StoryState;
  newly_unlocked: AchievementNotice[];
};

export type AchievementItem = {
  id: string;
  category: "chat" | "study" | "story";
  title: string;
  description: string;
  current: number;
  target: number;
  unlocked: boolean;
  unlocked_at: string | null;
};

export type AchievementsPayload = {
  language: "en" | "vi";
  items: AchievementItem[];
  newly_unlocked: string[];
  unlocked_count: number;
  total_count: number;
};

export function extractUnlockedNotices(
  payload: AchievementsPayload | null | undefined,
): AchievementNotice[] {
  if (!payload?.newly_unlocked?.length) return [];
  const ids = new Set(payload.newly_unlocked);
  return payload.items
    .filter((item) => ids.has(item.id))
    .map((item) => ({
      id: item.id,
      title: item.title,
      description: item.description,
    }));
}
