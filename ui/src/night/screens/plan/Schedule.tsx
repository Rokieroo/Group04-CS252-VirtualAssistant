import "./preview";
import "./plan.css";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import type { Entry, PlanRequest, Plan, Task } from "../../../api";
import { errorMessage } from "../../../api/backend";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { useMina } from "../../shell/mina";
import { Alert, Bar, Button, Chip, Empty, Head, IconButton, Modal, Seg, Skeleton, useToast } from "../../ui/kit";
import {
  addTask,
  checkIn,
  editTask,
  fetchToday,
  loadProgress,
  loadSchedule,
  loadWeekly,
  markRead,
  overall,
  replan,
  type Activity,
  type ScheduleSnapshot,
} from "./api";
import { loadPreferences, readStudyTime, type LearningPreferences } from "../account/studyTime";
import { useL, useNow, useOpenStage } from "./common";
import { addDays, dayLabel, fmtH, isoOf, localAfter, minutesBetween, mondayOf, parts, rangeLabel, stamp, weekDays } from "./when";

const H0 = 7;
const HOURS = 16;
const PX = 44;
export const MINA_PROMPT = "Nhờ Mina sắp xếp lại lịch học hôm nay.";

type Proposal = { request: PlanRequest; plan: Plan };
const overlaps = (a: { starts_at: string; ends_at: string }, b: { starts_at: string; ends_at: string }) =>
  Date.parse(a.starts_at) < Date.parse(b.ends_at) && Date.parse(b.starts_at) < Date.parse(a.ends_at);
const nowMinute = () => Math.floor(Date.now() / 60000) * 60000;
/** Same sessions: task and full interval for every entry, in order. */
const samePlan = (a: Plan, b: Plan) =>
  a.entries.length === b.entries.length &&
  a.entries.every((e, i) => e.task_id === b.entries[i].task_id && e.starts_at === b.entries[i].starts_at && e.ends_at === b.entries[i].ends_at);
/**
 * The next 7 days, capped by the study-time budget from Settings (readStudyTime): the account's
 * value once the server keeps it (#428), otherwise this device's copy.
 * PlanRequest.weekly_limit_minutes is in the backend schema but not yet in src/api's type.
 */
export function weekRequest(prefs?: LearningPreferences | null): PlanRequest & { weekly_limit_minutes: number } {
  const start = nowMinute();
  const budget = readStudyTime(prefs);
  return {
    starts_at: new Date(start).toISOString(),
    ends_at: new Date(start + 7 * 86_400_000).toISOString(),
    max_session_minutes: 60,
    daily_limit_minutes: Math.max(1, Math.min(1440, Math.round(budget.dailyHours * 60))),
    weekly_limit_minutes: Math.max(25, Math.min(10080, Math.round(budget.weeklyHours * 60))),
  };
}

