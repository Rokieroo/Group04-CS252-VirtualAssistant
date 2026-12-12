import { Mina } from "../../components/Mina";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { MinaFrame } from "./frame";
import "./panel.css";
import { useStudySuggestion } from "./suggestions";

// requestId tells a repeated Ask Mina apart from reopening the same context.
export type MinaContext = { courseId?: string; nodeId?: string; topic?: string; prompt?: string; requestId?: number };

export function MinaPanel({
  context, label, hidden, onOpen, onClose, children, courseId, onSuggest, k12 = false,
  docked = false, onExpand, onCollapse,
}: {
  context: MinaContext | null;
  label: string;
  k12?: boolean;
  courseId?: string;
  onSuggest?: (prompt: string) => void;
  hidden: boolean;
  onOpen: () => void;
  onClose: () => void;
  /** True on the #chat page: the same conversation fills the page beside the nav. */
  docked?: boolean;
  onExpand?: () => void;
  onCollapse?: () => void;
  children: ReactNode;
}) {
  const open = docked || (context !== null && !hidden);
  const { suggestion, dismiss } = useStudySuggestion(courseId, k12);
  const panel = useRef<HTMLElement>(null);
  const launcher = useRef<HTMLButtonElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const [started, setStarted] = useState(false);
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const wasOpen = useRef(false);

  useEffect(() => {
    if (open) {
      setStarted(true);
      if (!wasOpen.current && !docked) {
        close.current?.focus({ preventScroll: true });
      }
      const log = panel.current?.querySelector('[role="log"]');
      if (log) log.scrollTop = log.scrollHeight;
    }
    wasOpen.current = open;
  }, [open, context, docked]);

  function minimize() {
    onClose();
    requestAnimationFrame(() => launcher.current?.focus({ preventScroll: true }));
  }

  const expandLabel = docked
    ? (k12 ? "Thu về khung nhỏ" : "Back to the small chat")
    : (k12 ? "Mở toàn màn hình" : "Full screen");
  return <>
    {!hidden && !open && <Mina onOpen={onOpen} panelLauncher={launcher} k12={k12}
      hasSuggestion={Boolean(suggestion)} />}
    <aside ref={panel} id="mina-panel" aria-label={`Mina · ${context?.topic || label}`} hidden={!open}
      data-docked={docked}
      onKeyDown={event => {
        if (docked || event.key !== "Escape" || event.defaultPrevented ||
            event.currentTarget.querySelector('[role="menu"]')) return;
        minimize();
      }}>
      <header>
        <span className="mina-panel-slot" ref={setActions} />
        {(docked ? onCollapse : onExpand) && (
          <button type="button" onClick={docked ? onCollapse : onExpand}
            aria-label={expandLabel} title={expandLabel}>
            {docked ? "⤡" : "⤢"}
          </button>
        )}
        {!docked && <button type="button" aria-label={k12 ? "Thu nhỏ Mina" : "Minimize Mina"}
          title={k12 ? "Thu nhỏ Mina" : "Minimize Mina"} ref={close} onClick={minimize}>−</button>}
      </header>
      {suggestion && onSuggest && suggestion !== context?.prompt && (
        <div className="mina-suggestion-row">
          <button className="mina-suggestion" type="button"
            onClick={() => { onSuggest(suggestion); dismiss(); }}>{suggestion}</button>
          <button type="button" className="mina-dismiss" onClick={dismiss}
            aria-label={k12 ? "Bỏ qua gợi ý" : "Dismiss suggestion"}>×</button>
        </div>
      )}
      <MinaFrame.Provider value={{ compact: !docked, actions }}>
        {(started || open) && children}
      </MinaFrame.Provider>
    </aside>
  </>;
}
