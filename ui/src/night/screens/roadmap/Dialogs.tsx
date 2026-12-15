/** Roadmap dialogs: the placement test (UC-17, #166) and the syllabus update diff (#230). */
import { useEffect, useRef, useState, type FormEvent, type RefObject } from "react";
import { BackendError, errorMessage } from "../../../api/backend";
import { answerPlacement, startPlacement, type PlacementState } from "../../../api/placement";
import {
  applySyllabusChanges,
  fetchSyllabusChanges,
  undoSyllabusUpdate,
  type SyllabusChange,
  type SyllabusChanges,
} from "../../../api/syllabusUpdate";
import { Alert, Button, Chip, Modal, Skeleton } from "../../ui/kit";
import type { Labels } from "./labels";

const FOCUSABLE = 'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';

/**
 * Keep keyboard focus inside the dialog when its content swaps (loading → loaded): the control
 * that had focus (e.g. Cancel while loading) can disappear, which drops focus to the page.
 */
function useFocusInside(anchor: RefObject<HTMLElement | null>, step: unknown) {
  useEffect(() => {
    const dialog = anchor.current?.closest<HTMLElement>('[role="dialog"]');
    if (!dialog || dialog.contains(document.activeElement)) return;
    dialog.querySelector<HTMLElement>(`button.primary:not([disabled]), ${FOCUSABLE}`)?.focus();
  }, [anchor, step]);
}