/** Schedule (#340): today, the week/month calendar, progress, own tasks and replanning. */
export default function Schedule() {
  const L = useL();
  useCrumb([L("Schedule", "Lịch học")]);
  const { user, courses, course, k12 } = useApp();
  const mina = useMina();
  const toast = useToast();
  const tz = user?.timezone;
  const snap = useAsync(() => loadSchedule(), []);
  const today = useAsync(() => fetchToday(), []);
  const weekly = useAsync(() => loadWeekly(), []);
  const progress = useAsync(courses ? () => loadProgress(courses) : null, [courses]);
  // The Settings budget; a server without preferences leaves the device copy in charge.
  const prefs = useAsync(() => loadPreferences().catch(() => null), []);
  const budget = readStudyTime(prefs.data);
  const [view, setView] = useState<"week" | "month">("week");
  const now = useNow();
  const todayKey = parts(now, tz).key;
  // Weeks from this week, not a fixed Monday: the learner's timezone arrives with /me after the
  // first render, and "this week" moves on at midnight while the page stays open.
  const [weekOffset, setWeekOffset] = useState(0);
  const monday = addDays(mondayOf(todayKey), 7 * weekOffset);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  // The backend rebuilds the plan from the current tasks when it commits, so a proposal made
  // before a task changed no longer shows what accepting would save.
  const taskRev = useRef(0);
  const tasksChanged = () => {
    taskRev.current += 1;
    setProposal(null);
  };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [taskForm, setTaskForm] = useState<Task | "new" | null>(null);
  const [checking, setChecking] = useState<Entry | null>(null);

  const data = snap.data;
  const taskName = (id: string) => data?.tasks.find((t) => t.id === id)?.title || L("Archived task", "Nhiệm vụ đã lưu trữ");
  const reloadAll = () => {
    snap.reload();
    today.reload();
    weekly.reload();
  };
  async function act(fn: () => Promise<unknown>, message?: string) {
    setBusy(true);
    setError("");
    try {
      await fn();
      if (message) toast(message);
    } catch (e) {
      setError(errorMessage(e, L("The request failed.", "Yêu cầu thất bại.")));
    } finally {
      setBusy(false);
    }
  }
  const preview = () =>
    act(async () => {
      const request = weekRequest(prefs.data);
      const rev = taskRev.current;
      const plan = await replan(request);
      if (rev !== taskRev.current) throw new Error(L("Your tasks changed. Propose a new plan again.", "Nhiệm vụ của bạn đã thay đổi. Hãy đề xuất lại kế hoạch."));
      setProposal({ request, plan });
    });
  const accept = () =>
    act(async () => {
      if (!proposal) return;
      const rev = taskRev.current;
      if (Date.parse(proposal.request.starts_at) < nowMinute()) {
        const request = { ...proposal.request, starts_at: new Date(nowMinute()).toISOString() };
        const plan = await replan(request);
        if (rev !== taskRev.current) throw new Error(L("Your tasks changed. Propose a new plan again.", "Nhiệm vụ của bạn đã thay đổi. Hãy đề xuất lại kế hoạch."));
        if (!samePlan(plan, proposal.plan)) {
          setProposal({ request, plan });
          throw new Error(L("Time has advanced. Review the refreshed plan before saving.", "Thời gian đã trôi qua. Hãy xem lại kế hoạch mới trước khi lưu."));
        }
        await replan(request, true);
      } else await replan(proposal.request, true);
      setProposal(null);
      reloadAll();
    }, L("New plan saved to your calendar.", "Đã lưu kế hoạch mới vào lịch."));

  const missed = (data?.entries ?? []).filter((e) => e.status === "missed" && Date.parse(e.starts_at) > now - 7 * 86_400_000);
  const expired = (data?.entries ?? []).filter((e) => e.status === "planned" && Date.parse(e.ends_at) < now);
  const behind = missed.length + expired.length;
  const conflicts = useMemo(() => {
    if (!data) return [];
    return data.entries
      .filter((e) => e.status === "planned" && Date.parse(e.ends_at) > now)
      .flatMap((e) => data.blocks.filter((b) => overlaps(e, b)).map((b) => ({ entry: e, block: b })));
  }, [data, now]);
  const week = weekDays(monday);
  const freeMinutes = (data?.windows ?? [])
    .filter((w) => week.includes(parts(w.starts_at, tz).key))
    .reduce((n, w) => n + Math.max(0, minutesBetween(w.starts_at, w.ends_at)), 0)
    // No free windows this week yet: show the budget set in Settings instead of 0.
    || budget.weeklyHours * 60;

  const askMina = () => mina.open({ topic: "Schedule", prompt: MINA_PROMPT, courseId: course?.id });

  return (
    <>
      <Head
        title={L("Schedule", "Lịch học")}
        sub={L("Stages placed into your free time, around classes.", "Các bước học được xếp vào thời gian rảnh, quanh giờ lên lớp.")}
        actions={
          <>
            <Seg
              tabs
              label={L("Calendar view", "Kiểu lịch")}
              value={view}
              onChange={setView}
              options={[
                ["week", L("Week", "Tuần")],
                ["month", L("Month", "Tháng")],
              ]}
            />
            <Button href={href("settings")}>
              {L("Free time", "Thời gian rảnh")}: {Math.round((freeMinutes / 60) * 10) / 10} h/{L("week", "tuần")}
            </Button>
            <Button onClick={askMina}>{L("Ask Mina to rearrange", "Nhờ Mina sắp xếp lại")}</Button>
          </>
        }
      />
      {error && (
        <Alert tone="red" action={<Button sm onClick={() => setError("")}>{L("Dismiss", "Đóng")}</Button>}>
          {error}
        </Alert>
      )}
      {snap.error && (
        <Alert tone="red" action={<Button sm onClick={snap.reload}>{L("Retry", "Thử lại")}</Button>}>
          {snap.error}
        </Alert>
      )}
      {proposal ? (
        <ProposalAlert proposal={proposal} taskName={taskName} tz={tz} busy={busy} onAccept={accept} onKeep={() => { setProposal(null); toast(L("Kept your current plan.", "Đã giữ kế hoạch hiện tại.")); }} />
      ) : behind > 0 ? (
        <div className="alert lav pl-alert" role="status">
          <span aria-hidden="true">↻</span>
          <div style={{ flex: 1 }}>
            <b>{L(`You missed ${behind} session${behind === 1 ? "" : "s"}.`, `Bạn đã lỡ ${behind} phiên học.`)}</b>{" "}
            {L("Pathly can move them into your next free time. Nothing else moves until you accept.", "Pathly có thể dời chúng sang thời gian rảnh tiếp theo. Không có gì thay đổi cho đến khi bạn đồng ý.")}
          </div>
          <Button sm variant="primary" disabled={busy} onClick={() => void preview()}>
            {L("Propose a new plan", "Đề xuất kế hoạch mới")}
          </Button>
        </div>
      ) : null}
      {conflicts.length > 0 && (
        <Alert tone="red" action={<Button sm variant="primary" disabled={busy} onClick={() => void preview()}>{L("Find a new time", "Tìm giờ khác")}</Button>}>
          {conflicts.slice(0, 2).map(({ entry, block }) => (
            <div key={entry.id + block.id}>
              <b>
                {taskName(entry.task_id)} ({stamp(entry.starts_at, tz, k12)})
              </b>{" "}
              {L(`overlaps “${block.title}”.`, `trùng với “${block.title}”.`)}
            </div>
          ))}
        </Alert>
      )}
      <TodayStrip day={today} />
      <Notifications snap={data} onRead={(id) => void act(async () => { await markRead(id); snap.reload(); })} />
      {!data ? (
        !snap.error && (
          <div role="status" aria-label={L("Loading Schedule…", "Đang tải lịch học…")}>
            <Skeleton height={360} />
          </div>
        )
      ) : view === "week" ? (
        <>
          <div className="row between" style={{ marginBottom: 10 }}>
            <div className="row">
              <IconButton label={L("Previous week", "Tuần trước")} onClick={() => setWeekOffset((n) => n - 1)}>
                ‹
              </IconButton>
              <b>{rangeLabel(week[0], week[6], k12)}</b>
              <IconButton label={L("Next week", "Tuần sau")} onClick={() => setWeekOffset((n) => n + 1)}>
                ›
              </IconButton>
              {weekOffset !== 0 && (
                <Button sm variant="ghost" onClick={() => setWeekOffset(0)}>
                  {L("This week", "Tuần này")}
                </Button>
              )}
            </div>
            <span className="faint mono" style={{ fontSize: 11 }}>
              {L("Select a session to check in · hatched = free time", "Chọn một phiên để điểm danh · vùng gạch = thời gian rảnh")}
            </span>
          </div>
          <WeekCalendar days={week} todayKey={todayKey} nowMs={now} data={data} proposal={proposal} taskName={taskName} onPick={setChecking} />
        </>
      ) : (
        <MonthCalendar todayKey={todayKey} data={data} taskName={taskName} />
      )}
      <div className="grid g2" style={{ marginTop: 16 }}>
        <ProgressCard rows={progress} focus={course?.id} />
        <WeeklyCard weekly={weekly} />
      </div>
      {data && (
        <TasksCard
          tasks={data.tasks}
          tz={tz}
          busy={busy}
          onAdd={() => setTaskForm("new")}
          onEdit={setTaskForm}
          onPlan={() => void preview()}
          onToggle={(t) =>
            void act(async () => {
              await editTask(t.id, { status: t.status === "cancelled" ? "pending" : "cancelled" });
              tasksChanged();
              snap.reload();
            }, L("Task status updated.", "Đã cập nhật nhiệm vụ."))
          }
        />
      )}
      {taskForm && data && (
        <TaskModal
          task={taskForm === "new" ? null : taskForm}
          goals={data.goals}
          onClose={() => setTaskForm(null)}
          onSaved={(msg) => {
            tasksChanged();
            setTaskForm(null);
            toast(msg);
            snap.reload();
          }}
        />
      )}
      {checking && (
        <CheckInModal
          entry={checking}
          title={taskName(checking.task_id)}
          tz={tz}
          onClose={() => setChecking(null)}
          onDone={(msg) => {
            // A check-in moves the task's completed minutes, which the plan is built from.
            tasksChanged();
            setChecking(null);
            toast(msg);
            reloadAll();
          }}
        />
      )}
    </>
  );
}

