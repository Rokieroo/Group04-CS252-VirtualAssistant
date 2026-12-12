import "./preview";
import "./plan.css";
import { useState, type FormEvent } from "react";
import type { Entry, Goal, Report } from "../../../api";
import { call, errorMessage } from "../../../api/backend";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { href } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Empty, Head, Skeleton, useToast } from "../../ui/kit";
import { addGoal, editGoal, fetchReminder, isEmptyWeek, loadWeekly, setWeeklyReminder } from "./api";
import { useOpenStage } from "./common";
import { addDays, dayLabel, minutesBetween, parts, rangeLabel } from "./when";

/** Weekly recap (#340): what the week held, from GET /reports/weekly, plus the reminder setting. */
export default function Recap() {
  const { k12 } = useApp();
  const L = (en: string, vi: string) => (k12 ? vi : en);
  useCrumb([L("Weekly recap", "Tổng kết tuần")]);
  const weekly = useAsync(() => loadWeekly(), []);
  const reminder = useAsync(() => fetchReminder().catch(() => null), []);

  if (weekly.error)
    return (
      <>
        <Head title={L("Week in review", "Tổng kết tuần")} />
        <Alert tone="red" action={<Button sm onClick={weekly.reload}>{L("Retry weekly summary", "Thử lại tổng kết tuần")}</Button>}>
          {weekly.error}
        </Alert>
      </>
    );
  if (!weekly.data)
    return (
      <div role="status" aria-label={L("Loading weekly summary…", "Đang tải tổng kết tuần…")}>
        <Skeleton height={60} />
        <div style={{ height: 16 }} />
        <Skeleton height={260} />
      </div>
    );
  const { report, goals } = weekly.data;
  const range = rangeLabel(report.start_date, report.end_date, k12);
  const settings = <ReminderToggle report={report} onSaved={weekly.reload} />;

  if (isEmptyWeek(report))
    return (
      <>
        <Head
          title={
            <>
              <span className="kicker pl-kick">{range}</span>
              <span className="pl-h1">{L("Your first week", "Tuần đầu tiên của bạn")}</span>
            </>
          }
          sub={L("Not much to sum up yet, and that’s fine.", "Chưa có nhiều để tổng kết, và điều đó hoàn toàn ổn.")}
        />
        <Empty
          title={L("Your recap starts next Sunday", "Bản tổng kết sẽ có vào Chủ nhật tới")}
          action={<Button variant="primary" href={href("schedule")}>{L("Plan this week", "Lên lịch tuần này")}</Button>}
        >
          {L(
            "After a week of study we’ll show what you finished, time spent versus plan, and what to review.",
            "Sau một tuần học, Pathly sẽ cho bạn thấy những gì đã hoàn thành, thời gian học so với kế hoạch và phần cần ôn lại.",
          )}
        </Empty>
        <div style={{ marginTop: 16 }}>{settings}</div>
      </>
    );

  const milestone = report.upcoming_milestones?.[0];
  return (
    <>
      <Head
        title={
          <>
            <span className="kicker pl-kick">{range}</span>
            <span className="pl-h1">{L("Week in review", "Tổng kết tuần")}</span>
          </>
        }
        sub={headline(report, L)}
        actions={<Button href={href("schedule")}>{L("Open schedule", "Mở lịch học")}</Button>}
      />
      {reminder.data?.reminder_due && (
        <Alert tone="teal" icon="✓">
          {L("You can review your study week whenever it suits you.", "Bạn có thể xem lại tuần học bất cứ lúc nào thuận tiện.")}
        </Alert>
      )}
      <div className="grid pl-four">
        <div className="card stat">
          <span className="kicker">{L("Stages done", "Bước học xong")}</span>
          <b>{report.completed_nodes ?? 0}</b>
          <span className="muted" style={{ fontSize: 12.5 }}>
            {L(`${report.review_count ?? 0} reviews`, `${report.review_count ?? 0} lượt ôn tập`)}
          </span>
        </div>
        <div className="card stat">
          <span className="kicker">{L("Behind", "Bị chậm")}</span>
          <b style={report.overdue_nodes ? { color: "var(--amber)" } : undefined}>{report.overdue_nodes ?? 0}</b>
          <span className="muted" style={{ fontSize: 12.5 }}>
            {L(`stages overdue · ${report.missed_sessions} missed sessions`, `bước quá hạn · ${report.missed_sessions} phiên đã lỡ`)}
          </span>
        </div>
        <div className="card stat">
          <span className="kicker">{L("Studied", "Đã học")}</span>
          <b>{hours(report.completed_minutes)} h</b>
          <span className="muted" style={{ fontSize: 12.5 }}>
            {L(`of ${hours(report.planned_minutes)} h planned`, `trên ${hours(report.planned_minutes)} giờ dự kiến`)}
          </span>
        </div>
        <div className="card stat">
          <span className="kicker">{L("Tasks", "Nhiệm vụ")}</span>
          <b>
            {report.completed_tasks}/{report.total_tasks}
          </b>
          <span className="muted" style={{ fontSize: 12.5 }}>
            {milestone ? `${L("Next", "Sắp tới")}: ${milestone.title}` : L(`${report.completion_percent}% complete`, `hoàn thành ${report.completion_percent}%`)}
          </span>
        </div>
      </div>
      <div className="grid g2" style={{ marginTop: 16 }}>
        <HoursCard report={report} L={L} />
        <div className="card">
          <h3>{L("Stages to review", "Bước học cần ôn lại")}</h3>
          <NodeList nodes={report.review_nodes} L={L} />
          <h3 style={{ marginTop: 16 }}>{L("Milestones in the next 7 days", "Cột mốc trong 7 ngày tới")}</h3>
          <NodeList nodes={report.upcoming_milestones} L={L} />
        </div>
      </div>
      <NextWeek report={report} goals={goals} onSaved={weekly.reload} L={L} />
      <div style={{ marginTop: 16 }}>{settings}</div>
    </>
  );
}

