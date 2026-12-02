import { useEffect, useRef, type ReactNode } from "react";
import type { Message } from "../api";

type Props = {
  name: string;
  description: string;
  messages: Message[];
  canSend: boolean;
  pending: boolean;
  typing?: boolean;
  onSend: (message: string, mood: string, reset: () => void, restore: () => void) => void | Promise<void>;
  emptyState?: ReactNode;
};

export function CompanionThread({ name, description, messages, canSend, pending, typing = false, onSend, emptyState }: Props) {
  const chatEnd = useRef<HTMLDivElement>(null);
  useEffect(() => { chatEnd.current?.scrollIntoView({ block: "nearest" }); }, [messages.length, typing]);

  return (
    <section className="card companion-thread">
      <header className="companion-heading">
        <span aria-hidden="true" className="companion-monogram">{name[0]}</span>
        <div><h3>{name}</h3><p>{description}</p></div>
      </header>
      <div className="workspace-chat" role="log" aria-label={`Conversation with ${name}`} aria-live="polite">
        {!messages.length && (emptyState ?? <div className="companion-empty"><h4>{!canSend ? "Chat is paused" : "What's on your mind?"}</h4>
          <p>{!canSend ? "Choose a companion role to start a conversation." : "Tell me about your day, or share a small win."}</p></div>)}
        {messages.map(message => <div key={message.id} className={`workspace-message ${message.role}`}><b>{message.role === "user" ? "You" : name}</b><p>{message.content}</p></div>)}
        {typing && (
          <div className="workspace-message assistant companion-typing" role="status" aria-label={`${name} is typing`}>
            <b aria-hidden="true">{name}</b>
            <span className="companion-typing-dots" aria-hidden="true"><i /><i /><i /></span>
          </div>
        )}
        <div ref={chatEnd} />
      </div>
      {canSend && <form className="companion-compose" onSubmit={event => {
        event.preventDefault();
        const form = event.currentTarget;
        const fields = new FormData(form);
        const draft = String(fields.get("message") ?? "");
        const message = draft.trim();
        const mood = String(fields.get("mood"));
        const restore = () => {
          const input = form.elements.namedItem("message");
          const choice = form.elements.namedItem("mood");
          if (input instanceof HTMLTextAreaElement) input.value = draft;
          if (choice instanceof HTMLSelectElement) choice.value = mood;
        };
        if (!pending && message) void onSend(message, mood, () => form.reset(), restore);
      }}>
        <textarea
          aria-label="Message"
          placeholder={`Write to ${name}…`}
          name="message"
          required
          readOnly={pending}
          maxLength={4000}
          rows={2}
          onKeyDown={event => {
            if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
            event.preventDefault();
            if (!pending && !event.repeat && event.currentTarget.value.trim()) {
              event.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <div className="companion-compose-actions"><label>Mood<select aria-label="Mood" name="mood" disabled={pending}><option value="neutral">Neutral</option><option value="happy">Happy</option><option value="stressed">Stressed</option><option value="tired">Tired</option></select></label>
        <button className="companion-send" disabled={pending}>Send message</button></div>
      </form>}
    </section>
  );
}