function ProposalAlert({ proposal, taskName, tz, busy, onAccept, onKeep }: { proposal: Proposal; taskName: (id: string) => string; tz?: string; busy: boolean; onAccept: () => void; onKeep: () => void }) {
  const L = useL();
  const { k12 } = useApp();
  const { plan } = proposal;
  return (
    <div className="alert lav pl-alert" role="status" aria-label={L("Proposed plan", "Kế hoạch đề xuất")}>
      <span aria-hidden="true">↻</span>
      <div style={{ flex: 1 }}>
        <b>{plan.entries.length ? L(`New plan: ${plan.entries.length} session${plan.entries.length === 1 ? "" : "s"} (dashed).`, `Kế hoạch mới: ${plan.entries.length} phiên học (nét đứt).`) : L("No new sessions fit.", "Không xếp thêm được phiên nào.")}</b>{" "}
        {plan.entries
          .slice(0, 3)
          .map((e) => `${taskName(e.task_id)} → ${stamp(e.starts_at, tz, k12)}`)
          .join(" · ")}
        {plan.entries.length > 3 && " …"}
        {!plan.entries.length && " " + L("Add free time in Settings or review your task deadlines.", "Thêm thời gian rảnh trong Cài đặt hoặc xem lại hạn nhiệm vụ.")}
        {plan.expired_sessions > 0 && (
          <div className="pl-warn">
            {L(
              `Saving marks ${plan.expired_sessions} past unchecked session(s) as missed. If you studied them, check in first.`,
              `Khi lưu, ${plan.expired_sessions} phiên đã qua chưa điểm danh sẽ bị tính là lỡ. Nếu bạn đã học, hãy điểm danh trước.`,
            )}
          </div>
        )}
        {plan.unscheduled.map((u) => (
          <div className="pl-warn" key={u.task_id}>
            {taskName(u.task_id)}: {u.minutes} {L("min unscheduled", "phút chưa xếp")} ({u.reason.replaceAll("_", " ")}).
          </div>
        ))}
      </div>
      <Button sm disabled={busy} onClick={onKeep}>
        {L("Keep current plan", "Giữ kế hoạch cũ")}
      </Button>
      {plan.entries.length > 0 && (
        <Button sm variant="primary" disabled={busy} onClick={onAccept}>
          {L("Accept new plan", "Dùng kế hoạch mới")}
        </Button>
      )}
    </div>
  );
}

