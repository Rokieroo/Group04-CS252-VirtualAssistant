import { useState, type FormEvent, type ReactNode } from "react";
import { errorMessage } from "../../../api/backend";
import { rateExercise, type ExerciseItem } from "../../../api/exercises";
import { Alert, Button, Cite } from "../../ui/kit";
import { fetchHint, isHttp, recordOpen, submitAttempt, type AttemptResult, type Hint } from "./api";
import type { CardView } from "./Deck";
import { citeLabel, useLabels, type StageLabels } from "./labels";
import type { SourceRef } from "./SourcePage";

/** Recorded as the attempt of a learner who says they don't know; the server marks it like any answer. */
export const DONT_KNOW = "I don't know";
/** The hints before the source's own answer, which a card shows by flipping. */
const HINTS = 2;

const LETTERS = "ABCDEFGH";

/** The options as plain text, once there is nothing left to pick. */
export function Choices({ choices }: { choices: string[] }) {
  if (!choices.length) return null;
  return (
    <ol className="st-choices-list" type="A">
      {choices.map((c, i) => (
        <li key={`${i}-${c}`}>{c}</li>
      ))}
    </ol>
  );
}

/** Pick an option or type an answer; `children` are further buttons of the same row. */
export function AnswerForm({
  item,
  busy,
  onSubmit,
  children,
}: {
  item: { id: string; type: string; choices: string[] };
  busy: boolean;
  /** The answer's text, and which option it is when there are options. */
  onSubmit: (text: string, choice: number) => void;
  children?: ReactNode;
}) {
  const L = useLabels();
  const [text, setText] = useState("");
  const [choice, setChoice] = useState(-1);
  const isMcq = item.type === "mcq" && item.choices.length > 0;
  const given = (isMcq ? (item.choices[choice] ?? "") : text).trim();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!busy && given) onSubmit(given, choice);
  };
  return (
    <form className="stack" style={{ gap: 8, marginTop: 12 }} onSubmit={submit}>
      {isMcq ? (
        <div className="stack" style={{ gap: 6 }} role="radiogroup" aria-label={L.yourAnswer}>
          {item.choices.map((c, j) => (
            <label key={`${j}-${c}`} className={`btn st-choice${choice === j ? " on" : ""}`}>
              <input type="radio" name={`ex-${item.id}`} checked={choice === j} disabled={busy} onChange={() => setChoice(j)} />
              <span className="mono faint">{LETTERS[j] ?? String(j + 1)}</span> {c}
            </label>
          ))}
        </div>
      ) : (
        <>
          <Choices choices={item.choices} />
          <input type="text" value={text} onChange={(e) => setText(e.target.value)} placeholder={L.yourAnswer} aria-label={L.yourAnswer} autoComplete="off" maxLength={4000} disabled={busy} />
        </>
      )}
      <div className="row">
        <Button sm type="submit" disabled={busy || !given}>
          {L.submitAnswer}
        </Button>
        {children}
      </div>
    </form>
  );
}

