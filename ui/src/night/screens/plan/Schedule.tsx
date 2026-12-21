import "./preview";
import "./plan.css";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import type { Entry, PlanRequest, Plan, Task } from "../../../api";
import { errorMessage } from "../../../api/backend";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Empty, Head, IconButton, Modal, Seg, Skeleton, useToast } from "../../ui/kit";
import { scrollBehavior } from "../../ui/motion";
import {
  addTask,
  checkIn,
  editTask,
  fetchToday,
  loadSchedule,
  markRead,
  replan,
  type Activity,
  type ScheduleSnapshot,
  putAvailability,
} from "./api";
import { loadPreferences, readStudyTime, type LearningPreferences } from "../account/studyTime";
import { useL, useNow, useOpenStage } from "./common";
import { FREE_TIME_KEY, readUnsaved, TASK_KEY, useUnsaved } from "../../data/unsaved";
import { expandWeeklyPattern, freeTimeEnding, FreeTimeModal, lastWeeklyPattern } from "./FreeTime";
import { addDays, dayLabel, fmtH, isoOf, localAfter, minutesBetween, mondayOf, parts, rangeLabel, stamp, weekDays, zonedTimeToUtcMs } from "./when";

const H0 = 7;
const HOURS = 16;
const PX = 44;

type Proposal = { request: PlanRequest; plan: Plan };
type TaskWithNode = Task & { roadmap_node_id?: string | null };
export interface DaySegment {
  day: string;
  from: number;
  to: number;
}

/**
 * Split an interval across the visible calendar days (`days`) in `tz` so late-night and
 * midnight-crossing sessions render cleanly on each day they touch without clamping or overlap.
 */
export function splitIntervalByDays(
  interval: { starts_at: string; ends_at: string },
  days: readonly string[],
  tz?: string,
): DaySegment[] {
  const startMs = Date.parse(interval.starts_at);
  const endMs = Date.parse(interval.ends_at);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) return [];
  const segs: DaySegment[] = [];
  for (const day of days) {
    const dayStart = zonedTimeToUtcMs(day, 0, tz);
    const dayEnd = zonedTimeToUtcMs(addDays(day, 1), 0, tz);
    if (endMs <= dayStart || startMs >= dayEnd) continue;
    const s = Math.max(startMs, dayStart);
    const e = Math.min(endMs, dayEnd);
    if (e <= s) continue;
    const from = s === dayStart ? 0 : parts(s, tz).h;
    let to = e === dayEnd ? 24 : parts(e, tz).h;
    if (to <= from) to = Math.min(24, from + (e - s) / 3_600_000);
    if (to > from) segs.push({ day, from, to });
  }
  return segs;
}

/** Compute the visible hour bounds [startHour, endHour] (default 7..23, expanding up to 0..24). */
export function calendarHourBounds(segments: readonly DaySegment[]): { startHour: number; endHour: number } {
  let startHour = H0;
  let endHour = H0 + HOURS;
  for (const s of segments) {
    startHour = Math.min(startHour, Math.max(0, Math.floor(s.from)));
    endHour = Math.max(endHour, Math.min(24, Math.ceil(s.to)));
  }
  return { startHour, endHour };
}