function TodayStrip({ day }: { day: ReturnType<typeof useAsync<Awaited<ReturnType<typeof fetchToday>>>> }) {
  const L = useL();
  const { k12 } = useApp();
  const openStage = useOpenStage();
  const [error, setError] = useState("");
  const item = (a: Activity, i: number) => {
    const body = (
      <>
        <i className="dot" style={{ background: a.kind === "review" ? "var(--amber)" : "#fff" }} aria-hidden="true" />
        <span className="wiki">{a.title.replace(/^Review: /, "")}</span>
        <span className="faint">
          {a.kind === "review" ? L("review", "ôn tập") + " · " : ""}
          {a.minutes} {L("min", "phút")}
        </span>
      </>
    );
    return a.node_id && a.kind === "study" ? (
      <a
        key={i}
        className="today-item"
        href={href("stage", a.node_id)}
        title={a.reason}
        onClick={(e) => {
          e.preventDefault();
          setError("");
          void openStage(a.node_id!).catch((err) => setError(errorMessage(err)));
        }}
      >
        {body}
      </a>
    ) : a.kind === "review" ? (
      <a key={i} className="today-item" href={href("review")} title={a.reason}>
        {body}
      </a>
    ) : (
      <span key={i} className="today-item" title={a.reason}>
        {body}
      </span>
    );
  };
  if (day.error)
    return (
      <Alert tone="red" action={<Button sm onClick={day.reload}>{L("Retry daily plan", "Thử lại kế hoạch hôm nay")}</Button>}>
        {day.error}
      </Alert>
    );
  if (!day.data) return <Skeleton height={52} />;
  const d = day.data;
  return (
    <div className="card tight today-strip" aria-label={L("Daily plan", "Kế hoạch hôm nay")}>
      <span className="kicker">
        {L("Today", "Hôm nay")} · {dayLabel(d.day, k12, { weekday: "short", day: "numeric", month: "short" })}
      </span>
      {d.items.length ? d.items.map(item) : <span className="muted" style={{ fontSize: 13 }}>{L("No sessions planned for today.", "Chưa có phiên học nào cho hôm nay.")}</span>}
      <span className="faint" style={{ fontSize: 12.5 }}>
        {L(`${d.total_minutes} of ${d.free_minutes} free minutes planned`, `Đã xếp ${d.total_minutes}/${d.free_minutes} phút rảnh`)}
      </span>
      {d.deferred.length > 0 && (
        <details className="deferred">
          <summary className="muted">
            {L("Deferred", "Hoạt động dời lại")} ({d.deferred.length})
          </summary>
          <div className="pl-deferred">{d.deferred.map(item)}</div>
        </details>
      )}
      {error && (
        <p role="alert" className="pl-err">
          {error}
        </p>
      )}
    </div>
  );
}

function Notifications({ snap, onRead }: { snap?: ScheduleSnapshot; onRead: (id: string) => void }) {
  const L = useL();
  const unread = (snap?.notifications ?? []).filter((n) => !n.read).slice(0, 3);
  if (!unread.length) return null;
  return (
    <div className="stack pl-notes" aria-label={L("Notifications", "Thông báo")}>
      {unread.map((n) => (
        <Alert key={n.id} tone="teal" icon="◷" action={<Button sm variant="ghost" onClick={() => onRead(n.id)}>{L("Mark read", "Đã đọc")}</Button>}>
          {n.message}
        </Alert>
      ))}
    </div>
  );
}

