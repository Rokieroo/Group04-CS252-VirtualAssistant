import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiClient, type ChatReply, type Message, type User } from "../api";
import { CompanionThread } from "../components/CompanionThread";
import { Mina } from "../components/Mina";
import "../workspace.css";

export function MinaChat({ token, onUnauthorized }: { token: string; onUnauthorized: () => void }) {
  const api = useMemo(() => new ApiClient(token, onUnauthorized), [token, onUnauthorized]);
  const [user, setUser] = useState<User>();
  const [messages, setMessages] = useState<Message[]>([]);
  const [outgoing, setOutgoing] = useState<Message | null>(null);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    const profile = await api.request<User>("/api/v1/me");
    const history = profile.companion_mode === "girlfriend"
      ? await api.request<Message[]>("/api/v1/ai/messages")
      : [];
    setUser(profile);
    setMessages(history);
  }, [api]);

  const run = useCallback(async (action: () => Promise<unknown>) => {
    setPending(true);
    setError("");
    try { await action(); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "The request failed."); }
    finally { setPending(false); }
  }, []);

  useEffect(() => { void run(refresh); }, [refresh, run]);

  const access = user?.girlfriend_access;
  const canSend = user?.companion_mode === "girlfriend";
  const canEnable = access === "available" || access === "confirm";

  return <div className="live-workspace companion-active">
    {error && <div role="alert" className="workspace-error">{error}</div>}
    {pending && !outgoing && <p role="status">{user ? "Working…" : "Opening Mina’s chat…"}</p>}
    <fieldset disabled={pending && !outgoing}>
      {user ? (
        <div className="companion-layout">
          <CompanionThread
            name="Mina"
            description="AI virtual girlfriend"
            messages={outgoing ? [...messages, outgoing] : messages}
            typing={Boolean(outgoing)}
            canSend={canSend}
            pending={pending}
            onSend={(message, mood, reset, restore) => run(async () => {
              const sent: Message = { id: crypto.randomUUID(), role: "user", content: message };
              setOutgoing(sent);
              reset();
              try {
                const response = await api.request<ChatReply>("/api/v1/ai/chat", "POST", { message, mood, require_live: true });
                if (response.safety_flag) {
                  setOutgoing(null);
                  await refresh();
                  return;
                }
                const reply: Message = { id: crypto.randomUUID(), role: "assistant", content: response.reply };
                setMessages(history => [...history, sent, reply]);
              } catch (error) {
                restore();
                throw error;
              } finally {
                setOutgoing(null);
              }
            })}
            emptyState={canSend ? undefined : (
              <div className="companion-empty">
                <h4>{canEnable ? "Chat with Mina" : "Mina’s chat is unavailable"}</h4>
                {access === "confirm" && <p>Confirm that you’re 18 or older to start chatting.</p>}
                {access === "locked" && <p>Virtual girlfriend chat is available to eligible adult university accounts.</p>}
                {canEnable && <button className="button" type="button" onClick={() => void run(async () => {
                  if (access === "confirm") await api.request("/api/v1/me/confirm-adult", "POST");
                  await api.request("/api/v1/me", "PATCH", { companion_mode: "girlfriend" });
                  await refresh();
                })}>{access === "confirm" ? "I’m 18 or older · Start chat" : "Start chat"}</button>}
              </div>
            )}
          />
          <Mina />
        </div>
      ) : !pending && <button className="button" type="button" onClick={() => void run(refresh)}>Retry</button>}
    </fieldset>
  </div>;
}