/** Translate backend /today reasons and remove internal FSRS jargon in both EN and VI. */
export function formatTodayReason(raw: string, vi: boolean): string {
  if (!raw) return "";
  const translateSegment = (seg: string, index: number): string => {
    const s = seg.trim();
    const review = /^(\d+)\s+FSRS\s+review\s+cards?\s+due(?:,\s*oldest\s+overdue\s+by\s+(\d+)\s+days?)?$/i.exec(s);
    if (review) {
      const n = Number(review[1]);
      const overdue = review[2] ? Number(review[2]) : null;
      if (vi) return `${n} thẻ ôn tập đến hạn${overdue ? `, thẻ cũ nhất quá hạn ${overdue} ngày` : ""}`;
      return `${n} review ${n === 1 ? "card" : "cards"} due${overdue ? `, oldest overdue by ${overdue} ${overdue === 1 ? "day" : "days"}` : ""}`;
    }
    const fitCards = /^enough time today for (\d+)\/(\d+) cards$/i.exec(s);
    if (fitCards) return vi ? `đủ thời gian hôm nay cho ${fitCards[1]}/${fitCards[2]} thẻ` : s;
    const fitStudy = /^study (\d+)\/(\d+) min today$/i.exec(s);
    if (fitStudy) return vi ? `học ${fitStudy[1]}/${fitStudy[2]} phút hôm nay` : s;
    if (/^this stage's study week has started$/i.test(s)) {
      return vi ? "Tuần học của bước này đã bắt đầu" : "This stage's study week has started";
    }
    if (/^due today$/i.test(s)) {
      if (vi) return index === 0 ? "Hạn hôm nay" : "hạn hôm nay";
      return index === 0 ? "Due today" : "due today";
    }
    const dueIn = /^due in (\d+) days?$/i.exec(s);
    if (dueIn) {
      const n = Number(dueIn[1]);
      if (vi) return index === 0 ? `Hạn còn ${n} ngày` : `hạn còn ${n} ngày`;
      return `${index === 0 ? "Due" : "due"} in ${n} ${n === 1 ? "day" : "days"}`;
    }
    const overdueBy = /^overdue by (\d+) days?$/i.exec(s);
    if (overdueBy) {
      const n = Number(overdueBy[1]);
      if (vi) return index === 0 ? `Quá hạn ${n} ngày` : `quá hạn ${n} ngày`;
      return `${index === 0 ? "Overdue" : "overdue"} by ${n} ${n === 1 ? "day" : "days"}`;
    }
    if (/^prerequisites completed$/i.test(s)) {
      if (vi) return index === 0 ? "Đã hoàn thành điều kiện tiên quyết" : "đã hoàn thành điều kiện tiên quyết";
      return index === 0 ? "Prerequisites completed" : "prerequisites completed";
    }
    if (/^next stage on the roadmap$/i.test(s)) {
      return vi ? "Bước tiếp theo trong lộ trình" : "Next stage on the roadmap";
    }
    if (/^scheduled on your study plan for today$/i.test(s)) {
      return vi ? "Đã xếp trong lịch học hôm nay" : "Scheduled on your study plan for today";
    }
    const cpLeft = /^(.+?)\s+(today|in (\d+) days?),\s*(\d+)\s+prerequisite stages?\s+left$/i.exec(s);
    if (cpLeft) {
      const whenVi = cpLeft[3] ? `sau ${cpLeft[3]} ngày nữa` : "hôm nay";
      return vi ? `${cpLeft[1]} ${whenVi}, còn ${cpLeft[4]} bước tiên quyết` : s;
    }
    const cpReady = /^(.+?)\s+(today|in (\d+) days?):\s*prerequisites done,\s*review before the assessment$/i.exec(s);
    if (cpReady) {
      const whenVi = cpReady[3] ? `sau ${cpReady[3]} ngày nữa` : "hôm nay";
      return vi ? `${cpReady[1]} ${whenVi}: đã xong điều kiện tiên quyết, ôn lại trước bài kiểm tra` : s;
    }
    return s.replace(/\bFSRS\s+/gi, "");
  };
  return raw
    .split(" · ")
    .map((seg, i) => translateSegment(seg, i))
    .join(" · ");
}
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
export default function Schedule({ arg }: { arg?: string }) {
  const L = useL();
  useCrumb([L("Schedule", "Lịch học")]);
  const { user, vi } = useApp();
  const toast = useToast();
  const tz = user?.timezone;
  const snap = useAsync(() => loadSchedule(), []);
  const today = useAsync(() => fetchToday(), []);
  // The Settings budget; a server without preferences leaves the device copy in charge.
  const prefs = useAsync(() => loadPreferences().catch(() => null), []);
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
  const errorRef = useRef<HTMLDivElement>(null);
  const [taskForm, setTaskForm] = useState<Task | "new" | null>(() => {
    const kept = readUnsaved<KeptTask>(TASK_KEY);
    return kept ? (kept.task ?? "new") : null;
  });
  const [checking, setChecking] = useState<Entry | null>(null);
  const [freeOpen, setFreeOpen] = useState(() => arg === "free-time" || readUnsaved(FREE_TIME_KEY) !== null);

  useEffect(() => {
    if (arg === "free-time") setFreeOpen(true);
  }, [arg]);

  useEffect(() => {
    if (!error || !errorRef.current) return;
    errorRef.current.scrollIntoView?.({ behavior: scrollBehavior(), block: "nearest" });
    errorRef.current.focus?.({ preventScroll: true });
  }, [error]);

  const closeFreeTime = () => {
    setFreeOpen(false);
    if (location.hash === href("schedule", "free-time")) {
      try {
        history.replaceState(history.state, "", href("schedule"));
      } catch {
        /* ignore */
      }
    }
  };

  const data = snap.data;
  const taskName = (id: string) => data?.tasks.find((t) => t.id === id)?.title || L("Archived task", "Nhiệm vụ đã lưu trữ");
  const reloadAll = () => {
    snap.reload();
    today.reload();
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
  const freeEnds = data ? freeTimeEnding(data.windows, now) : null;
  const extendFreeTime = async () => {
    if (!data) return;
    setBusy(true);
    setError("");
    try {
      await putAvailability(expandWeeklyPattern(lastWeeklyPattern(data.windows, tz), Date.now(), tz), true);
      toast(L("Free time extended. Your planned sessions stay.", "Đã gia hạn giờ rảnh. Các phiên đã xếp vẫn giữ nguyên."));
      reloadAll();
    } catch (e) {
      setError(errorMessage(e, L("Could not extend your free time.", "Không gia hạn được giờ rảnh.")));
    } finally {
      setBusy(false);
    }
  };
  const hasAvailability = (data?.windows.length ?? 0) > 0;
  const freeMinutes = (data?.windows ?? [])
    .filter((w) => week.includes(parts(w.starts_at, tz).key))
    .reduce((n, w) => n + Math.max(0, minutesBetween(w.starts_at, w.ends_at)), 0);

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
            <Button disabled={!data} onClick={() => setFreeOpen(true)}>
              {hasAvailability
                ? `${L("Free time", "Thời gian rảnh")}: ${Math.round((freeMinutes / 60) * 10) / 10} h/${L("week", "tuần")}`
                : L("Set free time", "Đặt giờ rảnh")}
            </Button>
          </>
        }
      />
      {error && (
        <div ref={errorRef} tabIndex={-1}>
          <Alert tone="red" action={<Button sm onClick={() => setError("")}>{L("Dismiss", "Đóng")}</Button>}>
            {error}
          </Alert>
        </div>
      )}
      {snap.error && (
        <Alert tone="red" action={<Button sm onClick={snap.reload}>{L("Retry", "Thử lại")}</Button>}>
          {snap.error}
        </Alert>
      )}
      {proposal ? (
        <ProposalAlert
          proposal={proposal}
          taskName={taskName}
          tz={tz}
          busy={busy}
          onAccept={accept}
          onSetFreeTime={() => setFreeOpen(true)}
          onKeep={() => {
            setProposal(null);
            toast(L("Kept your current plan.", "Đã giữ kế hoạch hiện tại."));
          }}
        />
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
                {taskName(entry.task_id)} ({stamp(entry.starts_at, tz, vi)})
              </b>{" "}
              {L(`overlaps “${block.title}”.`, `trùng với “${block.title}”.`)}
            </div>
          ))}
        </Alert>
      )}
      {freeEnds !== null && (
        <Alert
          icon="i"
          action={
            <Button sm disabled={busy} onClick={() => void extendFreeTime()}>
              {L("Extend 8 weeks", "Gia hạn 8 tuần")}
            </Button>
          }
        >
          {freeEnds > now
            ? L(`Your free time runs until ${dayLabel(parts(freeEnds, tz).key, vi, { day: "numeric", month: "long" })}. Extend it to keep planning.`, `Giờ rảnh của bạn chỉ còn đến ${dayLabel(parts(freeEnds, tz).key, vi, { day: "numeric", month: "long" })}. Hãy gia hạn để xếp lịch tiếp.`)
            : L("Your free time has run out. Extend it with the same weekly times.", "Giờ rảnh của bạn đã hết hạn. Hãy gia hạn với khung giờ như cũ.")}
        </Alert>
      )}
      <TodayStrip day={today} data={data} todayKey={todayKey} tz={tz} taskName={taskName} onPick={setChecking} />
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
              <b>{rangeLabel(week[0], week[6], vi)}</b>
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
        <MonthCalendar todayKey={todayKey} data={data} proposal={proposal} taskName={taskName} />
      )}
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
      {freeOpen && data && (
        <FreeTimeModal
          windows={data.windows}
          tz={tz}
          onClose={closeFreeTime}
          onSaved={(cleared) => {
            closeFreeTime();
            setProposal(null);
            toast(
              cleared
                ? L("Free time cleared.", "Đã xoá thời gian rảnh.")
                : L("Free time saved. Plan your week to schedule sessions.", "Đã lưu thời gian rảnh. Hãy xếp lịch tuần để đưa phiên học vào lịch."),
            );
            reloadAll();
          }}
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

function ProposalAlert({
  proposal,
  taskName,
  tz,
  busy,
  onAccept,
  onKeep,
  onSetFreeTime,
}: {
  proposal: Proposal;
  taskName: (id: string) => string;
  tz?: string;
  busy: boolean;
  onAccept: () => void;
  onKeep: () => void;
  onSetFreeTime: () => void;
}) {
  const L = useL();
  const { vi } = useApp();
  const { plan } = proposal;
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.scrollIntoView?.({ behavior: scrollBehavior(), block: "nearest" });
    el.focus?.({ preventScroll: true });
  }, [proposal]);
  return (
    <div
      ref={ref}
      tabIndex={-1}
      className="alert lav pl-alert"
      role={plan.entries.length ? "status" : "alert"}
      aria-label={L("Proposed plan", "Kế hoạch đề xuất")}
    >
      <span aria-hidden="true">↻</span>
      <div style={{ flex: 1 }}>
        <b>{plan.entries.length ? L(`New plan: ${plan.entries.length} session${plan.entries.length === 1 ? "" : "s"} (dashed).`, `Kế hoạch mới: ${plan.entries.length} phiên học (nét đứt).`) : L("No new sessions fit.", "Không xếp thêm được phiên nào.")}</b>{" "}
        {plan.entries
          .slice(0, 3)
          .map((e) => `${taskName(e.task_id)} → ${stamp(e.starts_at, tz, vi)}`)
          .join(" · ")}
        {plan.entries.length > 3 && " …"}
        {!plan.entries.length && " " + L("Set your free time or review your task deadlines.", "Hãy đặt thời gian rảnh hoặc xem lại hạn nhiệm vụ.")}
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
      {plan.entries.length > 0 ? (
        <Button sm variant="primary" disabled={busy} onClick={onAccept}>
          {L("Accept new plan", "Dùng kế hoạch mới")}
        </Button>
      ) : (
        <Button sm variant="primary" disabled={busy} onClick={onSetFreeTime}>
          {L("Set free time", "Đặt giờ rảnh")}
        </Button>
      )}
    </div>
  );
}

