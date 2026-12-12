import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { errorMessage } from "../../../api/backend";
import type { RankedSource } from "../../../api/materials";
import { useApp } from "../../data/AppData";
import { Alert, Button, IconButton } from "../../ui/kit";
import { askStage, isHttp, type AskAnswer } from "./api";
import { useLabels } from "./labels";
import type { SourceRef } from "./SourcePage";

type Msg = { q: string; a?: AskAnswer & { sources?: RankedSource[] }; error?: string };

/**
 * Ask drawer (right side): answers only from this stage's sources and the learner's files, each
 * with its citation (POST /roadmap-nodes/{id}/ask). Esc closes it and focus returns to the
 * button that opened it.
 */
export function AskDrawer({
  nodeId,
  title,
  sourceCount,
  fileCount,
  suggestions,
  onClose,
  onOpenSource,
}: {
  nodeId: string;
  title: string;
  sourceCount: number;
  fileCount: number;
  suggestions: string[];
  onClose: () => void;
  onOpenSource: (s: SourceRef) => void;
}) {
  const L = useLabels();
  const { mode } = useApp();
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      // A source page opened from the drawer closes first.
      if (e.key === "Escape" && !document.querySelector(".modal")) closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      prev?.focus?.();
    };
  }, []);

  useEffect(() => {
    const b = bodyRef.current;
    if (b) b.scrollTop = b.scrollHeight;
  }, [msgs, busy]);

  const ask = async (q: string) => {
    const question = q.trim();
    if (!question || busy) return;
    setText("");
    setBusy(true);
    setMsgs((m) => [...m, { q: question }]);
    let next: Msg;
    try {
      next = { q: question, a: await askStage(nodeId, question) };
    } catch (e) {
      next = { q: question, error: mode === "preview" ? L.previewTry : errorMessage(e, "Could not get an answer.") };
    }
    setMsgs((m) => [...m.slice(0, -1), next]);
    setBusy(false);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void ask(text);
  };

  // Portalled so the drawer sits above the shell (and Mina's launcher), not inside the screen.
  return createPortal(
    <section className="drawer st-ask" role="dialog" aria-modal="false" aria-label={`${L.ask}: ${title}`}>
      <header>
        <div>
          <div className="kicker">{L.askKicker}</div>
          <h2 style={{ marginTop: 4 }}>{title}</h2>
          <div className="row" style={{ gap: 6, marginTop: 8 }}>
            {sourceCount > 0 && <span className="chip">{L.sources(sourceCount)}</span>}
            {fileCount > 0 && <span className="chip">{L.yourFiles(fileCount)}</span>}
          </div>
        </div>
        <IconButton label={L.close} onClick={onClose}>
          ✕
        </IconButton>
      </header>
      <div className="body" ref={bodyRef} aria-live="polite">
        {!msgs.length && <p className="muted" style={{ margin: 0 }}>{L.askEmpty}</p>}
        {mode === "preview" && (
          <Alert tone="teal" icon="i">
            {L.previewOnly}
          </Alert>
        )}
        {msgs.map((m, i) => (
          <div key={i} className="stack" style={{ gap: 10 }}>
            <div className="msg-q">{m.q}</div>
            {m.a?.found && (
              <div className="msg-a" data-testid="ask-answer">
                <p>{m.a.answer}</p>
                <div className="row" style={{ gap: 6 }}>
                  {m.a.citations.map((c, j) => {
                    const label = [c.file_name ?? "Source", c.page ? `p.${c.page}` : null].filter(Boolean).join(" · ");
                    return (
                      <button key={j} type="button" className="chip cite" title={c.quote} onClick={() => onOpenSource({ sourceId: c.source_id, page: c.page, label, quote: c.quote })}>
                        {label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            {m.a && !m.a.found && (
              <Alert icon="∅">
                <b>{L.notFound}</b> {L.notFoundSub}
                {(m.a.sources ?? []).filter((s) => isHttp(s.url)).slice(0, 3).map((s) => (
                  <div key={s.id} style={{ marginTop: 6 }}>
                    <a href={s.url!} target="_blank" rel="noreferrer">
                      {s.title} ↗
                    </a>
                  </div>
                ))}
              </Alert>
            )}
            {m.error && <Alert tone={mode === "preview" ? undefined : "red"}>{m.error}</Alert>}
            {!m.a && !m.error && (
              <div className="typing" aria-label="…">
                <span />
                <span />
                <span />
              </div>
            )}
          </div>
        ))}
      </div>
      <footer>
        <form className="row" style={{ flexWrap: "nowrap" }} onSubmit={submit}>
          <input
            ref={inputRef}
            type="text"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={L.askPlaceholder(title)}
            aria-label={L.askPlaceholder(title)}
            autoComplete="off"
            maxLength={1000}
          />
          <Button type="submit" variant="primary" disabled={busy || !text.trim()} style={{ minHeight: 40 }}>
            {L.ask}
          </Button>
        </form>
        {suggestions.length > 0 && (
          <div className="row" style={{ gap: 6, marginTop: 8 }}>
            {suggestions.slice(0, 3).map((s) => (
              <button key={s} type="button" className="chip" disabled={busy} onClick={() => void ask(s)}>
                {s}
              </button>
            ))}
          </div>
        )}
      </footer>
    </section>,
    document.body,
  );
}
