import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiClient,
  type ChatReply,
  type CompanionMode,
  type CompanionStatus,
  type CompanionTrigger,
  type Message,
  type Personality,
  type User,
} from "../api";
import { CompanionThread } from "../components/CompanionThread";
import { Mina } from "../components/Mina";
import type { Page } from "../navigation";
import "../workspace.css";

const MODE_LABELS: Record<Exclude<CompanionMode, "off">, { label: string; description: string }> = {
  buddy: { label: "Study Buddy", description: "Friendly study companion" },
  mentor: { label: "Mentor", description: "Calm study habits mentor" },
  girlfriend: { label: "Girlfriend", description: "AI virtual girlfriend (18+)" },
};

const PERSONALITY_LABELS: Record<Personality, string> = {
  warm: "Warm",
  direct: "Direct",
  playful: "Playful",
};

const STARTER_PROMPTS: Record<Exclude<CompanionMode, "off">, string[]> = {
  buddy: [
    "How is my study week looking?",
    "Hôm nay mình học xong một phần rồi!",
    "I’m feeling a bit tired before studying.",
  ],
  mentor: [
    "Help me pace my study sessions today.",
    "Mình nên ưu tiên chặng nào tuần này?",
    "I missed a couple of sessions—how do I reset?",
  ],
  girlfriend: [
    "Hey Mina, how’s your day going?",
    "Chào Mina, hôm nay mình hơi mệt chút.",
    "I finished my study session today!",
  ],
};

function todayStorageKey(kind: CompanionTrigger["kind"]) {
  const day = new Date().toISOString().slice(0, 10);
  return `pathly.mina.trigger.${day}.${kind}`;
}

function isDismissedToday(kind: CompanionTrigger["kind"]): boolean {
  try {
    return localStorage.getItem(todayStorageKey(kind)) === "1";
  } catch {
    return false;
  }
}

function dismissTriggerToday(kind: CompanionTrigger["kind"]) {
  try {
    localStorage.setItem(todayStorageKey(kind), "1");
  } catch {
    // Ignore storage issues.
  }
}

