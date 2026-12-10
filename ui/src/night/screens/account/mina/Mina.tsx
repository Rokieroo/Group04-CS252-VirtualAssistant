import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import type { ChatReply, CompanionStatus, CompanionTrigger, Message, User } from "../../../../api";
import { call, errorMessage } from "../../../../api/backend";
import { useStudySuggestion } from "../../../../features/mina/suggestions";
import { useApp } from "../../../data/AppData";
import { useLivingGraph } from "../../../graph/LivingGraph";
import { navigate, ROUTES, type RouteId } from "../../../router";
import { useMina, type MinaContext } from "../../../shell/mina";
import { Alert, More, Skeleton, Wiki } from "../../../ui/kit";
import "../account.css";
import { applySavedAccent } from "../accent";
import {
  activeModeOf,
  girlfriendAccess,
  modeOptions,
  MOOD_EVENT,
  MOODS,
  readMood,
  saveCompanionMode,
  saveMood,
  type ActiveMode,
  type Mood,
} from "../companion";
import "../preview";

// Mina is imported once by NightApp at startup, so the saved accent is applied here as well.
applySavedAccent();

const uid = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : String(Math.random()).slice(2));

const STARTERS: Record<ActiveMode, { en: string[]; vi: string[] }> = {
  buddy: { en: ["How is my study week looking?", "I just finished a stage!"], vi: ["Tuần này mình học thế nào rồi?", "Hôm nay mình học xong một phần rồi!"] },
  mentor: { en: ["Help me pace my study sessions today.", "Which stage should I prioritise this week?"], vi: ["Giúp mình chia thời gian học hôm nay.", "Mình nên ưu tiên chặng nào tuần này?"] },
  girlfriend: { en: ["Hey Mina, how's your day going?", "I'm a bit tired today."], vi: ["Chào Mina, hôm nay thế nào?", "Hôm nay mình hơi mệt chút."] },
};

const triggerKey = (kind: CompanionTrigger["kind"]) => `pathly.mina.trigger.${new Date().toISOString().slice(0, 10)}.${kind}`;
function triggerDismissed(kind: CompanionTrigger["kind"]) {
  try {
    return localStorage.getItem(triggerKey(kind)) === "1";
  } catch {
    return false;
  }
}
function dismissTrigger(kind: CompanionTrigger["kind"]) {
  try {
    localStorage.setItem(triggerKey(kind), "1");
  } catch {
    /* ignore */
  }
}
/** A trigger's call to action names a classic page ("Schedule", "Roadmap"…). */
function ctaRoute(page: string | null): RouteId | null {
  if (!page) return null;
  const id = page.toLowerCase();
  return (ROUTES as string[]).includes(id) ? (id as RouteId) : null;
}

/**
 * Mina (#341): the floating orb launcher and the glass companion panel, mounted once in the app
 * shell. Any screen opens her with useMina().open({ courseId, nodeId, topic, prompt }); a prompt
 * is sent once per request. The conversation and the unsent draft survive tab changes.
 */