type Lx = (en: string, vi: string) => string;
const hours = (m: number) => Math.round((m / 60) * 100) / 100;
function headline(r: Report, L: Lx) {
  if ((r.overdue_nodes ?? 0) > 0 || r.missed_sessions > 0) return L("A busy week. A few things moved; your schedule can catch them up.", "Một tuần bận rộn. Vài việc bị dời lại, lịch học sẽ giúp bạn bắt kịp.");
  if (r.planned_minutes && r.completed_minutes >= r.planned_minutes) return L("Right on plan. Nice, steady work.", "Đúng kế hoạch. Bạn học rất đều đặn.");
  return L("A steady week. Here’s how it went.", "Một tuần ổn định. Đây là kết quả của bạn.");
}

/** Report stages can belong to any course: switch to the stage's course before opening it. */
function NodeList({ nodes, L }: { nodes?: { id: string; title: string; roadmap_id: string }[]; L: Lx }) {
  const openStage = useOpenStage();
  const [error, setError] = useState("");
  if (!nodes?.length) return <p className="muted" style={{ fontSize: 12.5 }}>{L("Nothing here this week.", "Tuần này chưa có.")}</p>;
  return (
    <>
      <ul className="pl-nodes">
        {nodes.map((n) => (
          <li key={n.id}>
            <a
              className="wiki"
              href={href("stage", n.id)}
              onClick={(e) => {
                e.preventDefault();
                setError("");
                void openStage(n.id).catch((err) => setError(errorMessage(err)));
              }}
            >
              {n.title}
            </a>
          </li>
        ))}
      </ul>
      {error && (
        <p role="alert" className="pl-err">
          {error}
        </p>
      )}
    </>
  );
}