function TodayStrip({
  day,
  data,
  todayKey,
  tz,
  taskName,
  onPick,
}: {
  day: ReturnType<typeof useAsync<Awaited<ReturnType<typeof fetchToday>>>>;
  data?: ScheduleSnapshot;
  todayKey: string;
  tz?: string;
  taskName: (id: string) => string;
  onPick: (e: Entry) => void;
}) {
  const L = useL();
  const { vi } = useApp();
  const openStage = useOpenStage();
  const [error, setError] = useState("");
  const item = (a: Activity, i: number, showReason = false) => {
    const reason = formatTodayReason(a.reason, vi);
    const body = (
      <>
        <i className="dot" style={{ background: a.kind === "review" ? "var(--amber)" : "var(--progress)" }} aria-hidden="true" />
        <span className="wiki">{a.title.replace(/^Review: /, "")}</span>
        <span className="faint">
          {a.kind === "review" ? L("review", "ôn tập") + " · " : ""}
          {a.minutes} {L("min", "phút")}
          {showReason && reason ? ` · ${reason}` : ""}
        </span>
      </>
    );
    return a.node_id && a.kind === "study" ? (
      <a
        key={i}
        className="today-item"
        href={href("stage", a.node_id)}
        title={reason}
        onClick={(e) => {
          e.preventDefault();
          setError("");
          void openStage(a.node_id!).catch((err) => setError(errorMessage(err)));
        }}
      >
        {body}
      </a>
    ) : a.kind === "review" ? (
      <a key={i} className="today-item" href={href("review")} title={reason}>
        {body}
      </a>
    ) : (
      <span key={i} className="today-item" title={reason}>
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
  const todayNodeIds = new Set(d.items.filter((a) => a.kind === "study" && a.node_id).map((a) => a.node_id!));
  const extraSessions = (data?.entries ?? []).filter((e) => {
    if (e.status !== "planned" && e.status !== "completed") return false;
    if (parts(e.starts_at, tz).key !== todayKey) return false;
    const task = data?.tasks.find((t) => t.id === e.task_id) as TaskWithNode | undefined;
    if (e.status === "planned" && task?.roadmap_node_id && todayNodeIds.has(task.roadmap_node_id)) return false;
    return true;
  });
  const entryMinutes = (e: Entry) =>
    e.status === "completed" && e.actual_minutes > 0 ? e.actual_minutes : Math.max(0, minutesBetween(e.starts_at, e.ends_at));
  const extraMinutes = extraSessions.reduce((n, e) => n + entryMinutes(e), 0);
  const totalMinutes = d.total_minutes + extraMinutes;
  const freeMinutes = d.free_minutes + extraMinutes;
  const hasAny = d.items.length > 0 || extraSessions.length > 0;
  return (
    <div className="card tight today-strip" aria-label={L("Daily plan", "Kế hoạch hôm nay")}>
      <span className="kicker">
        {L("Today", "Hôm nay")} · {dayLabel(d.day, vi, { weekday: "short", day: "numeric", month: "short" })}
      </span>
      {hasAny ? (
        <>
          {d.items.map((a, i) => item(a, i))}
          {extraSessions.map((e) => {
            const mins = entryMinutes(e);
            const start = fmtH(parts(e.starts_at, tz).h);
            return (
              <button key={e.id} type="button" className="today-item pl-today-btn" onClick={() => onPick(e)}>
                <i className="dot" style={{ background: e.status === "completed" ? "var(--teal)" : "var(--lav)" }} aria-hidden="true" />
                <span className="wiki">{taskName(e.task_id)}</span>
                <span className="faint">
                  {start} · {mins} {L("min", "phút")}
                  {e.status === "completed" ? ` · ${L("done", "xong")}` : ""}
                </span>
              </button>
            );
          })}
        </>
      ) : (
        <span className="muted" style={{ fontSize: 13 }}>{L("No sessions planned for today.", "Chưa có phiên học nào cho hôm nay.")}</span>
      )}
      <span className="faint" style={{ fontSize: 12.5 }}>
        {L(`${totalMinutes} of ${freeMinutes} free minutes planned`, `Đã xếp ${totalMinutes}/${freeMinutes} phút rảnh`)}
      </span>
      {d.deferred.length > 0 && (
        <details className="deferred">
          <summary className="muted">
            {L("Deferred", "Hoạt động dời lại")} ({d.deferred.length})
          </summary>
          <div className="pl-deferred">{d.deferred.map((a, i) => item(a, i, true))}</div>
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
  const { user, vi } = useApp();
  const tz = user?.timezone;
  const wrap = useRef<HTMLDivElement>(null);

  const split = useMemo(() => {
    const winSegs = data.windows.flatMap((w) => splitIntervalByDays(w, days, tz).map((seg) => ({ w, seg })));
    const blockSegs = data.blocks.flatMap((b) => splitIntervalByDays(b, days, tz).map((seg) => ({ b, seg })));
    const entrySegs = data.entries.flatMap((e) => splitIntervalByDays(e, days, tz).map((seg) => ({ e, seg })));
    const propSegs = (proposal?.plan.entries ?? []).flatMap((e, i) => splitIntervalByDays(e, days, tz).map((seg) => ({ e, i, seg })));
    const allSegs = [
      ...winSegs.map((x) => x.seg),
      ...blockSegs.map((x) => x.seg),
      ...entrySegs.map((x) => x.seg),
      ...propSegs.map((x) => x.seg),
    ];
    const { startHour, endHour } = calendarHourBounds(allSegs);
    return { winSegs, blockSegs, entrySegs, propSegs, startHour, endHour, hours: endHour - startHour };
  }, [data, proposal, days, tz]);

  useEffect(() => {
    if (wrap.current) wrap.current.scrollTop = Math.max(0, (16 - split.startHour) * PX);
    // Scroll once on initial mount to the afternoon/evening study hours.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const placeSeg = (seg: DaySegment) => {
    const top = (seg.from - split.startHour) * PX + 1;
    const height = Math.max(10, (seg.to - seg.from) * PX - 2);
    return { top, height };
  };
  const now = parts(nowMs, tz);
  const ws = days;
  return (
    <div className="cal-wrap pl-cal" ref={wrap} tabIndex={0}>
      <div className="cal" role="grid" aria-label={L("Week calendar", "Lịch tuần")}>
        <div className="cal-row cal-head" role="row">
          <div className="hd corner" aria-hidden="true" />
          {ws.map((d) => (
            <div key={d} className={`hd${d === todayKey ? " today" : ""}`} role="columnheader">
              {dayLabel(d, vi, { weekday: "short" }).toUpperCase()}
              <b>{dayLabel(d, false, { day: "numeric" })}</b>
            </div>
          ))}
        </div>
        <div className="cal-row" role="row">
          <div className="times" aria-hidden="true">
            {Array.from({ length: split.hours }, (_, i) => (
              <div key={split.startHour + i}>{split.startHour + i}:00</div>
            ))}
          </div>
          {ws.map((d) => (
            <div key={d} className="day" style={{ height: split.hours * PX }} role="gridcell" aria-label={dayLabel(d, vi, { weekday: "long", day: "numeric", month: "long" })}>
              {split.winSegs.map(({ w, seg }, idx) => {
                if (seg.day !== d) return null;
                const box = placeSeg(seg);
                return <div key={`${w.id}-${idx}`} className="free" style={{ top: box.top - 1, height: box.height + 2 }} title={L("Free time", "Thời gian rảnh")} />;
              })}
              {split.blockSegs.map(({ b, seg }, idx) => {
                if (seg.day !== d) return null;
                const box = placeSeg(seg);
                return (
                  <div key={`${b.id}-${idx}`} className={`sess exam pl-class${box.height < 28 ? " pl-sess-short" : ""}`} style={box}>
                    <b>{b.title}</b>
                    <small>
                      {fmtH(seg.from)}–{fmtH(seg.to)} · {L("busy", "bận")}
                    </small>
                  </div>
                );
              })}
              {split.entrySegs.map(({ e, seg }, idx) => {
                if (seg.day !== d) return null;
                const box = placeSeg(seg);
                const late = e.status === "planned" && Date.parse(e.ends_at) < nowMs;
                const cls = e.status === "completed" ? "st-done" : e.status === "missed" || late ? "missed" : "st-available";
                const conflict = e.status === "planned" && data.blocks.some((b) => overlaps(e, b));
                const label = e.status === "completed" ? L("done", "xong") : e.status === "missed" ? L("missed", "đã lỡ") : late ? L("check in", "điểm danh") : "";
                return (
                  <button
                    key={`${e.id}-${idx}`}
                    type="button"
                    className={`sess pl-sess ${cls}${conflict ? " conflict" : ""}${box.height < 28 ? " pl-sess-short" : ""}`}
                    style={box}
                    onClick={() => onPick(e)}
                  >
                    <b>{taskName(e.task_id)}</b>
                    <small>
                      {fmtH(seg.from)}–{fmtH(seg.to)}
                      {label && ` · ${label}`}
                    </small>
                  </button>
                );
              })}
              {split.propSegs.map(({ e, i, seg }, idx) => {
                if (seg.day !== d) return null;
                const box = placeSeg(seg);
                return (
                  <div key={`g${i}-${idx}`} className={`sess st-available ghost${box.height < 28 ? " pl-sess-short" : ""}`} style={box}>
                    <b>{taskName(e.task_id)}</b>
                    <small>
                      {fmtH(seg.from)}–{fmtH(seg.to)} · {L("proposed", "đề xuất")}
                    </small>
                  </div>
                );
              })}
              {d === now.key && now.h >= split.startHour && now.h <= split.endHour && (
                <div className="now-line" style={{ top: (now.h - split.startHour) * PX }} title={`${L("Now", "Bây giờ")} · ${fmtH(now.h)}`} />
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function MonthCalendar({
  todayKey,
  data,
  proposal,
  taskName,
}: {
  todayKey: string;
  data: ScheduleSnapshot;
  proposal: Proposal | null;
  taskName: (id: string) => string;
}) {
  const L = useL();
  const { user, vi } = useApp();
  const tz = user?.timezone;
  // Months from this month, so the learner's timezone (loaded after mount) picks the start.
  const [monthOffset, setMonthOffset] = useState(0);
  const [ty, tm] = todayKey.split("-").map(Number);
  const month = new Date(Date.UTC(ty, tm - 1 + monthOffset, 1)).toISOString().slice(0, 7);
  const first = month + "-01";
  const start = mondayOf(first);
  const cells = Array.from({ length: 42 }, (_, i) => addDays(start, i));
  const shown = cells[35].slice(0, 7) === month ? cells : cells.slice(0, 35);
  const events = new Map<string, { label: string; title: string; exam?: boolean; ghost?: boolean }[]>();
  const push = (key: string, ev: { label: string; title?: string; exam?: boolean; ghost?: boolean }) =>
    events.set(key, [...(events.get(key) ?? []), { ...ev, title: ev.title ?? ev.label }]);
  for (const e of proposal?.plan.entries ?? []) {
    const p = parts(e.starts_at, tz);
    const name = taskName(e.task_id);
    push(p.key, { label: `${name} · ${fmtH(p.h)}`, title: `${name} · ${fmtH(p.h)} (${L("proposed", "đề xuất")})`, ghost: true });
  }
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
        <b>{dayLabel(first, vi, { month: "long", year: "numeric" })}</b>
        <IconButton label={L("Next month", "Tháng sau")} onClick={() => step(1)}>
          ›
        </IconButton>
      </div>
      <div className="month pl-month" role="grid" aria-label={L("Month calendar", "Lịch tháng")}>
        <div className="month-row" role="row">
          {weekDays(start).map((d) => (
            <div key={d} className="kicker" style={{ textAlign: "center" }} role="columnheader">
              {dayLabel(d, vi, { weekday: "short" }).toUpperCase()}
            </div>
          ))}
        </div>
        {Array.from({ length: shown.length / 7 }, (_, weekIdx) => (
          <div key={weekIdx} className="month-row" role="row">
            {shown.slice(weekIdx * 7, weekIdx * 7 + 7).map((d) => {
              const out = d.slice(0, 7) !== month;
              const evs = events.get(d) ?? [];
              return (
                <div key={d} className={`m${d === todayKey ? " today" : ""}${out ? " out" : ""}`} role="gridcell">
                  <div className="d">{Number(d.slice(8))}</div>
                  {!out &&
                    evs.slice(0, 3).map((e, i) => (
                      <div key={i} className={`ev${e.exam ? " exam" : ""}${e.ghost ? " ghost" : ""}`} title={e.title}>
                        {e.label}
                      </div>
                    ))}
                  {!out && evs.length > 3 && <div className="faint">+{evs.length - 3}</div>}
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </>
  );
}

function TasksCard({ tasks, tz, busy, onAdd, onEdit, onPlan, onToggle }: { tasks: Task[]; tz?: string; busy: boolean; onAdd: () => void; onEdit: (t: Task) => void; onPlan: () => void; onToggle: (t: Task) => void }) {
  const L = useL();
  const { vi } = useApp();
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
                  {status[t.status] ?? t.status} · {t.completed_minutes}/{t.duration_minutes} {L("min", "phút")} · {L("Due", "Hạn")} {stamp(t.due_at, tz, vi)}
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

/** A task form that was open when the session expired or the page reloaded. */
type KeptTask = { task: Task | null; values: Record<string, string> };

function TaskModal({ task, goals, onClose, onSaved }: { task: Task | null; goals: { id: string; title: string }[]; onClose: () => void; onSaved: (msg: string) => void }) {
  const L = useL();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [kept] = useState(() => readUnsaved<KeptTask>(TASK_KEY)?.values);
  const [values, setValues] = useState(kept);
  const unsaved = useMemo(() => ({ task, values }), [task, values]);
  useUnsaved(TASK_KEY, unsaved, Boolean(values));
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
      <form
        className="stack"
        onSubmit={(e) => void submit(e)}
        onChange={(e) => setValues(Object.fromEntries([...new FormData(e.currentTarget)].map(([k, v]) => [k, String(v)])))}
      >
        <h3>{title}</h3>
        <label className="field">
          {L("Task title", "Tên nhiệm vụ")}
          <input name="title" required maxLength={200} defaultValue={kept?.title ?? task?.title} />
        </label>
        <div className="grid g2">
          <label className="field">
            {L("Minutes", "Số phút")}
            <input name="minutes" type="number" min={Math.max(1, task?.completed_minutes ?? 1)} max={10080} required defaultValue={kept?.minutes ?? task?.duration_minutes ?? 45} />
          </label>
          <label className="field">
            {L("Priority", "Mức ưu tiên")}
            <select name="priority" defaultValue={kept?.priority ?? String(task?.priority ?? 2)}>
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
              <input name="due" type="datetime-local" required defaultValue={kept?.due ?? localAfter(1440)} />
            </label>
            <label className="field">
              {L("Goal", "Mục tiêu")}
              <select name="goal" defaultValue={kept?.goal ?? ""}>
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
  const { vi } = useApp();
  const length = minutesBetween(entry.starts_at, entry.ends_at);
  const [rawMinutes, setRawMinutes] = useState(String(length));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const early = Date.now() < Date.parse(entry.starts_at);
  const trimmed = rawMinutes.trim();
  const parsed = trimmed === "" ? NaN : Number(trimmed);
  const isWhole = /^\d+$/.test(trimmed) && Number.isInteger(parsed);
  const validMinutes = isWhole && parsed >= 1 && parsed <= length;
  const minutesHint = !trimmed
    ? L(`Enter a whole number between 1 and ${length} minutes.`, `Hãy nhập số nguyên từ 1 đến ${length} phút.`)
    : !isWhole
      ? L("Enter a whole number of minutes (e.g. 30).", "Hãy nhập số phút là số nguyên (ví dụ: 30).")
      : parsed < 1 || parsed > length
        ? L(`Enter a whole number between 1 and ${length} minutes.`, `Hãy nhập số nguyên từ 1 đến ${length} phút.`)
        : "";
  const send = async (status: "completed" | "missed") => {
    if (status === "completed" && !validMinutes) return;
    setBusy(true);
    setError("");
    try {
      await checkIn(entry.id, status, status === "completed" ? parsed : undefined);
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
            {stamp(entry.starts_at, tz, vi)} – {stamp(entry.ends_at, tz, vi).split(", ").pop()} · {entry.status === "completed" ? L(`${entry.actual_minutes} min recorded`, `đã ghi ${entry.actual_minutes} phút`) : entry.status === "missed" ? L("missed", "đã lỡ") : entry.status === "planned" ? L("planned", "đã lên lịch") : entry.status}
          </p>
        </div>
        {entry.status === "planned" ? (
          <>
            <label className="field">
              {L("Minutes studied", "Số phút đã học")}
              <input
                type="number"
                min={1}
                max={length}
                step={1}
                inputMode="numeric"
                value={rawMinutes}
                onChange={(e) => setRawMinutes(e.target.value)}
              />
            </label>
            {minutesHint ? (
              <p role="alert" className="pl-err" style={{ margin: 0 }}>
                {minutesHint}
              </p>
            ) : (
              <p className="faint" style={{ fontSize: 12, margin: 0 }}>
                {L(`Whole minutes, 1–${length}.`, `Số phút nguyên, từ 1 đến ${length}.`)}
              </p>
            )}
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
              <Button variant="primary" disabled={busy || early || !validMinutes} onClick={() => void send("completed")}>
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
