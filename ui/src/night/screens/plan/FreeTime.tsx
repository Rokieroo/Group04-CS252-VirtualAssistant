import { useMemo, useState, type FormEvent } from "react";
import type { Window as FreeWindow } from "../../../api";
import { errorMessage } from "../../../api/backend";
import { Alert, Button, Modal } from "../../ui/kit";
import { FREE_TIME_KEY, readUnsaved, useUnsaved } from "../../data/unsaved";
import { putAvailability } from "./api";
import { roundHours, type LearningPreferences } from "../account/studyTime";
import { useL } from "./common";
import { addDays, dayOf, formatClock, minutesOfDay, parseClock, parts, zonedTimeToUtcMs } from "./when";

export interface DayRange {
  start: string;
  end: string;
}

/** 7 entries indexed 0 = Monday … 6 = Sunday. */
export type WeeklyPattern = [DayRange[], DayRange[], DayRange[], DayRange[], DayRange[], DayRange[], DayRange[]];

export const MAX_AVAILABILITY_WINDOWS = 200;
export const DEFAULT_HORIZON_WEEKS = 8;

const WEEKDAYS: readonly [string, string][] = [
  ["Monday", "Thứ 2"],
  ["Tuesday", "Thứ 3"],
  ["Wednesday", "Thứ 4"],
  ["Thursday", "Thứ 5"],
  ["Friday", "Thứ 6"],
  ["Saturday", "Thứ 7"],
  ["Sunday", "Chủ nhật"],
];

export type DayValidationCode = "incomplete" | "order" | "overlap";

/** 23:59, the latest value a native <input type="time"> holds. */
const LAST_MINUTE = 23 * 60 + 59;

const emptyPattern = (): WeeklyPattern => [[], [], [], [], [], [], []];

/** Extract non-overlapping HH:MM ranges falling on local day `key` in `tz`. */
function rangesOnDay(windows: readonly { starts_at: string; ends_at: string }[], key: string, tz?: string): DayRange[] {
  const dayStart = zonedTimeToUtcMs(key, 0, tz);
  const dayEnd = zonedTimeToUtcMs(addDays(key, 1), 0, tz);
  const found: { s: number; e: number }[] = [];
  for (const w of windows) {
    const ws = Date.parse(w.starts_at);
    const we = Date.parse(w.ends_at);
    if (!Number.isFinite(ws) || !Number.isFinite(we) || we <= dayStart || ws >= dayEnd) continue;
    const s = Math.max(ws, dayStart);
    const e = Math.min(we, dayEnd);
    if (e <= s) continue;
    const startMin = s === dayStart ? 0 : minutesOfDay(s, tz);
    // Native <input type="time"> represents 00:00..23:59; clamp exact midnight end to 23:59.
    const endMin = e === dayEnd ? LAST_MINUTE : minutesOfDay(e, tz);
    if (endMin > startMin) found.push({ s: startMin, e: endMin });
  }
  found.sort((a, b) => a.s - b.s || a.e - b.e);
  const unique: DayRange[] = [];
  for (const item of found) {
    const start = formatClock(item.s);
    const end = formatClock(item.e);
    if (!unique.some((u) => u.start === start && u.end === end)) unique.push({ start, end });
  }
  return unique;
}

/**
 * Derive a Mon–Sun weekly pattern from existing availability windows over the next 7 days
 * starting today in `tz`. Today's weekday is read from the same day next week: saving drops
 * or trims today's ranges that already began, and those are not the learner's weekly times.
 */
export function prefillWeeklyPattern(
  windows: readonly { starts_at: string; ends_at: string }[],
  nowMs = Date.now(),
  tz?: string,
): WeeklyPattern {
  const pattern = emptyPattern();
  if (!windows.length) return pattern;
  const todayKey = parts(nowMs, tz).key;
  for (let offset = 0; offset < 7; offset++) {
    const key = addDays(todayKey, offset);
    const wd = (dayOf(key).getUTCDay() + 6) % 7;
    const nextWeek = offset === 0 ? rangesOnDay(windows, addDays(todayKey, 7), tz) : [];
    pattern[wd] = nextWeek.length ? nextWeek : rangesOnDay(windows, key, tz);
  }
  return pattern;
}

/** Days before the last free window at which the schedule offers to extend it. */
export const RENEW_WITHIN_DAYS = 14;

/** The weekly pattern of the last 7 days that have free time, also once it has all passed. */
export function lastWeeklyPattern(windows: readonly { starts_at: string; ends_at: string }[], tz?: string): WeeklyPattern {
  const last = Math.max(...windows.map((w) => Date.parse(w.starts_at)).filter(Number.isFinite));
  if (!Number.isFinite(last)) return emptyPattern();
  return prefillWeeklyPattern(windows, zonedTimeToUtcMs(addDays(parts(last, tz).key, -6), 0, tz), tz);
}

