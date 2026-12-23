import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Bar, Button } from "../../ui/kit";
import { useLabels } from "./labels";

export const RATES = ["again", "hard", "good", "easy"] as const;
/** FSRS ratings: 1 Again … 4 Easy. */
export type Rating = 1 | 2 | 3 | 4;

/** Whether the browser is offline; a caller also sets it when a request cannot reach the server. */
export function useOffline() {
  const [offline, setOffline] = useState(() => navigator.onLine === false);
  useEffect(() => {
    const on = () => setOffline(false);
    const off = () => setOffline(true);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", off);
    };
  }, []);
  return [offline, setOffline] as const;
}

/** The four "how well did you know it" buttons. */
export function RateButtons({
  busy,
  onRate,
  keys = false,
  scheduled = true,
}: {
  busy: boolean;
  onRate: (rating: Rating) => void;
  /** The 1–4 keys work here, so show them. */
  keys?: boolean;
  /** Say when each choice brings the card back; false when nothing is scheduled. */
  scheduled?: boolean;
}) {
  const L = useLabels();
  return (
    <div className="rate" role="group" aria-label={L.rateGroup}>
      {RATES.map((k, i) => (
        <button key={k} type="button" className={k} disabled={busy} onClick={() => onRate((i + 1) as Rating)} aria-keyshortcuts={keys ? String(i + 1) : undefined}>
          <b>{L.rate[k]}</b>
          {scheduled && <small>{L.rateSub[k]}</small>}
          {keys && <kbd>{i + 1}</kbd>}
        </button>
      ))}
    </div>
  );
}

/**
 * One flashcard with its place in the deck: a question, then its answer and a rating. Review and
 * Practice share it. Space shows the answer and 1–4 rate it. Focus follows the learner's own
 * step, to the answer after a flip and to the question on the next card, and `note` is read out.
 */
export function FlashCard({
  id,
  position,
  progress,
  action,
  head,
  prompt,
  front,
  back,
  tools,
  note,
  revealed,
  busy,
  scheduled,
  everywhere = false,
  focusFirst = false,
  onReveal,
  onRate,
}: {
  /** Changes with every card shown, also when the same card comes back. */
  id: string;
  /** Where the learner is, e.g. "Card 2 of 5". */
  position: string;
  /** Part of the deck that is finished, 0 to 1. */
  progress: number;
  action?: ReactNode;
  head: ReactNode;
  prompt: ReactNode;
  /** Shown with the question on both sides, or only before the flip: the caller decides. */
  front?: ReactNode;
  back: ReactNode;
  tools?: ReactNode;
  note: string;
  revealed: boolean;
  busy: boolean;
  scheduled?: boolean;
  /** Take the keys wherever the focus is; otherwise only while it is inside the card. */
  everywhere?: boolean;
  /** The learner just asked for this card, so it takes the focus when it appears. */
  focusFirst?: boolean;
  /** Absent while the learner still has to answer first. */
  onReveal?: () => void;
  onRate: (rating: Rating) => void;
}) {
  const L = useLabels();
  const promptId = useId();
  const answerId = useId();
  const card = useRef<HTMLElement>(null);
  const answer = useRef<HTMLDivElement>(null);

  const side = `${id}|${revealed}`;
  const shown = useRef(focusFirst ? null : side);
  // With the card's own render, so a quick next key press already lands on it.
  useLayoutEffect(() => {
    if (shown.current === side) return;
    shown.current = side;
    (revealed ? answer : card).current?.focus();
  }, [side, revealed]);

  const latest = useRef({ revealed, everywhere, onReveal, onRate });
  useLayoutEffect(() => {
    latest.current = { revealed, everywhere, onReveal, onRate };
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const now = latest.current;
      const t = e.target instanceof HTMLElement ? e.target : null;
      if (!now.everywhere && !card.current?.contains(t)) return;
      if (t && (t.matches("input,textarea,select") || t.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (!now.revealed && now.onReveal && (e.key === " " || e.code === "Space")) {
        if (t?.closest("button,summary")) return; // Space presses the focused control
        e.preventDefault();
        now.onReveal();
      } else if (now.revealed && /^[1-4]$/.test(e.key)) {
        e.preventDefault();
        now.onRate(Number(e.key) as Rating);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div>
      <p role="status" className="st-sr">
        {note}
      </p>
      <div className="row between" style={{ marginBottom: 10 }}>
        <span className="kicker">{position}</span>
        {action}
      </div>
      <div style={{ marginBottom: 20 }}>
        <Bar value={progress} label={L.deckProgress} />
      </div>
      <article className="card qcard st-flash" ref={card} tabIndex={-1} aria-label={position} aria-describedby={promptId}>
        <div className="row between">{head}</div>
        <div className="q" id={promptId}>
          {prompt}
        </div>
        {front}
        {!revealed && onReveal && (
          <div className="row" style={{ justifyContent: "flex-end", marginTop: 16 }}>
            <Button variant="primary" onClick={onReveal}>
              {L.reveal} <kbd className="st-kbd">{L.revealHint}</kbd>
            </Button>
          </div>
        )}
        {revealed && (
          <div className="st-back" ref={answer} tabIndex={-1} role="group" aria-label={L.answerSide} aria-describedby={answerId}>
            <div className="solution" id={answerId}>
              {back}
            </div>
            <RateButtons busy={busy} onRate={onRate} scheduled={scheduled} keys />
          </div>
        )}
        {tools}
      </article>
    </div>
  );
}
