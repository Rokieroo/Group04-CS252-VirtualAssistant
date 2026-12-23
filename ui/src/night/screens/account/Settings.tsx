import { useEffect, useRef, useState } from "react";
import { uiLanguage, type CompanionMode, type Language, type Personality, type User } from "../../../api";
import { errorMessage } from "../../../api/backend";
import { useApp, useT } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { useCrumb } from "../../shell/Shell";
import { SignOutButton } from "../../shell/SignOutButton";
import { Alert, Button, Card, Head, Kicker, Seg, Skeleton, ThemeIcon, useToast } from "../../ui/kit";
import "./account.css";
import { ACCENTS, THEMES, accentSwatch, setAccent, setThemeMode, useAccent, useThemeMode } from "../../theme/theme";
import { ConfirmAdultModal } from "./ConfirmAdultModal";
import {
  girlfriendAccess,
  modeOptions,
  MOODS,
  PERSONALITIES,
  readMood,
  saveCompanionMode,
  saveLanguage,
  saveMood,
  savePersonality,
  type ActiveMode,
  type Mood,
} from "./companion";
import "./preview";
import { fitsDailyLimit, loadPreferences, readStudyTime, roundHours, savePreferences, saveStudyTime, StudyTimeStorageError, type StudyTime } from "./studyTime";