/** The last day with free time when it is near or past, else null: time to extend it. */
export function freeTimeEnding(windows: readonly { ends_at: string }[], nowMs: number): number | null {
  const last = Math.max(...windows.map((w) => Date.parse(w.ends_at)).filter(Number.isFinite));
  return Number.isFinite(last) && last - nowMs <= RENEW_WITHIN_DAYS * 86_400_000 ? last : null;
}

/** Validate one weekday's ranges: complete times, end > start, and no overlaps. */
export function validateDayRanges(ranges: readonly DayRange[]): DayValidationCode | null {
  const parsed: { s: number; e: number }[] = [];
  for (const r of ranges) {
    const s = parseClock(r.start);
    const e = parseClock(r.end);
    if (s === null || e === null) return "incomplete";
    if (e <= s) return "order";
    parsed.push({ s, e });
  }
  parsed.sort((a, b) => a.s - b.s || a.e - b.e);
  for (let i = 1; i < parsed.length; i++) {
    if (parsed[i].s < parsed[i - 1].e) return "overlap";
  }
  return null;
}

/**
 * Expand a Mon–Sun weekly pattern into whole-minute UTC ISO windows over the next `weeks` weeks
 * starting today in `tz`. Skips ranges already over today, trims an in-progress range to start
 * at the next whole minute, and shortens the horizon by whole days to stay within `maxWindows`.
 */
export function expandWeeklyPattern(
  pattern: readonly (readonly DayRange[])[],
  nowMs = Date.now(),
  tz?: string,
  weeks = DEFAULT_HORIZON_WEEKS,
  maxWindows = MAX_AVAILABILITY_WINDOWS,
): { starts_at: string; ends_at: string }[] {
  const todayKey = parts(nowMs, tz).key;
  const nextWholeMinute = Math.ceil(nowMs / 60_000) * 60_000;
  const totalDays = Math.max(0, Math.round(weeks * 7));
  const out: { starts_at: string; ends_at: string }[] = [];

  for (let offset = 0; offset < totalDays; offset++) {
    const key = addDays(todayKey, offset);
    const wd = (dayOf(key).getUTCDay() + 6) % 7;
    const ranges = [...(pattern[wd] ?? [])]
      .map((r) => ({ s: parseClock(r.start), e: parseClock(r.end) }))
      .filter((r): r is { s: number; e: number } => r.s !== null && r.e !== null && r.e > r.s)
      .sort((a, b) => a.s - b.s || a.e - b.e);

    const dayWindows: { starts_at: string; ends_at: string }[] = [];
    for (const r of ranges) {
      let startMs = zonedTimeToUtcMs(key, r.s, tz);
      const endMs = zonedTimeToUtcMs(key, r.e, tz);
      if (endMs <= nowMs) continue;
      if (startMs < nextWholeMinute) startMs = nextWholeMinute;
      if (endMs <= startMs) continue;
      dayWindows.push({
        starts_at: new Date(startMs).toISOString(),
        ends_at: new Date(endMs).toISOString(),
      });
    }

    if (out.length + dayWindows.length > maxWindows) {
      if (out.length === 0) out.push(...dayWindows.slice(0, maxWindows));
      break;
    }
    out.push(...dayWindows);
  }
  return out;
}

/** Pick a sensible non-overlapping default range when adding a new slot to a day. */
function nextDefaultRange(existing: readonly DayRange[]): DayRange {
  if (!existing.length) return { start: "19:00", end: "21:00" };
  const parsed = existing
    .map((r) => ({ s: parseClock(r.start), e: parseClock(r.end) }))
    .filter((r): r is { s: number; e: number } => r.s !== null && r.e !== null)
    .sort((a, b) => a.e - b.e);
  const lastEnd = parsed[parsed.length - 1]?.e ?? 21 * 60;
  if (lastEnd + 90 <= LAST_MINUTE) {
    const s = lastEnd + 30;
    return { start: formatClock(s), end: formatClock(Math.min(LAST_MINUTE, s + 60)) };
  }
  const firstStart = Math.min(...parsed.map((r) => r.s));
  if (firstStart >= 90) {
    const e = firstStart - 30;
    return { start: formatClock(Math.max(0, e - 60)), end: formatClock(e) };
  }
  return { start: "08:00", end: "09:00" };
}

type EditableRange = DayRange & { id: string };

let nextRowId = 1;
const withIds = (pattern: WeeklyPattern): EditableRange[][] =>
  pattern.map((ranges) => ranges.map((r) => ({ ...r, id: `r${nextRowId++}` })));