/** Hints 1 and 2 of an exercise, one press at a time; they never contain the answer. */
function Hints({ nodeId, exerciseId, children }: { nodeId: string; exerciseId: string; children?: ReactNode }) {
  const L = useLabels();
  const [hints, setHints] = useState<Hint[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const next = hints.length + 1;
  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      const hint = await fetchHint(nodeId, exerciseId, next);
      setHints((all) => [...all, hint]);
    } catch (e) {
      setError(errorMessage(e, "Could not load a hint."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div role="status">
        {hints.map((h) => (
          <div className="hint" key={h.level}>
            <div className="kicker" style={{ color: "var(--lav)" }}>
              {L.hintOf(h.level, HINTS)}
            </div>
            <div style={{ marginTop: 4 }}>{h.content}</div>
            {h.citation && (
              <span style={{ display: "inline-block", marginTop: 6 }}>
                <Cite>{citeLabel(h.citation)}</Cite>
              </span>
            )}
          </div>
        ))}
      </div>
      {error && <Alert tone="red">{error}</Alert>}
      <div className="row" style={{ marginTop: 12 }}>
        {next <= HINTS && (
          <Button sm disabled={busy} onClick={() => void ask()}>
            {L.hint} · {next}/{HINTS}
          </Button>
        )}
        {children}
      </div>
    </>
  );
}

const canOpen = (item: ExerciseItem) => isHttp(item.citation.url) || Boolean(item.citation.source_id);

/** Open the page an exercise is quoted from. */
function openExercise(item: ExerciseItem, nodeId: string, onOpenSource: (s: SourceRef) => void) {
  const c = item.citation;
  // A stored page opens through onOpenSource, which logs the open itself.
  if (!isHttp(c.url)) {
    if (c.source_id) onOpenSource({ sourceId: c.source_id, page: c.page, label: citeLabel(c), quote: item.prompt ?? undefined });
    return;
  }
  recordOpen(nodeId);
  window.open(c.url, "_blank", "noopener");
}

const verdict = (r: AttemptResult, L: StageLabels) => (r.correct === null ? L.answerSaved : r.correct ? L.answerCorrect : L.answerWrong);

/** "B" alone says little once the options are out of sight: add the option's text. */
function withChoice(answer: string, choices: string[]) {
  const letter = /^\(?([A-H])\)?[.):]?$/i.exec(answer.trim())?.[1].toUpperCase();
  const text = letter && choices[LETTERS.indexOf(letter)];
  return text ? `${letter}. ${text}` : answer;
}

type ExerciseProps = {
  item: ExerciseItem;
  nodeId: string;
  onOpenSource: (s: SourceRef) => void;
  onRemoveQuote: (item: ExerciseItem) => void;
};

function RemoveQuote({ item, onRemoveQuote }: Pick<ExerciseProps, "item" | "onRemoveQuote">) {
  const L = useLabels();
  if (item.origin !== "user_material") return null;
  return (
    <Button sm variant="ghost" data-testid="remove-quote-btn" onClick={() => onRemoveQuote(item)}>
      {L.removeQuote}
    </Button>
  );
}

/** What the learner answered, and the attempt as the server marked it. */
type Given = AttemptResult & { answered: string | null };

/** An exercise as a flashcard: an attempt or "I don't know" unlocks its answer on the server. */
export function exerciseCard({ item, nodeId, onOpenSource, onRemoveQuote }: ExerciseProps, L: StageLabels): CardView<Given> {
  const c = item.citation;
  const open = () => openExercise(item, nodeId, onOpenSource);
  const attempt = async (text: string | null): Promise<Given> => ({ ...(await submitAttempt(nodeId, item.id, text ?? DONT_KNOW)), answered: text });
  return {
    head: (
      <>
        <span className="chip">{L.kinds[item.type] ?? item.type}</span>
        <Cite>{citeLabel(c)}</Cite>
      </>
    ),
    prompt: item.prompt ?? L.linkedExercise(item.location ?? citeLabel(c)),
    ask: (answer, busy) => (
      <>
        <AnswerForm item={item} busy={busy} onSubmit={(text) => answer(() => attempt(text))}>
          <Button sm disabled={busy} onClick={() => answer(() => attempt(null))}>
            {L.dontKnow}
          </Button>
        </AnswerForm>
        <Hints nodeId={nodeId} exerciseId={item.id}>
          {canOpen(item) && (
            <Button sm variant="ghost" onClick={open}>
              {L.compare}
            </Button>
          )}
        </Hints>
      </>
    ),
    recall: <Choices choices={item.choices} />,
    back: (given, returned) => (
      <>
        {!returned && given.answered !== null && (
          <p style={{ margin: "0 0 10px" }}>
            <span className="faint">{L.answerWas}</span> {given.answered} <b>{verdict(given, L)}</b>
          </p>
        )}
        {given.source_answer || given.solution_ref ? (
          <>
            <div className="kicker" style={{ color: "var(--teal)" }}>
              {L.sourceAnswer}
            </div>
            {given.source_answer && <p className="st-prompt">{withChoice(given.source_answer, item.choices)}</p>}
            {given.solution_ref && <p className="st-prompt">{given.solution_ref}</p>}
          </>
        ) : (
          <p style={{ margin: "0 0 8px" }}>{item.prompt ? L.noAnswerPrinted : L.answerAtSource}</p>
        )}
        <button type="button" className="chip cite" disabled={!canOpen(item)} onClick={open}>
          {citeLabel(c)}
        </button>
      </>
    ),
    tools: <RemoveQuote item={item} onRemoveQuote={onRemoveQuote} />,
    // Only a quote from the learner's own file has a page to hang a review card on.
    save: item.origin === "user_material" ? (rating) => rateExercise(nodeId, item.id, rating) : undefined,
  };
}

/** A milestone's exercise: a test question, so it is marked and hinted but never solved here. */
export function ExerciseRow({ n, item, nodeId, onOpenSource, onRemoveQuote }: ExerciseProps & { n: number }) {
  const L = useLabels();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [marked, setMarked] = useState<string | null>(null);
  const attempt = async (text: string) => {
    setBusy(true);
    setError(null);
    try {
      setMarked(verdict(await submitAttempt(nodeId, item.id, text), L));
    } catch (e) {
      setError(errorMessage(e, "Could not save your answer."));
    } finally {
      setBusy(false);
    }
  };
  const c = item.citation;
  return (
    <details className="st-ex" data-testid="exercise-row">
      <summary className="pr-row">
        <span className="mono faint">{n}</span>
        <span style={{ flex: 1 }}>
          {L.kinds[item.type] ?? item.type}
          {item.prompt && <span className="faint"> · {item.prompt.length > 70 ? item.prompt.slice(0, 70) + "…" : item.prompt}</span>}
        </span>
        <Cite>{citeLabel(c)}</Cite>
      </summary>
      <div className="st-ex-body">
        {item.prompt ? <p className="st-prompt">{item.prompt}</p> : <p className="muted">{L.open(c.title)}</p>}
        <AnswerForm item={item} busy={busy} onSubmit={(text) => void attempt(text)} />
        {marked && (
          <p className="faint" role="status" style={{ marginTop: 6 }}>
            {marked}
          </p>
        )}
        {error && <Alert tone="red">{error}</Alert>}
        <Hints nodeId={nodeId} exerciseId={item.id}>
          {canOpen(item) && (
            <Button sm variant="ghost" onClick={() => openExercise(item, nodeId, onOpenSource)}>
              {L.compare}
            </Button>
          )}
          <RemoveQuote item={item} onRemoveQuote={onRemoveQuote} />
        </Hints>
      </div>
    </details>
  );
}
