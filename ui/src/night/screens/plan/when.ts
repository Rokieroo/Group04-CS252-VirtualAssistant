/** Calendar helpers. Times show in the learner's server timezone (User.timezone). */

export interface Parts {
  /** yyyy-mm-dd in the zone. */
  key: string;
  y: number;
  mo: number;
  d: number;
  /** Hours since midnight, fractional. */
  h: number;
  /** 0 = Monday … 6 = Sunday. */
  wd: number;
}

const WD: Record<string, number> = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 };
const fmtCache = new Map<string, Intl.DateTimeFormat>();
function fmt(tz?: string) {
  const k = tz || "";
  let f = fmtCache.get(k);
  if (!f) {
    const opts: Intl.DateTimeFormatOptions = { hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", weekday: "short" };
    try {
      f = new Intl.DateTimeFormat("en-US", { ...opts, timeZone: tz || undefined });
    } catch {
      f = new Intl.DateTimeFormat("en-US", opts);
    }
    fmtCache.set(k, f);
  }
  return f;
}

export function parts(at: string | number | Date, tz?: string): Parts {
  const p: Record<string, string> = {};
  for (const x of fmt(tz).formatToParts(new Date(at))) p[x.type] = x.value;
  const y = +p.year;
  const mo = +p.month;
  const d = +p.day;
  return { key: `${p.year}-${p.month}-${p.day}`, y, mo, d, h: (+p.hour % 24) + +p.minute / 60, wd: WD[p.weekday] ?? 0 };
}

/** Exact integer minutes since midnight (0..1439) for `at` in `tz`. */
export function minutesOfDay(at: string | number | Date, tz?: string): number {
  const p: Record<string, string> = {};
  for (const x of fmt(tz).formatToParts(new Date(at))) p[x.type] = x.value;
  return (+p.hour % 24) * 60 + +p.minute;
}

/** Format minutes since midnight (0..1440) as "HH:MM". */
export function formatClock(totalMinutes: number): string {
  const clamped = Math.max(0, Math.min(1440, Math.round(totalMinutes)));
  const hh = Math.floor(clamped / 60);
  const mm = clamped % 60;
  return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

/** Parse "HH:MM" into minutes since midnight, or null if malformed. */
export function parseClock(value: string): number | null {
  const m = /^(\d{2}):(\d{2})$/.exec(value.trim());
  if (!m) return null;
  const hh = Number(m[1]);
  const mm = Number(m[2]);
  if (hh < 0 || hh > 23 || mm < 0 || mm > 59) return null;
  return hh * 60 + mm;
}

function isValidTimeZone(tz?: string): tz is string {
  if (!tz) return false;
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

function wallAsUtcMs(ms: number, tz: string): number {
  const p: Record<string, string> = {};
  for (const x of fmt(tz).formatToParts(new Date(ms))) p[x.type] = x.value;
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour % 24, +p.minute, 0, 0);
}

/**
 * Convert a wall-clock date (`yyyy-mm-dd`) and minutes since midnight (0..1440+) in `tz`
 * to a UTC epoch timestamp on a whole minute. Handles fixed-offset zones (e.g. Asia/Ho_Chi_Minh)
 * and DST transitions (spring-forward / fall-back).
 */
export function zonedTimeToUtcMs(key: string, totalMinutes: number, tz?: string): number {
  const dayDelta = Math.floor(totalMinutes / 1440);
  const rem = ((totalMinutes % 1440) + 1440) % 1440;
  const targetKey = dayDelta === 0 ? key : addDays(key, dayDelta);
  const [y, mo, d] = targetKey.split("-").map(Number);
  const hh = Math.floor(rem / 60);
  const mm = rem % 60;
  if (!isValidTimeZone(tz)) {
    return new Date(y, mo - 1, d, hh, mm, 0, 0).getTime();
  }
  const targetUtc = Date.UTC(y, mo - 1, d, hh, mm, 0, 0);
  // Two-pass fixed-point inversion using the zone's offset at the guessed instant.
  const guess1 = targetUtc - (wallAsUtcMs(targetUtc, tz) - targetUtc);
  const wall1 = wallAsUtcMs(guess1, tz);
  if (wall1 === targetUtc) return Math.round(guess1 / 60_000) * 60_000;
  const guess2 = guess1 - (wall1 - targetUtc);
  const wall2 = wallAsUtcMs(guess2, tz);
  if (wall2 === targetUtc) return Math.round(guess2 / 60_000) * 60_000;
  // Nonexistent spring-forward wall time (wall2 < targetUtc < wall1): keep the post-gap instant.
  return Math.round(guess1 / 60_000) * 60_000;
}

/** A calendar day (no time): a UTC midnight Date used only for date arithmetic. */
export const dayOf = (key: string) => new Date(key + "T00:00:00Z");
export const keyOf = (d: Date) => d.toISOString().slice(0, 10);
export const addDays = (key: string, n: number) => keyOf(new Date(dayOf(key).getTime() + n * 86_400_000));
/** Monday of the week holding `key`. */
export const mondayOf = (key: string) => addDays(key, -((dayOf(key).getUTCDay() + 6) % 7));
export const weekDays = (monday: string) => Array.from({ length: 7 }, (_, i) => addDays(monday, i));

export const fmtH = (h: number) => {
  const total = Math.round(h * 60);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
};
export const minutesBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 60000);

/** Overlap duration in milliseconds between `[startsAt, endsAt]` and `[windowStartMs, windowEndMs]`. */
export function overlapMs(startsAt: string, endsAt: string, windowStartMs: number, windowEndMs: number): number {
  const startMs = Date.parse(startsAt);
  const endMs = Date.parse(endsAt);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || !Number.isFinite(windowStartMs) || !Number.isFinite(windowEndMs)) return 0;
  return Math.max(0, Math.min(endMs, windowEndMs) - Math.max(startMs, windowStartMs));
}

