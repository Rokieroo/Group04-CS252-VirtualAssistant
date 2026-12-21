import { Mina } from "../../components/Mina";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Language } from "../../api";
import { MinaFrame } from "./frame";
import { MinaAchievements } from "./MinaAchievements";
import { MinaStory } from "./MinaStory";
import { useUnlockNotices } from "./useUnlockNotices";
import "./panel.css";
import { useStudySuggestion } from "./suggestions";

// requestId tells a repeated Ask Mina apart from reopening the same context.
export type MinaContext = { courseId?: string; nodeId?: string; topic?: string; prompt?: string; requestId?: number };
type PanelView = "chat" | "story" | "achievements";

export function MinaPanel({
  context, label, hidden, onOpen, onClose, children, courseId, onSuggest, k12 = false,
  language, docked = false, onExpand, onCollapse,
}: {
  context: MinaContext | null;
  label: string;
  k12?: boolean;
  language?: Language;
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
  const back = useRef<HTMLButtonElement>(null);
  const [started, setStarted] = useState(false);
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const [activeView, setActiveView] = useState<PanelView>("chat");
  const { items: unlockedNotices, show: handleUnlocked, clear: clearUnlocked, hold: noticeHold } = useUnlockNotices();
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

  useEffect(() => {
    if (activeView !== "chat") {
      back.current?.focus({ preventScroll: true });
    }
  }, [activeView]);

  function minimize() {
    onClose();
    requestAnimationFrame(() => launcher.current?.focus({ preventScroll: true }));
  }

  // Story and Achievements need the room of #chat; the small panel only chats.
  useEffect(() => {
    if (!docked) setActiveView("chat");
  }, [docked]);

  function toggleView(view: Exclude<PanelView, "chat">) {
    setActiveView((current) => (current === view ? "chat" : view));
  }

  const vi = language ? language === "vi" : k12;
  const expandLabel = docked
    ? (vi ? "Thu về khung nhỏ" : "Back to the small chat")
    : (vi ? "Mở toàn màn hình" : "Full screen");
  const storyLabel = vi ? "Câu chuyện của Mina" : "Mina’s story";
  const achievementsLabel = vi ? "Thành tựu của Mina" : "Mina’s achievements";
  const backLabel = vi ? "Quay lại trò chuyện" : "Back to chat";

  return <>
    {!hidden && !open && <Mina onOpen={onOpen} panelLauncher={launcher} k12={vi}
      hasSuggestion={Boolean(suggestion)} />}
    <aside ref={panel} id="mina-panel" aria-label={`Mina · ${context?.topic || label}`} hidden={!open}
      data-docked={docked}
      data-view={activeView}
      onKeyDown={event => {
        if (event.key !== "Escape" || event.defaultPrevented ||
            event.currentTarget.querySelector('[role="menu"]')) return;
        if (activeView !== "chat") {
          event.preventDefault();
          setActiveView("chat");
          return;
        }
        if (docked) return;
        minimize();
      }}>
      <header>
        {docked && <><button
          type="button"
          className="mina-header-feature-btn"
          aria-label={storyLabel}
          title={storyLabel}
          aria-pressed={activeView === "story"}
          onClick={() => toggleView("story")}
        >
          <span aria-hidden="true">{k12 ? "◈" : "♡"}</span>
        </button>
        <button
          type="button"
          className="mina-header-feature-btn"
          aria-label={achievementsLabel}
          title={achievementsLabel}
          aria-pressed={activeView === "achievements"}
          onClick={() => toggleView("achievements")}
        >
          <span aria-hidden="true">★</span>
        </button></>}
        <span className="mina-panel-slot" ref={setActions} />
        {(docked ? onCollapse : onExpand) && (
          <button type="button" onClick={docked ? onCollapse : onExpand}
            aria-label={expandLabel} title={expandLabel}>
            {docked ? "⤡" : "⤢"}
          </button>
        )}
        {!docked && <button type="button" aria-label={vi ? "Thu nhỏ Mina" : "Minimize Mina"}
          title={vi ? "Thu nhỏ Mina" : "Minimize Mina"} ref={close} onClick={minimize}>−</button>}
      </header>
      {unlockedNotices.length > 0 && (
        <div className="mina-achievement-toast" {...noticeHold} role="status" aria-live="polite">
          <span>
            {vi ? "Thành tựu mới: " : "Achievement unlocked: "}
            <strong>{unlockedNotices.map((item) => item.title).join(", ")}</strong>
          </span>
          <button
            type="button"
            className="mina-dismiss"
            onClick={() => clearUnlocked()}
            aria-label={vi ? "Đóng thông báo thành tựu" : "Dismiss achievement notice"}
          >
            ×
          </button>
        </div>
      )}
      {activeView === "chat" && suggestion && onSuggest && suggestion !== context?.prompt && (
        <div className="mina-suggestion-row">
          <button className="mina-suggestion" type="button"
            onClick={() => { onSuggest(suggestion); dismiss(); }}>{suggestion}</button>
          <button type="button" className="mina-dismiss" onClick={dismiss}
            aria-label={vi ? "Bỏ qua gợi ý" : "Dismiss suggestion"}>×</button>
        </div>
      )}
      {activeView !== "chat" && (
        <div className="mina-subview">
          <div className="mina-subview-bar">
            <button
              ref={back}
              type="button"
              className="mina-subview-back"
              onClick={() => setActiveView("chat")}
            >
              ← {backLabel}
            </button>
          </div>
          {activeView === "story" ? (
            <MinaStory k12={k12} language={language} onUnlocked={handleUnlocked} />
          ) : (
            <MinaAchievements k12={k12} language={language} onUnlocked={handleUnlocked} />
          )}
        </div>
      )}
      <div className="mina-chat-shell" hidden={activeView !== "chat"}>
        <MinaFrame.Provider value={{ compact: !docked, actions }}>
          {(started || open) && children}
        </MinaFrame.Provider>
      </div>
    </aside>
  </>;
}
