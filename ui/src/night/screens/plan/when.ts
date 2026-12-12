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

/** A calendar day (no time): a UTC midnight Date used only for date arithmetic. */
export const dayOf = (key: string) => new Date(key + "T00:00:00Z");
export const keyOf = (d: Date) => d.toISOString().slice(0, 10);
export const addDays = (key: string, n: number) => keyOf(new Date(dayOf(key).getTime() + n * 86_400_000));
/** Monday of the week holding `key`. */
export const mondayOf = (key: string) => addDays(key, -((dayOf(key).getUTCDay() + 6) % 7));
export const weekDays = (monday: string) => Array.from({ length: 7 }, (_, i) => addDays(monday, i));

export const fmtH = (h: number) => `${Math.floor(h)}:${String(Math.round((h % 1) * 60)).padStart(2, "0")}`;
export const minutesBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 60000);

const lang = (k12: boolean) => (k12 ? "vi-VN" : "en-US");
export const dayLabel = (key: string, k12: boolean, o: Intl.DateTimeFormatOptions) => dayOf(key).toLocaleDateString(lang(k12), { ...o, timeZone: "UTC" });
export function rangeLabel(from: string, to: string, k12: boolean) {
  const a = dayOf(from);
  const b = dayOf(to);
  const sameMonth = a.getUTCMonth() === b.getUTCMonth();
  const left = dayLabel(from, k12, { month: "short", day: "numeric" });
  const right = sameMonth && !k12 ? String(b.getUTCDate()) : dayLabel(to, k12, { month: "short", day: "numeric" });
  return `${left} – ${right}, ${b.getUTCFullYear()}`;
}
/** "Dec 9, 18:30" in the zone. */
export function stamp(at: string, tz: string | undefined, k12: boolean) {
  try {
    return new Date(at).toLocaleString(lang(k12), { timeZone: tz || undefined, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  } catch {
    return new Date(at).toLocaleString(lang(k12), { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }
}

/** A `datetime-local` value `minutes` from now (browser time, like the classic forms). */
export function localAfter(minutes: number) {
  const date = new Date(Date.now() + minutes * 60_000);
  date.setSeconds(0, 0);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}
export const isoOf = (local: string) => new Date(local).toISOString();
