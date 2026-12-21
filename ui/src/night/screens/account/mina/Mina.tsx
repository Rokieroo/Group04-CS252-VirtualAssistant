import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { ChatReply, CompanionAction, CompanionStatus, CompanionTrigger, Language, Message, User } from "../../../../api";
import { call, errorMessage } from "../../../../api/backend";
import { Mina as MinaSprite } from "../../../../components/Mina";
import { applyCompanionAction, cardLanguageFor } from "../../../../features/mina/applyAction";
import { focusFirstMenuItem, moveMenuFocus } from "../../../../features/mina/menuKeys";
import { MinaActionCard } from "../../../../features/mina/MinaActionCard";
import { MinaAchievements, type AchievementsPayload } from "../../../../features/mina/MinaAchievements";
import { MinaStory, type AchievementNotice } from "../../../../features/mina/MinaStory";
import { useUnlockNotices } from "../../../../features/mina/useUnlockNotices";
import { useStudySuggestion } from "../../../../features/mina/suggestions";
import { useApp, useT } from "../../../data/AppData";
import { useLivingGraph } from "../../../graph/LivingGraph";
import { navigate, ROUTES, type RouteId } from "../../../router";
import { useMina, type MinaContext } from "../../../shell/mina";
import { Alert, Button, Modal, Skeleton, useToast, Wiki } from "../../../ui/kit";
import "../account.css";
import {
  activeModeOf,
  adultConfirmCopy,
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

const PAGE_LABELS: Partial<Record<RouteId, { en: string; vi: string }>> = {
  roadmap: { en: "Roadmap", vi: "Lộ trình" },
  schedule: { en: "Schedule", vi: "Lịch học" },
  library: { en: "Library", vi: "Thư viện" },
  insights: { en: "Insights", vi: "Phân tích" },
  review: { en: "Review", vi: "Ôn tập" },
  recap: { en: "Recap", vi: "Tổng kết" },
  courses: { en: "Courses", vi: "Môn học" },
  program: { en: "Program", vi: "Chương trình" },
  settings: { en: "Settings", vi: "Cài đặt" },
  graph: { en: "Graph", vi: "Đồ thị" },
  upload: { en: "Upload", vi: "Tải lên" },
};

const INLINE_MD = /\*\*([^\s*](?:[^*]*?[^\s*])?)\*\*|\*([^\s*](?:[^*\n]*?[^\s*])?)\*/g;

function renderInline(line: string, prefix: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  INLINE_MD.lastIndex = 0;
  while ((match = INLINE_MD.exec(line)) !== null) {
    if (match.index > last) out.push(line.slice(last, match.index));
    if (match[1] !== undefined) out.push(<strong key={`${prefix}-b-${match.index}`}>{match[1]}</strong>);
    else if (match[2] !== undefined) out.push(<em key={`${prefix}-i-${match.index}`}>{match[2]}</em>);
    last = match.index + match[0].length;
  }
  if (last < line.length) out.push(line.slice(last));
  return out;
}

/** Safe React formatter for assistant replies: **bold**, *italic*, line breaks and "- " bullets. */
function formatAssistantReply(content: string): ReactNode {
  const lines = content.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let para: string[] = [];
  let list: string[] = [];

  const flushPara = () => {
    if (!para.length) return;
    const idx = blocks.length;
    blocks.push(
      <p key={`p-${idx}`} className="acc-md-p">
        {para.map((line, i) => (
          <Fragment key={i}>
            {i > 0 && <br />}
            {renderInline(line, `p-${idx}-${i}`)}
          </Fragment>
        ))}
      </p>,
    );
    para = [];
  };

  const flushList = () => {
    if (!list.length) return;
    const idx = blocks.length;
    blocks.push(
      <ul key={`ul-${idx}`} className="acc-md-list">
        {list.map((item, i) => (
          <li key={i}>{renderInline(item, `li-${idx}-${i}`)}</li>
        ))}
      </ul>,
    );
    list = [];
  };

  for (const line of lines) {
    const bullet = /^\s*-\s+(.+)$/.exec(line);
    if (bullet) {
      flushPara();
      list.push(bullet[1]);
    } else if (!line.trim()) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara();
  flushList();
  return blocks.length ? blocks : content;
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
  const { vi, liveSession, setUser: setAppUser } = app;
  const viRef = useRef(vi);
  viRef.current = vi;
  const t = useT();
  const toast = useToast();

  // #chat hands Mina a dock: the same panel then fills the page beside the rail.
  const docked = Boolean(mina.dock);
  const hidden = !docked && (graph.building || graph.exploring);
  const open = docked || (mina.isOpen && !hidden);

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
  const [confirmAdult, setConfirmAdult] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [dismissedKinds, setDismissedKinds] = useState<Set<string>>(() => new Set());
  const [menuOpen, setMenuOpen] = useState(false);
  const [activeView, setActiveView] = useState<"chat" | "story" | "achievements">("chat");
  const [storySceneId, setStorySceneId] = useState<string | null>(null);
  const { items: unlockedNotices, show: handleUnlocked, clear: clearUnlocked, hold: noticeHold } = useUnlockNotices();
  const menuWrap = useRef<HTMLDivElement>(null);
  const backBtn = useRef<HTMLButtonElement>(null);

  const alive = useRef(true);
  const sending = useRef(false);
  const epoch = useRef(0);
  const lastSession = useRef(app.session);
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

  // The topic a screen opened Mina with; minimising keeps it.
  const ctx: MinaContext = mina.context;
  const courseId = ctx.courseId ?? app.course?.id;
  const activeNodeTitle = ctx.nodeId ? ctx.topic : undefined;

  const user = profile ?? app.user;
  const userRef = useRef<User | null>(user);
  userRef.current = user;
  const lang: Language = vi ? "vi" : "en";
  const access = girlfriendAccess(user, status);
  const activeMode = activeModeOf(user, access);
  const isOff = activeMode === "off";
  const limitReached = Boolean(status?.daily_limit_reached);
  const ready = started && !loading && !loadError && profile !== null;
  const canSend = ready && !isOff && !limitReached;
  const modes = modeOptions(vi, access);

  const { suggestion, dismiss: dismissSuggestion } = useStudySuggestion(courseId, vi);

  const loadStatus = useCallback(async () => {
    try {
      const s = await call<CompanionStatus>("/ai/status");
      if (alive.current) setStatus(s);
    } catch {
      /* optional: chat works without it */
    }
  }, []);

  const checkAchievements = useCallback(
    async (expectedSession: number) => {
      try {
        const res = await call<AchievementsPayload>("/ai/companion/achievements");
        if (!alive.current || liveSession() !== expectedSession) return;
        if (res?.newly_unlocked?.length) {
          const ids = new Set(res.newly_unlocked);
          const notices = res.items
            .filter((item) => ids.has(item.id))
            .map((item) => ({ id: item.id, title: item.title, description: item.description }));
          if (notices.length > 0) handleUnlocked(notices);
        }
      } catch {
        /* optional: chat keeps working if achievements endpoint is unavailable */
      }
    },
    [liveSession, handleUnlocked],
  );

  const load = useCallback(async () => {
    const loadSession = liveSession();
    setLoading(true);
    setLoadError("");
    try {
      const me = await call<User>("/me");
      const history = me.companion_mode !== "off" ? await call<Message[]>("/ai/messages") : [];
      if (!alive.current || liveSession() !== loadSession) return;
      epoch.current += 1;
      setProfile(me);
      setMessages(history);
      if (me.companion_mode !== "off") void loadStatus();
    } catch (e) {
      if (alive.current && liveSession() === loadSession)
        setLoadError(errorMessage(e, viRef.current ? "Không mở được cuộc trò chuyện với Mina." : "Couldn't open Mina's chat."));
    } finally {
      if (alive.current && liveSession() === loadSession) setLoading(false);
    }
  }, [liveSession, loadStatus]);

  // Load the conversation the first time Mina opens, not in the background.
  useEffect(() => {
    if (open && !started) setStarted(true);
  }, [open, started]);
  useEffect(() => {
    if (started) void load();
  }, [started, load]);

  // Session switch (sign-out / different learner): drop all in-memory messages, cards and notices.
  useEffect(() => {
    if (lastSession.current === app.session) return;
    lastSession.current = app.session;
    epoch.current += 1;
    setProfile(null);
    setStatus(null);
    setMessages([]);
    setOutgoing(null);
    setDraft("");
    setError("");
    setNotice("");
    setConfirmClear(false);
    setActiveView("chat");
    setStorySceneId(null);
    clearUnlocked();
    if (started) void load();
  }, [app.session, started, load]);

  useEffect(() => {
    if (isOff && activeView !== "chat") {
      setActiveView("chat");
      setStorySceneId(null);
    }
  }, [isOff, activeView]);

  const prevView = useRef(activeView);
  useEffect(() => {
    if (activeView !== "chat" && prevView.current !== activeView) {
      backBtn.current?.focus({ preventScroll: true });
    } else if (activeView === "chat" && prevView.current !== "chat" && open) {
      input.current?.focus({ preventScroll: true });
    }
    prevView.current = activeView;
  }, [activeView, open]);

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

  const applyProposedAction = useCallback(
    async (action: CompanionAction) => {
      const applySession = liveSession();
      const result = await applyCompanionAction(action, (path, method, payload) =>
        call(path, {
          method,
          ...(payload !== undefined ? { body: JSON.stringify(payload) } : {}),
        }),
      );
      if (!alive.current || liveSession() !== applySession) return;
      if (result.updatedUser) {
        const current = userRef.current;
        const merged: User = {
          ...(current ?? {}),
          ...result.updatedUser,
          girlfriend_access:
            result.updatedUser.girlfriend_access ?? current?.girlfriend_access,
        };
        setProfile(merged);
        setAppUser(merged);
      }
      await loadStatus();
    },
    [liveSession, setAppUser, loadStatus],
  );

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (!message || sending.current) return false;
      sending.current = true;
      setError("");
      setNotice("");
      const sentEpoch = epoch.current;
      const sentSession = liveSession();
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
        if (!alive.current || liveSession() !== sentSession) return true;
        if (epoch.current === sentEpoch) {
          const mine = r.safety_flag ? { ...sent, content: vi ? "[Đã lọc nội dung vì an toàn]" : "[Content filtered for safety]" } : sent;
          const replyMsg: Message = {
            id: uid(),
            role: "assistant",
            content: r.reply,
            ...(r.actions && r.actions.length > 0 ? { actions: r.actions } : {}),
          };
          setMessages((h) => [...h, mine, replyMsg]);
        }
        if (r.provider === "offline" && r.fallback_reason && r.fallback_reason !== "daily_limit_reached")
          setNotice(t("Mina's AI service is unavailable right now, so this reply comes from offline mode.", "Dịch vụ AI của Mina đang bận, câu trả lời này là bản ngoại tuyến."));
        void loadStatus();
        void checkAchievements(sentSession);
        return true;
      } catch (e) {
        if (alive.current && liveSession() === sentSession) {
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
    [liveSession, mood, activeMode, courseId, activeNodeTitle, vi, loadStatus, checkAchievements],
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
  // Switching between the small chat and #chat closes the ⋯ menu.
  useEffect(() => setMenuOpen(false), [docked]);
  // The ⋯ menu closes on a click outside it.
  useEffect(() => {
    if (!menuOpen) return;
    focusFirstMenuItem(menuWrap.current?.querySelector('[role="menu"]'));
    const away = (e: MouseEvent) => {
      if (!menuWrap.current?.contains(e.target as Node)) setMenuOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [menuOpen]);

  const expand = () => {
    if (!location.hash.startsWith("#chat")) mina.setChatFrom(location.hash || "#courses");
    navigate("chat");
  };
  const collapse = () => {
    const { courseId: c, nodeId, topic } = ctx;
    mina.open(c || nodeId || topic ? { courseId: c, nodeId, topic } : {});
    location.hash = mina.chatFrom;
  };
  const toggle = () => {
    if (mina.isOpen) return minimise();
    const { courseId: c, nodeId, topic } = ctx;
    mina.open(c || nodeId || topic ? { courseId: c, nodeId, topic } : {});
  };

  async function switchMode(next: ActiveMode | "off", adultConfirmed = false) {
    if (sending.current || modeBusy || next === activeMode) return;
    if (next === "girlfriend" && access === "confirm" && !adultConfirmed) {
      setConfirmAdult(true);
      return;
    }
    setModeBusy(true);
    setError("");
    setConfirmClear(false);
    try {
      const me = await saveCompanionMode(next, access, adultConfirmed);
      epoch.current += 1;
      if (!alive.current) return;
      setProfile(me);
      app.setUser(me);
      if (next === "off") {
        mina.close();
        toast(t("Mina is off. You can turn her back on any time in Settings.", "Đã tắt Mina. Bạn có thể bật lại bất cứ lúc nào trong Cài đặt."));
        const focusView = () => document.getElementById("view")?.focus({ preventScroll: true });
        focusView();
        requestAnimationFrame(() => {
          if (!document.activeElement || document.activeElement === document.body) focusView();
        });
      }
      setMessages(me.companion_mode !== "off" ? await call<Message[]>("/ai/messages") : []);
      if (me.companion_mode !== "off") void loadStatus();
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

  // The ⋯ menu: mode, mood and chat actions (Settings keeps personality and defaults).
  const menuItem = (label: string, run: () => void, opts: { checked?: boolean; disabled?: boolean } = {}) => (
    <button
      key={label}
      type="button"
      role={opts.checked === undefined ? "menuitem" : "menuitemradio"}
      aria-checked={opts.checked}
      disabled={opts.disabled}
      className={opts.checked ? "acc-menu-on" : undefined}
      onClick={() => {
        setMenuOpen(false);
        run();
      }}
    >
      <span>{label}</span>
      {opts.checked && <span aria-hidden="true">✓</span>}
    </button>
  );
  const options = ready && (
    <div className="more" ref={menuWrap}>
      <button
        type="button"
        className="icon-btn"
        aria-label={t("Chat options", "Tùy chọn trò chuyện")}
        title={t("Chat options", "Tùy chọn trò chuyện")}
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        onClick={() => setMenuOpen((o) => !o)}
      >
        ⋯
      </button>
      <div className="menu acc-menu" role="menu" aria-label={t("Chat options", "Tùy chọn trò chuyện")} hidden={!menuOpen}
        onKeyDown={moveMenuFocus}>
        {status && !isOff && <p className="faint mono acc-menu-meta">{minutesLeft} {t("min left today", "phút còn lại hôm nay")}</p>}
        {!isOff && (
          <div role="group" aria-label={t("Mina mode", "Chế độ của Mina")}>
            {modes.map((m) => menuItem(m.id === "girlfriend" ? `${m.label} · ${m.sub}` : m.label, () => void switchMode(m.id), { checked: activeMode === m.id, disabled: modeBusy || Boolean(outgoing) }))}
          </div>
        )}
        {!isOff && (
          <div role="group" aria-label={t("Your mood", "Tâm trạng của bạn")}>
            {MOODS.map((m) => menuItem(`${t("Mood", "Tâm trạng")}: ${vi ? m.vi : m.label}`, () => chooseMood(m.id), { checked: mood === m.id }))}
          </div>
        )}
        <div role="group">
          {!isOff && menuItem(t("Clear conversation", "Xóa cuộc trò chuyện"), () => setConfirmClear(true), { disabled: !messages.length })}
          {!isOff && menuItem(t("Turn off Mina", "Tắt Mina"), () => void switchMode("off"), { disabled: modeBusy || Boolean(outgoing) })}
        </div>
      </div>
    </div>
  );

  const openStory = (sceneId: string | null = null) => {
    setMenuOpen(false);
    setStorySceneId(sceneId);
    setActiveView("story");
  };
  const toggleView = (view: "story" | "achievements") => {
    setMenuOpen(false);
    setStorySceneId(null);
    setActiveView((current) => (current === view ? "chat" : view));
  };

  const panel = (
    <section
      className="mina acc-mina"
      id="mina-panel"
      aria-label="Mina"
      data-docked={docked}
      data-view={activeView}
      hidden={!open}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || e.defaultPrevented) return;
        if (menuOpen) {
          e.stopPropagation();
          // The menu hides with focus inside it: give focus back to the ⋯ button.
          if (menuWrap.current?.contains(document.activeElement)) {
            menuWrap.current.querySelector<HTMLElement>(".icon-btn")?.focus();
          }
          setMenuOpen(false);
          return;
        }
        if (activeView !== "chat") {
          e.stopPropagation();
          e.preventDefault();
          setActiveView("chat");
          return;
        }
        if (!docked) {
          e.stopPropagation();
          minimise();
        }
      }}
    >
      {/* Mina leans on the panel's top edge; on #chat she sits above the scenes instead. */}
      <aside className="acc-mina-side" aria-hidden={!docked || undefined}>
        <MinaSprite typing={Boolean(outgoing)} mood={mood} />
        {docked && ready && !isOff && scenes.length > 0 && (
          <div className="acc-scenes">
            <div className="row between" style={{ marginBottom: 8 }}>
              <span className="kicker">{t("Hangouts", "Điểm hẹn")}</span>
              <span className="faint mono" style={{ fontSize: 10.5 }}>
                {status!.unlocks.unlocked_count}/{status!.unlocks.total_scenes}
              </span>
            </div>
            <div className="scenes">
              {scenes.map((s) =>
                s.unlocked ? (
                  <button
                    key={s.id}
                    type="button"
                    className="scene open acc-scene-btn"
                    title={s.description}
                    onClick={() => openStory(s.id)}
                  >
                    <b>{s.title}</b>
                    <span className="faint">{t("Unlocked", "Đã mở")}</span>
                  </button>
                ) : (
                  <div key={s.id} className={`scene ${s === nextScene ? "next" : "lock"}`} title={s.description}>
                    <b>{s.title}</b>
                    {s === nextScene ? (
                      <span className="muted">
                        {status!.unlocks.next_unlock_nodes_remaining} {t("stages to go", "chặng nữa")}
                      </span>
                    ) : (
                      <span>{s.description}</span>
                    )}
                  </div>
                ),
              )}
            </div>
          </div>
        )}
      </aside>

      <div className="acc-mina-bar">
        {docked && (
          <div className="acc-mina-title">
            <h3>Mina</h3>
            <div className="faint mono acc-mina-sub">
              {t("AI study companion", "Bạn đồng hành học tập AI")} · {modeName}
            </div>
          </div>
        )}
        {!isOff && (
          <div className="acc-mina-tabs">
            <button
              type="button"
              className="btn sm ghost acc-mina-nav-btn"
              aria-pressed={activeView === "story"}
              onClick={() => toggleView("story")}
            >
              {t("Story", "Câu chuyện")}
            </button>
            <button
              type="button"
              className="btn sm ghost acc-mina-nav-btn"
              aria-pressed={activeView === "achievements"}
              onClick={() => toggleView("achievements")}
            >
              {t("Achievements", "Thành tựu")}
            </button>
          </div>
        )}
        <div className="acc-mina-controls">
          {options}
          <button
            type="button"
            className="icon-btn"
            aria-label={docked ? t("Back to the small chat", "Thu về khung nhỏ") : t("Full screen", "Mở toàn màn hình")}
            title={docked ? t("Back to the small chat", "Thu về khung nhỏ") : t("Full screen", "Mở toàn màn hình")}
            onClick={docked ? collapse : expand}
          >
            {docked ? "⤡" : "⤢"}
          </button>
          {!docked && (
            <button type="button" className="icon-btn" aria-label={t("Minimise Mina", "Thu nhỏ Mina")} title={t("Minimise", "Thu nhỏ")} onClick={minimise}>
              −
            </button>
          )}
        </div>
      </div>

      {started && (
        <div className="acc-mina-stage">
          {unlockedNotices.length > 0 && (
            <div className="acc-ach-notice" {...noticeHold} role="status" aria-live="polite">
              <span>
                {t("Achievement unlocked: ", "Thành tựu mới: ")}
                <strong>{unlockedNotices.map((item) => item.title).join(", ")}</strong>
              </span>
              <button
                type="button"
                className="icon-btn acc-ach-dismiss"
                aria-label={t("Dismiss achievement notice", "Đóng thông báo thành tựu")}
                onClick={() => clearUnlocked()}
              >
                ✕
              </button>
            </div>
          )}

          {activeView !== "chat" && (
            <div className="acc-mina-subview">
              <div className="acc-mina-subview-bar">
                <button
                  ref={backBtn}
                  type="button"
                  className="btn sm ghost acc-mina-back"
                  onClick={() => setActiveView("chat")}
                >
                  ← {t("Back to chat", "Quay lại trò chuyện")}
                </button>
              </div>
              {activeView === "story" ? (
                <MinaStory
                  k12={app.k12}
                  language={lang}
                  initialSceneId={storySceneId}
                  onUnlocked={handleUnlocked}
                />
              ) : (
                <MinaAchievements
                  k12={app.k12}
                  language={lang}
                  onUnlocked={handleUnlocked}
                />
              )}
            </div>
          )}

          <div className="mina-body acc-mina-body" ref={body} hidden={activeView !== "chat"}>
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
                {(() => {
                  const route = ctaRoute(visibleTrigger.cta_page);
                  if (!route) return null;
                  const label = PAGE_LABELS[route]?.[vi ? "vi" : "en"] ?? visibleTrigger.cta_page;
                  return (
                    <button type="button" className="btn sm" onClick={() => navigate(route)}>
                      {t("Open", "Mở")} {label}
                    </button>
                  );
                })()}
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
                    {STARTERS[activeMode][vi ? "vi" : "en"].map((p) => (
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
                {m.role === "assistant" ? formatAssistantReply(m.content) : m.content}
                {m.role === "assistant" && m.actions && m.actions.length > 0 && (
                  <div className="mina-action-cards">
                    {m.actions.map((action, index) => (
                      <MinaActionCard
                        key={`${m.id}-action-${index}`}
                        action={action}
                        language={cardLanguageFor(user, action)}
                        onApply={applyProposedAction}
                      />
                    ))}
                  </div>
                )}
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
          {error && <Alert tone="red">{error}</Alert>}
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
          {app.k12 && ready && !isOff && (
            <p className="faint acc-mina-note">
              {t("High-school accounts can use Buddy or Mentor mode.", "Tài khoản phổ thông dùng được chế độ Bạn học hoặc Người hướng dẫn.")}
            </p>
          )}
          </div>
        </div>
      )}

      {ready && !isOff && (
        <form className="row acc-compose" hidden={activeView !== "chat"} onSubmit={(e) => void submit(e)}>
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
        <span>{t("Mina is an AI", "Mina là AI")}</span>
      </div>
    </section>
  );

  const adultCopy = adultConfirmCopy(vi);

  return (
    <>
      {!hidden && !open && (
        <MinaSprite onOpen={toggle} panelLauncher={launcher} k12={vi} hasSuggestion={Boolean(suggestion) && !open} />
      )}
      {docked && mina.dock ? createPortal(panel, mina.dock) : panel}
      {confirmAdult && (
        <Modal title={adultCopy.title} onClose={() => setConfirmAdult(false)}>
          <div className="stack">
            <div>
              <h3>{adultCopy.title}</h3>
              <p className="muted" style={{ fontSize: 13, margin: "4px 0 0" }}>
                {adultCopy.body}
              </p>
            </div>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              {/* Cancel comes first, so the dialog opens with focus on the safe choice. */}
              <Button variant="ghost" onClick={() => setConfirmAdult(false)}>
                {adultCopy.cancel}
              </Button>
              <Button
                disabled={modeBusy || Boolean(outgoing)}
                onClick={() => {
                  setConfirmAdult(false);
                  void switchMode("girlfriend", true);
                }}
              >
                {adultCopy.confirm}
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