function WeekCalendar({
  days,
  todayKey,
  nowMs,
  data,
  proposal,
  taskName,
  onPick,
}: {
  days: string[];
  todayKey: string;
  nowMs: number;
  data: ScheduleSnapshot;
  proposal: Proposal | null;
  taskName: (id: string) => string;
  onPick: (e: Entry) => void;
}) {
  const L = useL();
  const { user, k12 } = useApp();
  const tz = user?.timezone;
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (wrap.current) wrap.current.scrollTop = (16 - H0) * PX;
  }, []);
  const place = (w: { starts_at: string; ends_at: string }) => {
    const p = parts(w.starts_at, tz);
    const h1 = p.h + minutesBetween(w.starts_at, w.ends_at) / 60;
    // Sessions outside the visible hours stay visible at the top or bottom edge.
    const top = Math.min(Math.max(p.h, H0), H0 + HOURS - 0.75);
    const bottom = Math.max(Math.min(h1, H0 + HOURS), top + 0.75);
    return { key: p.key, from: p.h, to: h1, style: { top: (top - H0) * PX + 2, height: (bottom - top) * PX - 4 } };
  };
  const now = parts(nowMs, tz);
  const ws = days;
  return (
    <div className="cal-wrap pl-cal" ref={wrap}>
      <div className="cal" role="grid" aria-label={L("Week calendar", "Lịch tuần")}>
        <div className="hd corner" />
        {ws.map((d) => (
          <div key={d} className={`hd${d === todayKey ? " today" : ""}`} role="columnheader">
            {dayLabel(d, k12, { weekday: "short" }).toUpperCase()}
            <b>{dayLabel(d, false, { day: "numeric" })}</b>
          </div>
        ))}
        <div className="times" aria-hidden="true">
          {Array.from({ length: HOURS }, (_, i) => (
            <div key={i}>{H0 + i}:00</div>
          ))}
        </div>
        {ws.map((d) => (
          <div key={d} className="day" style={{ height: HOURS * PX }} role="gridcell" aria-label={dayLabel(d, k12, { weekday: "long", day: "numeric", month: "long" })}>
            {data.windows.map((w) => {
              const p = place(w);
              return p.key === d && p.from < H0 + HOURS && p.to > H0 ? <div key={w.id} className="free" style={{ top: p.style.top - 2, height: p.style.height + 4 }} title={L("Free time", "Thời gian rảnh")} /> : null;
            })}
            {data.blocks.map((b) => {
              const p = place(b);
              return p.key === d ? (
                <div key={b.id} className="sess exam pl-class" style={p.style}>
                  <b>{b.title}</b>
                  <small>
                    {fmtH(p.from)}–{fmtH(p.to)} · {L("busy", "bận")}
                  </small>
                </div>
              ) : null;
            })}
            {data.entries.map((e) => {
              const p = place(e);
              if (p.key !== d) return null;
              const late = e.status === "planned" && Date.parse(e.ends_at) < nowMs;
              const cls = e.status === "completed" ? "st-done" : e.status === "missed" || late ? "missed" : "st-available";
              const conflict = e.status === "planned" && data.blocks.some((b) => overlaps(e, b));
              const label = e.status === "completed" ? L("done", "xong") : e.status === "missed" ? L("missed", "đã lỡ") : late ? L("check in", "điểm danh") : "";
              return (
                <button key={e.id} type="button" className={`sess pl-sess ${cls}${conflict ? " conflict" : ""}`} style={p.style} onClick={() => onPick(e)}>
                  <b>{taskName(e.task_id)}</b>
                  <small>
                    {fmtH(p.from)}–{fmtH(p.to)}
                    {label && ` · ${label}`}
                  </small>
                </button>
              );
            })}
            {proposal?.plan.entries.map((e, i) => {
              const p = place(e);
              return p.key === d ? (
                <div key={"g" + i} className="sess st-available ghost" style={p.style}>
                  <b>{taskName(e.task_id)}</b>
                  <small>
                    {fmtH(p.from)}–{fmtH(p.to)} · {L("proposed", "đề xuất")}
                  </small>
                </div>
              ) : null;
            })}
            {d === now.key && now.h >= H0 && now.h <= H0 + HOURS && <div className="now-line" style={{ top: (now.h - H0) * PX }} title={`${L("Now", "Bây giờ")} · ${fmtH(now.h)}`} />}
          </div>
        ))}
      </div>
    </div>
  );
}

function MonthCalendar({ todayKey, data, taskName }: { todayKey: string; data: ScheduleSnapshot; taskName: (id: string) => string }) {
  const L = useL();
  const { user, k12 } = useApp();
  const tz = user?.timezone;
  // Months from this month, so the learner's timezone (loaded after mount) picks the start.
  const [monthOffset, setMonthOffset] = useState(0);
  const [ty, tm] = todayKey.split("-").map(Number);
  const month = new Date(Date.UTC(ty, tm - 1 + monthOffset, 1)).toISOString().slice(0, 7);
  const first = month + "-01";
  const start = mondayOf(first);
  const cells = Array.from({ length: 42 }, (_, i) => addDays(start, i));
  const shown = cells[35].slice(0, 7) === month ? cells : cells.slice(0, 35);
  const events = new Map<string, { label: string; exam?: boolean }[]>();
  const push = (key: string, ev: { label: string; exam?: boolean }) => events.set(key, [...(events.get(key) ?? []), ev]);
  for (const e of data.entries) push(parts(e.starts_at, tz).key, { label: taskName(e.task_id) });
  for (const b of data.blocks) push(parts(b.starts_at, tz).key, { label: b.title, exam: true });
  for (const t of data.tasks) if (t.status !== "completed" && t.status !== "cancelled") push(parts(t.due_at, tz).key, { label: `${L("Due", "Hạn")}: ${t.title}`, exam: true });
  const step = (n: number) => setMonthOffset((o) => o + n);
  return (
    <>
      <div className="row" style={{ marginBottom: 10 }}>
        <IconButton label={L("Previous month", "Tháng trước")} onClick={() => step(-1)}>
          ‹
        </IconButton>
        <b>{dayLabel(first, k12, { month: "long", year: "numeric" })}</b>
        <IconButton label={L("Next month", "Tháng sau")} onClick={() => step(1)}>
          ›
        </IconButton>
      </div>
      <div className="month pl-month" role="grid" aria-label={L("Month calendar", "Lịch tháng")}>
        {weekDays(start).map((d) => (
          <div key={d} className="kicker" style={{ textAlign: "center" }} role="columnheader">
            {dayLabel(d, k12, { weekday: "short" }).toUpperCase()}
          </div>
        ))}
        {shown.map((d) => {
          const out = d.slice(0, 7) !== month;
          const evs = events.get(d) ?? [];
          return (
            <div key={d} className={`m${d === todayKey ? " today" : ""}${out ? " out" : ""}`} role="gridcell">
              <div className="d">{Number(d.slice(8))}</div>
              {!out &&
                evs.slice(0, 3).map((e, i) => (
                  <div key={i} className={`ev${e.exam ? " exam" : ""}`} title={e.label}>
                    {e.label}
                  </div>
                ))}
              {!out && evs.length > 3 && <div className="faint">+{evs.length - 3}</div>}
            </div>
          );
        })}
      </div>
    </>
  );
}

