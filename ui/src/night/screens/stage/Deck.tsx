import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { BackendError, errorMessage } from "../../../api/backend";
import { Alert, Button, Chip } from "../../ui/kit";
import { href } from "../../router";
import { FlashCard, RATES, useOffline, type Rating } from "./FlashCard";
import { useLabels } from "./labels";

/** How one card of a deck looks; `A` is what the learner's answer gave back. */
export interface CardView<A> {
  head: ReactNode;
  prompt: ReactNode;
  /** The way to answer (or say "I don't know"); `answer` flips the card once its work is done. */
  ask: (answer: (work: () => Promise<A>) => void, busy: boolean) => ReactNode;
  /** Shown instead of `ask` when the card comes back: it was answered, so the learner only thinks. */
  recall?: ReactNode;
  back: (given: A, returned: boolean) => ReactNode;
  tools?: ReactNode;
  /** Schedules the rating; absent when it only counts in this session. */
  save?: (rating: Rating) => Promise<unknown>;
}

/**
 * A practice session: one card at a time, and a card rated Again returns after the others.
 * The session lives in this component only; `cards` may grow or shrink while it runs.
 */
export function Deck<T extends { id: string }, A>({ cards, view, local = false }: {
  cards: T[];
  view: (card: T) => CardView<A>;
  /** Nothing here needs the server, so being offline does not matter. */
  local?: boolean;
}) {
  const L = useLabels();
  const [log, setLog] = useState<{ id: string; rating: Rating }[]>([]);
  const [answers, setAnswers] = useState<Record<string, A>>({});
  const [current, setCurrent] = useState<string | null>(null);
  const [flipped, setFlipped] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [offline, setOffline] = useOffline();
  const [restarted, setRestarted] = useState(false);
  // Two fast key presses arrive before `busy` re-renders.
  const lock = useRef(false);

  // The latest rating of each card, oldest first.
  const last = new Map<string, Rating>();
  for (const r of log) {
    last.delete(r.id);
    last.set(r.id, r.rating);
  }
  const byId = new Map(cards.map((c) => [c.id, c]));
  const returning = [...last].flatMap(([id, rating]) => (rating === 1 && byId.has(id) ? [byId.get(id)!] : []));
  const open = [...cards.filter((c) => !last.has(c.id)), ...returning];
  // Stay on the card in front of the learner when the list changes around it.
  const card = open.find((c) => c.id === current) ?? open[0];
  if (card && card.id !== current) setCurrent(card.id);

  const summary = useRef<HTMLElement>(null);
  const finished = !card && log.length > 0;
  useLayoutEffect(() => {
    if (finished) summary.current?.focus();
  }, [finished]);

  const run = async (work: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError(null);
    try {
      await work();
      setOffline(navigator.onLine === false);
    } catch (e) {
      if (e instanceof BackendError && e.status === 0) setOffline(true);
      else setError(errorMessage(e, L.saveFailed));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };

  if (!card) {
    if (!log.length) return null;
    const first = new Map<string, Rating>();
    for (const r of log) if (!first.has(r.id)) first.set(r.id, r.rating);
    const firsts = [...first.values()];
    return (
      <section className="empty" ref={summary} tabIndex={-1} aria-label={L.deckDone} data-testid="deck-summary">
        <span className="serif">{L.deckDone}</span>
        <p className="muted">{L.deckSummary(first.size)}</p>
        <div className="row" style={{ justifyContent: "center", marginBottom: 14 }}>
          {RATES.map((k, i) => (
            <Chip key={k}>
              {L.rate[k]} · {firsts.filter((r) => r === i + 1).length}
            </Chip>
          ))}
        </div>
        {cards.some((c) => view(c).save) && <p className="muted">{L.deckScheduled}</p>}
        <div className="row" style={{ justifyContent: "center" }}>
          <Button
            variant="primary"
            onClick={() => {
              setLog([]);
              setAnswers({});
              setRestarted(true);
            }}
          >
            {L.deckRestart}
          </Button>
          {!local && (
            <Button variant="ghost" href={href("review")}>
              {L.review}
            </Button>
          )}
        </div>
      </section>
    );
  }

  const { id } = card;
  const v = view(card);
  const visit = `${id}:${log.filter((r) => r.id === id).length}`;
  const returned = last.has(id);
  const revealed = flipped === visit;
  const left = open.length;
  const lastRated = log.at(-1);

  return (
    <div className="stack" data-testid="deck">
      {!local && offline && (
        <Alert icon="⚡">
          <b>{L.offline}</b> {L.deckOffline}
        </Alert>
      )}
      <FlashCard
        id={visit}
        position={returned ? L.cardAgain(left) : L.cardOf([...last.keys()].filter((k) => byId.has(k)).length + 1, cards.length)}
        progress={(cards.length - left) / cards.length}
        head={v.head}
        prompt={v.prompt}
        front={
          returned || revealed ? (
            v.recall
          ) : (
            <div key={visit}>
              {v.ask(
                (work) =>
                  void run(async () => {
                    const given = await work();
                    setAnswers((a) => ({ ...a, [id]: given }));
                    setFlipped(visit);
                  }),
                busy,
              )}
            </div>
          )
        }
        back={revealed && v.back(answers[id], returned)}
        tools={v.tools}
        note={!lastRated ? "" : lastRated.rating === 1 ? L.againNote(left) : L.reviewedNote(left)}
        revealed={revealed}
        busy={busy}
        focusFirst={restarted || log.length > 0}
        scheduled={Boolean(v.save)}
        onReveal={returned ? () => setFlipped(visit) : undefined}
        onRate={(rating) =>
          void run(async () => {
            await v.save?.(rating);
            setLog((l) => [...l, { id, rating }]);
            setCurrent(null);
          })
        }
      />
      {revealed && !v.save && <p className="faint st-session">{L.sessionOnly}</p>}
      {error && <Alert tone="red">{error}</Alert>}
    </div>
  );
}
