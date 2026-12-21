import type { StoryChapter } from "../../../api/companion";

export function StoryChapterList({
  chapters,
  completedChapters,
  totalChapters,
  nextLockedId,
  waiting,
  vi,
  onReview,
}: {
  chapters: StoryChapter[];
  completedChapters: number;
  totalChapters: number;
  nextLockedId: string | undefined;
  waiting: boolean;
  vi: boolean;
  onReview: (chapterId: string) => void;
}) {
  return (
    <div className="mina-story-chapters">
      <h4 className="mina-story-chapters-heading">
        {vi
          ? `Các chương (${completedChapters}/${totalChapters})`
          : `Chapters (${completedChapters}/${totalChapters})`}
      </h4>
      <ol className="mina-story-chapter-list">
        {chapters.map((chapter) => {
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
                    onClick={() => onReview(chapter.id)}
                  >
                    {vi ? "Xem lại" : "Review"}
                  </button>
                )}
              </div>
              {!waiting && chapter.id === nextLockedId && (
                <p className="mina-story-chapter-hint">{chapter.unlock_hint}</p>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
