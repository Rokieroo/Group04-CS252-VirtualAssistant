import { minaAccess } from "../features/mina/access";
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { applyCompanionAction, cardLanguageFor } from "../features/mina/applyAction";
import { MinaFrame } from "../features/mina/frame";
import { focusFirstMenuItem, moveMenuFocus } from "../features/mina/menuKeys";
import { MinaActionCard } from "../features/mina/MinaActionCard";
import {
  ApiClient,
  type ChatReply,
  type CompanionAction,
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

// Settings live in the app's Settings dialog; the chat menu keeps mode, mood and chat actions.
// K-12 accounts read the Vietnamese labels.
const MOODS = [
  ["neutral", "Neutral", "Bình thường"],
  ["happy", "Happy", "Vui"],
  ["stressed", "Stressed", "Căng thẳng"],
  ["tired", "Tired", "Mệt"],
] as const;

const PERSONALITY_LABELS: Record<Personality, string> = {
  warm: "Warm",
  direct: "Direct",
  playful: "Playful",
};

const STARTER_PROMPTS: Record<Exclude<CompanionMode, "off">, string[]> = {
  buddy: [
    "How is my study week looking?",
    "Hôm nay mình học xong một phần rồi!",
  ],
  mentor: [
    "Help me pace my study sessions today.",
    "Mình nên ưu tiên chặng nào tuần này?",
  ],
  girlfriend: [
    "Hey Mina, how’s your day going?",
    "Chào Mina, hôm nay mình hơi mệt chút.",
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

let pendingClearPromise: Promise<unknown> | null = null;

export function MinaChat({
  initialMessage,
  initialMessageId,
  courseId,
  activeNodeTitle,
  refreshKey = 0,
  token,
  onUnauthorized,
  onProfileChange,
  onNavigate,
}: {
  initialMessage?: string;
  initialMessageId?: number;
  courseId?: string;
  activeNodeTitle?: string;
  refreshKey?: number;
  token: string;
  onUnauthorized: () => void;
  onProfileChange?: (user: User) => void;
  onNavigate?: (page: Page) => void;
}) {
  const api = useMemo(() => new ApiClient(token, onUnauthorized), [token, onUnauthorized]);
  const [user, setUser] = useState<User>();
  const [status, setStatus] = useState<CompanionStatus | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [outgoing, setOutgoing] = useState<Message | null>(null);
  const [mood, setMood] = useState("neutral");
  const [pending, setPending] = useState(true);
  const [menuOpen, setMenuOpen] = useState(false);
  // In the small floating chat the options sit in the panel title bar instead.
  const frame = useContext(MinaFrame);
  const [confirmClear, setConfirmClear] = useState(false);
  const [dismissedKinds, setDismissedKinds] = useState<Set<string>>(() => new Set());
  const [error, setError] = useState("");
  const [syncFailed, setSyncFailed] = useState(false);
  const menuWrapRef = useRef<HTMLDivElement>(null);
  const mountedRef = useRef(true);
  const tokenRef = useRef(token);
  tokenRef.current = token;
  const refreshSeqRef = useRef(0);
  const historyEpochRef = useRef(0);
  const pendingCountRef = useRef(0);
  const sendingRef = useRef(false);
  const clearingRef = useRef(false);
  const deferredRefreshRef = useRef(false);
  // A restored draft keeps the course it was first sent for, so an untouched
  // retry after navigating cannot propose the same edit on a second course.
  const failedSendRef = useRef<{ courseId?: string; activeNodeTitle?: string } | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadStatus = useCallback(async () => {
    const statusToken = token;
    try {
      const next = await api.request<CompanionStatus>("/api/v1/ai/status");
      if (mountedRef.current && tokenRef.current === statusToken) setStatus(next);
    } catch {
      // Optional enrichment endpoint; chat still operates if unavailable.
    }
  }, [api, token]);

  const refresh = useCallback(async () => {
    if (sendingRef.current || clearingRef.current) {
      deferredRefreshRef.current = true;
      return;
    }
    const seq = ++refreshSeqRef.current;
    try {
      if (pendingClearPromise) {
        await pendingClearPromise.catch(() => undefined);
      }
      let profile: User | undefined;
      let history: Message[] = [];
      let reconciled = false;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        profile = await api.request<User>("/api/v1/me");
        history = profile.companion_mode !== "off"
          ? await api.request<Message[]>("/api/v1/ai/messages")
          : [];
        const confirmedMode = profile.companion_mode === "off"
          ? "off"
          : (await api.request<User>("/api/v1/me")).companion_mode;
        if (profile.companion_mode === confirmedMode) {
          reconciled = true;
          break;
        }
      }
      if (!reconciled || !profile) throw new Error("Mina’s mode changed while refreshing. Please retry.");
      if (!mountedRef.current || seq !== refreshSeqRef.current) return;
      historyEpochRef.current += 1;
      setSyncFailed(false);
      setUser(profile);
      onProfileChange?.(profile);
      setMessages(history);
      if (profile.companion_mode !== "off") {
        await loadStatus();
      } else {
        setStatus(null);
      }
    } catch (caught) {
      if (!mountedRef.current || seq !== refreshSeqRef.current) return;
      historyEpochRef.current += 1;
      setSyncFailed(true);
      setMessages([]);
      throw caught;
    }
  }, [api, loadStatus, onProfileChange]);

  const run = useCallback(async (action: () => Promise<unknown>, keepError = false) => {
    pendingCountRef.current += 1;
    setPending(true);
    if (!keepError) setError("");
    try {
      await action();
    } catch (caught) {
      if (mountedRef.current) {
        setError(caught instanceof Error ? caught.message : "The request failed.");
      }
    } finally {
      pendingCountRef.current = Math.max(0, pendingCountRef.current - 1);
      if (mountedRef.current && pendingCountRef.current === 0) {
        setPending(false);
      }
    }
  }, []);

  useEffect(() => {
    if (sendingRef.current || clearingRef.current) {
      deferredRefreshRef.current = true;
      return;
    }
    void run(refresh);
  }, [refresh, run, refreshKey]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !menuWrapRef.current?.contains(event.target)) {
        setMenuOpen(false);
        setConfirmClear(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        // Focus was inside the menu, which unmounts: give it back to the ⋯ button.
        if (menuWrapRef.current?.contains(document.activeElement)) {
          menuWrapRef.current.querySelector<HTMLElement>(".companion-menu-btn")?.focus();
        }
        setMenuOpen(false);
        setConfirmClear(false);
      }
    };
    focusFirstMenuItem(menuWrapRef.current?.querySelector('[role="menu"]'));
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const k12 = user?.account_level === "k12";
  const access = status?.girlfriend_access === "locked" || status?.girlfriend_access === "hidden"
    ? "hidden" : minaAccess(user);
  const activeMode = user?.companion_mode === "girlfriend" && access !== "available"
    ? "off" : user?.companion_mode ?? "off";
  const isOff = activeMode === "off";
  const canSeeGirlfriend = access === "available" || access === "confirm";
  const dailyLimitReached = Boolean(status?.daily_limit_reached);
  const canSend = !isOff && !dailyLimitReached && !syncFailed;

  const visibleTrigger = useMemo(() => {
    if (!status?.triggers?.length) return null;
    return (
      status.triggers.find(
        (item) => !dismissedKinds.has(item.kind) && !isDismissedToday(item.kind),
      ) ?? null
    );
  }, [dismissedKinds, status]);

  const applyProposedAction = useCallback(
    async (action: CompanionAction) => {
      const applyToken = token;
      const result = await applyCompanionAction(action, (path, method, body) =>
        api.request(`/api/v1${path}`, method, body),
      );
      if (!mountedRef.current || tokenRef.current !== applyToken) return result;
      if (result.updatedUser) {
        const updated = result.updatedUser;
        setUser((current) => (current ? { ...current, ...updated } : updated));
        onProfileChange?.(updated);
      }
      await loadStatus();
      return result;
    },
    [api, loadStatus, onProfileChange, token],
  );

  async function switchMode(next: CompanionMode) {
    if (sendingRef.current) return;
    setMenuOpen(false);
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
    if (isOff || sendingRef.current || clearingRef.current) return;
    await run(async () => {
      clearingRef.current = true;
      let failed = false;
      try {
        const clearRequest = api.request(`/api/v1/ai/messages?mode=${activeMode}`, "DELETE");
        pendingClearPromise = clearRequest;
        await clearRequest;
        refreshSeqRef.current += 1;
        historyEpochRef.current += 1;
        setMessages([]);
        setConfirmClear(false);
        setMenuOpen(false);
        if (!deferredRefreshRef.current) await loadStatus();
      } catch (caught) {
        failed = true;
        throw caught;
      } finally {
        pendingClearPromise = null;
        clearingRef.current = false;
        if (mountedRef.current && deferredRefreshRef.current) {
          deferredRefreshRef.current = false;
          void run(refresh, failed);
        }
      }
    });
  }

  const modeMeta = isOff ? null : MODE_LABELS[activeMode];
  const subtitle = user
    ? modeMeta
      ? `${modeMeta.description} · ${PERSONALITY_LABELS[user.personality]}`
      : "Companion paused"
    : "";

  const headerActions = user ? (
    <div className="companion-menu-wrap" ref={menuWrapRef}>
      <button
        type="button"
        className="button companion-menu-btn"
        aria-label="Chat options"
        aria-expanded={menuOpen}
        aria-haspopup="menu"
        onClick={() => {
          setMenuOpen((open) => !open);
          setConfirmClear(false);
        }}
      >
        ⋯
      </button>
      {menuOpen && (
        <div className="companion-menu-popover" role="menu" aria-label="Chat options" onKeyDown={moveMenuFocus}>
          {status && !isOff && (
            <p className={dailyLimitReached ? "companion-menu-meta warning" : "companion-menu-meta"}>
              {status.daily_minutes_used} / {status.daily_limit_minutes} min today
            </p>
          )}
          <div className="companion-menu-section" role="group" aria-label="Mina mode">
            {(["buddy", "mentor"] as const).map((key) => (
              <button
                key={key}
                type="button"
                role="menuitemradio"
                aria-checked={activeMode === key}
                className={activeMode === key ? "companion-menu-item active" : "companion-menu-item"}
                disabled={Boolean(outgoing)}
                onClick={() => void switchMode(key)}
              >
                <span>{MODE_LABELS[key].label}</span>
                {activeMode === key && <span aria-hidden="true">✓</span>}
              </button>
            ))}
            {canSeeGirlfriend && (
              <button
                type="button"
                role="menuitemradio"
                aria-checked={activeMode === "girlfriend"}
                className={activeMode === "girlfriend" ? "companion-menu-item active" : "companion-menu-item"}
                disabled={Boolean(outgoing)}
                onClick={() => void switchMode("girlfriend")}
              >
                <span>{access === "confirm" ? "Girlfriend (18+)" : "Girlfriend"}</span>
                {activeMode === "girlfriend" && <span aria-hidden="true">✓</span>}
              </button>
            )}
          </div>
          {!isOff && (
            <div className="companion-menu-section" role="group" aria-label={k12 ? "Tâm trạng" : "Mood"}>
              {MOODS.map(([value, label, vi]) => (
                <button
                  key={value}
                  type="button"
                  role="menuitemradio"
                  aria-checked={mood === value}
                  className={mood === value ? "companion-menu-item active" : "companion-menu-item"}
                  disabled={Boolean(outgoing)}
                  onClick={() => setMood(value)}
                >
                  <span>{k12 ? `Tâm trạng: ${vi}` : `Mood: ${label}`}</span>
                  {mood === value && <span aria-hidden="true">✓</span>}
                </button>
              ))}
            </div>
          )}
          {!isOff && (
            <div className="companion-menu-section">
              {!isOff && messages.length > 0 && (
                confirmClear ? (
                  <div className="companion-clear-confirm">
                    <button
                      type="button"
                      className="button"
                      disabled={Boolean(outgoing)}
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
                  </div>
                ) : (
                  <button
                    type="button"
                    role="menuitem"
                    className="companion-menu-item"
                    onClick={() => setConfirmClear(true)}
                  >
                    Clear chat
                  </button>
                )
              )}
              {!isOff && (
                <button
                  type="button"
                  role="menuitem"
                  className="companion-menu-item"
                  disabled={Boolean(outgoing)}
                  onClick={() => void switchMode("off")}
                >
                  Turn off Mina
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  ) : null;

  const banner = (
    <>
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
      {frame.compact && frame.actions && headerActions && !syncFailed && createPortal(
        <fieldset className="companion-active mina-title-actions" disabled={pending && !outgoing}>
          {headerActions}
        </fieldset>,
        frame.actions,
      )}
      {error && <div role="alert" className="workspace-error">{error}</div>}
      {pending && !outgoing && <p role="status">{user ? "Working…" : "Opening Mina’s chat…"}</p>}
      <fieldset disabled={pending && !outgoing}>
        {user ? (
          <div className="companion-layout">
            {syncFailed && !pending && (
              <button className="button" type="button" onClick={() => void run(refresh)}>
                Retry
              </button>
            )}
            <CompanionThread initialMessage={initialMessage} initialMessageId={initialMessageId}
              name="Mina"
              description={subtitle}
              messages={outgoing ? [...messages, outgoing] : messages}
              typing={Boolean(outgoing)}
              canSend={canSend}
              showComposerWhenDisabled={syncFailed}
              pending={pending || Boolean(outgoing)}
              hideHeader={frame.compact}
              headerActions={syncFailed || frame.compact ? undefined : headerActions}
              banner={banner}
              starterPrompts={!isOff ? STARTER_PROMPTS[activeMode] : undefined}
              mood={mood}
              renderMessageActions={(msg) =>
                msg.actions && msg.actions.length > 0 ? (
                  <div className="mina-action-cards">
                    {msg.actions.map((action, index) => (
                      <MinaActionCard
                        key={`${msg.id}-action-${index}`}
                        action={action}
                        language={cardLanguageFor(user, action)}
                        onApply={applyProposedAction}
                      />
                    ))}
                  </div>
                ) : null
              }
              onSend={(message, selectedMood, reset, restore, retry) =>
                run(async () => {
                  const sendEpoch = historyEpochRef.current;
                  const sendMode = activeMode;
                  const target = retry && failedSendRef.current
                    ? failedSendRef.current
                    : { courseId, activeNodeTitle };
                  failedSendRef.current = null;
                  sendingRef.current = true;
                  let failed = false;
                  const sent: Message = { id: crypto.randomUUID(), role: "user", content: message };
                  setOutgoing(sent);
                  reset();
                  try {
                    const response = await api.request<ChatReply>("/api/v1/ai/chat", "POST", {
                      message,
                      mood: selectedMood,
                      require_live: sendMode === "girlfriend",
                      // The server resolves ownership and live progress for this course.
                      course_id: target.courseId,
                      context_snapshot: target.courseId && target.activeNodeTitle
                        ? { active_node_title: target.activeNodeTitle.slice(0, 200) } : undefined,
                    });
                    if (!mountedRef.current) return;
                    const userMessage = response.safety_flag
                      ? { ...sent, content: "[Content filtered for safety]" }
                      : sent;
                    const reply: Message = {
                      id: crypto.randomUUID(),
                      role: "assistant",
                      content: response.reply,
                      ...(response.actions && response.actions.length > 0
                        ? { actions: response.actions }
                        : {}),
                    };
                    if (historyEpochRef.current === sendEpoch) {
                      setMessages((history) => [...history, userMessage, reply]);
                    }
                    if (!deferredRefreshRef.current) await loadStatus();
                  } catch (caught) {
                    failed = true;
                    if (historyEpochRef.current === sendEpoch) {
                      failedSendRef.current = target;
                      restore();
                    }
                    throw caught;
                  } finally {
                    sendingRef.current = false;
                    if (mountedRef.current) setOutgoing(null);
                    if (mountedRef.current && deferredRefreshRef.current) {
                      deferredRefreshRef.current = false;
                      void run(refresh, failed);
                    }
                  }
                })
              }
              emptyState={emptyState}
            />
            <aside className="companion-sidebar">
              <Mina typing={Boolean(outgoing)} mood={mood} />
              {status?.unlocks && !isOff && !frame.compact && (
                <details className="companion-scenes-drawer">
                  <summary>
                    Scenes · {status.unlocks.unlocked_count}/{status.unlocks.total_scenes} unlocked
                  </summary>
                  <div className="companion-scenes-body">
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
                  </div>
                </details>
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
