import { Mina } from "../../components/Mina";
import { useEffect, useRef, useState, type ReactNode } from "react";
import "./panel.css";
import { useStudySuggestion } from "./suggestions";

// requestId tells a repeated Ask Mina apart from reopening the same context.
export type MinaContext = { courseId?: string; nodeId?: string; topic?: string; prompt?: string; requestId?: number };

export function MinaPanel({ context, label, hidden, onOpen, onClose, children, courseId, onSuggest, k12 = false }: {
  context: MinaContext | null;
  label: string;
  k12?: boolean;
  courseId?: string;
  onSuggest?: (prompt: string) => void;
  hidden: boolean;
  onOpen: () => void;
  onClose: () => void;
  children: ReactNode;
}) {
  const open = context !== null && !hidden;
  const { suggestion, dismiss } = useStudySuggestion(courseId, k12);
  const panel = useRef<HTMLElement>(null);
  const launcher = useRef<HTMLButtonElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const [started, setStarted] = useState(false);
  const wasOpen = useRef(false);

  useEffect(() => {
    if (open) {
      setStarted(true);
      if (!wasOpen.current) {
        close.current?.focus({ preventScroll: true });
      }
      const log = panel.current?.querySelector('[role="log"]');
      if (log) log.scrollTop = log.scrollHeight;
    }
    wasOpen.current = open;
  }, [open, context]);

  function minimize() {
    onClose();
    requestAnimationFrame(() => launcher.current?.focus({ preventScroll: true }));
  }

  return <>
    {!hidden && !open && <Mina onOpen={onOpen} panelLauncher={launcher} k12={k12}
      hasSuggestion={Boolean(suggestion)} />}
    <aside ref={panel} id="mina-panel" aria-label="Mina" hidden={!open}
      onKeyDown={event => {
        if (event.key === "Escape" && !event.defaultPrevented &&
            !event.currentTarget.querySelector('[role="menu"]')) minimize();
      }}>
      <header>
        <strong>{context?.topic || label}</strong>
        <button type="button" aria-label={k12 ? "Thu nhỏ Mina" : "Minimize Mina"} ref={close} onClick={minimize}>−</button>
      </header>
      {suggestion && onSuggest && suggestion !== context?.prompt && (
        <div className="mina-suggestion-row">
          <button className="mina-suggestion" type="button"
            onClick={() => { onSuggest(suggestion); dismiss(); }}>{suggestion}</button>
          <button type="button" className="mina-dismiss" onClick={dismiss}
            aria-label={k12 ? "Bỏ qua gợi ý" : "Dismiss suggestion"}>×</button>
        </div>
      )}
      {(started || open) && children}
    </aside>
  </>;
}