export function FreeTimeModal({
  windows,
  tz,
  prefs,
  onClose,
  onSaved,
}: {
  windows: FreeWindow[];
  tz?: string;
  prefs?: LearningPreferences | null;
  onClose: () => void;
  onSaved: (cleared: boolean) => void;
}) {
  const L = useL();
  const [kept] = useState(() => readUnsaved<DayRange[][]>(FREE_TIME_KEY));
  const [initial] = useState(() => {
    if (kept) return withIds(kept as WeeklyPattern);
    const next = prefillWeeklyPattern(windows, Date.now(), tz);
    // Free time that has run out still says when this learner is usually free.
    return withIds(next.some((d) => d.length) ? next : lastWeeklyPattern(windows, tz));
  });
  const [days, setDays] = useState<EditableRange[][]>(initial);
  useUnsaved(FREE_TIME_KEY, days, Boolean(kept) || days !== initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const dayErrors = useMemo(() => days.map((ranges) => validateDayRanges(ranges)), [days]);
  const hasErrors = dayErrors.some(Boolean);
  const totalRanges = days.reduce((n, r) => n + r.length, 0);

  // Free time says when, the Settings limits say how much (#679): more than them is fine, but explained.
  const dayMinutes = days.map((ranges) => ranges.reduce((n, r) => n + (parseClock(r.end) ?? 0) - (parseClock(r.start) ?? 0), 0));
  const [daily, weekly] = [prefs?.max_daily_minutes, prefs?.weekly_hours];
  const exceeded = hasErrors
    ? []
    : [
        daily != null && Math.max(...dayMinutes) > daily && L(`${roundHours(daily / 60)} h a day`, `${roundHours(daily / 60)} giờ mỗi ngày`),
        weekly != null && dayMinutes.reduce((a, b) => a + b, 0) > weekly * 60 && L(`${weekly} h a week`, `${weekly} giờ mỗi tuần`),
      ].filter(Boolean);

  const errorText = (code: DayValidationCode) => {
    if (code === "incomplete") return L("Enter both a start and end time.", "Hãy nhập đủ giờ bắt đầu và kết thúc.");
    if (code === "order") return L("End time must be after start time.", "Giờ kết thúc phải sau giờ bắt đầu.");
    return L("Time ranges on the same day cannot overlap.", "Các khung giờ trong cùng một ngày không được trùng nhau.");
  };

  const addRange = (wd: number) =>
    setDays((prev) => prev.map((list, i) => (i === wd ? [...list, { ...nextDefaultRange(list), id: `r${nextRowId++}` }] : list)));

  const removeRange = (wd: number, id: string) =>
    setDays((prev) => prev.map((list, i) => (i === wd ? list.filter((r) => r.id !== id) : list)));

  const updateRange = (wd: number, id: string, field: "start" | "end", value: string) =>
    setDays((prev) => prev.map((list, i) => (i === wd ? list.map((r) => (r.id === id ? { ...r, [field]: value } : r)) : list)));

  const copyToWeekdays = () =>
    setDays((prev) => {
      const monday = prev[0];
      return prev.map((list, i) => (i >= 1 && i <= 4 ? monday.map((r) => ({ start: r.start, end: r.end, id: `r${nextRowId++}` })) : list));
    });

  async function save(e: FormEvent) {
    e.preventDefault();
    if (busy || hasErrors) return;
    setBusy(true);
    setError("");
    try {
      const expanded = expandWeeklyPattern(days, Date.now(), tz);
      await putAvailability(expanded);
      onSaved(expanded.length === 0);
    } catch (err) {
      setError(errorMessage(err, L("Could not save your free time.", "Không lưu được thời gian rảnh.")));
      setBusy(false);
    }
  }

  const title = L("Free time", "Thời gian rảnh");
  return (
    <Modal title={title} onClose={() => { if (!busy) onClose(); }} wide>
      <form className="stack" onSubmit={(e) => void save(e)}>
        <div className="row between">
          <div>
            <h3>{title}</h3>
            <p className="muted" style={{ fontSize: 12.5, margin: "4px 0 0" }}>
              {L(
                `Set when you are free each week. Pathly applies this schedule for up to ${DEFAULT_HORIZON_WEEKS} weeks.`,
                `Đặt khung giờ bạn rảnh mỗi tuần. Pathly áp dụng lịch này trong tối đa ${DEFAULT_HORIZON_WEEKS} tuần.`,
              )}
              {tz ? ` (${tz})` : ""}
            </p>
          </div>
          <Button sm variant="ghost" disabled={busy} onClick={onClose}>
            {L("Close", "Đóng")}
          </Button>
        </div>

        <Alert>
          {L(
            "Saving replaces your free time and clears future sessions that have not started yet so you can re-plan them.",
            "Khi lưu, lịch rảnh sẽ được thay thế và các phiên học sắp tới chưa bắt đầu sẽ bị xoá để bạn xếp lại lịch mới.",
          )}
        </Alert>

        <div className="ft-days">
          {WEEKDAYS.map(([en, vi], wd) => {
            const label = L(en, vi);
            const ranges = days[wd];
            const rowErr = dayErrors[wd];
            return (
              <div className="ft-day" key={en} data-weekday={wd}>
                <div className="ft-day-head">
                  <b>{label}</b>
                  <div className="row" style={{ gap: 6 }}>
                    {wd === 0 && (
                      <Button sm variant="ghost" disabled={busy || ranges.length === 0} onClick={copyToWeekdays}>
                        {L("Copy to weekdays", "Áp dụng T2–T6")}
                      </Button>
                    )}
                    <Button
                      sm
                      variant="ghost"
                      disabled={busy}
                      onClick={() => addRange(wd)}
                      aria-label={L(`Add range for ${en}`, `Thêm khung giờ cho ${vi}`)}
                    >
                      + {L("Add", "Thêm")}
                    </Button>
                  </div>
                </div>
                {ranges.length === 0 ? (
                  <span className="faint ft-empty">{L("Not available", "Không có giờ rảnh")}</span>
                ) : (
                  <div className="ft-ranges">
                    {ranges.map((r, idx) => (
                      <div className="ft-range" key={r.id}>
                        <input
                          type="time"
                          value={r.start}
                          disabled={busy}
                          aria-label={L(`${en} range ${idx + 1} start`, `${vi} khung ${idx + 1} bắt đầu`)}
                          onChange={(e) => updateRange(wd, r.id, "start", e.target.value)}
                        />
                        <span className="faint" aria-hidden="true">
                          –
                        </span>
                        <input
                          type="time"
                          value={r.end}
                          disabled={busy}
                          aria-label={L(`${en} range ${idx + 1} end`, `${vi} khung ${idx + 1} kết thúc`)}
                          onChange={(e) => updateRange(wd, r.id, "end", e.target.value)}
                        />
                        <Button
                          sm
                          variant="ghost"
                          disabled={busy}
                          onClick={() => removeRange(wd, r.id)}
                          aria-label={L(`Remove ${en} range ${idx + 1}`, `Xoá khung ${idx + 1} ${vi}`)}
                        >
                          ×
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
                {rowErr && (
                  <p role="alert" className="pl-err">
                    {errorText(rowErr)}
                  </p>
                )}
              </div>
            );
          })}
        </div>

        {exceeded.length > 0 && (
          <p role="status" className="muted">
            {L(
              `This is more than your study limit in Settings (${exceeded.join(", ")}). You can still save it: Pathly plans only up to the limit.`,
              `Giờ rảnh này nhiều hơn giới hạn học trong Cài đặt (${exceeded.join(", ")}). Bạn vẫn lưu được: Pathly chỉ xếp lịch trong giới hạn đó.`,
            )}
          </p>
        )}

        {totalRanges * DEFAULT_HORIZON_WEEKS > MAX_AVAILABILITY_WINDOWS && (
          <p role="status" className="muted">
            {L(
              `Only ${MAX_AVAILABILITY_WINDOWS} time slots can be saved. Later weeks may be skipped. Reduce the number of weekly slots to cover all ${DEFAULT_HORIZON_WEEKS} weeks.`,
              `Chỉ lưu được ${MAX_AVAILABILITY_WINDOWS} khung giờ. Một số tuần cuối có thể bị bỏ qua. Hãy giảm số khung giờ mỗi tuần để lưu đủ ${DEFAULT_HORIZON_WEEKS} tuần.`,
            )}
          </p>
        )}

        {error && (
          <p role="alert" className="pl-err">
            {error}
          </p>
        )}

        <div className="row between">
          <span className="faint" style={{ fontSize: 12 }}>
            {totalRanges === 0
              ? L("No ranges set. Saving clears your free time.", "Chưa đặt khung giờ nào. Lưu sẽ xoá toàn bộ giờ rảnh.")
              : L(`${totalRanges} weekly range${totalRanges === 1 ? "" : "s"} set.`, `Đã đặt ${totalRanges} khung giờ mỗi tuần.`)}
          </span>
          <div className="row" style={{ gap: 8 }}>
            <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>
              {L("Cancel", "Huỷ")}
            </Button>
            <Button type="submit" variant="primary" disabled={busy || hasErrors}>
              {busy ? L("Saving…", "Đang lưu…") : L("Save", "Lưu")}
            </Button>
          </div>
        </div>
      </form>
    </Modal>
  );
}