/** #settings: study time, Mina, appearance and account (#419, #341). */
export default function Settings() {
  const app = useApp();
  const { vi, user } = app;
  const t = useT();
  const toast = useToast();
  useCrumb([t("Settings", "Cài đặt")]);

  const prefs = useAsync(() => loadPreferences(), []);
  const [time, setTime] = useState<StudyTime>(() => readStudyTime());
  const [timeDirty, setTimeDirty] = useState(false);
  const [timeBusy, setTimeBusy] = useState(false);
  const [timeError, setTimeError] = useState("");
  const timeFits = fitsDailyLimit(time);
  const [reminderBusy, setReminderBusy] = useState(false);
  const [reminderError, setReminderError] = useState("");

  // Take the saved budget once it loads, unless the learner already moved a slider.
  const dirtyRef = useRef(false);
  const markDirty = (dirty: boolean) => {
    dirtyRef.current = dirty;
    setTimeDirty(dirty);
  };
  useEffect(() => {
    if (prefs.data && !dirtyRef.current) setTime(readStudyTime(prefs.data));
  }, [prefs.data]);
  // The sliders as last rendered, to tell whether the learner moved one while a save was pending.
  const timeRef = useRef(time);
  timeRef.current = time;

  async function saveTime() {
    const snapshot = time;
    setTimeBusy(true);
    setTimeError("");
    try {
      const saved = await saveStudyTime(snapshot);
      // A newer edit stays unsaved (and Save stays on) unless it is back at the saved values.
      const current = timeRef.current;
      if (current.weeklyHours === snapshot.weeklyHours && current.dailyHours === snapshot.dailyHours) markDirty(false);
      if (saved.prefs) {
        const echoed = saved.prefs;
        prefs.setData((d) => ({ ...(d ?? { guide_enabled: true, weekly_reminder: true }), ...echoed }));
      }
      toast(
        saved.where === "account"
          ? t("Study time saved.", "Đã lưu thời gian học.")
          : t("Study time saved on this device only. Your account can't store it yet.", "Đã lưu thời gian học trên thiết bị này. Tài khoản chưa lưu được mục này."),
      );
    } catch (e) {
      setTimeError(
        e instanceof StudyTimeStorageError
          ? t("This browser couldn't store your study time. Check that site storage is allowed, then try again.", "Trình duyệt không lưu được thời gian học. Hãy cho phép lưu trữ trang web rồi thử lại.")
          : errorMessage(e, t("Couldn't save your study time. Try again.", "Chưa lưu được thời gian học. Thử lại nhé.")),
      );
    } finally {
      setTimeBusy(false);
    }
  }

  async function toggleReminder() {
    const current = prefs.data;
    if (!current) return;
    setReminderBusy(true);
    setReminderError("");
    const next = !current.weekly_reminder;
    prefs.setData({ ...current, weekly_reminder: next });
    try {
      const saved = await savePreferences({ weekly_reminder: next });
      prefs.setData({ ...current, ...saved });
    } catch (e) {
      prefs.setData(current);
      setReminderError(errorMessage(e, t("Couldn't save the reminder setting.", "Chưa lưu được lời nhắc.")));
    } finally {
      setReminderBusy(false);
    }
  }

  // ---- Mina ----
  const access = girlfriendAccess(user);
  const rawMode: CompanionMode = user?.companion_mode ?? "buddy";
  const mode: CompanionMode = rawMode === "girlfriend" && access !== "available" ? "buddy" : rawMode;
  const [lastMode, setLastMode] = useState<ActiveMode>(mode === "off" ? "buddy" : mode);
  const [minaBusy, setMinaBusy] = useState(false);
  const [minaError, setMinaError] = useState("");
  const [confirmAdult, setConfirmAdult] = useState(false);
  const [mood, setMood] = useState<Mood>(readMood);
  const modes = modeOptions(vi, access);

  // PATCH /me answers a UserOut without `girlfriend_access`: keep the profile's value so the
  // Girlfriend option (and the mode itself) don't vanish after any save.
  function keepProfile(saved: User): User {
    const merged: User = { ...(user ?? {}), ...saved, girlfriend_access: saved.girlfriend_access ?? user?.girlfriend_access };
    // The backend accepts companion_mode=girlfriend only once the adult is verified.
    if (saved.companion_mode === "girlfriend") merged.girlfriend_access = "available";
    return merged;
  }

  async function chooseMode(next: CompanionMode, adultConfirmed = false) {
    if (minaBusy || next === mode) return;
    if (next === "girlfriend" && access === "confirm" && !adultConfirmed) {
      setConfirmAdult(true);
      return;
    }
    setMinaBusy(true);
    setMinaError("");
    try {
      const saved = await saveCompanionMode(next, access, adultConfirmed);
      // Remember the mode being left, so turning Mina back on restores it.
      setLastMode(next === "off" ? (mode === "off" ? lastMode : (mode as ActiveMode)) : (next as ActiveMode));
      app.setUser(keepProfile(saved));
      toast(next === "off" ? t("Mina is off. Every study feature still works.", "Đã tắt Mina. Mọi tính năng học vẫn hoạt động.") : t("Mina updated.", "Đã cập nhật Mina."));
    } catch (e) {
      setMinaError(errorMessage(e, t("Couldn't update Mina's mode. Please try again.", "Chưa đổi được chế độ của Mina. Thử lại nhé.")));
    } finally {
      setMinaBusy(false);
    }
  }
  async function choosePersonality(next: Personality) {
    if (minaBusy || next === user?.personality) return;
    setMinaBusy(true);
    setMinaError("");
    try {
      app.setUser(keepProfile(await savePersonality(next)));
      toast(t("Personality saved.", "Đã lưu tính cách."));
    } catch (e) {
      setMinaError(errorMessage(e, t("Couldn't save. Select the personality again to retry.", "Chưa lưu được. Chọn lại để thử lại nhé.")));
    } finally {
      setMinaBusy(false);
    }
  }

  // ---- Language ----
  const [langBusy, setLangBusy] = useState(false);
  const [langError, setLangError] = useState("");
  async function chooseLanguage(next: Language) {
    if (langBusy || !user || next === uiLanguage(user)) return;
    setLangBusy(true);
    setLangError("");
    try {
      app.setUser(keepProfile(await saveLanguage(next)));
      // Said in the language just chosen: the page switches to it with this save.
      toast(next === "vi" ? "Đã chuyển sang tiếng Việt." : "Switched to English.");
    } catch (e) {
      setLangError(errorMessage(e, t("Couldn't change the language. Please try again.", "Chưa đổi được ngôn ngữ. Thử lại nhé.")));
    } finally {
      setLangBusy(false);
    }
  }

  // ---- Appearance ----
  const theme = useThemeMode();
  const accent = useAccent();

  const enabled = mode !== "off";
  const level = user?.account_level === "k12" ? t("High school", "Trung học phổ thông") : t("University", "Đại học");

  return (
    <div className="acc-settings">
      <Head title={t("Settings", "Cài đặt")} sub={t("Your time, your companion, your look.", "Thời gian, bạn đồng hành và giao diện của bạn.")} />
      <div className="grid acc-set">
        <div className="stack">
          <Card>
            <h2>{t("Study time", "Thời gian học")}</h2>
            {prefs.error && (
              <Alert tone="red" action={<Button sm onClick={() => void prefs.reload()}>{t("Retry", "Thử lại")}</Button>}>
                {t("Couldn't load your study preferences.", "Không tải được cài đặt học tập.")} {prefs.error}
              </Alert>
            )}
            <div className="set-row">
              <div>
                <b>{t("Free hours per week", "Số giờ rảnh mỗi tuần")}</b>
                <div className="muted acc-hint">{t("Pathly schedules stages only inside this budget.", "Pathly chỉ xếp lịch trong quỹ thời gian này.")}</div>
              </div>
              <label className="field">
                <span>
                  <b style={{ color: "var(--text)" }}>{time.weeklyHours} h</b>
                </span>
                <input
                  type="range"
                  min={2}
                  max={30}
                  step={1}
                  value={time.weeklyHours}
                  aria-label={t("Free hours per week", "Số giờ rảnh mỗi tuần")}
                  aria-describedby={timeFits ? undefined : "acc-time-conflict"}
                  onChange={(e) => {
                    setTime({ ...time, weeklyHours: Number(e.target.value) });
                    markDirty(true);
                  }}
                />
              </label>
            </div>
            <div className="set-row">
              <div>
                <b>{t("Most hours in one day", "Tối đa số giờ trong một ngày")}</b>
                <div className="muted acc-hint">{t("Prevents cramming before exams.", "Tránh học dồn trước kỳ thi.")}</div>
              </div>
              <label className="field">
                <span>
                  <b style={{ color: "var(--text)" }}>{time.dailyHours} h</b>
                </span>
                <input
                  type="range"
                  min={0.5}
                  max={8}
                  step={0.5}
                  value={time.dailyHours}
                  aria-label={t("Most hours in one day", "Tối đa số giờ trong một ngày")}
                  aria-describedby={timeFits ? undefined : "acc-time-conflict"}
                  onChange={(e) => {
                    setTime({ ...time, dailyHours: Number(e.target.value) });
                    markDirty(true);
                  }}
                />
              </label>
            </div>
            {!timeFits && (
              <p id="acc-time-conflict" className="acc-hint" style={{ color: "var(--red)", margin: "0 0 18px" }} role="alert">
                {t(
                  `At most ${roundHours(time.dailyHours)} h a day adds up to ${roundHours(7 * time.dailyHours)} h a week, less than the ${time.weeklyHours} h you chose. Lower the weekly hours or raise the daily limit.`,
                  `Tối đa ${roundHours(time.dailyHours)} giờ mỗi ngày thì một tuần chỉ được ${roundHours(7 * time.dailyHours)} giờ, ít hơn ${time.weeklyHours} giờ bạn chọn. Hãy giảm số giờ mỗi tuần hoặc tăng giới hạn mỗi ngày.`,
                )}
              </p>
            )}
            <div className="set-row">
              <div>
                <b>{t("Pick free slots on a calendar", "Chọn giờ rảnh trên lịch")}</b>
                <div className="muted acc-hint">{t("Instead of a weekly total.", "Thay cho tổng số giờ mỗi tuần.")}</div>
              </div>
              <Button sm href="#schedule/free-time">
                {t("Set free time", "Đặt giờ rảnh")}
              </Button>
            </div>
            <div className="set-row">
              <div>
                <b>{t("Sunday recap reminder", "Nhắc tổng kết Chủ nhật")}</b>
                {reminderError && <div className="acc-hint" style={{ color: "var(--red)" }} role="alert">{reminderError}</div>}
              </div>
              {prefs.loading && !prefs.data ? (
                <Skeleton height={26} />
              ) : (
                <button
                  type="button"
                  className="switch"
                  role="switch"
                  aria-checked={Boolean(prefs.data?.weekly_reminder)}
                  aria-label={t("Sunday recap reminder", "Nhắc tổng kết Chủ nhật")}
                  disabled={!prefs.data || reminderBusy}
                  onClick={() => void toggleReminder()}
                />
              )}
            </div>
            {timeError && <Alert tone="red">{timeError}</Alert>}
            <div className="row" style={{ justifyContent: "flex-end", marginTop: 8 }}>
              <Button variant="primary" sm disabled={!timeDirty || timeBusy || !timeFits} onClick={() => void saveTime()}>
                {timeBusy ? t("Saving…", "Đang lưu…") : t("Save study time", "Lưu thời gian học")}
              </Button>
            </div>
          </Card>

          <Card>
            <h2>Mina</h2>
            {minaError && <Alert tone="red">{minaError}</Alert>}
            <div className="set-row">
              <div>
                <b>{t("Companion", "Bạn đồng hành")}</b>
                <div className="muted acc-hint">{t("Turning Mina off keeps every study feature working.", "Tắt Mina thì mọi tính năng học vẫn hoạt động.")}</div>
              </div>
              <button
                type="button"
                className="switch"
                role="switch"
                aria-checked={enabled}
                aria-label={t("Mina on", "Bật Mina")}
                disabled={!user || minaBusy}
                onClick={() => void chooseMode(enabled ? "off" : lastMode)}
              />
            </div>
            {enabled && (
              <>
                <div className="set-row">
                  <div>
                    <b>{t("Mode", "Chế độ")}</b>
                    <div className="muted acc-hint">{modes.find((m) => m.id === mode)?.desc}</div>
                  </div>
                  <Seg
                    label={t("Mina's mode", "Chế độ của Mina")}
                    options={modes.map((m) => [m.id, m.id === "girlfriend" && access === "confirm" ? `${m.label} (18+)` : m.label] as const)}
                    value={mode as ActiveMode}
                    onChange={(v) => void chooseMode(v)}
                  />
                </div>
                <div className="set-row">
                  <div>
                    <b>{t("Personality", "Tính cách")}</b>
                    <div className="muted acc-hint">
                      {(() => {
                        const p = PERSONALITIES.find((x) => x.id === user?.personality);
                        return p ? t(p.desc, p.descVi) : "";
                      })()}
                    </div>
                  </div>
                  <Seg
                    label={t("Mina's personality", "Tính cách của Mina")}
                    options={PERSONALITIES.map((p) => [p.id, t(p.label, p.vi)] as const)}
                    value={(user?.personality ?? "warm") as Personality}
                    onChange={(v) => void choosePersonality(v)}
                  />
                </div>
                <div className="set-row">
                  <div>
                    <b>{t("Default mood", "Tâm trạng mặc định")}</b>
                    <div className="muted acc-hint">{t("Mina adjusts her tone to it. You can change it in the chat.", "Mina điều chỉnh giọng theo tâm trạng. Có thể đổi trong khung chat.")}</div>
                  </div>
                  <div className="row" style={{ gap: 6, justifySelf: "end" }} role="group" aria-label={t("Mood", "Tâm trạng")}>
                    {MOODS.map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        className="chip acc-chip"
                        aria-pressed={mood === m.id}
                        onClick={() => {
                          setMood(m.id);
                          saveMood(m.id);
                        }}
                      >
                        {t(m.label, m.vi)}
                      </button>
                    ))}
                  </div>
                </div>
              </>
            )}
          </Card>

          <Card>
            <h2>{t("Account", "Tài khoản")}</h2>
            {user ? (
              <dl className="acc-dl">
                <dt>{t("Name", "Tên")}</dt>
                <dd>{user.name}</dd>
                <dt>Email</dt>
                <dd>{user.email}</dd>
                <dt>{t("Level", "Cấp học")}</dt>
                <dd>{level}</dd>
              </dl>
            ) : (
              <Skeleton height={80} />
            )}
            <div className="set-row" style={{ marginTop: 10 }}>
              <div>
                <b>{t("Language", "Ngôn ngữ")}</b>
                <div className="muted acc-hint">{t("For the whole app and for what Mina writes.", "Cho toàn bộ ứng dụng và lời Mina viết.")}</div>
                {langError && <div className="acc-hint" style={{ color: "var(--red)" }} role="alert">{langError}</div>}
              </div>
              {user ? (
                <Seg
                  label={t("Language", "Ngôn ngữ")}
                  options={[["vi", "Tiếng Việt"], ["en", "English"]] as const}
                  value={uiLanguage(user)}
                  onChange={(v) => void chooseLanguage(v)}
                />
              ) : (
                <Skeleton height={26} />
              )}
            </div>
            <div className="set-row">
              <div>
                <b>{t("Sign out", "Đăng xuất")}</b>
                <div className="muted acc-hint">
                  {app.mode === "preview"
                    ? t("Unavailable in the preview: there is no account to sign out of.", "Không dùng được trong bản xem trước vì chưa có tài khoản thật.")
                    : t("You can sign back in any time.", "Bạn có thể đăng nhập lại bất cứ lúc nào.")}
                </div>
              </div>
              <SignOutButton variant="danger" disabled={app.mode === "preview"} />
            </div>
          </Card>
        </div>

        <Card className="acc-side">
          <Kicker>{t("Appearance", "Giao diện")}</Kicker>
          <div className="stack" style={{ marginTop: 12 }}>
            <div className="kicker">{t("Theme", "Chủ đề")}</div>
            <div className="acc-themes" role="group" aria-label={t("Theme", "Chủ đề")}>
              {THEMES.map((option) => (
                <button
                  key={option.id}
                  type="button"
                  className="acc-theme-btn"
                  aria-pressed={theme === option.id}
                  onClick={() => setThemeMode(option.id)}
                >
                  <b>
                    <ThemeIcon mode={option.id} />
                    {t(option.label, option.vi)}
                  </b>
                  <small>{t(option.desc, option.descVi)}</small>
                </button>
              ))}
            </div>
            <div className="kicker" style={{ marginTop: 6 }}>
              {t("Accent", "Màu nhấn")}
            </div>
            <div className="row" style={{ gap: 8 }} role="group" aria-label={t("Accent colour", "Màu nhấn")}>
              {ACCENTS.map((a) => (
                <button
                  key={a.id}
                  type="button"
                  className="swatch"
                  aria-pressed={accent === a.id}
                  aria-label={t(a.label, a.vi)}
                  title={t(a.label, a.vi)}
                  style={{ ["--sw" as string]: accentSwatch(a, theme) }}
                  onClick={() => setAccent(a.id)}
                />
              ))}
            </div>
          </div>
        </Card>
      </div>
      {confirmAdult && (
        <ConfirmAdultModal
          vi={vi}
          disabled={minaBusy}
          onCancel={() => setConfirmAdult(false)}
          onConfirm={() => {
            setConfirmAdult(false);
            void chooseMode("girlfriend", true);
          }}
        />
      )}
    </div>
  );
}