// ---------------------------------------------------------------- placement
export function PlacementModal({ roadmapId, L, onClose, onFinished }: { roadmapId: string; L: Labels; onClose: () => void; onFinished: () => void }) {
  const [state, setState] = useState<PlacementState | null>(null);
  const [response, setResponse] = useState("");
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const finished = useRef(onFinished);
  finished.current = onFinished;

  // The finished result is saved on the graph's nodes: reload only when answers changed it.
  const show = (next: PlacementState) => {
    setState(next);
    if (next.status === "finished" && next.asked > 0) finished.current();
  };
  const start = () => {
    setBusy(true);
    setError("");
    let cancelled = false;
    startPlacement(roadmapId)
      .then((s) => !cancelled && show(s))
      .catch((e) => !cancelled && setError(errorMessage(e)))
      .finally(() => !cancelled && setBusy(false));
    return () => {
      cancelled = true;
    };
  };
  useEffect(start, [roadmapId]); // start once per roadmap

  async function answer(value: string) {
    if (!state?.question || !value.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      show(await answerPlacement(state.id, state.question.exercise.id, value));
      setResponse("");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void answer(response);
  };

  const last = state?.last_attempt;
  const q = state?.status === "active" ? state.question : null;
  const top = useRef<HTMLSpanElement>(null);
  useFocusInside(top, `${state?.status}:${state?.asked}:${Boolean(error)}:${busy && !state}`);
  const cite = (c: { location: string; citation: { institution: string | null; title: string; page: number | null } }) =>
    [c.location, c.citation.institution || c.citation.title, c.citation.page ? `p.${c.citation.page}` : ""].filter(Boolean).join(" · ");

  return (
    <Modal title={L.plTitle} onClose={onClose}>
      <span ref={top} hidden />
      {error && (
        <Alert tone="red" action={!state ? <Button sm onClick={start}>{L.tryAgain}</Button> : undefined}>
          {error}
        </Alert>
      )}
      {busy && !state && !error && (
        <div className="stack" role="status">
          <span className="muted">{L.plPreparing}</span>
          <Skeleton height={90} />
          {/* A focus target while the first question loads (Esc also closes). */}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <Button variant="ghost" sm onClick={onClose}>
              {L.upCancel}
            </Button>
          </div>
        </div>
      )}
      {last && (
        <p className={`rm-last ${last.correct ? "ok" : "no"}`} role="status">
          <b>{last.correct ? L.plCorrect : L.plWrong}</b> {L.plSource} {last.source_answer ?? "—"}
        </p>
      )}
      {state && q && (
        <form onSubmit={submit}>
          <div className="row between">
            <span className="kicker">{L.plKicker(state.asked + 1, state.max_questions)}</span>
            <Chip tone="cite">{cite(q.exercise)}</Chip>
          </div>
          <p className="faint rm-q-topic">{q.title}</p>
          <h2 className="rm-q">{q.exercise.prompt}</h2>
          {q.exercise.choices.length > 0 ? (
            <div className="stack rm-choices">
              {q.exercise.choices.map((c) => (
                <button key={c} type="button" className="btn rm-choice" disabled={busy} onClick={() => void answer(c)}>
                  {c}
                </button>
              ))}
            </div>
          ) : (
            <div className="stack rm-choices">
              <label className="field">
                <span>{L.plAnswer}</span>
                <input type="text" value={response} maxLength={4000} onChange={(e) => setResponse(e.target.value)} />
              </label>
              <div className="row" style={{ justifyContent: "flex-end" }}>
                <Button variant="primary" sm type="submit" disabled={busy || !response.trim()}>
                  {L.plSubmit}
                </Button>
              </div>
            </div>
          )}
          <div className="row between rm-q-foot">
            <Button variant="ghost" sm disabled={busy} onClick={() => void answer(L.plDontKnow)}>
              {L.plDontKnow}
            </Button>
            <Button variant="ghost" sm onClick={onClose}>
              {L.plStop}
            </Button>
          </div>
        </form>
      )}
      {state?.status === "finished" &&
        (state.asked === 0 ? (
          <div className="stack" role="status">
            {/* Every stage was skipped: no markable exercise, so "done" would mislead. */}
            <h2>{L.plNoneTitle}</h2>
            <p className="muted">{L.plNone}</p>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <Button variant="primary" onClick={onClose}>
                {L.done}
              </Button>
            </div>
          </div>
        ) : (
          <div className="stack" role="status">
            <h2>{L.plDone}</h2>
            <p className="muted">{L.plKnown(state.known.length, state.known_minutes, state.total_minutes)}</p>
            {state.skipped.length > 0 && <p className="faint">{L.plSkipped(state.skipped.length)}</p>}
            <p className="faint">{L.plAfter}</p>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <Button variant="primary" onClick={onClose}>
                {L.done}
              </Button>
            </div>
          </div>
        ))}
    </Modal>
  );
}

// ---------------------------------------------------------------- syllabus update
function describe(c: SyllabusChange, L: Labels) {
  const wk = (n: number | null) => (n == null ? L.unscheduled : `${L.week} ${n}`);
  if (c.action === "add") return { tone: "teal" as const, chip: L.added, where: wk(c.week), text: `“${c.title}”` };
  if (c.action === "drop") return { tone: "red" as const, chip: L.removed, where: wk(c.before_week ?? c.week), text: `“${c.title}”` };
  const parts: string[] = [];
  if (c.before_title && c.before_title !== c.title) parts.push(`“${c.before_title}” → “${c.title}”`);
  else parts.push(`“${c.title}”`);
  if (c.before_week !== c.week) parts.push(`${wk(c.before_week)} → ${wk(c.week)}`);
  return { tone: "amber" as const, chip: L.changed, where: wk(c.week), text: parts.join(" · ") };
}

export function SyllabusUpdateModal({ roadmapId, L, onClose, onChanged }: { roadmapId: string; L: Labels; onClose: () => void; onChanged: () => void }) {
  const [data, setData] = useState<SyllabusChanges | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [applied, setApplied] = useState<number | null>(null);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let live = true;
    setError("");
    setData(null);
    fetchSyllabusChanges(roadmapId).then(
      (d) => {
        if (!live) return;
        setData(d);
        setPicked(new Set(d.changes.map((c) => c.key)));
      },
      (e) => live && setError(errorMessage(e, L.upFailed)),
    );
    return () => {
      live = false;
    };
  }, [roadmapId, version, L.upFailed]);

  async function apply() {
    if (!data || !picked.size || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await applySyllabusChanges(roadmapId, data.changes.filter((c) => picked.has(c.key)).map((c) => c.key));
      setApplied(picked.size);
      onChanged();
    } catch (e) {
      // 409 proposal_stale: the syllabus or roadmap moved on. Show the fresh list instead of an
      // error the learner cannot act on.
      if (e instanceof BackendError && e.status === 409) {
        setVersion((v) => v + 1);
        setNotice(L.upStale);
      } else setError(errorMessage(e, L.upApplyFailed));
    } finally {
      setBusy(false);
    }
  }
  async function undo() {
    setBusy(true);
    setError("");
    try {
      await undoSyllabusUpdate(roadmapId);
      setApplied(null);
      onChanged();
      setVersion((v) => v + 1);
    } catch (e) {
      setError(errorMessage(e, L.upUndoFailed));
    } finally {
      setBusy(false);
    }
  }

  const top = useRef<HTMLHeadingElement>(null);
  useFocusInside(top, `${Boolean(data)}:${Boolean(error)}:${applied}`);
  const total = data?.changes.length ?? 0;
  const all = total > 0 && picked.size === total;
  const sched = data?.schedule;
  const schedRows = sched
    ? ([
        [L.upMoved, sched.moved],
        [L.upAdded, sched.added],
        [L.upDropped, sched.dropped],
      ] as const).filter(([, list]) => list.length)
    : [];

  return (
    <Modal title={L.upTitle} onClose={onClose} wide>
      <h2 ref={top}>{L.upTitle}</h2>
      {error && (
        <Alert tone="red" action={!data ? <Button sm onClick={() => setVersion((v) => v + 1)}>{L.tryAgain}</Button> : undefined}>
          {error}
        </Alert>
      )}
      {applied !== null ? (
        <div className="stack" role="status">
          <Alert tone="teal" icon="✓">
            {L.upApplied(applied)}
          </Alert>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <Button disabled={busy} onClick={() => void undo()}>
              {L.upUndo}
            </Button>
            <Button variant="primary" onClick={onClose}>
              {L.done}
            </Button>
          </div>
        </div>
      ) : !data ? (
        !error && (
          <div className="stack" role="status">
            <span className="muted">{L.upComparing}</span>
            <Skeleton height={100} />
            {/* A focus target while the comparison loads (Esc also closes). */}
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <Button variant="ghost" sm onClick={onClose}>
                {L.upCancel}
              </Button>
            </div>
          </div>
        )
      ) : (
        <>
          {notice && (
            <Alert>{notice}</Alert>
          )}
          <p className="muted rm-up-intro">{total ? L.upIntro : L.upSame}</p>
          {total > 0 && (
            <div className="stack rm-diffs">
              <label className="rm-diff-all">
                <input type="checkbox" checked={all} onChange={(e) => setPicked(new Set(e.target.checked ? data.changes.map((c) => c.key) : []))} />
                <b>{L.upAll}</b>
              </label>
              {data.changes.map((c) => {
                const d = describe(c, L);
                return (
                  <label key={c.key} className="diff rm-diff">
                    <input
                      type="checkbox"
                      checked={picked.has(c.key)}
                      onChange={(e) =>
                        setPicked((prev) => {
                          const next = new Set(prev);
                          if (e.target.checked) next.add(c.key);
                          else next.delete(c.key);
                          return next;
                        })
                      }
                    />
                    <Chip tone={d.tone}>{d.chip}</Chip>
                    <span>
                      <b>{d.where}</b> · {d.text}
                    </span>
                  </label>
                );
              })}
              <div className="card tight rm-sched">
                <div className="kicker">{L.upSchedule}</div>
                {schedRows.length ? (
                  schedRows.map(([label, list]) => (
                    <div key={label} className="rm-sched-row">
                      <span className="muted">{label}</span> {list.join(", ")}
                    </div>
                  ))
                ) : (
                  <div className="faint">{L.upNoSchedule}</div>
                )}
                <div className="faint">{L.upPast}</div>
              </div>
            </div>
          )}
          <div className="row rm-up-foot">
            {data.can_undo && (
              <Button variant="ghost" sm disabled={busy} onClick={() => void undo()}>
                {L.upUndoLast}
              </Button>
            )}
            <span style={{ flex: 1 }} />
            <Button onClick={onClose}>{L.upCancel}</Button>
            {total > 0 && (
              <Button variant="primary" disabled={busy || !picked.size} onClick={() => void apply()}>
                {L.upApply(picked.size, total)}
              </Button>
            )}
          </div>
        </>
      )}
    </Modal>
  );
}
