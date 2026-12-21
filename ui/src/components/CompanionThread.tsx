import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Message } from "../api";

type Props = {
  initialMessage?: string;
  /** A new id re-inserts the same text; reopening with the same id does not. */
  initialMessageId?: number;
  name: string;
  description: string;
  messages: Message[];
  canSend: boolean;
  showComposerWhenDisabled?: boolean;
  pending: boolean;
  typing?: boolean;
  /** ``retry`` is true when the learner resends a restored draft without touching it. */
  onSend: (
    message: string,
    mood: string,
    reset: () => void,
    restore: () => void,
    retry: boolean,
  ) => void | Promise<void>;
  emptyState?: ReactNode;
  headerActions?: ReactNode;
  /** Drop the name/description bar, e.g. in the small floating chat. */
  hideHeader?: boolean;
  banner?: ReactNode;
  footerNote?: ReactNode;
  starterPrompts?: string[];
  onMoodChange?: (mood: string) => void;
  /** Mood chosen outside the composer (e.g. Mina's options menu); hides the picker. */
  mood?: string;
  /** Optional renderer for session-only confirmation cards beneath an assistant message. */
  renderMessageActions?: (message: Message) => ReactNode;
};

export function CompanionThread({
  initialMessage,
  initialMessageId,
  name,
  description,
  messages,
  canSend,
  showComposerWhenDisabled = false,
  pending,
  typing = false,
  onSend,
  emptyState,
  headerActions,
  hideHeader = false,
  banner,
  footerNote,
  starterPrompts,
  onMoodChange,
  mood: outsideMood,
  renderMessageActions,
}: Props) {
  const chatEnd = useRef<HTMLDivElement>(null);
  const formRef = useRef<HTMLFormElement>(null);
  const handledInitialRef = useRef<string | number | undefined>(undefined);
  // True while the composer holds a draft restored after a failed send, untouched.
  const restoredDraftRef = useRef(false);
  const [pickedMood, setMood] = useState("neutral");
  const mood = outsideMood ?? pickedMood;
  const [draftNotice, setDraftNotice] = useState("");

  useEffect(() => {
    if (!initialMessage) {
      handledInitialRef.current = undefined;
      setDraftNotice("");
      return;
    }
    const request = initialMessageId ?? initialMessage;
    if (handledInitialRef.current === request) return;
    const message = formRef.current?.elements.namedItem("message");
    if (!(message instanceof HTMLTextAreaElement) || message.readOnly) return;
    handledInitialRef.current = request;
    const maxLength = message.maxLength > 0 ? message.maxLength : Infinity;
    if (!message.value) {
      if (initialMessage.length <= maxLength) {
        message.value = initialMessage;
        restoredDraftRef.current = false;
        setDraftNotice("");
      } else {
        setDraftNotice(`Suggestion is too long to fit (${maxLength} character limit): ${initialMessage}`);
      }
    } else if (!message.value.includes(initialMessage)) {
      const combined = message.value + "\n" + initialMessage;
      if (combined.length <= maxLength) {
        message.value = combined;
        restoredDraftRef.current = false;
        setDraftNotice("");
      } else {
        setDraftNotice(`Suggestion couldn't fit within the ${maxLength}-character limit: ${initialMessage}`);
      }
    }
  }, [initialMessage, initialMessageId, canSend, pending]);

  useEffect(() => {
    const log = chatEnd.current?.closest('[role="log"]');
    if (log) log.scrollTop = log.scrollHeight;
  }, [messages.length, typing]);

  return (
    <section className="card companion-thread">
      {!hideHeader && <header className="companion-heading">
        <span aria-hidden="true" className="companion-monogram">{name[0]}</span>
        <div className="companion-heading-title">
          <h3>{name}</h3>
          <p>{description}</p>
        </div>
        {headerActions && <div className="companion-header-actions">{headerActions}</div>}
      </header>}
      {banner}
      <div className="workspace-chat" role="log" aria-label={`Conversation with ${name}`} aria-live="polite">
        {!messages.length && (
          emptyState ?? (
            <div className="companion-empty">
              <h4>{!canSend ? "Chat is paused" : "What's on your mind?"}</h4>
              <p>{!canSend ? "Choose a companion role to start a conversation." : "Tell me about your day, or share a small win."}</p>
              {canSend && starterPrompts && starterPrompts.length > 0 && (
                <div className="companion-starters" aria-label="Conversation starters">
                  {starterPrompts.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      className="button companion-starter-chip"
                      disabled={pending}
                      onClick={() => {
                        if (pending) return;
                        void onSend(prompt, mood, () => {
                          formRef.current?.reset();
                          restoredDraftRef.current = false;
                        }, () => {}, false);
                      }}
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )
        )}
        {messages.map((message) => (
          <div key={message.id} className={`workspace-message ${message.role}`}>
            <b>{message.role === "user" ? "You" : name}</b>
            <p>{message.content}</p>
            {message.role === "assistant" && renderMessageActions?.(message)}
          </div>
        ))}
        {typing && (
          <div className="workspace-message assistant companion-typing" role="status" aria-label={`${name} is typing`}>
            <b aria-hidden="true">{name}</b>
            <span className="companion-typing-dots" aria-hidden="true"><i /><i /><i /></span>
          </div>
        )}
        <div ref={chatEnd} />
      </div>
      {(canSend || showComposerWhenDisabled) && (
        <form
          ref={formRef}
          className="companion-compose"
          onSubmit={(event) => {
            event.preventDefault();
            const form = event.currentTarget;
            const fields = new FormData(form);
            const draft = String(fields.get("message") ?? "");
            const message = draft.trim();
            const selectedMood = String(fields.get("mood") ?? mood);
            const restore = () => {
              const input = form.elements.namedItem("message");
              const choice = form.elements.namedItem("mood");
              if (input instanceof HTMLTextAreaElement) input.value = draft;
              if (choice instanceof HTMLSelectElement) choice.value = selectedMood;
              restoredDraftRef.current = true;
            };
            if (canSend && !pending && message) {
              const retry = restoredDraftRef.current;
              void onSend(message, selectedMood, () => {
                form.reset();
                restoredDraftRef.current = false;
                setDraftNotice("");
              }, restore, retry);
            }
          }}
        >
          <textarea
            aria-label="Message"
            placeholder={`Write to ${name}…`}
            name="message"
            required
            disabled={!canSend}
            readOnly={pending}
            maxLength={4000}
            rows={2}
            onChange={() => {
              restoredDraftRef.current = false;
              if (draftNotice) setDraftNotice("");
            }}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
              event.preventDefault();
              if (!pending && !event.repeat && event.currentTarget.value.trim()) {
                event.currentTarget.form?.requestSubmit();
              }
            }}
          />
          <div className="companion-compose-actions">
            {outsideMood === undefined && <label>
              Mood
              <select
                aria-label="Mood"
                name="mood"
                value={mood}
                disabled={pending}
                onChange={(event) => {
                  const next = event.target.value;
                  setMood(next);
                  onMoodChange?.(next);
                }}
              >
                <option value="neutral">Neutral</option>
                <option value="happy">Happy</option>
                <option value="stressed">Stressed</option>
                <option value="tired">Tired</option>
              </select>
            </label>}
            <button className="companion-send" disabled={!canSend || pending}>Send message</button>
          </div>
          {draftNotice && <p className="companion-draft-notice" role="status">{draftNotice}</p>}
          {footerNote}
        </form>
      )}
    </section>
  );
}
