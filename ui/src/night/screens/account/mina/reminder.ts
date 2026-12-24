import type { Entry } from "../../../../api";
import type { TaskWithNode } from "../../plan/api";
import { fmtH, parts } from "../../plan/when";

const MINUTE = 60_000;
export const DAY = 24 * 60 * MINUTE;
/** The server's own lead for session reminders (REMINDER_LEAD in planning_service.py). */
const LEAD = 15 * MINUTE;

export interface Reminder {
  kind: "start" | "missed" | "due";
  /** What a dismissal remembers: every item this reminder speaks for. */
  keys: string[];
  /** The session or task its button opens in Schedule. */
  id: string;
  title: string;
  /** The stage to study, when the task belongs to one. */
  nodeId?: string | null;
  /** How many more items the same reminder covers. */
  more: number;
  at: string;
}

type Item = { id: string; at: string; task: TaskWithNode };

function remind(kind: Reminder["kind"], items: Item[], dismissed: readonly string[]): Reminder | null {
  const key = (i: Item) => `${kind}:${i.id}:${i.at}`;
  const left = items.filter((i) => !dismissed.includes(key(i)));
  if (!left.length) return null;
  const { id, at, task } = left[0];
  return { kind, keys: left.map(key), id, at, title: task.title, nodeId: task.roadmap_node_id, more: left.length - 1 };
}

/** The one thing worth saying now: a session starting, then sessions without a check-in, then own tasks due. */
export function pickReminder(
  data: { entries: Entry[]; tasks: TaskWithNode[] },
  userId: string,
  now: number,
  dismissed: readonly string[],
): Reminder | null {
  const pending = new Map(data.tasks.filter((t) => t.status === "pending").map((t) => [t.id, t]));
  // Latest first: the next session matters more than the one still running.
  const planned = data.entries
    .filter((e) => e.status === "planned" && pending.has(e.task_id))
    .map((e) => ({ id: e.id, at: e.starts_at, from: Date.parse(e.starts_at), to: Date.parse(e.ends_at), task: pending.get(e.task_id)! }))
    .sort((a, b) => b.from - a.from);
  for (const s of planned.filter((s) => now >= s.from - LEAD && now < s.to)) {
    const starting = remind("start", [s], dismissed);
    if (starting) return starting;
  }
  const ended = planned.filter((s) => s.to <= now && s.to > now - DAY);
  // A roadmap stage's due date is a planning target, and a known stage keeps a pending task: own tasks only.
  const due = [...pending.values()]
    .filter((t) => !t.roadmap_node_id && t.assignee_id === userId && Date.parse(t.due_at) > now && Date.parse(t.due_at) <= now + DAY)
    .sort((a, b) => Date.parse(a.due_at) - Date.parse(b.due_at))
    .map((t) => ({ id: t.id, at: t.due_at, task: t }));
  return remind("missed", ended, dismissed) ?? remind("due", due, dismissed);
}

export function reminderText({ kind, title, more, at }: Reminder, now: number, tz: string | undefined, vi: boolean): string {
  const today = parts(now, tz).key;
  const { key, h } = parts(at, tz);
  const [dayEn, dayVi] = key === today ? ["today", "hôm nay"] : key < today ? ["yesterday", "hôm qua"] : ["tomorrow", "ngày mai"];
  const time = fmtH(h);
  if (kind === "start") {
    const minutes = Math.ceil((Date.parse(at) - now) / MINUTE);
    if (minutes <= 0) return vi ? `Đến giờ học “${title}” rồi, từ ${time}.` : `It's time for “${title}”, planned for ${time}.`;
    return vi ? `“${title}” bắt đầu sau ${minutes} phút nữa, lúc ${time}.` : `“${title}” starts in ${minutes} min, at ${time}.`;
  }
  if (kind === "missed") {
    if (more) return vi ? `“${title}” và ${more} phiên khác chưa được điểm danh.` : `“${title}” and ${more} more are waiting for a check-in.`;
    return vi ? `Bạn đã học “${title}” ${dayVi} lúc ${time} chưa?` : `Did you study “${title}” ${dayEn} at ${time}?`;
  }
  if (more)
    return vi
      ? `“${title}” và ${more} nhiệm vụ khác sắp đến hạn, sớm nhất là ${dayVi} lúc ${time}.`
      : `“${title}” and ${more} more are due soon, the first ${dayEn} at ${time}.`;
  return vi ? `“${title}” đến hạn ${dayVi} lúc ${time}.` : `“${title}” is due ${dayEn} at ${time}.`;
}

/** Cleared when another account signs in (data/endSession.ts). */
const KEY = "pathly.mina.reminders";
export function readDismissed(): string[] {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(kept) ? kept : [];
  } catch {
    return [];
  }
}
export function saveDismissed(keys: string[]) {
  try {
    // Read again first: another tab may have dismissed something since. 200 outlasts the 24 hours a reminder lives.
    localStorage.setItem(KEY, JSON.stringify([...readDismissed(), ...keys].slice(-200)));
  } catch {
    /* storage unavailable: dismissed until the reminder is mounted again */
  }
}