function ProgressCard({ rows, focus }: { rows: ReturnType<typeof useAsync<Awaited<ReturnType<typeof loadProgress>>>>; focus?: string }) {
  const L = useL();
  const { k12 } = useApp();
  if (rows.error)
    return (
      <div className="card">
        <Alert tone="red" action={<Button sm onClick={rows.reload}>{L("Retry progress", "Thử lại tiến độ")}</Button>}>
          {rows.error}
        </Alert>
      </div>
    );
  if (!rows.data) return <Skeleton height={200} />;
  const all = overall(rows.data);
  const insight = (rows.data.find((r) => r.id === focus && r.insight) ?? rows.data.find((r) => r.insight))?.insight;
  return (
    <section className="card" aria-label={L("Course progress", "Tiến độ học tập")}>
      <div className="row between">
        <h3>{L("Course progress", "Tiến độ học tập")}</h3>
        <span className="faint mono" style={{ fontSize: 11 }}>
          {L("verified", "đã xác thực")} · {all.passed}/{all.total} {L("stages", "bước học")}
        </span>
      </div>
      {!rows.data.length ? (
        <p className="muted">{L("No courses yet.", "Chưa có môn học nào.")}</p>
      ) : (
        <>
          <div className="pl-progress" aria-label={L("Overall progress", "Tiến độ tổng")}>
            <Bar value={all.total ? all.passed / all.total : 0} />
          </div>
          <div className="stack" style={{ gap: 10, marginTop: 12 }}>
            {rows.data.map((r) => {
              const t = r.insight?.total_stages ?? 0;
              const p = Math.max(0, Math.min(r.insight?.verified_passed_count ?? 0, t));
              return (
                <div key={r.id}>
                  <div className="row between" style={{ fontSize: 13 }}>
                    <span>{r.title}</span>
                    <span className="faint mono" style={{ fontSize: 11 }}>
                      {r.insight ? `${p}/${t}` : L("Insight unavailable", "Chưa tải được nhận xét")}
                    </span>
                  </div>
                  {r.insight && (
                    <>
                      <Bar value={t ? p / t : 0} />
                      <div className="faint" style={{ fontSize: 12 }}>
                        {r.insight.self_marked_count} {L("self-marked", "tự đánh dấu")}
                        {r.insight.last_test_score_pct != null && ` · ${L("Last test", "Bài kiểm tra gần nhất")} ${r.insight.last_test_score_pct}%`}
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
      {/* Insights come in Vietnamese only until the API adds English (backend gap #432). */}
      {insight?.message_vi && (
        <div className="pl-insight" role="note" aria-label={L("Mina's insight", "Nhận xét của Mina")}>
          <div className="row between">
            <span className="kicker">{L("Mina's insight", "Nhận xét của Mina")}</span>
            <Chip tone={insight.tone === "nudge" ? "amber" : insight.tone === "celebrate" ? "teal" : "lav"}>{toneLabel(insight.tone, L)}</Chip>
          </div>
          <p lang="vi">{insight.message_vi}</p>
          {!k12 && <p className="faint" style={{ fontSize: 11.5, margin: 0 }}>Mina writes this note in Vietnamese.</p>}
        </div>
      )}
    </section>
  );
}

/** CourseInsightsOut.tone is encourage | nudge | celebrate (pathly-v1 §5.5). */
function toneLabel(tone: string, L: (en: string, vi: string) => string) {
  if (tone === "nudge") return L("nudge", "nhắc nhẹ");
  if (tone === "celebrate") return L("celebrate", "chúc mừng");
  if (tone === "encourage") return L("encourage", "động viên");
  return tone;
}

function WeeklyCard({ weekly }: { weekly: ReturnType<typeof useAsync<Awaited<ReturnType<typeof loadWeekly>>>> }) {
  const L = useL();
  if (weekly.error)
    return (
      <div className="card">
        <Alert tone="red" action={<Button sm onClick={weekly.reload}>{L("Retry weekly summary", "Thử lại tổng kết tuần")}</Button>}>
          {weekly.error}
        </Alert>
      </div>
    );
  if (!weekly.data) return <Skeleton height={200} />;
  const r = weekly.data.report;
  return (
    <section className="card" aria-label={L("This week's progress", "Tiến độ tuần này")}>
      <div className="row between">
        <h3>{L("This week", "Tuần này")}</h3>
        <a href={href("recap")} className="faint" style={{ fontSize: 12.5 }}>
          {L("Weekly recap →", "Tổng kết tuần →")}
        </a>
      </div>
      <div className="grid g3 pl-stats">
        <div className="stat">
          <span className="kicker">{L("Tasks", "Nhiệm vụ")}</span>
          <b>
            {r.completed_tasks}/{r.total_tasks}
          </b>
          <span className="muted" style={{ fontSize: 12 }}>{L("due this week, done", "đến hạn tuần này đã xong")}</span>
        </div>
        <div className="stat">
          <span className="kicker">{L("Studied", "Đã học")}</span>
          <b>{r.completed_minutes}m</b>
          <span className="muted" style={{ fontSize: 12 }}>
            {L(`of ${r.planned_minutes} min planned`, `trên ${r.planned_minutes} phút dự kiến`)}
          </span>
        </div>
        <div className="stat">
          <span className="kicker">{L("Missed", "Đã lỡ")}</span>
          <b style={r.missed_sessions ? { color: "var(--amber)" } : undefined}>{r.missed_sessions}</b>
          <span className="muted" style={{ fontSize: 12 }}>{L("sessions", "phiên học")}</span>
        </div>
      </div>
      <Bar value={r.planned_minutes ? r.completed_minutes / r.planned_minutes : 0} />
    </section>
  );
}

function TasksCard({ tasks, tz, busy, onAdd, onEdit, onPlan, onToggle }: { tasks: Task[]; tz?: string; busy: boolean; onAdd: () => void; onEdit: (t: Task) => void; onPlan: () => void; onToggle: (t: Task) => void }) {
  const L = useL();
  const { k12 } = useApp();
  const status: Record<string, string> = { pending: L("to do", "cần làm"), in_progress: L("in progress", "đang làm"), completed: L("done", "xong"), cancelled: L("cancelled", "đã huỷ") };
  return (
    <section className="card" style={{ marginTop: 16 }} aria-label={L("Your tasks", "Nhiệm vụ của bạn")}>
      <div className="row between">
        <div>
          <h3>{L("Your tasks", "Nhiệm vụ của bạn")}</h3>
          <p className="muted" style={{ fontSize: 12.5, margin: "4px 0 0" }}>
            {L("Your own work, planned alongside your stages.", "Việc riêng của bạn, được xếp cùng các bước học.")}
          </p>
        </div>
        <div className="row">
          <Button sm disabled={busy || !tasks.some((t) => t.status === "pending" || t.status === "in_progress")} onClick={onPlan}>
            {L("Plan my week", "Xếp lịch tuần")}
          </Button>
          <Button sm variant="primary" onClick={onAdd}>
            {L("Add task", "Thêm nhiệm vụ")}
          </Button>
        </div>
      </div>
      {!tasks.length ? (
        <Empty title={L("No tasks yet", "Chưa có nhiệm vụ")}>{L("Add one to begin. Pathly places it in your free time.", "Thêm một nhiệm vụ để bắt đầu. Pathly sẽ xếp vào thời gian rảnh.")}</Empty>
      ) : (
        <div className="list" style={{ marginTop: 10 }}>
          {tasks.map((t) => (
            <div className="lib-row" key={t.id}>
              <div style={{ minWidth: 0 }}>
                <b style={t.status === "cancelled" ? { textDecoration: "line-through", opacity: 0.6 } : undefined}>{t.title}</b>
                <div className="faint pl-meta">
                  {status[t.status] ?? t.status} · {t.completed_minutes}/{t.duration_minutes} {L("min", "phút")} · {L("Due", "Hạn")} {stamp(t.due_at, tz, k12)}
                  {t.team_id ? ` · ${L("Team task", "Nhiệm vụ nhóm")}` : ""}
                </div>
              </div>
              {t.status !== "completed" && (
                <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                  {t.status !== "cancelled" && (
                    <Button sm variant="ghost" onClick={() => onEdit(t)} aria-label={L(`Edit ${t.title}`, `Sửa ${t.title}`)}>
                      {L("Edit", "Sửa")}
                    </Button>
                  )}
                  <Button sm variant="ghost" disabled={busy} onClick={() => onToggle(t)}>
                    {t.status === "cancelled" ? L("Restore", "Khôi phục") : L("Cancel task", "Huỷ")}
                  </Button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function TaskModal({ task, goals, onClose, onSaved }: { task: Task | null; goals: { id: string; title: string }[]; onClose: () => void; onSaved: (msg: string) => void }) {
  const L = useL();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const title = task ? L("Edit task", "Sửa nhiệm vụ") : L("Add a task", "Thêm nhiệm vụ");
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const v = new FormData(e.currentTarget);
    const s = (k: string) => String(v.get(k) ?? "").trim();
    setBusy(true);
    setError("");
    try {
      if (task) {
        await editTask(task.id, { title: s("title"), duration_minutes: Number(s("minutes")), priority: Number(s("priority")) });
        onSaved(L("Task updated. Propose a new plan to reschedule it.", "Đã cập nhật nhiệm vụ. Hãy xếp lại lịch."));
      } else {
        await addTask({ title: s("title"), duration_minutes: Number(s("minutes")), priority: Number(s("priority")), due_at: isoOf(s("due")), goal_id: s("goal") || null });
        onSaved(L("Task added. Plan your week to schedule it.", "Đã thêm nhiệm vụ. Hãy xếp lịch tuần để đưa vào lịch."));
      }
    } catch (err) {
      setError(errorMessage(err, L("Could not save the task.", "Không lưu được nhiệm vụ.")));
      setBusy(false);
    }
  }
  return (
    <Modal title={title} onClose={onClose}>
      <form className="stack" onSubmit={(e) => void submit(e)}>
        <h3>{title}</h3>
        <label className="field">
          {L("Task title", "Tên nhiệm vụ")}
          <input name="title" required maxLength={200} defaultValue={task?.title} />
        </label>
        <div className="grid g2">
          <label className="field">
            {L("Minutes", "Số phút")}
            <input name="minutes" type="number" min={Math.max(1, task?.completed_minutes ?? 1)} max={10080} required defaultValue={task?.duration_minutes ?? 45} />
          </label>
          <label className="field">
            {L("Priority", "Mức ưu tiên")}
            <select name="priority" defaultValue={String(task?.priority ?? 2)}>
              <option value="1">{L("High", "Cao")}</option>
              <option value="2">{L("Normal", "Bình thường")}</option>
              <option value="3">{L("Low", "Thấp")}</option>
            </select>
          </label>
        </div>
        {!task && (
          <div className="grid g2">
            <label className="field">
              {L("Deadline", "Hạn chót")}
              <input name="due" type="datetime-local" required defaultValue={localAfter(1440)} />
            </label>
            <label className="field">
              {L("Goal", "Mục tiêu")}
              <select name="goal" defaultValue="">
                <option value="">{L("No goal", "Không có mục tiêu")}</option>
                {goals.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.title}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}
        {error && (
          <p role="alert" className="pl-err">
            {error}
          </p>
        )}
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <Button type="button" variant="ghost" onClick={onClose}>
            {L("Cancel", "Huỷ")}
          </Button>
          <Button type="submit" variant="primary" disabled={busy}>
            {task ? L("Save task", "Lưu nhiệm vụ") : L("Add task", "Thêm nhiệm vụ")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function CheckInModal({ entry, title, tz, onClose, onDone }: { entry: Entry; title: string; tz?: string; onClose: () => void; onDone: (msg: string) => void }) {
  const L = useL();
  const { k12 } = useApp();
  const length = minutesBetween(entry.starts_at, entry.ends_at);
  const [minutes, setMinutes] = useState(length);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const early = Date.now() < Date.parse(entry.starts_at);
  const send = async (status: "completed" | "missed") => {
    setBusy(true);
    setError("");
    try {
      await checkIn(entry.id, status, minutes);
      onDone(status === "completed" ? L("Progress recorded.", "Đã ghi nhận tiến độ.") : L("Marked missed. Propose a new plan to reschedule.", "Đã đánh dấu lỡ. Hãy xếp lại lịch."));
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  };
  return (
    <Modal title={title} onClose={onClose}>
      <div className="stack">
        <div>
          <h3>{title}</h3>
          <p className="muted" style={{ fontSize: 13, margin: "4px 0 0" }}>
            {stamp(entry.starts_at, tz, k12)} – {stamp(entry.ends_at, tz, k12).split(", ").pop()} · {entry.status === "completed" ? L(`${entry.actual_minutes} min recorded`, `đã ghi ${entry.actual_minutes} phút`) : entry.status === "missed" ? L("missed", "đã lỡ") : entry.status === "planned" ? L("planned", "đã lên lịch") : entry.status}
          </p>
        </div>
        {entry.status === "planned" ? (
          <>
            <label className="field">
              {L("Minutes studied", "Số phút đã học")}
              <input type="number" min={1} max={length} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} />
            </label>
            {early && <p className="faint" style={{ fontSize: 12.5, margin: 0 }}>{L("You can check in once the session starts.", "Bạn có thể điểm danh khi phiên học bắt đầu.")}</p>}
            {error && (
              <p role="alert" className="pl-err">
                {error}
              </p>
            )}
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <Button variant="ghost" onClick={onClose}>
                {L("Close", "Đóng")}
              </Button>
              <Button disabled={busy || early} onClick={() => void send("missed")}>
                {L("Missed", "Đã lỡ")}
              </Button>
              <Button variant="primary" disabled={busy || early || minutes < 1 || minutes > length} onClick={() => void send("completed")}>
                {L("Complete", "Hoàn thành")}
              </Button>
            </div>
          </>
        ) : (
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <Button onClick={onClose}>{L("Close", "Đóng")}</Button>
          </div>
        )}
      </div>
    </Modal>
  );
}
