import { useCallback, useEffect, useRef, useState } from "react";
import type { Language } from "../../api";
import { call, errorMessage } from "../../api/backend";
import { MinaExpression } from "./MinaExpression";
import { StoryScene } from "./StoryScene";
import "./story.css";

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

type StoryChoiceResponse = {
  beat_id: string;
  choice_id: string;
  reaction: string;
  mood: string;
  idempotent: boolean;
  story: StoryState;
  newly_unlocked: AchievementNotice[];
};

function filledHearts(affection: number, maxAffection: number): number {
  if (maxAffection <= 0 || affection <= 0) return 0;
  return Math.min(5, Math.max(1, Math.round((affection / maxAffection) * 5)));
}

export function MinaStory({
  k12 = false,
  language,
  initialSceneId = null,
  onUnlocked,
}: {
  k12?: boolean;
  language?: Language;
  initialSceneId?: string | null;
  onUnlocked?: (items: AchievementNotice[]) => void;
}) {
  const [story, setStory] = useState<StoryState | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [confirmRestart, setConfirmRestart] = useState(false);
  const [error, setError] = useState("");
  const [reaction, setReaction] = useState<{
    text: string;
    mood: string;
    sceneId: string;
    chapterTitle: string;
    setting: string;
  } | null>(null);
  const [recapChapterId, setRecapChapterId] = useState<string | null>(null);

  // The line on screen: focus follows it, so the next line is read out and Tab starts there.
  const line = useRef<HTMLDivElement>(null);
  const moveFocus = useRef(false);
  // A choice can appear right under a resting pointer; it must not look picked until the
  // pointer really moves.
  const [hoverReady, setHoverReady] = useState(false);

  useEffect(() => {
    setHoverReady(false);
    if (!moveFocus.current) return;
    moveFocus.current = false;
    line.current?.focus({ preventScroll: true });
  }, [reaction, story?.current_beat?.id]);

  const preferredVi = language ? language === "vi" : k12;

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const next = await call<StoryState>("/ai/companion/story");
      setStory(next);
      if (initialSceneId) {
        const matched = next.chapters.find(
          (c) => c.scene_id === initialSceneId && c.status === "finished" && c.completed_beats.length > 0,
        );
        setRecapChapterId(matched ? matched.id : null);
      }
    } catch (caught) {
      setError(
        errorMessage(
          caught,
          preferredVi ? "Chưa tải được câu chuyện của Mina." : "Couldn’t load Mina’s story.",
        ),
      );
    } finally {
      setLoading(false);
    }
  }, [initialSceneId, preferredVi]);

  useEffect(() => {
    void load();
  }, [load, language]);

  const vi = language ? language === "vi" : story ? story.language === "vi" : k12;

  async function pickChoice(beat: StoryBeat, option: StoryChoiceOption) {
    if (!story || submitting) return;
    const chapter = story.chapters.find((c) => c.id === beat.chapter_id);
    setSubmitting(true);
    setError("");
    try {
      const result = await call<StoryChoiceResponse>("/ai/companion/story/choices", {
        method: "POST",
        body: JSON.stringify({ beat_id: beat.id, choice_id: option.id }),
      });
      moveFocus.current = true;
      setStory(result.story);
      setReaction({
        text: result.reaction,
        mood: result.mood,
        sceneId: chapter?.scene_id ?? "desk",
        chapterTitle: chapter?.title ?? "",
        setting: chapter?.setting ?? "",
      });
      if (result.newly_unlocked.length > 0) {
        onUnlocked?.(result.newly_unlocked);
      }
    } catch (caught) {
      setError(
        errorMessage(
          caught,
          vi ? "Không thể lưu lựa chọn lúc này." : "Couldn’t save that choice right now.",
        ),
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRestart() {
    if (restarting) return;
    setRestarting(true);
    setError("");
    try {
      const fresh = await call<StoryState>("/ai/companion/story/restart", {
        method: "POST",
      });
      setStory(fresh);
      setReaction(null);
      setRecapChapterId(null);
      setConfirmRestart(false);
    } catch (caught) {
      setError(
        errorMessage(
          caught,
          vi ? "Chưa thể khởi động lại câu chuyện." : "Couldn’t restart the story right now.",
        ),
      );
    } finally {
      setRestarting(false);
    }
  }

  if (loading && !story) {
    return (
      <section className="mina-story" aria-label={vi ? "Câu chuyện của Mina" : "Mina’s Story"}>
        <p role="status" className="mina-story-notice">
          {vi ? "Đang mở câu chuyện của Mina…" : "Opening Mina’s story…"}
        </p>
      </section>
    );
  }

  if (!story) {
    return (
      <section className="mina-story" aria-label={vi ? "Câu chuyện của Mina" : "Mina’s Story"}>
        <p role="alert" className="mina-story-error">
          {error || (vi ? "Chưa tải được câu chuyện." : "Story unavailable.")}
        </p>
        <button type="button" className="mina-story-secondary-btn" onClick={() => void load()}>
          {vi ? "Thử lại" : "Retry"}
        </button>
      </section>
    );
  }

  const activeChapter =
    story.chapters.find((c) => c.id === story.current_chapter_id) ??
    [...story.chapters].reverse().find((c) => c.status === "finished") ??
    story.chapters[0];
  const sceneId = reaction?.sceneId ?? activeChapter?.scene_id ?? "desk";
  const sceneTitle = reaction?.chapterTitle || activeChapter?.title || "";
  const sceneSetting = reaction?.setting || activeChapter?.setting || "";
  const mood = reaction?.mood ?? story.current_beat?.mood ?? "happy";
  const hearts = filledHearts(story.affection, story.max_affection);
  const meterWord =
    story.route === "romance"
      ? (vi ? "Tình cảm" : "Affection")
      : (vi ? "Độ thân thiết" : "Bond");
  const recapChapter = recapChapterId
    ? story.chapters.find((c) => c.id === recapChapterId && c.status === "finished") ?? null
    : null;
  const hasAnyProgress = story.chapters.some((c) => c.beats_completed > 0);
  const nextLocked = story.chapters.find((c) => c.status === "locked");
  // Every open chapter is played. How to open the next one is the app's to say, not Mina's.
  const waiting = !reaction && !recapChapter && !story.current_beat && !story.all_finished;

  return (
    <section
      className="mina-story"
      aria-label={vi ? "Câu chuyện của Mina" : "Mina’s Story"}
      data-route={story.route}
    >
      <div className="mina-story-top">
        <h3 className="mina-story-title">
          {vi ? "Câu chuyện cùng Mina" : "Mina’s Story"}
        </h3>
        <div
          className="mina-story-meter"
          role="img"
          aria-label={`${meterWord}: ${story.affection} / ${story.max_affection}`}
        >
          <span>{meterWord}</span>
          <span className="mina-story-hearts" aria-hidden="true">
            {[0, 1, 2, 3, 4].map((index) => (
              <span
                key={index}
                className={index < hearts ? "mina-story-heart-full" : "mina-story-heart-empty"}
              >
                ♥
              </span>
            ))}
          </span>
          <span>
            {story.affection}/{story.max_affection}
          </span>
        </div>
      </div>

      {error && (
        <p role="alert" className="mina-story-error">
          {error}
        </p>
      )}

      {story.daily_limit_reached && (
        <p role="status" className="mina-story-notice">
          {vi
            ? "Hôm nay bạn đã trò chuyện đủ 15 phút cùng Mina rồi. Nghỉ ngơi một chút rồi mai chơi tiếp nhé."
            : "You’ve reached today’s 15-minute companion limit. Take a breather and continue tomorrow."}
        </p>
      )}

      {recapChapter ? (
        <div className="mina-story-recap" aria-label={recapChapter.title}>
          <div className="mina-story-chapter-row">
            <strong>{recapChapter.title}</strong>
            <button
              type="button"
              className="mina-story-secondary-btn"
              onClick={() => setRecapChapterId(null)}
            >
              {vi ? "Đóng xem lại" : "Close recap"}
            </button>
          </div>
          {recapChapter.completed_beats.map((entry) => (
            <div key={entry.beat_id} className="mina-story-recap-entry">
              <div>
                <strong>{entry.speaker}:</strong> {entry.text}
              </div>
              <div>
                <em>{vi ? "Bạn:" : "You:"}</em> {entry.choice_text}
              </div>
              <div>
                <strong>{entry.speaker}:</strong> {entry.reaction}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="mina-story-stage" data-scene={sceneId}>
          <StoryScene sceneId={sceneId} route={story.route}>
            <div className="mina-story-character">
              <MinaExpression mood={mood} />
            </div>
          </StoryScene>
          <div className="mina-story-scene-meta">
            <strong>{sceneTitle}</strong>
            <small>{sceneSetting}</small>
          </div>

          {reaction ? (
            <div className="mina-story-dialogue" ref={line} tabIndex={-1}>
              <span className="mina-story-speaker">Mina</span>
              <p className="mina-story-line">{reaction.text}</p>
              <button
                type="button"
                className="mina-story-continue"
                onClick={() => {
                  moveFocus.current = true;
                  setReaction(null);
                }}
              >
                {vi ? "Tiếp tục" : "Continue"}
              </button>
            </div>
          ) : story.all_finished && story.ending ? (
            <div className="mina-story-ending" ref={line} tabIndex={-1}>
              <h4>{story.ending.title}</h4>
              <p>{story.ending.summary}</p>
              <p>{story.ending.message}</p>
            </div>
          ) : story.current_beat ? (
            <div className="mina-story-dialogue" ref={line} tabIndex={-1}>
              <span className="mina-story-speaker">{story.current_beat.speaker}</span>
              <p className="mina-story-line">{story.current_beat.text}</p>
              <div
                className="mina-story-choices"
                data-hover={hoverReady}
                onPointerMove={(event) => {
                  if (event.movementX || event.movementY) setHoverReady(true);
                }}
                role="group"
                aria-label={vi ? "Lựa chọn câu trả lời" : "Story choices"}
              >
                {story.current_beat.choices.map((option) => (
                  <button
                    key={option.id}
                    type="button"
                    className="mina-story-choice-btn"
                    disabled={submitting || story.daily_limit_reached}
                    onClick={(event) => {
                      // The second click of a double-click on "Continue" is not an answer.
                      if (event.detail > 1) return;
                      void pickChoice(story.current_beat!, option);
                    }}
                  >
                    {option.text}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mina-story-dialogue" ref={line} tabIndex={-1}>
              <span className="mina-story-speaker">Mina</span>
              <p className="mina-story-line">
                {vi
                  ? "Chuyện hôm nay mình dừng ở đây nhé. Cảm ơn bạn đã ngồi cùng mình!"
                  : "Let’s pause the story here for today. Thanks for sitting with me!"}
              </p>
            </div>
          )}
        </div>
      )}

      {waiting && nextLocked && (
        <p className="mina-story-next" role="note">
          <span aria-hidden="true">🔒</span>
          <span>
            <strong>{vi ? "Chương tiếp theo" : "Next chapter"}: {nextLocked.title}</strong>
            <small>{nextLocked.unlock_hint}</small>
          </span>
        </p>
      )}

      <div className="mina-story-chapters">
        <h4 className="mina-story-chapters-heading">
          {vi
            ? `Các chương (${story.completed_chapters}/${story.total_chapters})`
            : `Chapters (${story.completed_chapters}/${story.total_chapters})`}
        </h4>
        <ol className="mina-story-chapter-list">
          {story.chapters.map((chapter) => {
            const statusText =
              chapter.status === "finished"
                ? (vi ? "Hoàn thành" : "Finished")
                : chapter.status === "available"
                  ? (vi ? "Đang mở" : "Available")
                  : (vi ? "Đang khóa" : "Locked");
            return (
              <li
                key={chapter.id}
                className="mina-story-chapter-item"
                data-status={chapter.status}
              >
                <div className="mina-story-chapter-row">
                  <span className="mina-story-chapter-name">
                    {chapter.order}. {chapter.title}
                  </span>
                  <span className="mina-story-chapter-badge">
                    {statusText} · {chapter.beats_completed}/{chapter.beats_total}
                  </span>
                  {chapter.status === "finished" && chapter.completed_beats.length > 0 && (
                    <button
                      type="button"
                      className="mina-story-replay"
                      aria-label={vi ? `Xem lại chương ${chapter.title}` : `Review chapter ${chapter.title}`}
                      onClick={() => setRecapChapterId(chapter.id)}
                    >
                      {vi ? "Xem lại" : "Review"}
                    </button>
                  )}
                </div>
                {!waiting && chapter.id === nextLocked?.id && (
                  <p className="mina-story-chapter-hint">{chapter.unlock_hint}</p>
                )}
              </li>
            );
          })}
        </ol>
      </div>

      {hasAnyProgress && (
        <div className="mina-story-footer">
          {confirmRestart ? (
            <div
              className="mina-story-confirm"
              role="region"
              aria-label={vi ? "Xác nhận chơi lại" : "Confirm restart"}
            >
              <span>
                {vi
                  ? "Xóa tiến độ câu chuyện hiện tại để chơi lại từ đầu? Thành tựu đã mở vẫn được giữ nguyên."
                  : "Reset your story choices and start from Chapter 1? Earned achievements stay unlocked."}
              </span>
              <button
                type="button"
                className="mina-story-action-btn"
                disabled={restarting}
                onClick={() => void handleRestart()}
              >
                {restarting
                  ? (vi ? "Đang đặt lại…" : "Restarting…")
                  : (vi ? "Xác nhận chơi lại" : "Confirm restart")}
              </button>
              <button
                type="button"
                className="mina-story-secondary-btn"
                disabled={restarting}
                onClick={() => setConfirmRestart(false)}
              >
                {vi ? "Hủy" : "Cancel"}
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="mina-story-secondary-btn"
              onClick={() => setConfirmRestart(true)}
            >
              {vi ? "Chơi lại câu chuyện" : "Restart story"}
            </button>
          )}
        </div>
      )}
    </section>
  );
}