export default function Mina() {
  const app = useApp();
  const mina = useMina();
  const graph = useLivingGraph();
  const { k12 } = app;
  const t = (en: string, vi: string) => (k12 ? vi : en);

  const hidden = graph.building || graph.exploring;
  const open = mina.isOpen && !hidden;

  const [started, setStarted] = useState(false);
  const [profile, setProfile] = useState<User | null>(null);
  const [status, setStatus] = useState<CompanionStatus | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [outgoing, setOutgoing] = useState<Message | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [draft, setDraft] = useState("");
  const [mood, setMoodState] = useState<Mood>(readMood);
  const [modeBusy, setModeBusy] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [dismissedKinds, setDismissedKinds] = useState<Set<string>>(() => new Set());
  const [dropped, setDropped] = useState<MinaContext | null>(null);

  const alive = useRef(true);
  const sending = useRef(false);
  const epoch = useRef(0);
  const handled = useRef<number | undefined>(undefined);
  const launcher = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // The topic a screen opened Mina with; "Close" drops it, "Minimise" keeps it.
  const ctx = mina.context === dropped ? {} : mina.context;
  const courseId = ctx.courseId ?? app.course?.id;
  const activeNodeTitle = ctx.nodeId ? ctx.topic : undefined;

  const user = profile ?? app.user;
  const access = girlfriendAccess(user, status);
  const activeMode = activeModeOf(user, access);
  const isOff = activeMode === "off";
  const limitReached = Boolean(status?.daily_limit_reached);
  const ready = started && !loading && !loadError && profile !== null;
  const canSend = ready && !isOff && !limitReached;
  const modes = modeOptions(k12, access);

  const { suggestion, dismiss: dismissSuggestion } = useStudySuggestion(courseId, k12);

  const loadStatus = useCallback(async () => {
    try {
      const s = await call<CompanionStatus>("/ai/status");
      if (alive.current) setStatus(s);
    } catch {
      /* optional: chat works without it */
    }
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      const me = await call<User>("/me");
      const history = me.companion_mode !== "off" ? await call<Message[]>("/ai/messages") : [];
      if (!alive.current) return;
      epoch.current += 1;
      setProfile(me);
      setMessages(history);
      if (me.companion_mode !== "off") void loadStatus();
    } catch (e) {
      if (alive.current) setLoadError(errorMessage(e, k12 ? "Không mở được cuộc trò chuyện với Mina." : "Couldn't open Mina's chat."));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [loadStatus, k12]);

  // Load the conversation the first time Mina opens, not in the background.
  useEffect(() => {
    if (open && !started) setStarted(true);
  }, [open, started]);
  useEffect(() => {
    if (started) void load();
  }, [started, load]);

  // Settings changed Mina's mode or personality: pick up the new conversation.
  const appMode = app.user?.companion_mode;
  const appPersonality = app.user?.personality;
  useEffect(() => {
    if (!started || !profile || !appMode) return;
    if (appMode !== profile.companion_mode || appPersonality !== profile.personality) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [appMode, appPersonality]);

  // The default mood set in Settings.
  useEffect(() => {
    const on = (e: Event) => setMoodState((e as CustomEvent<Mood>).detail);
    window.addEventListener(MOOD_EVENT, on);
    return () => window.removeEventListener(MOOD_EVENT, on);
  }, []);

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (!message || sending.current) return false;
      sending.current = true;
      setError("");
      setNotice("");
      const sentEpoch = epoch.current;
      const sent: Message = { id: uid(), role: "user", content: message };
      setOutgoing(sent);
      try {
        const r = await call<ChatReply>("/ai/chat", {
          method: "POST",
          body: JSON.stringify({
            message,
            mood,
            require_live: activeMode === "girlfriend",
            course_id: courseId,
            context_snapshot: courseId && activeNodeTitle ? { active_node_title: activeNodeTitle.slice(0, 200) } : undefined,
          }),
        });
        if (!alive.current) return true;
        if (epoch.current === sentEpoch) {
          const mine = r.safety_flag ? { ...sent, content: k12 ? "[Đã lọc nội dung vì an toàn]" : "[Content filtered for safety]" } : sent;
          setMessages((h) => [...h, mine, { id: uid(), role: "assistant", content: r.reply }]);
        }
        if (r.provider === "offline" && r.fallback_reason && r.fallback_reason !== "daily_limit_reached")
          setNotice(t("Mina's AI service is unavailable right now, so this reply comes from offline mode.", "Dịch vụ AI của Mina đang bận, câu trả lời này là bản ngoại tuyến."));
        void loadStatus();
        return true;
      } catch (e) {
        if (alive.current) {
          setError(errorMessage(e, t("Mina couldn't answer. Please try again.", "Mina chưa trả lời được. Thử lại nhé.")));
          if (epoch.current === sentEpoch) setDraft((d) => d || message);
        }
        return false;
      } finally {
        sending.current = false;
        if (alive.current) setOutgoing(null);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [mood, activeMode, courseId, activeNodeTitle, k12, loadStatus],
  );

  // A screen asked Mina something: send it once per request.
  useEffect(() => {
    const { prompt, requestId } = mina.context;
    if (!prompt || requestId === undefined || handled.current === requestId) return;
    if (!ready || outgoing) return;
    handled.current = requestId;
    if (canSend) void send(prompt);
    else setDraft((d) => (d ? (d.includes(prompt) ? d : d + "\n" + prompt) : prompt));
  }, [mina.context, ready, canSend, outgoing, send]);

  // Focus the composer when the panel opens; keep the newest message in view.
  const wasOpen = useRef(false);
  useEffect(() => {
    if (open && !wasOpen.current) {
      requestAnimationFrame(() => (input.current ?? body.current?.closest("section")?.querySelector<HTMLElement>("button"))?.focus({ preventScroll: true }));
    }
    wasOpen.current = open;
  }, [open, ready]);
  useEffect(() => {
    const b = body.current;
    const e = end.current;
    if (!b || !e || !open) return;
    b.scrollTop = Math.max(0, e.offsetTop - b.clientHeight + 24);
  }, [messages.length, outgoing, open, loading]);

  const minimise = () => {
    mina.close();
    requestAnimationFrame(() => launcher.current?.focus({ preventScroll: true }));
  };
  const closePanel = () => {
    setDropped(mina.context);
    minimise();
  };
  const toggle = () => {
    if (mina.isOpen) return minimise();
    const { courseId: c, nodeId, topic } = ctx;
    mina.open(c || nodeId || topic ? { courseId: c, nodeId, topic } : {});
  };

  async function switchMode(next: ActiveMode | "off") {
    if (sending.current || modeBusy || next === activeMode) return;
    setModeBusy(true);
    setError("");
    setConfirmClear(false);
    try {
      const me = await saveCompanionMode(next, access);
      epoch.current += 1;
      if (!alive.current) return;
      setProfile(me);
      app.setUser(me);
      setMessages(me.companion_mode !== "off" ? await call<Message[]>("/ai/messages") : []);
      void loadStatus();
    } catch (e) {
      if (alive.current) setError(errorMessage(e, t("Couldn't change Mina's mode. Please try again.", "Chưa đổi được chế độ của Mina. Thử lại nhé.")));
    } finally {
      if (alive.current) setModeBusy(false);
    }
  }

  async function clearConversation() {
    if (isOff || sending.current) return;
    setError("");
    try {
      await call(`/ai/messages?mode=${activeMode}`, { method: "DELETE" });
      epoch.current += 1;
      if (!alive.current) return;
      setMessages([]);
      setConfirmClear(false);
      void loadStatus();
    } catch (e) {
      setError(errorMessage(e, t("Couldn't clear the conversation.", "Chưa xóa được cuộc trò chuyện.")));
    }
  }

  const chooseMood = (m: Mood) => {
    setMoodState(m);
    saveMood(m);
  };

  const submit = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!canSend || outgoing) return;
    const text = draft;
    if (!text.trim()) return;
    setDraft("");
    await send(text);
  };
  const onComposerKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    if (!e.repeat) void submit();
  };

  const visibleTrigger = useMemo(
    () => status?.triggers?.find((x) => !dismissedKinds.has(x.kind) && !triggerDismissed(x.kind)) ?? null,
    [status, dismissedKinds],
  );
  const showSuggestion = Boolean(suggestion) && suggestion !== mina.context.prompt && canSend;
  const minutesLeft = status ? Math.max(0, Math.round(status.daily_limit_minutes - status.daily_minutes_used)) : null;
  const firstName = (user?.name || "").split(/\s+/)[0];
  const modeName = modes.find((m) => m.id === activeMode)?.label ?? t("Paused", "Tạm dừng");
  const scenes = status?.unlocks?.scenes ?? [];
  const nextScene = scenes.find((s) => !s.unlocked);

  return (
    <>
      <button
        ref={launcher}
        type="button"
        className="mina-launcher acc-launcher"
        hidden={hidden}
        aria-expanded={open}
        aria-controls="mina-panel"
        aria-label={open ? t("Minimise Mina", "Thu nhỏ Mina") : t("Open Mina", "Mở Mina")}
        title="Mina"
        onClick={toggle}
      >
        <span className="mina-orb small" aria-hidden="true" />
        {(showSuggestion || Boolean(suggestion && !started)) && !open && <span className="badge" aria-hidden="true" />}
      </button>
      <section
        className="mina acc-mina"
        id="mina-panel"
        aria-label="Mina"
        hidden={!open}
        onKeyDown={(e) => {
          if (e.key === "Escape" && !e.defaultPrevented && !e.currentTarget.querySelector('[role="menu"]:not([hidden])')) {
            e.stopPropagation();
            minimise();
          }
        }}
      >
        <div className="mina-top">
          <span className="mina-orb acc-orb" aria-hidden="true" />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="row between" style={{ flexWrap: "nowrap" }}>
              <h3>Mina</h3>
              <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                {ready && !isOff && (
                  <More
                    label={t("Chat options", "Tùy chọn trò chuyện")}
                    items={[
                      { label: t("Clear conversation", "Xóa cuộc trò chuyện"), run: () => setConfirmClear(true), disabled: !messages.length },
                      { label: t("Mina settings", "Cài đặt Mina"), run: () => navigate("settings") },
                    ]}
                  />
                )}
                <button type="button" className="icon-btn" aria-label={t("Minimise Mina", "Thu nhỏ Mina")} title={t("Minimise", "Thu nhỏ")} onClick={minimise}>
                  −
                </button>
                <button type="button" className="icon-btn" aria-label={t("Close Mina", "Đóng Mina")} title={t("Close", "Đóng")} onClick={closePanel}>
                  ✕
                </button>
              </div>
            </div>
            <div className="faint mono acc-mina-sub">
              {t("AI study companion", "Bạn đồng hành học tập AI")} · {modeName}
            </div>
          </div>
        </div>

        {started && (
          <div className="mina-body acc-mina-body" ref={body}>
            {ctx.topic && (
              <div className="faint acc-mina-topic">
                {t("About", "Về")} <Wiki>{ctx.topic}</Wiki>
              </div>
            )}
            {loadError && (
              <Alert
                tone="red"
                action={
                  <button type="button" className="btn sm" onClick={() => void load()}>
                    {t("Retry", "Thử lại")}
                  </button>
                }
              >
                {loadError}
              </Alert>
            )}
            {visibleTrigger && !isOff && ready && (
              <Alert tone="teal" icon="✦">
                <b>{visibleTrigger.title}</b>
                <div>{visibleTrigger.message}</div>
                <div className="row" style={{ gap: 6, marginTop: 8 }}>
                  {ctaRoute(visibleTrigger.cta_page) && (
                    <button type="button" className="btn sm" onClick={() => navigate(ctaRoute(visibleTrigger.cta_page)!)}>
                      {t("Open", "Mở")} {visibleTrigger.cta_page}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn sm ghost"
                    onClick={() => {
                      dismissTrigger(visibleTrigger.kind);
                      setDismissedKinds((p) => new Set(p).add(visibleTrigger.kind));
                    }}
                  >
                    {t("Dismiss", "Bỏ qua")}
                  </button>
                </div>
              </Alert>
            )}
            {showSuggestion && (
              <div className="alert lav acc-suggest">
                <span aria-hidden="true">✦</span>
                <div style={{ flex: 1 }}>
                  <div className="kicker" style={{ marginBottom: 4 }}>
                    {t("Suggestion", "Gợi ý")}
                  </div>
                  <button
                    type="button"
                    className="acc-suggest-btn"
                    disabled={Boolean(outgoing)}
                    onClick={() => {
                      void send(suggestion);
                      dismissSuggestion();
                    }}
                  >
                    {suggestion}
                  </button>
                </div>
                <button type="button" className="icon-btn" aria-label={t("Dismiss suggestion", "Bỏ qua gợi ý")} onClick={dismissSuggestion}>
                  ✕
                </button>
              </div>
            )}

            <div className="acc-log" role="log" aria-label={t("Conversation with Mina", "Trò chuyện với Mina")} aria-live="polite">
              {loading && !messages.length && (
                <>
                  <Skeleton height={44} />
                  <Skeleton height={32} />
                </>
              )}
              {ready && isOff && (
                <div className="bubble">
                  <b>{t("Mina is paused", "Mina đang tạm nghỉ")}</b>
                  <div className="muted">{t("Your roadmap and tools keep working. Turn her back on any time.", "Lộ trình và công cụ vẫn chạy bình thường. Bật lại Mina bất cứ lúc nào.")}</div>
                  <div className="row" style={{ gap: 6, marginTop: 8 }}>
                    <button type="button" className="btn sm primary" disabled={modeBusy} onClick={() => void switchMode("buddy")}>
                      {t("Turn on · Study buddy", "Bật lại · Bạn học")}
                    </button>
                  </div>
                </div>
              )}
              {ready && !isOff && !messages.length && !outgoing && (
                <>
                  <div className="bubble">
                    {activeMode === "mentor"
                      ? t(`Hello${firstName ? " " + firstName : ""}. What would you like to plan today?`, `Chào ${firstName || "bạn"}. Hôm nay mình lên kế hoạch gì nào?`)
                      : t(`Hi ${firstName || "there"}! What are we studying today?`, `Chào ${firstName || "bạn"}! Hôm nay mình học gì nào?`)}
                  </div>
                  {canSend && (
                    <div className="row acc-starters" aria-label={t("Conversation starters", "Gợi ý mở đầu")}>
                      {STARTERS[activeMode][k12 ? "vi" : "en"].map((p) => (
                        <button key={p} type="button" className="chip" onClick={() => void send(p)}>
                          {p}
                        </button>
                      ))}
                    </div>
                  )}
                </>
              )}
              {messages.map((m) => (
                <div key={m.id} className={`bubble${m.role === "user" ? " me" : ""}`}>
                  <span className="sr">{m.role === "user" ? t("You", "Bạn") : "Mina"}: </span>
                  {m.content}
                </div>
              ))}
              {outgoing && (
                <>
                  <div className="bubble me">
                    <span className="sr">{t("You", "Bạn")}: </span>
                    {outgoing.content}
                  </div>
                  <div className="bubble typing" role="status" aria-label={t("Mina is typing", "Mina đang trả lời")}>
                    <span />
                    <span />
                    <span />
                  </div>
                </>
              )}
              <div ref={end} />
            </div>

            {notice && <p className="faint acc-mina-note">{notice}</p>}
            {error && (
              <Alert tone="red">
                {error}
              </Alert>
            )}
            {confirmClear && (
              <Alert
                tone="red"
                action={
                  <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                    <button type="button" className="btn sm" onClick={() => setConfirmClear(false)}>
                      {t("Cancel", "Hủy")}
                    </button>
                    <button type="button" className="btn sm danger" onClick={() => void clearConversation()}>
                      {t("Clear", "Xóa")}
                    </button>
                  </div>
                }
              >
                {t("Clear this conversation?", "Xóa cuộc trò chuyện này?")}
              </Alert>
            )}
            {limitReached && !isOff && (
              <Alert>{t("You've reached today's chat time with Mina. Take a breather and come back tomorrow.", "Hôm nay bạn đã trò chuyện đủ giờ với Mina. Nghỉ ngơi rồi mai gặp lại nhé.")}</Alert>
            )}

            {ready && !isOff && (
              <div>
                <div className="kicker" style={{ marginBottom: 8 }}>
                  {t("Mode", "Chế độ")}
                </div>
                <div className="modes" role="group" aria-label={t("Mina mode", "Chế độ của Mina")} style={modes.length === 2 ? { gridTemplateColumns: "repeat(2,1fr)" } : undefined}>
                  {modes.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      className="mode"
                      aria-pressed={activeMode === m.id}
                      disabled={modeBusy || Boolean(outgoing)}
                      onClick={() => void switchMode(m.id)}
                    >
                      <b>{m.label}</b>
                      <span className="faint">{m.sub}</span>
                    </button>
                  ))}
                </div>
                {k12 && <p className="faint acc-mina-note">Tài khoản phổ thông dùng được chế độ Bạn học hoặc Người hướng dẫn.</p>}
                <div className="row" style={{ gap: 6, marginTop: 10 }} role="group" aria-label={t("Your mood", "Tâm trạng của bạn")}>
                  <span className="faint" style={{ fontSize: 12 }}>
                    {t("Mood", "Tâm trạng")}
                  </span>
                  {MOODS.map((m) => (
                    <button key={m.id} type="button" className="chip acc-chip" aria-pressed={mood === m.id} onClick={() => chooseMood(m.id)}>
                      {k12 ? m.vi : m.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {ready && !isOff && scenes.length > 0 && (
              <div>
                <div className="row between" style={{ marginBottom: 8 }}>
                  <span className="kicker">{t("Hangouts", "Điểm hẹn")}</span>
                  <span className="faint mono" style={{ fontSize: 10.5 }}>
                    {status!.unlocks.unlocked_count}/{status!.unlocks.total_scenes} {t("UNLOCKED BY STUDYING", "MỞ KHÓA KHI HỌC")}
                  </span>
                </div>
                <div className="scenes">
                  {scenes.slice(0, 3).map((s) => (
                    <div key={s.id} className={`scene ${s.unlocked ? "open" : s === nextScene ? "next" : "lock"}`} title={s.description}>
                      <b>{s.title}</b>
                      {s.unlocked ? (
                        <span className="faint">{t("Unlocked", "Đã mở")}</span>
                      ) : s === nextScene ? (
                        <span className="muted">
                          {status!.unlocks.next_unlock_nodes_remaining} {t("stages to go", "chặng nữa")}
                        </span>
                      ) : (
                        <span>{s.description}</span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {ready && !isOff && (
          <form className="row acc-compose" onSubmit={(e) => void submit(e)}>
            <textarea
              ref={input}
              rows={1}
              name="message"
              aria-label={t("Message Mina", "Nhắn cho Mina")}
              placeholder={t("Message Mina…", "Nhắn cho Mina…")}
              value={draft}
              maxLength={4000}
              disabled={!canSend}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={onComposerKey}
            />
            <button type="submit" className="btn sm primary" disabled={!canSend || Boolean(outgoing) || !draft.trim()}>
              {t("Send", "Gửi")}
            </button>
          </form>
        )}
        <div className="mina-foot">
          <span>
            {t("Mina is an AI", "Mina là AI")}
            {minutesLeft !== null && !isOff ? ` · ${minutesLeft} ${t("min left today", "phút còn lại hôm nay")}` : ""}
          </span>
          <a href="#settings" style={{ color: "var(--muted)" }}>
            {t("Turn off", "Tắt")}
          </a>
        </div>
      </section>
    </>
  );
}
