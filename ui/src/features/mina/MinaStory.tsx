import { useLayoutEffect, useRef } from "react";
import type { Language } from "../../api";
import type { AchievementNotice } from "../../api/companion";
import { StoryChapterList } from "./story/StoryChapterList";
import { StoryDialogue } from "./story/StoryDialogue";
import { StoryHeader } from "./story/StoryHeader";
import { StoryRecap } from "./story/StoryRecap";
import { useMinaStory } from "./useMinaStory";
import "./story.css";

export function MinaStory({
  k12 = false,
  language,
  initialSceneId = null,
  sceneRequestSeq = 0,
  onUnlocked,
}: {
  k12?: boolean;
  language?: Language;
  initialSceneId?: string | null;
  sceneRequestSeq?: number;
  onUnlocked?: (items: AchievementNotice[]) => void;
}) {
  const {
    story,
    loading,
    restarting,
    busy,
    confirmRestart,
    setConfirmRestart,
    error,
    reaction,
    setReaction,
    recapChapterId,
    setRecapChapterId,
    vi,
    load,
    pickChoice,
    handleRestart,
  } = useMinaStory({ k12, language, initialSceneId, sceneRequestSeq, onUnlocked });

  // The line on screen: focus follows it, so the next line is read out and Tab starts there.
  const line = useRef<HTMLDivElement>(null);
  const moveFocus = useRef(false);

  useLayoutEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    line.current?.focus({ preventScroll: true });
  }, [reaction, story?.current_beat?.id]);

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

  const route = k12 ? "friendship" : story.route;
  const activeChapter =
    story.chapters.find((c) => c.id === story.current_chapter_id) ??
    [...story.chapters].reverse().find((c) => c.status === "finished") ??
    story.chapters[0];
  const sceneId = reaction?.sceneId ?? activeChapter?.scene_id ?? "desk";
  const sceneTitle = reaction?.chapterTitle || activeChapter?.title || "";
  const sceneSetting = reaction?.setting || activeChapter?.setting || "";
  const mood = reaction?.mood ?? story.current_beat?.mood ?? "happy";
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
      data-route={route}
    >
      <StoryHeader
        route={route}
        vi={vi}
        affection={story.affection}
        maxAffection={story.max_affection}
      />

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
        <StoryRecap
          chapter={recapChapter}
          vi={vi}
          onClose={() => setRecapChapterId(null)}
        />
      ) : (
        <StoryDialogue
          route={route}
          sceneId={sceneId}
          sceneTitle={sceneTitle}
          sceneSetting={sceneSetting}
          mood={mood}
          reaction={reaction}
          allFinished={story.all_finished}
          ending={story.ending}
          currentBeat={story.current_beat}
          dailyLimitReached={story.daily_limit_reached}
          busy={busy}
          vi={vi}
          lineRef={line}
          onContinue={() => {
            moveFocus.current = true;
            setReaction(null);
          }}
          onPickChoice={(beat, option) => {
            void pickChoice(beat, option, () => {
              moveFocus.current = true;
            });
          }}
        />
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

      <StoryChapterList
        chapters={story.chapters}
        completedChapters={story.completed_chapters}
        totalChapters={story.total_chapters}
        nextLockedId={nextLocked?.id}
        waiting={waiting}
        vi={vi}
        onReview={(chapterId) => setRecapChapterId(chapterId)}
      />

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
                disabled={busy}
                onClick={() => void handleRestart()}
              >
                {restarting
                  ? (vi ? "Đang đặt lại…" : "Restarting…")
                  : (vi ? "Xác nhận chơi lại" : "Confirm restart")}
              </button>
              <button
                type="button"
                className="mina-story-secondary-btn"
                disabled={busy}
                onClick={() => setConfirmRestart(false)}
              >
                {vi ? "Hủy" : "Cancel"}
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="mina-story-secondary-btn"
              disabled={busy}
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
