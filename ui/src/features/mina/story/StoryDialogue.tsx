import { useEffect, useRef, useState, type RefObject } from "react";
import type { StoryBeat, StoryChoiceOption, StoryEnding } from "../../../api/companion";
import { MinaExpression } from "../MinaExpression";
import { StoryScene } from "../StoryScene";
import type { StoryReaction } from "../useMinaStory";

export function StoryDialogue({
  route,
  sceneId,
  sceneTitle,
  sceneSetting,
  mood,
  reaction,
  allFinished,
  ending,
  currentBeat,
  dailyLimitReached,
  busy,
  vi,
  lineRef,
  onContinue,
  onPickChoice,
}: {
  route: "friendship" | "romance";
  sceneId: string;
  sceneTitle: string;
  sceneSetting: string;
  mood: string;
  reaction: StoryReaction | null;
  allFinished: boolean;
  ending: StoryEnding | null;
  currentBeat: StoryBeat | null;
  dailyLimitReached: boolean;
  busy: boolean;
  vi: boolean;
  lineRef: RefObject<HTMLDivElement | null>;
  onContinue: () => void;
  onPickChoice: (beat: StoryBeat, option: StoryChoiceOption) => void;
}) {
  // A choice can appear right under a resting pointer; it must not look picked until the
  // pointer really moves from its initial coordinates.
  const [hoverReady, setHoverReady] = useState(false);
  const pointerStartRef = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    setHoverReady(false);
    pointerStartRef.current = null;
  }, [reaction, currentBeat?.id]);

  return (
    <div className="mina-story-stage" data-scene={sceneId}>
      <StoryScene sceneId={sceneId} route={route}>
        <div className="mina-story-character">
          <MinaExpression mood={mood} />
        </div>
      </StoryScene>
      <div className="mina-story-scene-meta">
        <strong>{sceneTitle}</strong>
        <small>{sceneSetting}</small>
      </div>

      {reaction ? (
        <div className="mina-story-dialogue" ref={lineRef} tabIndex={-1}>
          <span className="mina-story-speaker">Mina</span>
          <p className="mina-story-line">{reaction.text}</p>
          <button
            type="button"
            className="mina-story-continue"
            onClick={onContinue}
          >
            {vi ? "Tiếp tục" : "Continue"}
          </button>
        </div>
      ) : allFinished && ending ? (
        <div className="mina-story-ending" ref={lineRef} tabIndex={-1}>
          <h4>{ending.title}</h4>
          <p>{ending.summary}</p>
          <p>{ending.message}</p>
        </div>
      ) : currentBeat ? (
        <div className="mina-story-dialogue" ref={lineRef} tabIndex={-1}>
          <span className="mina-story-speaker">{currentBeat.speaker}</span>
          <p className="mina-story-line">{currentBeat.text}</p>
          <div
            className="mina-story-choices"
            data-hover={hoverReady}
            onPointerMove={(event) => {
              const start = pointerStartRef.current;
              if (!start) {
                pointerStartRef.current = { x: event.clientX, y: event.clientY };
                return;
              }
              if (event.clientX !== start.x || event.clientY !== start.y) {
                setHoverReady(true);
              }
            }}
            role="group"
            aria-label={vi ? "Lựa chọn câu trả lời" : "Story choices"}
          >
            {currentBeat.choices.map((option) => (
              <button
                key={option.id}
                type="button"
                className="mina-story-choice-btn"
                disabled={busy || dailyLimitReached}
                onClick={(event) => {
                  // The second click of a double-click on "Continue" is not an answer.
                  if (event.detail > 1) return;
                  onPickChoice(currentBeat, option);
                }}
              >
                {option.text}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="mina-story-dialogue" ref={lineRef} tabIndex={-1}>
          <span className="mina-story-speaker">Mina</span>
          <p className="mina-story-line">
            {vi
              ? "Chuyện hôm nay mình dừng ở đây nhé. Cảm ơn bạn đã ngồi cùng mình!"
              : "Let’s pause the story here for today. Thanks for sitting with me!"}
          </p>
        </div>
      )}
    </div>
  );
}