/** Planned vs checked-in minutes per day of the report week, from the calendar entries. */
function HoursCard({ report, L }: { report: Report; L: Lx }) {
  const { user, k12 } = useApp();
  const entries = useAsync(() => call<Entry[]>("/schedule"), []);
  const days = Array.from({ length: 7 }, (_, i) => addDays(report.start_date, i));
  const plan = new Map<string, number>();
  const done = new Map<string, number>();
  for (const e of entries.data ?? []) {
    const k = parts(e.starts_at, user?.timezone).key;
    plan.set(k, (plan.get(k) ?? 0) + minutesBetween(e.starts_at, e.ends_at));
    if (e.status === "completed") done.set(k, (done.get(k) ?? 0) + e.actual_minutes);
  }
  const max = Math.max(60, ...days.map((d) => Math.max(plan.get(d) ?? 0, done.get(d) ?? 0)));
  return (
    <div className="card">
      <div className="row between">
        <h3>{L("Time studied vs plan", "Thời gian học so với kế hoạch")}</h3>
        <div className="legend">
          <span>
            <i className="dot" style={{ background: "var(--lav)" }} />
            {L("Studied", "Đã học")}
          </span>
          <span>
            <i className="dot" style={{ background: "rgb(255 255 255/.2)" }} />
            {L("Planned", "Dự kiến")}
          </span>
        </div>
      </div>
      {entries.error ? (
        <Alert tone="red" action={<Button sm onClick={entries.reload}>{L("Retry", "Thử lại")}</Button>}>
          {entries.error}
        </Alert>
      ) : (
        <div className="hours" role="img" aria-label={L(`${report.completed_minutes} of ${report.planned_minutes} planned minutes studied`, `Đã học ${report.completed_minutes}/${report.planned_minutes} phút dự kiến`)}>
          {days.map((d) => (
            <div className="col" key={d}>
              <div className="bars">
                <i className="plan" style={{ height: `${((plan.get(d) ?? 0) / max) * 100}%` }} />
                <i className="act" style={{ height: `${((done.get(d) ?? 0) / max) * 100}%` }} />
              </div>
              <small className="faint">{dayLabel(d, k12, { weekday: "narrow" })}</small>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** Next week's goal, as the classic weekly summary: pick a goal due next week or add one. */
function NextWeek({ report, goals, onSaved, L }: { report: Report; goals: Goal[]; onSaved: () => void; L: Lx }) {
  const toast = useToast();
  const deadline = report.next_week_deadline;
  const due = deadline
    ? goals.filter((g) => g.due_at && Date.parse(g.due_at) <= Date.parse(deadline) && Date.parse(g.due_at) > Date.parse(deadline) - 7 * 86_400_000)
    : [];
  const [goalId, setGoalId] = useState(due[0]?.id ?? "");
  const [title, setTitle] = useState(due[0]?.title ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (!deadline) return null;
  async function save(e: FormEvent) {
    e.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    setError("");
    try {
      if (goalId) await editGoal(goalId, title.trim(), goals.find((g) => g.id === goalId)?.due_at ?? deadline);
      else await addGoal(title.trim(), deadline);
      toast(L("Next week's goal saved.", "Đã lưu mục tiêu tuần tới."));
      onSaved();
    } catch (err) {
      setError(errorMessage(err, L("Could not save the change.", "Không lưu được thay đổi.")));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="card" style={{ marginTop: 16 }} onSubmit={(e) => void save(e)}>
      <div className="row between">
        <div>
          <h3>{L("Plan next week", "Kế hoạch tuần tới")}</h3>
          <p className="muted" style={{ fontSize: 12.5, margin: "4px 0 0" }}>
            {L("Set one goal. You can change it any time.", "Đặt một mục tiêu. Bạn có thể đổi bất cứ lúc nào.")}
          </p>
        </div>
        <Button type="submit" variant="primary" disabled={busy || !title.trim()}>
          {L("Save", "Lưu")}
        </Button>
      </div>
      <div className="grid g2" style={{ marginTop: 14 }}>
        {due.length > 0 && (
          <label className="field">
            {L("Goal", "Mục tiêu")}
            <select
              value={goalId}
              onChange={(e) => {
                setGoalId(e.target.value);
                setTitle(goals.find((g) => g.id === e.target.value)?.title ?? "");
              }}
            >
              <option value="">{L("Add a goal", "Thêm mục tiêu")}</option>
              {due.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.title}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="field">
          {L("Next week's goal", "Mục tiêu tuần tới")}
          <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} placeholder={L("Finish this week's stages before the review", "Hoàn thành các bước học tuần này trước buổi ôn tập")} />
        </label>
      </div>
      {error && (
        <p role="alert" className="pl-err">
          {error}
        </p>
      )}
    </form>
  );
}

function ReminderToggle({ report, onSaved }: { report: Report; onSaved: () => void }) {
  const { k12 } = useApp();
  const L = (en: string, vi: string) => (k12 ? vi : en);
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [on, setOn] = useState(report.reminder_enabled ?? false);
  async function change(next: boolean) {
    setBusy(true);
    setError("");
    setOn(next);
    try {
      await setWeeklyReminder(next);
      toast(L("Reminder setting saved.", "Đã lưu cài đặt nhắc nhở."));
      onSaved();
    } catch (e) {
      setOn(!next);
      setError(errorMessage(e, L("Could not save the change.", "Không lưu được thay đổi.")));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="card tight pl-reminder">
      <label className="row between" style={{ width: "100%", cursor: "pointer" }}>
        <span>
          <b>{L("Weekly recap reminder", "Nhắc tổng kết tuần")}</b>
          <span className="faint" style={{ display: "block", fontSize: 12.5 }}>
            {L("A gentle nudge on Sunday when your recap is ready.", "Một lời nhắc nhẹ vào Chủ nhật khi bản tổng kết sẵn sàng.")}
          </span>
        </span>
        <input type="checkbox" role="switch" className="pl-switch" checked={on} disabled={busy} onChange={(e) => void change(e.target.checked)} aria-label={L("Weekly recap reminder", "Nhắc tổng kết tuần")} />
      </label>
      {error && (
        <p role="alert" className="pl-err">
          {error}
        </p>
      )}
    </div>
  );
}
