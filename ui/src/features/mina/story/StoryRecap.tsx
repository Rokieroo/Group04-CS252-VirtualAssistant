import type { StoryChapter } from "../../../api/companion";

export function StoryRecap({
  chapter,
  vi,
  onClose,
}: {
  chapter: StoryChapter;
  vi: boolean;
  onClose: () => void;
}) {
  return (
    <div className="mina-story-recap" aria-label={chapter.title}>
      <div className="mina-story-chapter-row">
        <strong>{chapter.title}</strong>
        <button
          type="button"
          className="mina-story-secondary-btn"
          onClick={onClose}
        >
          {vi ? "Đóng xem lại" : "Close recap"}
        </button>
      </div>
      {chapter.completed_beats.map((entry) => (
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
  );
}