/** Overlap duration in rounded minutes between `[startsAt, endsAt]` and `[windowStartMs, windowEndMs]`. */
export function overlapMinutes(startsAt: string, endsAt: string, windowStartMs: number, windowEndMs: number): number {
  return Math.round(overlapMs(startsAt, endsAt, windowStartMs, windowEndMs) / 60_000);
}

const lang = (vi: boolean) => (vi ? "vi-VN" : "en-US");
export const dayLabel = (key: string, vi: boolean, o: Intl.DateTimeFormatOptions) => dayOf(key).toLocaleDateString(lang(vi), { ...o, timeZone: "UTC" });
export function rangeLabel(from: string, to: string, vi: boolean) {
  const a = dayOf(from);
  const b = dayOf(to);
  const sameMonth = a.getUTCMonth() === b.getUTCMonth();
  const left = dayLabel(from, vi, { month: "short", day: "numeric" });
  const right = sameMonth && !vi ? String(b.getUTCDate()) : dayLabel(to, vi, { month: "short", day: "numeric" });
  return `${left} – ${right}, ${b.getUTCFullYear()}`;
}
/** "Dec 9, 18:30" in the zone. */
export function stamp(at: string, tz: string | undefined, vi: boolean) {
  try {
    return new Date(at).toLocaleString(lang(vi), { timeZone: tz || undefined, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  } catch {
    return new Date(at).toLocaleString(lang(vi), { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }
}

/** A `datetime-local` value `minutes` from now in `tz` (or browser time when omitted). */
export function localAfter(minutes: number, tz?: string) {
  const target = Date.now() + minutes * 60_000;
  const p = parts(target, tz);
  return `${p.key}T${formatClock(minutesOfDay(target, tz))}`;
}
export function isoOf(local: string, tz?: string) {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})/.exec(local.trim());
  if (!m) return new Date(local).toISOString();
  return new Date(zonedTimeToUtcMs(m[1], Number(m[2]) * 60 + Number(m[3]), tz)).toISOString();
}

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