export function MinaChat({
  token,
  onUnauthorized,
  onProfileChange,
  onNavigate,
  onOpenSettings,
}: {
  token: string;
  onUnauthorized: () => void;
  onProfileChange?: (user: User) => void;
  onNavigate?: (page: Page) => void;
  onOpenSettings?: () => void;
}) {
  const api = useMemo(() => new ApiClient(token, onUnauthorized), [token, onUnauthorized]);
  const [user, setUser] = useState<User>();
  const [status, setStatus] = useState<CompanionStatus | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [outgoing, setOutgoing] = useState<Message | null>(null);
  const [mood, setMood] = useState("neutral");
  const [pending, setPending] = useState(true);
  const [confirmClear, setConfirmClear] = useState(false);
  const [dismissedKinds, setDismissedKinds] = useState<Set<string>>(() => new Set());
  const [error, setError] = useState("");

  const loadStatus = useCallback(async () => {
    try {
      const next = await api.request<CompanionStatus>("/api/v1/ai/status");
      setStatus(next);
    } catch {
      // Optional enrichment endpoint; chat still operates if unavailable.
    }
  }, [api]);

  const refresh = useCallback(async () => {
    const profile = await api.request<User>("/api/v1/me");
    const active = profile.companion_mode !== "off";
    const history = active ? await api.request<Message[]>("/api/v1/ai/messages") : [];
    setUser(profile);
    onProfileChange?.(profile);
    setMessages(history);
    if (active) {
      await loadStatus();
    } else {
      setStatus(null);
    }
  }, [api, loadStatus, onProfileChange]);

  const run = useCallback(async (action: () => Promise<unknown>) => {
    setPending(true);
    setError("");
    try {
      await action();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The request failed.");
    } finally {
      setPending(false);
    }
  }, []);

  useEffect(() => {
    void run(refresh);
  }, [refresh, run]);

  const access = user?.girlfriend_access;
  const activeMode = user?.companion_mode ?? "off";
  const isOff = activeMode === "off";
  const canSeeGirlfriend = access === "available" || access === "confirm";
  const dailyLimitReached = Boolean(status?.daily_limit_reached);
  const canSend = !isOff && !dailyLimitReached;

  const visibleTrigger = useMemo(() => {
    if (!status?.triggers?.length) return null;
    return (
      status.triggers.find(
        (item) => !dismissedKinds.has(item.kind) && !isDismissedToday(item.kind),
      ) ?? null
    );
  }, [dismissedKinds, status]);

  async function switchMode(next: CompanionMode) {
    setConfirmClear(false);
    await run(async () => {
      if (next === "girlfriend" && access === "confirm") {
        await api.request("/api/v1/me/confirm-adult", "POST");
      }
      await api.request("/api/v1/me", "PATCH", { companion_mode: next });
      await refresh();
    });
  }

  async function clearConversation() {
    if (isOff) return;
    await run(async () => {
      await api.request(`/api/v1/ai/messages?mode=${activeMode}`, "DELETE");
      setMessages([]);
      setConfirmClear(false);
      await loadStatus();
    });
  }

  const modeMeta = isOff ? null : MODE_LABELS[activeMode];

  const headerActions = user ? (
    <div className="companion-header-controls">
      {!isOff && (
        <span className="companion-badge" title="Active personality">
          {PERSONALITY_LABELS[user.personality]}
        </span>
      )}
      {status && !isOff && (
        <span
          className={dailyLimitReached ? "companion-badge warning" : "companion-badge"}
          aria-label="Daily chat time"
        >
          {status.daily_minutes_used} / {status.daily_limit_minutes} min today
        </span>
      )}
      {onOpenSettings && (
        <button type="button" className="button" onClick={onOpenSettings}>
          Preferences
        </button>
      )}
      {!isOff && messages.length > 0 && (
        confirmClear ? (
          <span className="companion-clear-confirm">
            <button
              type="button"
              className="button"
              onClick={() => void clearConversation()}
            >
              Confirm clear
            </button>
            <button
              type="button"
              className="button"
              onClick={() => setConfirmClear(false)}
            >
              Cancel
            </button>
          </span>
        ) : (
          <button
            type="button"
            className="button"
            onClick={() => setConfirmClear(true)}
          >
            Clear chat
          </button>
        )
      )}
    </div>
  ) : null;

  const banner = (
    <>
      {user && (
        <div className="companion-mode-bar" role="group" aria-label="Mina mode">
          {(["buddy", "mentor"] as const).map((key) => (
            <button
              key={key}
              type="button"
              className={activeMode === key ? "button active" : "button"}
              aria-pressed={activeMode === key}
              onClick={() => void switchMode(key)}
            >
              {MODE_LABELS[key].label}
            </button>
          ))}
          {canSeeGirlfriend && (
            <button
              type="button"
              className={activeMode === "girlfriend" ? "button active" : "button"}
              aria-pressed={activeMode === "girlfriend"}
              onClick={() => void switchMode("girlfriend")}
            >
              {access === "confirm" ? "Girlfriend (18+)" : "Girlfriend"}
            </button>
          )}
          {!isOff && (
            <button
              type="button"
              className="button"
              onClick={() => void switchMode("off")}
            >
              Turn off
            </button>
          )}
        </div>
      )}
      {visibleTrigger && !isOff && (
        <div className="companion-trigger-banner" role="status">
          <div>
            <strong>{visibleTrigger.title}</strong>
            <p>{visibleTrigger.message}</p>
          </div>
          <div className="companion-trigger-actions">
            {visibleTrigger.cta_page && onNavigate && (
              <button
                type="button"
                className="button"
                onClick={() => onNavigate(visibleTrigger.cta_page as Page)}
              >
                Open {visibleTrigger.cta_page}
              </button>
            )}
            <button
              type="button"
              className="button"
              onClick={() => {
                dismissTriggerToday(visibleTrigger.kind);
                setDismissedKinds((prev) => new Set(prev).add(visibleTrigger.kind));
              }}
            >
              Dismiss
            </button>
          </div>
        </div>
      )}
      {dailyLimitReached && !isOff && (
        <div className="workspace-status" role="status">
          You’ve reached today’s 15-minute chat limit with Mina. Take a breather and come back tomorrow.
        </div>
      )}
    </>
  );

  const emptyState = isOff ? (
    <div className="companion-empty">
      <h4>Mina is paused</h4>
      <p>Turn Mina back on anytime—your study roadmap and tools stay active.</p>
      <div className="companion-empty-actions">
        <button
          className="button"
          type="button"
          onClick={() => void switchMode("buddy")}
        >
          Turn Mina on · Study Buddy
        </button>
        {access === "confirm" && (
          <button
            className="button"
            type="button"
            onClick={() => void switchMode("girlfriend")}
          >
            I’m 18 or older · Girlfriend mode
          </button>
        )}
        {access === "available" && (
          <button
            className="button"
            type="button"
            onClick={() => void switchMode("girlfriend")}
          >
            Start Girlfriend chat
          </button>
        )}
      </div>
    </div>
  ) : undefined;

  return (
    <div className="live-workspace companion-active">
      {error && <div role="alert" className="workspace-error">{error}</div>}
      {pending && !outgoing && <p role="status">{user ? "Working…" : "Opening Mina’s chat…"}</p>}
      <fieldset disabled={pending && !outgoing}>
        {user ? (
          <div className="companion-layout">
            <CompanionThread
              name="Mina"
              description={modeMeta ? modeMeta.description : "Companion paused"}
              messages={outgoing ? [...messages, outgoing] : messages}
              typing={Boolean(outgoing)}
              canSend={canSend}
              pending={pending}
              headerActions={headerActions}
              banner={banner}
              starterPrompts={!isOff ? STARTER_PROMPTS[activeMode] : undefined}
              onMoodChange={setMood}
              onSend={(message, selectedMood, reset, restore) =>
                run(async () => {
                  const sent: Message = { id: crypto.randomUUID(), role: "user", content: message };
                  setOutgoing(sent);
                  reset();
                  try {
                    const response = await api.request<ChatReply>("/api/v1/ai/chat", "POST", {
                      message,
                      mood: selectedMood,
                      require_live: activeMode === "girlfriend",
                    });
                    const userMessage = response.safety_flag
                      ? { ...sent, content: "[Content filtered for safety]" }
                      : sent;
                    const reply: Message = {
                      id: crypto.randomUUID(),
                      role: "assistant",
                      content: response.reply,
                    };
                    setMessages((history) => [...history, userMessage, reply]);
                    await loadStatus();
                  } catch (caught) {
                    restore();
                    throw caught;
                  } finally {
                    setOutgoing(null);
                  }
                })
              }
              emptyState={emptyState}
            />
            <aside className="companion-sidebar">
              <Mina typing={Boolean(outgoing)} mood={mood} />
              {status?.unlocks && (
                <section className="card companion-unlocks" aria-label="Study scene unlocks">
                  <div className="companion-unlocks-head">
                    <h4>Scenes</h4>
                    <span>
                      {status.unlocks.unlocked_count}/{status.unlocks.total_scenes} unlocked
                    </span>
                  </div>
                  <p className="companion-unlocks-hint">
                    {status.unlocks.next_unlock_nodes_remaining > 0
                      ? `Complete ${status.unlocks.next_unlock_nodes_remaining} more topic(s) or 1 milestone to unlock the next scene.`
                      : "All study scenes unlocked!"}
                  </p>
                  <ul className="companion-scenes-list">
                    {status.unlocks.scenes.map((scene) => (
                      <li
                        key={scene.id}
                        className={scene.unlocked ? "unlocked" : "locked"}
                      >
                        <strong>{scene.unlocked ? "✓ " : "🔒 "}{scene.title}</strong>
                        <span>{scene.description}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </aside>
          </div>
        ) : (
          !pending && (
            <button className="button" type="button" onClick={() => void run(refresh)}>
              Retry
            </button>
          )
        )}
      </fieldset>
    </div>
  );
}
